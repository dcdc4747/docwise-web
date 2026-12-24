"""Provider 统一异常（D4，契约 §8.1）。

所有外部模型调用（DeepSeek chat / SiliconFlow embed·rerank / 智谱视觉）统一抛
`ProviderError` 子类，带中文可读的 `user_message`、可重试标记与降级提示；
异常文本**不含 API Key / Authorization / 请求头 / 完整提示词**。
"""

from __future__ import annotations

from typing import Any


class ProviderError(Exception):
    """Provider 统一异常基类。"""

    code = "provider_error"
    retryable = False
    default_message = "模型服务暂时不可用，请稍后重试。"

    def __init__(
        self,
        message: str | None = None,
        *,
        provider: str = "",
        model: str = "",
        status: int | None = None,
        code: str | None = None,
        retryable: bool | None = None,
        retry_after: float | None = None,
        detail: str = "",
    ) -> None:
        self.provider = str(provider or "")
        self.model = str(model or "")
        self.status = status
        self.retry_after = retry_after
        self.detail = str(detail or "")
        if code is not None:
            self.code = code
        if retryable is not None:
            self.retryable = retryable
        self.user_message = str(message or self.default_message)
        super().__init__(self.user_message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "provider": self.provider,
            "model": self.model,
            "status": self.status,
            "retryable": bool(self.retryable),
            "message": self.user_message,
        }


class ProviderConfigError(ProviderError):
    code = "config_missing"
    default_message = "模型服务未配置（缺少 API Key 或接口地址）。"


class ProviderAuthError(ProviderError):
    code = "auth_failed"
    default_message = "模型密钥不对或已失效（401/403），请检查配置。"


class ProviderRateLimitError(ProviderError):
    code = "rate_limited"
    retryable = True
    default_message = "模型服务限流（429），请稍后重试。"


class ProviderTimeoutError(ProviderError):
    code = "timeout"
    retryable = True
    default_message = "模型响应超时，请稍后重试。"


class ProviderServerError(ProviderError):
    code = "server_error"
    retryable = True
    default_message = "模型服务暂时不可用（5xx），请稍后重试。"


class ProviderConnectionError(ProviderError):
    code = "connection_error"
    retryable = True
    default_message = "连不上模型服务，请检查网络或接口地址。"


class ProviderBadResponseError(ProviderError, ValueError):
    """非 JSON / 结构不符 / 缺字段 / 类型错 / 4xx 请求错误（不重试）。"""

    code = "bad_response"
    default_message = "模型返回内容不符合预期（坏 JSON 或结构不符）。"


class ProviderCircuitOpenError(ProviderError):
    code = "circuit_open"
    default_message = "模型服务连续失败，已暂停调用一段时间，请稍后重试。"


def from_status(
    status: int,
    *,
    provider: str = "",
    model: str = "",
    retry_after: float | None = None,
) -> ProviderError:
    """HTTP 状态码 → 统一异常（401/403 不重试；429/5xx 可重试；其余 4xx 不重试）。"""
    if status in (401, 403):
        return ProviderAuthError(
            provider=provider, model=model, status=status
        )
    if status == 429:
        return ProviderRateLimitError(
            provider=provider,
            model=model,
            status=status,
            retry_after=retry_after,
        )
    if status >= 500:
        return ProviderServerError(provider=provider, model=model, status=status)
    return ProviderBadResponseError(
        provider=provider,
        model=model,
        status=status,
        code="bad_request",
        detail=f"HTTP {status}",
    )
