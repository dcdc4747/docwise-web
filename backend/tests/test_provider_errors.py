"""Provider 统一异常与降级映射测试（D4，契约 §8.1/§8.2）。"""

from __future__ import annotations

from app.providers import (
    ProviderAuthError,
    ProviderBadResponseError,
    ProviderCircuitOpenError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderError,
    ProviderRateLimitError,
    ProviderServerError,
    ProviderTimeoutError,
    fallback_for,
    from_status,
)

ALL_ERRORS = (
    ProviderConfigError,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderServerError,
    ProviderConnectionError,
    ProviderBadResponseError,
    ProviderCircuitOpenError,
)


def test_all_error_types_share_base_and_readable_chinese_message() -> None:
    for cls in ALL_ERRORS:
        exc = cls(provider="deepseek", model="deepseek-chat")
        assert isinstance(exc, ProviderError)
        assert exc.user_message
        assert any("\u4e00" <= ch <= "\u9fff" for ch in exc.user_message)
        assert str(exc) == exc.user_message
        data = exc.to_dict()
        assert data["provider"] == "deepseek"
        assert data["model"] == "deepseek-chat"
        assert data["message"] == exc.user_message


def test_bad_response_is_also_value_error_for_backward_compat() -> None:
    assert issubclass(ProviderBadResponseError, ValueError)
    assert issubclass(ProviderBadResponseError, ProviderError)


def test_from_status_mapping_and_retryable_flags() -> None:
    auth = from_status(401, provider="deepseek", model="m")
    assert isinstance(auth, ProviderAuthError)
    assert auth.status == 401
    assert auth.retryable is False

    assert isinstance(from_status(403), ProviderAuthError)

    rate = from_status(429, provider="deepseek", model="m", retry_after=3.0)
    assert isinstance(rate, ProviderRateLimitError)
    assert rate.retryable is True
    assert rate.retry_after == 3.0

    for status in (500, 502, 503):
        server = from_status(status)
        assert isinstance(server, ProviderServerError)
        assert server.retryable is True
        assert server.status == status

    bad = from_status(400)
    assert isinstance(bad, ProviderBadResponseError)
    assert bad.code == "bad_request"
    assert bad.retryable is False


def test_fallback_matrix_for_each_stage() -> None:
    rate = ProviderRateLimitError(provider="siliconflow", model="bge-m3")
    assert fallback_for("embed", rate) == {
        "stage": "embed",
        "fallback": "fts_only",
        "degraded": True,
        "error_code": "rate_limited",
        "provider": "siliconflow",
        "retryable": True,
        "message": rate.user_message,
    }
    assert fallback_for("rerank", ProviderServerError(provider="siliconflow"))[
        "fallback"
    ] == "rrf"
    assert fallback_for("vision", ProviderTimeoutError(provider="zhipu"))[
        "fallback"
    ] == "text_only"
    chat_info = fallback_for("chat", ProviderAuthError(provider="deepseek"))
    assert chat_info["fallback"] == "unavailable"
    assert chat_info["retryable"] is False
    # 无异常时也有确定降级方向
    assert fallback_for("embed")["fallback"] == "fts_only"
    assert fallback_for("unknown")["fallback"] == "unavailable"


def test_error_text_never_contains_key() -> None:
    exc = ProviderAuthError(provider="deepseek", model="m", status=401)
    assert "sk-" not in str(exc)
    assert "Bearer" not in str(exc)
    assert "Authorization" not in str(exc)
