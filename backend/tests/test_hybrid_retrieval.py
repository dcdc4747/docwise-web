"""B2 混合检索（FTS5 + Dense + RRF + Rerank）单元与 ask 集成测试。"""

from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.db import SessionLocal, ensure_fts
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock
from app.services import embeddings
from app.services.retrieval import (
    Candidate,
    combined_text,
    page_of,
    retrieve,
    rrf_fuse,
)


@pytest.fixture(autouse=True)
def _clean_retrieval_state(monkeypatch):
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()
    embeddings.reset_usage_stats()
    monkeypatch.delenv(embeddings.CACHE_DIR_ENV, raising=False)
    monkeypatch.delenv(embeddings.CACHE_MAX_ENV, raising=False)
    yield
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()


def _make_task(
    blocks: list[dict],
    *,
    user_id: int = TEST_USER_ID,
    filename: str = "a.pdf",
    source_lang: str = "en",
    target_lang: str = "zh",
    text_source: str | None = None,
    archived: bool = False,
    deleted: bool = False,
) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=user_id,
            filename=filename,
            status="completed",
            source_lang=source_lang,
            target_lang=target_lang,
            text_source=text_source,
        )
        if archived:
            task.archived_at = datetime(2026, 1, 1)
        if deleted:
            task.deleted_at = datetime(2026, 1, 1)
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


def _enable_hybrid(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_retrieval", True
    )


def _fake_embed_factory(calls: list | None = None):
    """按文本内容给出确定性向量：甲→[1,0]，乙→[0.8,0.6]，关键词→[0.3,0.954]。"""

    def fake_embed(texts, **kwargs):
        if calls is not None:
            calls.append(list(texts))
        out = []
        for text in texts:
            if text == "关键词方法":
                out.append([1.0, 0.0])
            elif "甲" in text:
                out.append([1.0, 0.0])
            elif "乙" in text:
                out.append([0.8, 0.6])
            elif "关键词" in text:
                out.append([0.3, 0.954])
            elif "实验方法" in text:
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return out

    return fake_embed


def _fake_rerank_factory(calls: list | None = None):
    def fake_rerank(query, docs, **kwargs):
        if calls is not None:
            calls.append((query, list(docs)))
        scores = []
        for doc in docs:
            if "乙" in doc:
                scores.append(0.95)
            elif "甲" in doc:
                scores.append(0.8)
            elif "关键词" in doc:
                scores.append(0.1)
            else:
                scores.append(0.5)
        return scores

    return fake_rerank


def test_page_of_derivation() -> None:
    assert page_of("p12_b3") == 13
    assert page_of("p0_b0") == 1
    assert page_of("p0_b9001") == 1
    assert page_of("b1") is None
    assert page_of("p1_b") is None
    assert page_of("p-1_b2") is None
    assert page_of("P1_b2") is None
    assert page_of("") is None
    assert page_of(None) is None  # type: ignore[arg-type]


def test_combined_text_skips_empty_parts() -> None:
    assert combined_text("原文", "译文") == "原文\n译文"
    assert combined_text("原文", "") == "原文"
    assert combined_text("原文", None) == "原文"
    assert combined_text("", "译文") == "译文"
    assert combined_text(None, None) == ""
    assert combined_text("  原文 ", " 译文 ") == "原文\n译文"


