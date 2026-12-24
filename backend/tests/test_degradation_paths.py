"""故障注入 / 降级路径测试（D4，契约 §8.2）。

覆盖降级矩阵里 D4 负责的部分（全 mock，0 真实外部调用）：
- DeepSeek 429/5xx/401/超时/坏 JSON → 统一异常 + 中文可读提示 + 有限重试；
- Embedding 失败 → `fallback_for("embed") == "fts_only"`；
- Rerank 失败 → `fallback_for("rerank") == "rrf"`；
- 视觉失败 → `fallback_for("vision") == "text_only"`；
- `agent/runtime._human_error` 映射 ProviderError；
- 降级/失败不产生无依据答案（异常路径不返回半成品）。
"""

from __future__ import annotations

import httpx
import pytest

from app import llm
from app.agent.runtime import _human_error
from app.config import settings
from app.providers import (
    ProviderAuthError,
    ProviderBadResponseError,
    ProviderConfigError,
    ProviderRateLimitError,
    ProviderServerError,
    ProviderTimeoutError,
    chat,
    embed,
    fallback_for,
    rerank,
    reset_circuits,
    resilience,
)

FAKE_KEY = "sk-fake-degradation-key-1234567890"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    reset_circuits()
    monkeypatch.setattr(resilience.time, "sleep", lambda _s: None)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", True)
    yield
    reset_circuits()


def _transport(handler):
    return httpx.MockTransport(handler)


def _chat_once_with(handler, monkeypatch) -> Exception:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    with pytest.raises(Exception) as excinfo:
        chat(
            [{"role": "user", "content": "问题"}],
            model="deepseek-chat",
            retry=2,
            transport=_transport(handler),
        )
    return excinfo.value


def test_deepseek_failure_matrix_has_predictable_errors(monkeypatch) -> None:
    cases = [
        (lambda req: httpx.Response(429, json={}), ProviderRateLimitError),
        (lambda req: httpx.Response(503, json={}), ProviderServerError),
        (lambda req: httpx.Response(401, json={}), ProviderAuthError),
        (
            lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("t")),
            ProviderTimeoutError,
        ),
        (lambda req: httpx.Response(200, text="not json"), ProviderBadResponseError),
    ]
    for handler, expected in cases:
        reset_circuits()
        exc = _chat_once_with(handler, monkeypatch)
        assert isinstance(exc, expected), (expected, type(exc))
        assert any("\u4e00" <= ch <= "\u9fff" for ch in str(exc))
        assert FAKE_KEY not in str(exc)
        info = fallback_for("chat", exc)
        assert info["fallback"] == "unavailable"
        assert info["degraded"] is True
        assert info["error_code"] == exc.code


def test_deepseek_missing_key_maps_to_config_error(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", None, raising=False)
    with pytest.raises(ProviderConfigError) as excinfo:
        chat([{"role": "user", "content": "问题"}], model="deepseek-chat")
    assert fallback_for("chat", excinfo.value)["fallback"] == "unavailable"


def test_retry_counts_are_bounded_for_every_failure(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)

    for handler, expected_calls in (
        (lambda req: httpx.Response(429, json={}), 3),
        (lambda req: httpx.Response(500, json={}), 3),
        (lambda req: httpx.Response(401, json={}), 1),
        (lambda req: httpx.Response(200, text="bad"), 1),
    ):
        reset_circuits()
        calls: list[int] = []

        def counting(request, _handler=handler):
            calls.append(1)
            return _handler(request)

        with pytest.raises(Exception):
            chat(
                [{"role": "user", "content": "问题"}],
                model="deepseek-chat",
                retry=2,
                transport=_transport(counting),
            )
        assert len(calls) == expected_calls


def test_embed_failure_degrades_to_fts_only(monkeypatch) -> None:
    monkeypatch.setattr(settings, "siliconflow_api_key", FAKE_KEY, raising=False)
    for handler, expected in (
        (lambda req: httpx.Response(429, json={}), ProviderRateLimitError),
        (lambda req: httpx.Response(500, json={}), ProviderServerError),
        (lambda req: httpx.Response(200, text="bad"), ProviderBadResponseError),
        (
            lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("t")),
            ProviderTimeoutError,
        ),
    ):
        reset_circuits()
        with pytest.raises(expected) as excinfo:
            embed(
                ["文本"],
                model="BAAI/bge-m3",
                retry=1,
                transport=_transport(handler),
            )
        info = fallback_for("embed", excinfo.value)
        assert info["fallback"] == "fts_only"
        assert info["stage"] == "embed"


def test_rerank_failure_degrades_to_rrf(monkeypatch) -> None:
    monkeypatch.setattr(settings, "siliconflow_api_key", FAKE_KEY, raising=False)
    for handler, expected in (
        (lambda req: httpx.Response(429, json={}), ProviderRateLimitError),
        (lambda req: httpx.Response(503, json={}), ProviderServerError),
        (
            lambda req: httpx.Response(200, json={"results": []}),
            ProviderBadResponseError,
        ),
    ):
        reset_circuits()
        with pytest.raises(expected) as excinfo:
            rerank(
                "q",
                ["d1", "d2"],
                model="BAAI/bge-reranker-v2-m3",
                retry=1,
                transport=_transport(handler),
            )
        assert fallback_for("rerank", excinfo.value)["fallback"] == "rrf"


def test_vision_failure_degrades_to_text_only() -> None:
    exc = ProviderTimeoutError(provider="zhipu", model="glm-4v-flash")
    info = fallback_for("vision", exc)
    assert info["fallback"] == "text_only"
    assert info["degraded"] is True


def test_human_error_maps_provider_errors_to_chinese() -> None:
    cases = [
        ProviderAuthError(provider="deepseek"),
        ProviderRateLimitError(provider="deepseek"),
        ProviderTimeoutError(provider="deepseek"),
        ProviderServerError(provider="deepseek"),
        ProviderConfigError(provider="deepseek"),
        ProviderBadResponseError(provider="deepseek"),
    ]
    for exc in cases:
        message = _human_error(exc)
        assert message == exc.user_message
        assert any("\u4e00" <= ch <= "\u9fff" for ch in message)
        assert "sk-" not in message
    # 既有异常映射不回归
    assert "限流" in _human_error(RuntimeError("429 rate limit"))
    assert "超时" in _human_error(TimeoutError("timeout"))


def test_provider_failure_never_returns_half_baked_answer(monkeypatch) -> None:
    """问答链路 provider 失败必须抛错（由上层映射 503/降级），不能返回空答案。"""
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", False)
    monkeypatch.setattr(
        llm,
        "_chat",
        lambda *a, **k: (_ for _ in ()).throw(
            ProviderRateLimitError(provider="deepseek", model="deepseek-chat")
        ),
    )
    with pytest.raises(ProviderRateLimitError):
        llm.answer_question([("p0_b1", "原文")], "问题")


def test_no_evidence_refusal_text_is_preserved(monkeypatch) -> None:
    """模型按提示诚实说"没有相关信息"时，答案原样返回（不添油加醋、不伪造出处）。"""
    monkeypatch.setattr(
        llm,
        "_chat",
        lambda *a, **k: (
            '{"answer": "给定文本中没有相关信息。", "source_block_ids": []}'
        ),
    )
    result = llm.answer_question([("p0_b1", "原文")], "无关问题")
    assert result["answer"] == "给定文本中没有相关信息。"
    assert result["source_block_ids"] == []
