"""Provider 统一调用与故障降级（D4，契约 §8）。

- `errors.py`：统一异常类型；
- `resilience.py`：有限重试 / 退避 / 熔断 / 降级映射；
- `json_contract.py`：JSON 解析与结构校验（坏 JSON 不再静默变空答案）；
- `client.py`：`chat` / `embed` / `rerank`。
"""

from __future__ import annotations

from .client import (
    DEFAULT_DEEPSEEK_BASE_URL,
    DEFAULT_SILICONFLOW_BASE_URL,
    ProviderResponse,
    chat,
    embed,
    rerank,
)
from .errors import (
    ProviderAuthError,
    ProviderBadResponseError,
    ProviderCircuitOpenError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderError,
    ProviderRateLimitError,
    ProviderServerError,
    ProviderTimeoutError,
    from_status,
)
from .json_contract import (
    find_json_candidate,
    parse_json_object,
    strip_code_fences,
    validate_json_object,
)
from .resilience import (
    CircuitBreaker,
    RetryPolicy,
    breaker_key,
    call_with_retry,
    fallback_for,
    reset_circuits,
    resilience_enabled,
)

__all__ = [
    "DEFAULT_DEEPSEEK_BASE_URL",
    "DEFAULT_SILICONFLOW_BASE_URL",
    "CircuitBreaker",
    "ProviderAuthError",
    "ProviderBadResponseError",
    "ProviderCircuitOpenError",
    "ProviderConfigError",
    "ProviderConnectionError",
    "ProviderError",
    "ProviderRateLimitError",
    "ProviderResponse",
    "ProviderServerError",
    "ProviderTimeoutError",
    "RetryPolicy",
    "breaker_key",
    "call_with_retry",
    "chat",
    "embed",
    "fallback_for",
    "find_json_candidate",
    "from_status",
    "parse_json_object",
    "rerank",
    "reset_circuits",
    "resilience_enabled",
    "strip_code_fences",
    "validate_json_object",
]