def test_rrf_fuse_k60_scores_and_order() -> None:
    scores = rrf_fuse([["a", "b"], ["b", "c"]], k=60)
    assert scores["a"] == pytest.approx(1 / 61)
    assert scores["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert scores["c"] == pytest.approx(1 / 62)
    order = sorted(scores, key=lambda bid: (-scores[bid], bid))
    assert order == ["b", "a", "c"]


def test_candidate_shape_and_page_and_channel() -> None:
    task_id = _make_task(
        [
            {
                "block_id": "p12_b3",
                "text": "实验方法使用卷积",
                "translated": "卷积网络",
                "layout": {"source": "text-layer-backfill"},
            }
        ]
    )
    with SessionLocal() as db:
        result = retrieve(
            db, user_id=TEST_USER_ID, task_id=task_id, query="实验方法", requested="fts"
        )
    assert result.used == "fts"
    assert result.degraded is False
    assert result.fallback_reason is None
    assert len(result.items) == 1
    cand = result.items[0]
    assert isinstance(cand, Candidate)
    data = cand.to_dict()
    assert set(data) == {
        "task_id",
        "block_id",
        "page",
        "text",
        "translated",
        "source_channel",
        "scores",
        "ranks",
        "flags",
    }
    assert data["task_id"] == task_id
    assert data["block_id"] == "p12_b3"
    assert data["page"] == 13
    assert data["text"] == "实验方法使用卷积"
    assert data["translated"] == "卷积网络"
    assert data["source_channel"] == "text-layer-backfill"
    assert set(data["scores"]) == {"fts"}
    assert data["scores"]["fts"] <= 0
    assert data["ranks"] == {"fts": 1}
    assert data["flags"] == []
    # 公共形状不暴露内部候选 / 原始分
    public = result.public_dict()
    assert set(public) == {
        "requested",
        "used",
        "degraded",
        "fallback_reason",
        "stages",
        "error",
    }
    assert "items" not in public


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"layout": {"source": "text-layer-backfill"}}, "text-layer-backfill"),
        ({"layout": {"source": "ocr"}, "text_source": "ocr"}, "ocr"),
        ({"text_source": "ocr"}, "ocr"),
        ({"source_lang": "zh", "target_lang": "zh"}, "text-layer"),
        ({"source_lang": "en", "target_lang": "zh"}, "engine"),
    ],
)
def test_source_channel_derivation(kwargs: dict, expected: str) -> None:
    block = {"block_id": "p0_b1", "text": "手性度量讨论", "translated": None}
    layout = kwargs.pop("layout", None)
    if layout is not None:
        block["layout"] = layout
    task_id = _make_task([block], **kwargs)
    with SessionLocal() as db:
        result = retrieve(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            query="手性度量",
            requested="fts",
        )
    assert result.items
    assert result.items[0].source_channel == expected


def test_scope_user_deleted_archived_excluded_and_no_embed(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)

    def forbid_embed(*args, **kwargs):
        raise AssertionError("不可访问的任务不应调用嵌入服务")

    monkeypatch.setattr(embeddings, "embed_texts", forbid_embed)
    other_user_task = _make_task(
        [{"block_id": "p0_b1", "text": "实验方法使用卷积"}], user_id=99
    )
    deleted_task = _make_task(
        [{"block_id": "p0_b1", "text": "实验方法使用卷积"}], deleted=True
    )
    archived_task = _make_task(
        [{"block_id": "p0_b1", "text": "实验方法使用卷积"}], archived=True
    )
    with SessionLocal() as db:
        for task_id in (other_user_task, deleted_task, archived_task):
            result = retrieve(
                db,
                user_id=TEST_USER_ID,
                task_id=task_id,
                query="实验方法是什么",
                requested="auto",
            )
            assert result.used == "fts"
            assert result.items == []
            assert result.degraded is False


