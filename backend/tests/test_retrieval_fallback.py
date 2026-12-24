"""B2 检索降级矩阵与故障隔离测试（全部 mock，不调用真实外部服务）。"""

from __future__ import annotations

import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.db import SessionLocal, ensure_fts
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock
from app.routers.ask import _HONEST_NO_HIT
from app.services import embeddings
from app.services.embeddings import ProviderCallError
from app.services.retrieval import retrieve

FAKE_KEY = "sk-fake-test-key-not-real-123456"


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, json_error: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("not json")
        return self._payload


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()
    embeddings.reset_usage_stats()
    monkeypatch.delenv(embeddings.CACHE_DIR_ENV, raising=False)
    monkeypatch.delenv(embeddings.CACHE_MAX_ENV, raising=False)
    yield
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()


def _enable_hybrid(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_retrieval", True
    )


def _make_task(blocks: list[dict], **task_kwargs) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="a.pdf",
            status="completed",
            **task_kwargs,
        )
        session.add(task)
        session.flush()
        for idx, item in enumerate(blocks, start=1):
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=item.get("block_id", f"p0_b{idx}"),
                    text=item.get("text", "orig"),
                    translated=item.get("translated"),
                    layout=item.get("layout"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def _task_with_hits() -> int:
    return _make_task(
        [
            {
                "block_id": "p0_b1",
                "text": "实验方法使用卷积神经网络进行图像分类",
                "translated": "实验方法使用卷积神经网络进行图像分类",
            },
            {
                "block_id": "p0_b2",
                "text": "实验方法采用随机梯度下降优化",
                "translated": "实验方法采用随机梯度下降优化",
            },
        ]
    )


def _embedding_ok_payload(payload: dict) -> dict:
    inputs = payload.get("input") or []
    return {
        "data": [
            {"index": idx, "embedding": [1.0, 0.0]} for idx in range(len(inputs))
        ],
        "usage": {"total_tokens": 5 * len(inputs)},
    }


def _retrieve_auto(task_id: int):
    with SessionLocal() as db:
        return retrieve(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            query="实验方法是什么",
            requested="auto",
        )


# ---- embedding 失败矩阵 ----

@pytest.mark.parametrize(
    ("mode", "expected_code", "expected_attempts", "expected_sleeps"),
    [
        ("429", "embedding_rate_limited", 3, 2),
        ("500", "embedding_unavailable", 3, 2),
        ("timeout", "embedding_timeout", 3, 2),
        ("bad_json", "embedding_unavailable", 1, 0),
    ],
)
def test_embedding_failure_degrades_to_fts(
    monkeypatch,
    caplog,
    mode: str,
    expected_code: str,
    expected_attempts: int,
    expected_sleeps: int,
) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", FAKE_KEY)
    sleeps: list = []
    calls: list = []
    monkeypatch.setattr(embeddings, "_sleep", lambda delay: sleeps.append(delay))

    def fake_post(url, payload, timeout, api_key):
        calls.append(url)
        if mode == "429":
            return FakeResponse(429)
        if mode == "500":
            return FakeResponse(500)
        if mode == "timeout":
            raise httpx.ReadTimeout("timeout")
        return FakeResponse(200, json_error=True)

    monkeypatch.setattr(embeddings, "_http_post", fake_post)
    task_id = _task_with_hits()
    caplog.set_level(logging.WARNING)
    result = _retrieve_auto(task_id)

    assert result.used == "fts"
    assert result.degraded is True
    assert result.fallback_reason == expected_code
    assert result.error == expected_code
    assert len(calls) == expected_attempts
    assert len(sleeps) == expected_sleeps
    assert [s["name"] for s in result.stages] == ["fts", "dense"]
    assert result.stages[0]["ok"] is True
    assert result.stages[1]["ok"] is False
    assert result.stages[1]["n_out"] == 0
    assert result.items
    for cand in result.items:
        assert set(cand.scores) == {"fts"}
        assert set(cand.ranks) == {"fts"}
    # 失败不缓存
    assert embeddings.cache_size() == 0
    # 日志与错误信息不包含 Key
    assert FAKE_KEY not in caplog.text
    assert FAKE_KEY not in str(result.error)
    assert FAKE_KEY not in str(result.fallback_reason)


def test_embedding_missing_key_degrades_without_http(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", None)

    def forbid_post(*args, **kwargs):
        raise AssertionError("无 Key 时不应发 HTTP 请求")

    monkeypatch.setattr(embeddings, "_http_post", forbid_post)
    task_id = _task_with_hits()
    result = _retrieve_auto(task_id)
    assert result.used == "fts"
    assert result.degraded is True
    assert result.fallback_reason == "embedding_config_missing"
    assert result.error == "embedding_config_missing"
    assert result.items
    assert all(set(c.scores) == {"fts"} for c in result.items)
    assert result.stages[1]["ok"] is False


# ---- rerank 失败矩阵 ----

@pytest.mark.parametrize(
    ("mode", "expected_code", "expected_attempts", "expected_sleeps"),
    [
        ("429", "rerank_rate_limited", 3, 2),
        ("500", "rerank_unavailable", 3, 2),
        ("timeout", "rerank_timeout", 3, 2),
        ("bad_json", "rerank_unavailable", 1, 0),
    ],
)
def test_rerank_failure_falls_back_to_rrf(
    monkeypatch,
    mode: str,
    expected_code: str,
    expected_attempts: int,
    expected_sleeps: int,
) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", FAKE_KEY)
    sleeps: list = []
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "_sleep", lambda delay: sleeps.append(delay))

    def fake_post(url, payload, timeout, api_key):
        if url.endswith("/rerank"):
            rerank_calls.append(payload)
            if mode == "429":
                return FakeResponse(429)
            if mode == "500":
                return FakeResponse(500)
            if mode == "timeout":
                raise httpx.ReadTimeout("timeout")
            return FakeResponse(200, json_error=True)
        return FakeResponse(200, _embedding_ok_payload(payload))

    monkeypatch.setattr(embeddings, "_http_post", fake_post)
    task_id = _task_with_hits()
    result = _retrieve_auto(task_id)

    assert result.used == "hybrid_rrf"
    assert result.degraded is True
    assert result.fallback_reason == expected_code
    assert result.error == expected_code
    assert len(rerank_calls) == expected_attempts
    assert len(sleeps) == expected_sleeps
    assert [s["name"] for s in result.stages] == ["fts", "dense", "rrf", "rerank"]
    assert result.stages[3]["ok"] is False
    assert result.stages[3]["n_in"] == len(result.items)
    assert result.items
    for cand in result.items:
        assert "rerank" not in cand.scores
        assert "rerank" not in cand.ranks
        assert "rrf" in cand.scores
    rrf_scores = [c.scores["rrf"] for c in result.items]
    assert rrf_scores == sorted(rrf_scores, reverse=True)


# ---- 无命中 + 降级：不调模型，诚实拒答 ----

def test_ask_fts_no_hit_and_embedding_failure_honest_no_llm(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", None)
    llm_calls: list = []

    def forbid_answer(*args, **kwargs):
        llm_calls.append(args)
        raise AssertionError("无命中且降级时不应调用 LLM")

    monkeypatch.setattr("app.routers.ask.answer_question", forbid_answer)
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "无关内容" * 4,
                    "translated": "无关内容" * 4,
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "zzqqxx"}
        )

    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert data["answer"] == _HONEST_NO_HIT
    assert data["source_block_ids"] == []
    assert data["retrieval"]["used"] == "fts"
    assert data["retrieval"]["degraded"] is True
    assert data["retrieval"]["fallback_reason"] == "embedding_config_missing"
    assert data["retrieval"]["error"] == "embedding_config_missing"
    assert llm_calls == []


