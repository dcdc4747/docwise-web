"""Provider 有限重试 / 熔断 / 客户端测试（D4，契约 §8.1/§8.2）。

全部用 `httpx.MockTransport` 或本地假函数，**0 真实外部调用、0 付费调用**。
"""

from __future__ import annotations

import httpx
import pytest

from app.config import settings
from app.providers import (
    CircuitBreaker,
    ProviderAuthError,
    ProviderBadResponseError,
    ProviderCircuitOpenError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderRateLimitError,
    ProviderServerError,
    ProviderTimeoutError,
    RetryPolicy,
    breaker_key,
    call_with_retry,
    chat,
    embed,
    rerank,
    reset_circuits,
    resilience,
)
from app.providers import client as provider_client

FAKE_KEY = "sk-fake-provider-key-1234567890"


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    reset_circuits()
    monkeypatch.setattr(resilience.time, "sleep", lambda _seconds: None)
    yield
    reset_circuits()


def _json_response(status: int, body: dict, headers: dict | None = None):
    return httpx.Response(status, json=body, headers=headers or {})


def _chat_body(content: str = '{"answer": "ok", "source_block_ids": []}') -> dict:
    return {"choices": [{"message": {"content": content}}]}


def _transport(handler):
    return httpx.MockTransport(handler)


# ---- RetryPolicy ----


def test_retry_policy_backoff_and_cap() -> None:
    policy = RetryPolicy(max_attempts=5, base_delay=0.5, max_delay=2.0, jitter=0.25)
    assert policy.delay_for(1, rand=lambda: 0.0) == pytest.approx(0.375)
    assert policy.delay_for(1, rand=lambda: 1.0) == pytest.approx(0.5)
    assert policy.delay_for(2, rand=lambda: 1.0) == pytest.approx(1.0)
    assert policy.delay_for(3, rand=lambda: 1.0) == pytest.approx(2.0)
    assert policy.delay_for(9, rand=lambda: 1.0) == pytest.approx(2.0)


# ---- call_with_retry ----


def test_call_with_retry_succeeds_without_retry() -> None:
    calls: list[int] = []
    sleeps: list[float] = []
    result, attempts = call_with_retry(
        lambda: calls.append(1) or "ok",
        provider="deepseek",
        model="m",
        enabled=True,
        sleep=sleeps.append,
    )
    assert result == "ok"
    assert attempts == 1
    assert calls == [1]
    assert sleeps == []


def test_call_with_retry_retries_retryable_then_succeeds() -> None:
    calls: list[int] = []
    sleeps: list[float] = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise ProviderRateLimitError(provider="deepseek", model="m")
        return "done"

    result, attempts = call_with_retry(
        flaky,
        provider="deepseek",
        model="m",
        max_attempts=3,
        policy=RetryPolicy(base_delay=0.01, jitter=0),
        sleep=sleeps.append,
        enabled=True,
    )
    assert result == "done"
    assert attempts == 3
    assert len(calls) == 3
    assert sleeps == [0.01, 0.02]


def test_call_with_retry_is_finite_when_always_failing() -> None:
    calls: list[int] = []

    def always_fail():
        calls.append(1)
        raise ProviderServerError(provider="deepseek", model="m", status=503)

    with pytest.raises(ProviderServerError):
        call_with_retry(
            always_fail,
            provider="deepseek",
            model="m",
            max_attempts=3,
            policy=RetryPolicy(base_delay=0.01, jitter=0),
            sleep=lambda _s: None,
            enabled=True,
        )
    assert len(calls) == 3  # 有上限，不会无限重试


def test_call_with_retry_does_not_retry_auth_or_bad_json() -> None:
    for exc in (
        ProviderAuthError(provider="deepseek", model="m", status=401),
        ProviderBadResponseError(provider="deepseek", model="m", code="bad_json"),
    ):
        calls: list[int] = []

        def fail(exc=exc):
            calls.append(1)
            raise exc

        with pytest.raises(type(exc)):
            call_with_retry(
                fail,
                provider="deepseek",
                model="m",
                max_attempts=3,
                sleep=lambda _s: None,
                enabled=True,
            )
        assert len(calls) == 1