def test_fts_scoped_to_task_and_matches_ask_fts(monkeypatch) -> None:
    from app.routers import ask as ask_module

    task_a = _make_task(
        [
            {"block_id": "p0_b1", "text": "实验方法使用卷积神经网络进行图像分类"},
            {"block_id": "p0_b2", "text": "实验方法采用随机梯度下降优化"},
            {"block_id": "p0_b3", "text": "结论精度达到百分之九十九"},
        ]
    )
    _make_task(
        [{"block_id": "p0_b1", "text": "另一篇论文同样讨论了实验方法"}],
        filename="other.pdf",
    )
    with SessionLocal() as db:
        result = retrieve(
            db,
            user_id=TEST_USER_ID,
            task_id=task_a,
            query="实验方法是什么",
            requested="fts",
        )
        ask_hits = ask_module._fts_search(db, task_a, "实验方法是什么")
    assert result.used == "fts"
    assert result.degraded is False
    assert result.fallback_reason is None
    assert [c.block_id for c in result.items] == [bid for bid, _ in ask_hits]
    assert {c.block_id for c in result.items} == {"p0_b1", "p0_b2"}
    assert all(c.task_id == task_a for c in result.items)
    assert [c.scores["fts"] for c in result.items] == sorted(
        c.scores["fts"] for c in result.items
    )
    assert all("dense" not in c.scores and "rrf" not in c.scores for c in result.items)


def test_switch_off_and_requested_fts_do_not_call_embedding(monkeypatch) -> None:
    def forbid_embed(*args, **kwargs):
        raise AssertionError("FTS-only 路径不应调用嵌入服务")

    monkeypatch.setattr(embeddings, "embed_texts", forbid_embed)
    task_id = _make_task(
        [{"block_id": "p0_b1", "text": "实验方法使用卷积神经网络"}]
    )
    with SessionLocal() as db:
        off = retrieve(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            query="实验方法",
            requested="auto",
        )
        assert off.used == "fts"
        assert off.degraded is False
        assert off.fallback_reason is None
        assert [s["name"] for s in off.stages] == ["fts"]
        assert len(off.items) == 1

        _enable_hybrid(monkeypatch)
        explicit = retrieve(
            db, user_id=TEST_USER_ID, task_id=task_id, query="实验方法", requested="fts"
        )
        assert explicit.used == "fts"
        assert explicit.degraded is False
        assert [s["name"] for s in explicit.stages] == ["fts"]


def test_retrieve_hybrid_rerank_full_path(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    embed_calls: list = []
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory(rerank_calls))
    task_id = _make_task(
        [
            {"block_id": "p0_b1", "text": "关键词方法", "translated": "译文一"},
            {"block_id": "p0_b2", "text": "乙段落", "translated": "译文二"},
            {"block_id": "p0_b3", "text": "甲段落", "translated": None},
        ]
    )
    with SessionLocal() as db:
        result = retrieve(
            db, user_id=TEST_USER_ID, task_id=task_id, query="关键词方法"
        )

    assert result.requested == "auto"
    assert result.used == "hybrid_rerank"
    assert result.degraded is False
    assert result.fallback_reason is None
    assert result.error is None
    assert [s["name"] for s in result.stages] == ["fts", "dense", "rrf", "rerank"]
    assert all(s["ok"] for s in result.stages)
    stages = {s["name"]: s for s in result.stages}
    assert stages["fts"]["n_out"] == 1
    assert stages["dense"]["n_in"] == 3
    assert stages["dense"]["n_out"] == 3
    assert stages["rrf"]["n_in"] == 3
    assert stages["rerank"]["n_in"] == 3
    assert stages["rerank"]["n_out"] == 3

    # 嵌入输入：query + combined(text, translated)
    assert embed_calls[0][0] == "关键词方法"
    assert "关键词方法\n译文一" in embed_calls[0]
    assert "甲段落" in embed_calls[0]

    # rerank 顺序：乙 > 甲 > 关键词
    assert [c.block_id for c in result.items] == ["p0_b2", "p0_b3", "p0_b1"]
    by_id = {c.block_id: c for c in result.items}
    assert set(by_id["p0_b1"].scores) == {"fts", "dense", "rrf", "rerank"}
    assert set(by_id["p0_b3"].scores) == {"dense", "rrf", "rerank"}
    assert set(by_id["p0_b2"].scores) == {"dense", "rrf", "rerank"}
    assert "fts" not in by_id["p0_b3"].ranks
    assert by_id["p0_b2"].scores["rerank"] == pytest.approx(0.95)
    assert by_id["p0_b2"].ranks["rerank"] == 1
    assert by_id["p0_b2"].ranks["rrf"] == 3
    assert by_id["p0_b1"].ranks["fts"] == 1
    assert by_id["p0_b3"].ranks["dense"] == 1
    assert by_id["p0_b1"].ranks["dense"] == 3
    # rerank 文档与 combined 口径一致
    assert rerank_calls[0][0] == "关键词方法"
    assert sorted(rerank_calls[0][1]) == sorted(
        ["关键词方法\n译文一", "乙段落\n译文二", "甲段落"]
    )