# ---- 开关关闭：现网行为 ----

def test_ask_switch_off_uses_legacy_fts(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )

    def forbid_embed(*args, **kwargs):
        raise AssertionError("开关关闭时不应调用嵌入服务")

    monkeypatch.setattr(embeddings, "embed_texts", forbid_embed)
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": "实验方法使用卷积神经网络。",
            "source_block_ids": ["p0_b1"],
        },
    )
    with TestClient(app) as client:
        task_id = _task_with_hits()
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert "retrieval" not in data
    assert data["source_block_ids"] == ["p0_b1"]


# ---- 重试 / 熔断快速失败 ----

def test_embedding_retry_backoff_and_circuit_breaker_fast_fail(monkeypatch) -> None:
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", FAKE_KEY)
    sleeps: list = []
    http_calls: list = []
    monkeypatch.setattr(embeddings, "_sleep", lambda delay: sleeps.append(delay))

    def failing_post(url, payload, timeout, api_key):
        http_calls.append(url)
        return FakeResponse(503)

    monkeypatch.setattr(embeddings, "_http_post", failing_post)
    for _ in range(embeddings.CIRCUIT_THRESHOLD):
        with pytest.raises(ProviderCallError) as exc_info:
            embeddings.embed_texts(["文本一"])
        assert exc_info.value.code == "embedding_unavailable"
    # 每次调用 1 次首次 + 2 次重试；退避 0.5 / 1.0（未真实 sleep）
    assert len(http_calls) == 3 * (1 + embeddings.MAX_RETRIES)
    assert sleeps == [0.5, 1.0] * embeddings.CIRCUIT_THRESHOLD
    assert embeddings.cache_size() == 0

    # 熔断打开：后续调用快速失败，不再发 HTTP
    http_calls.clear()
    with pytest.raises(ProviderCallError) as exc_info:
        embeddings.embed_texts(["文本二"])
    assert exc_info.value.code == "embedding_unavailable"
    assert http_calls == []
    assert len(sleeps) == 2 * embeddings.CIRCUIT_THRESHOLD

    # 重置熔断后恢复
    embeddings.reset_circuit_breakers()

    def ok_post(url, payload, timeout, api_key):
        http_calls.append(url)
        return FakeResponse(200, _embedding_ok_payload(payload))

    monkeypatch.setattr(embeddings, "_http_post", ok_post)
    vectors = embeddings.embed_texts(["文本三"])
    assert len(vectors) == 1
    assert len(vectors[0]) == 2
    assert len(http_calls) == 1