def test_call_with_retry_single_attempt_when_switch_off() -> None:
    calls: list[int] = []

    def fail():
        calls.append(1)
        raise ProviderRateLimitError(provider="deepseek", model="m")

    with pytest.raises(ProviderRateLimitError):
        call_with_retry(
            fail,
            provider="deepseek",
            model="m",
            max_attempts=3,
            sleep=lambda _s: None,
            enabled=False,
        )
    assert len(calls) == 1


def test_circuit_breaker_opens_and_recovers_after_cooldown() -> None:
    now = [0.0]
    breaker = CircuitBreaker(
        failure_threshold=2, cooldown_seconds=10.0, clock=lambda: now[0]
    )
    calls: list[int] = []

    def fail():
        calls.append(1)
        raise ProviderServerError(provider="deepseek", model="m")

    for _ in range(2):
        with pytest.raises(ProviderServerError):
            call_with_retry(
                fail,
                provider="deepseek",
                model="m",
                max_attempts=1,
                breaker=breaker,
                enabled=True,
            )
    assert len(calls) == 2
    assert breaker.is_open(breaker_key("deepseek", "m"))

    # 熔断打开：不再发起调用，快速失败
    with pytest.raises(ProviderCircuitOpenError):
        call_with_retry(
            fail,
            provider="deepseek",
            model="m",
            max_attempts=1,
            breaker=breaker,
            enabled=True,
        )
    assert len(calls) == 2

    # 冷却结束 → 半开放行；成功即恢复
    now[0] = 10.1
    result, _ = call_with_retry(
        lambda: "recovered",
        provider="deepseek",
        model="m",
        max_attempts=1,
        breaker=breaker,
        enabled=True,
    )
    assert result == "recovered"
    assert not breaker.is_open(breaker_key("deepseek", "m"))


# ---- chat ----