def test_rerank_doc_truncated_to_1200_chars(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory(rerank_calls))
    long_text = "甲" * 1300
    long_translated = "乙" * 300
    task_id = _make_task(
        [
            {
                "block_id": "p0_b1",
                "text": long_text,
                "translated": long_translated,
            }
        ]
    )
    with SessionLocal() as db:
        result = retrieve(
            db, user_id=TEST_USER_ID, task_id=task_id, query="无关查询词"
        )
    assert result.used == "hybrid_rerank"
    assert rerank_calls
    docs = rerank_calls[0][1]
    assert len(docs) == 1
    assert len(docs[0]) == 1200
    assert docs[0] == (long_text + "\n" + long_translated)[:1200]


def test_limit_capped_at_20_and_min_1(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_top_n", 20
    )
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory())
    blocks = [
        {
            "block_id": f"p0_b{i}",
            "text": f"共同实验内容{i:02d}",
            "translated": f"译文{i:02d}",
        }
        for i in range(1, 26)
    ]
    task_id = _make_task(blocks)
    with SessionLocal() as db:
        capped = retrieve(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            query="共同实验",
            limit=100,
        )
        assert len(capped.items) == 20
        smallest = retrieve(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            query="共同实验",
            limit=0,
        )
        assert len(smallest.items) == 1


def test_retrieve_rejects_unknown_requested() -> None:
    task_id = _make_task([{"block_id": "p0_b1", "text": "实验方法"}])
    with SessionLocal() as db:
        with pytest.raises(ValueError):
            retrieve(
                db,
                user_id=TEST_USER_ID,
                task_id=task_id,
                query="实验方法",
                requested="dense",
            )


# ---- ask 集成 ----

def _ask_task(blocks: list[dict]) -> int:
    return _make_task(blocks, filename="ask.pdf")


def test_ask_switch_on_hybrid_mode_and_retrieval_field(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_top_n", 1
    )
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory())
    captured: list = []

    def fake_answer(items, question, **kwargs):
        captured.append(list(items))
        return {
            "answer": "实验方法使用卷积神经网络。",
            "source_block_ids": ["p0_b1", "p9_b9", "p0_b1"],
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _ask_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "实验方法使用卷积神经网络进行图像分类",
                    "translated": "实验方法使用卷积神经网络进行图像分类",
                },
                {
                    "block_id": "p0_b2",
                    "text": "结论精度达到百分之九十九",
                    "translated": "结论精度达到百分之九十九",
                },
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )

    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "hybrid"
    assert data["source_block_ids"] == ["p0_b1"]  # 伪造的 p9_b9 被过滤
    assert set(data["retrieval"]) == {
        "requested",
        "used",
        "degraded",
        "fallback_reason",
        "stages",
        "error",
    }
    assert data["retrieval"]["requested"] == "auto"
    assert data["retrieval"]["used"] == "hybrid_rerank"
    assert data["retrieval"]["degraded"] is False
    assert data["retrieval"]["fallback_reason"] is None
    assert [s["name"] for s in data["retrieval"]["stages"]] == [
        "fts",
        "dense",
        "rrf",
        "rerank",
    ]
    assert "scores" not in str(data["retrieval"])
    assert len(captured) == 1
    # 只把检索命中的块给 LLM（不是整篇）
    assert [bid for bid, _ in captured[0]] == ["p0_b1"]