def test_rerank_circuit_breaker_fast_fail(monkeypatch) -> None:
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", FAKE_KEY)
    monkeypatch.setattr(embeddings, "_sleep", lambda delay: None)
    http_calls: list = []

    def failing_post(url, payload, timeout, api_key):
        http_calls.append(url)
        return FakeResponse(502)

    monkeypatch.setattr(embeddings, "_http_post", failing_post)
    for _ in range(embeddings.CIRCUIT_THRESHOLD):
        with pytest.raises(ProviderCallError) as exc_info:
            embeddings.rerank("查询", ["文档一"])
        assert exc_info.value.code == "rerank_unavailable"
    assert len(http_calls) == 3 * (1 + embeddings.MAX_RETRIES)

    http_calls.clear()
    with pytest.raises(ProviderCallError) as exc_info:
        embeddings.rerank("查询", ["文档一"])
    assert exc_info.value.code == "rerank_unavailable"
    assert http_calls == []


# ---- hybrid 内部异常：降级 FTS；FTS 也异常：诚实无命中 ----

def test_ask_retrieve_exception_falls_back_to_fts(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )

    def broken_retrieve(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "app.routers.ask.retrieval_service.retrieve", broken_retrieve
    )
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": "实验方法使用卷积神经网络。",
            "source_block_ids": ["p0_b1", "p9_b9"],
        },
    )
    with TestClient(app) as client:
        task_id = _task_with_hits()
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert data["source_block_ids"] == ["p0_b1"]
    assert data["retrieval"]["used"] == "fts"
    assert data["retrieval"]["degraded"] is True
    assert data["retrieval"]["fallback_reason"] == "hybrid_unavailable"
    assert data["retrieval"]["stages"][0]["name"] == "fts"
    assert data["retrieval"]["stages"][0]["ok"] is True


def test_ask_retrieve_and_fts_both_fail_honest_no_hit(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )

    def broken_retrieve(*args, **kwargs):
        raise RuntimeError("boom")

    def broken_fts(*args, **kwargs):
        raise RuntimeError("fts boom")

    llm_calls: list = []

    def forbid_answer(*args, **kwargs):
        llm_calls.append(args)
        return {"answer": "不应调用", "source_block_ids": []}

    monkeypatch.setattr(
        "app.routers.ask.retrieval_service.retrieve", broken_retrieve
    )
    monkeypatch.setattr("app.routers.ask._fts_search", broken_fts)
    monkeypatch.setattr("app.routers.ask.answer_question", forbid_answer)
    with TestClient(app) as client:
        task_id = _task_with_hits()
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert data["answer"] == _HONEST_NO_HIT
    assert data["source_block_ids"] == []
    assert data["retrieval"]["used"] == "fts"
    assert data["retrieval"]["degraded"] is True
    assert data["retrieval"]["fallback_reason"] == "fts_unavailable"
    assert data["retrieval"]["stages"][0]["ok"] is False
    assert llm_calls == []