def test_chat_success_returns_response_and_payload_shape(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _json_response(200, _chat_body('{"answer": "ok"}'))

    resp = chat(
        [{"role": "user", "content": "hi"}],
        model="deepseek-chat",
        transport=_transport(handler),
    )
    assert resp.content == '{"answer": "ok"}'
    assert resp.attempts == 1
    assert resp.provider == "deepseek"
    assert len(seen) == 1
    assert seen[0].method == "POST"
    assert str(seen[0].url).endswith("/chat/completions")
    body = seen[0].read().decode("utf-8")
    assert '"model": "deepseek-chat"' in body or '"model":"deepseek-chat"' in body
    assert "response_format" not in body  # json_mode 默认关


def test_chat_429_retried_when_resilience_on_and_finite(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", True)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return _json_response(429, {"error": "rate"}, {"retry-after": "1"})
        return _json_response(200, _chat_body("ok"))

    resp = chat(
        [{"role": "user", "content": "hi"}],
        model="deepseek-chat",
        retry=2,
        transport=_transport(handler),
    )
    assert resp.content == "ok"
    assert resp.attempts == 2
    assert len(calls) == 2


def test_chat_429_exhausts_retries_finitely(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", True)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return _json_response(429, {"error": "rate"})

    with pytest.raises(ProviderRateLimitError) as excinfo:
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            retry=2,
            transport=_transport(handler),
        )
    assert len(calls) == 3  # 1 + retry(2)，有限
    assert "429" in str(excinfo.value) or "限流" in str(excinfo.value)


def test_chat_switch_off_does_not_retry(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", False)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return _json_response(500, {"error": "boom"})

    with pytest.raises(ProviderServerError):
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            retry=2,
            transport=_transport(handler),
        )
    assert len(calls) == 1


def test_chat_auth_error_not_retried_even_when_resilience_on(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", True)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return _json_response(401, {"error": "bad key"})

    with pytest.raises(ProviderAuthError):
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            retry=2,
            transport=_transport(handler),
        )
    assert len(calls) == 1


def test_chat_timeout_and_connection_errors(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", False)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    with pytest.raises(ProviderTimeoutError):
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            transport=_transport(timeout_handler),
        )

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(ProviderConnectionError):
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            transport=_transport(connect_handler),
        )


def test_chat_bad_json_response_is_not_retried(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", True)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, text="not json")

    with pytest.raises(ProviderBadResponseError):
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            retry=2,
            transport=_transport(handler),
        )
    assert len(calls) == 1


def test_chat_missing_structure_and_missing_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    with pytest.raises(ProviderBadResponseError):
        chat(
            [{"role": "user", "content": "hi"}],
            model="deepseek-chat",
            transport=_transport(lambda req: _json_response(200, {"choices": []})),
        )

    monkeypatch.setattr(settings, "deepseek_api_key", None, raising=False)
    with pytest.raises(ProviderConfigError):
        chat([{"role": "user", "content": "hi"}], model="deepseek-chat")


def test_logs_contain_metadata_only_not_key_or_prompt(monkeypatch, caplog) -> None:
    monkeypatch.setattr(settings, "deepseek_api_key", FAKE_KEY, raising=False)
    prompt_text = "绝密提示词_PROMPT_SECRET_123"
    caplog.set_level("INFO", logger=provider_client.logger.name)
    chat(
        [{"role": "user", "content": prompt_text}],
        model="deepseek-chat",
        transport=_transport(lambda req: _json_response(200, _chat_body("ok"))),
    )
    text = caplog.text
    assert "provider chat ok" in text
    assert FAKE_KEY not in text
    assert prompt_text not in text
    assert "Authorization" not in text


# ---- embed / rerank ----


def test_embed_returns_vectors_in_input_order(monkeypatch) -> None:
    monkeypatch.setattr(settings, "siliconflow_api_key", FAKE_KEY, raising=False)
    body = {
        "data": [
            {"index": 1, "embedding": [0.3, 0.4]},
            {"index": 0, "embedding": [0.1, 0.2]},
        ]
    }
    vectors = embed(
        ["a", "b"],
        model="BAAI/bge-m3",
        transport=_transport(lambda req: _json_response(200, body)),
    )
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert embed([], model="BAAI/bge-m3") == []


def test_embed_failures_are_typed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "siliconflow_api_key", FAKE_KEY, raising=False)
    monkeypatch.setattr(settings, "docwise_stage1_provider_resilience", False)

    with pytest.raises(ProviderRateLimitError):
        embed(
            ["a"],
            model="BAAI/bge-m3",
            transport=_transport(lambda req: _json_response(429, {})),
        )
    with pytest.raises(ProviderBadResponseError):
        embed(
            ["a"],
            model="BAAI/bge-m3",
            transport=_transport(lambda req: _json_response(200, {"data": []})),
        )
    monkeypatch.setattr(settings, "siliconflow_api_key", None, raising=False)
    with pytest.raises(ProviderConfigError):
        embed(["a"], model="BAAI/bge-m3")


def test_rerank_maps_scores_to_original_order_and_failures(monkeypatch) -> None:
    monkeypatch.setattr(settings, "siliconflow_api_key", FAKE_KEY, raising=False)
    body = {
        "results": [
            {"index": 2, "relevance_score": 0.9},
            {"index": 0, "relevance_score": 0.1},
            {"index": 1, "relevance_score": 0.5},
        ]
    }
    scores = rerank(
        "q",
        ["d0", "d1", "d2"],
        model="BAAI/bge-reranker-v2-m3",
        transport=_transport(lambda req: _json_response(200, body)),
    )
    assert scores == [0.1, 0.5, 0.9]
    assert rerank("q", [], model="m") == []

    with pytest.raises(ProviderBadResponseError):
        rerank(
            "q",
            ["d0", "d1"],
            model="m",
            transport=_transport(
                lambda req: _json_response(
                    200, {"results": [{"index": 0, "relevance_score": 0.5}]}
                )
            ),
        )
    with pytest.raises(ProviderServerError):
        rerank(
            "q",
            ["d0"],
            model="m",
            transport=_transport(lambda req: _json_response(503, {})),
        )