def test_ask_full_context_unchanged_when_switch_on(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)

    def forbid(*args, **kwargs):
        raise AssertionError("full_context 路径不应调用嵌入服务")

    monkeypatch.setattr(embeddings, "embed_texts", forbid)
    captured: list = []

    def fake_answer(items, question, **kwargs):
        captured.append(list(items))
        return {"answer": "答", "source_block_ids": ["p0_b1"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _ask_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "原文一",
                    "translated": "短文本一",
                }
            ]
        )
        res = client.post(f"/api/tasks/{task_id}/ask", json={"question": "问题"})

    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "full_context"
    assert "retrieval" not in data
    assert captured[0] == [("p0_b1", "短文本一")]


def test_ask_switch_off_keeps_legacy_response(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )

    def forbid(*args, **kwargs):
        raise AssertionError("开关关闭时不应调用嵌入服务")

    monkeypatch.setattr(embeddings, "embed_texts", forbid)
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": "实验方法使用卷积神经网络。",
            "source_block_ids": ["p0_b1"],
        },
    )
    with TestClient(app) as client:
        task_id = _ask_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "实验方法使用卷积神经网络进行图像分类",
                    "translated": "实验方法使用卷积神经网络进行图像分类",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )

    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert "retrieval" not in data
    assert data["source_block_ids"] == ["p0_b1"]


def test_ask_hybrid_anchor_block_injected_into_context(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_top_n", 1
    )
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory())
    captured: dict = {}

    def fake_answer(items, question, focus_block_ids=None, **kwargs):
        captured["items"] = list(items)
        captured["focus"] = list(focus_block_ids or [])
        return {"answer": "这一段说的是实验方法。", "source_block_ids": ["p0_b2"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _ask_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "实验方法使用卷积神经网络进行图像分类",
                    "translated": "实验方法使用卷积神经网络进行图像分类",
                },
                {
                    "block_id": "p0_b2",
                    "text": "结论精度达到百分之九十九",
                    "translated": "结论精度达到百分之九十九",
                },
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "实验方法是什么", "focus_block_ids": ["p0_b2"]},
        )

    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "hybrid"
    # 检索只命中 p0_b1；锚点 p0_b2 必须补进上下文且排在最前
    assert [bid for bid, _ in captured["items"]] == ["p0_b2", "p0_b1"]
    assert captured["focus"] == ["p0_b2"]
    assert data["source_block_ids"] == ["p0_b2"]


def test_ask_anchor_outside_known_ids_is_dropped(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10
    )
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory())
    captured: dict = {}

    def fake_answer(items, question, focus_block_ids=None, **kwargs):
        captured["focus"] = list(focus_block_ids or [])
        return {"answer": "答", "source_block_ids": ["p0_b1"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _ask_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "实验方法使用卷积神经网络进行图像分类",
                    "translated": "实验方法使用卷积神经网络进行图像分类",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "实验方法是什么", "focus_block_ids": ["p9_b9"]},
        )
    assert res.status_code == 200
    assert captured["focus"] == []


def test_search_blocks_and_blocks_of_behavior_kept() -> None:
    from app.services.search import blocks_of, search_blocks

    task_id = _make_task(
        [
            {
                "block_id": "p0_b1",
                "text": "实验方法使用卷积神经网络",
                "translated": "实验方法使用卷积神经网络",
            }
        ]
    )
    with SessionLocal() as db:
        hits = search_blocks(db, TEST_USER_ID, "实验方法是什么", limit=8)
        assert [h["block_id"] for h in hits] == ["p0_b1"]
        assert hits[0]["task_id"] == task_id
        rows = blocks_of(db, TEST_USER_ID, task_id)
        assert rows == [{"block_id": "p0_b1", "text": "实验方法使用卷积神经网络"}]
        assert blocks_of(db, 99, task_id) == []
