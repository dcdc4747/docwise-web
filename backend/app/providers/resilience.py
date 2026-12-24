"""Provider 有限重试 / 退避 / 熔断 / 降级映射（D4，契约 §8）。

- 仅 429 / 5xx / 超时 / 连接失败可重试；401/400/坏 JSON 不重试；
- 重试次数有硬上限（`max_attempts`，默认 `1 + retry`），指数退避 + 抖动；
- 熔断按 `(provider, model)` 维度：连续失败达阈值后冷却一段时间，快速失败避免雪崩；
- 开关 `DOCWISE_STAGE1_PROVIDER_RESILIENCE`（默认 false）：关闭时**只尝试 1 次**
  （不重试、不熔断），保持现网行为；异常类型仍统一。
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..config import settings
from ..logging_setup import get_logger
from .errors import (
    ProviderCircuitOpenError,
    ProviderError,
)

logger = get_logger(__name__)


#: 默认熔断参数
FAILURE_THRESHOLD = 3
COOLDOWN_SECONDS = 30.0


def resilience_enabled() -> bool:
    return bool(getattr(settings, "docwise_stage1_provider_resilience", False))


@dataclass
class RetryPolicy:
    """有限重试策略：最多 `max_attempts` 次总尝试（含首次）。"""

    max_attempts: int = 3
    base_delay: float = 0.5
    max_delay: float = 8.0
    jitter: float = 0.25

    def delay_for(
        self, attempt: int, *, rand: Callable[[], float] = random.random
    ) -> float:
        """第 `attempt` 次失败后的退避秒数（attempt 从 1 起）。"""
        raw = min(self.max_delay, self.base_delay * (2 ** max(0, attempt - 1)))
        if self.jitter <= 0:
            return raw
        # 在 [raw*(1-jitter), raw] 间抖动，避免同刻重试风暴
        return max(0.0, raw * (1.0 - self.jitter) + rand() * raw * self.jitter)


class CircuitBreaker:
    """按 key（provider+model）维度的进程内熔断器（线程安全）。"""

    def __init__(
        self,
        *,
        failure_threshold: int = FAILURE_THRESHOLD,
        cooldown_seconds: float = COOLDOWN_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = max(1, int(failure_threshold))
        self.cooldown_seconds = float(cooldown_seconds)
        self._clock = clock
        self._failures: dict[str, int] = {}
        self._open_until: dict[str, float] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return True
            if now >= until:
                # 冷却结束：半开放行，重新计数
                self._open_until.pop(key, None)
                self._failures[key] = 0
                return True
            return False

    def record_success(self, key: str) -> None:
        with self._lock:
            self._failures[key] = 0
            self._open_until.pop(key, None)

    def record_failure(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            count = self._failures.get(key, 0) + 1
            self._failures[key] = count
            if count >= self.failure_threshold:
                self._open_until[key] = now + self.cooldown_seconds

    def is_open(self, key: str) -> bool:
        return not self.allow(key)

    def reset(self) -> None:
        with self._lock:
            self._failures.clear()
            self._open_until.clear()


_BREAKER = CircuitBreaker()


def reset_circuits() -> None:
    """测试用：清掉全局熔断状态。"""
    _BREAKER.reset()


def breaker_key(provider: str, model: str) -> str:
    return f"{provider or 'unknown'}:{model or '-'}"


def call_with_retry[T](
    fn: Callable[[], T],
    *,
    provider: str,
    model: str = "",
    max_attempts: int = 3,
    policy: RetryPolicy | None = None,
    sleep: Callable[[float], None] | None = None,
    rand: Callable[[], float] = random.random,
    breaker: CircuitBreaker | None = None,
    enabled: bool | None = None,
) -> tuple[T, int]:
    """执行 `fn`，按策略有限重试；返回 `(结果, 实际尝试次数)`。

    - `enabled` 未传时读 `DOCWISE_STAGE1_PROVIDER_RESILIENCE`；关闭 → 只尝试 1 次；
    - 只重试 `ProviderError.retryable` 的异常；其余立即抛出；
    - 熔断打开时直接抛 `ProviderCircuitOpenError`（不发起调用）。
    """
    use_resilience = resilience_enabled() if enabled is None else bool(enabled)
    attempts_allowed = max(1, int(max_attempts)) if use_resilience else 1
    pol = policy or RetryPolicy()
    brk = breaker if breaker is not None else _BREAKER
    sleeper = sleep or time.sleep
    key = breaker_key(provider, model)

    attempt = 0
    while attempt < attempts_allowed:
        attempt += 1
        if use_resilience and not brk.allow(key):
            raise ProviderCircuitOpenError(provider=provider, model=model)
        try:
            result = fn()
        except ProviderError as exc:
            if use_resilience and exc.retryable:
                brk.record_failure(key)
            if not exc.retryable or attempt >= attempts_allowed:
                raise
            delay = pol.delay_for(attempt, rand=rand)
            logger.warning(
                "provider retry: provider=%s model=%s code=%s attempt=%d/%d "
                "delay=%.2fs",
                provider,
                model or "-",
                exc.code,
                attempt,
                attempts_allowed,
                delay,
            )
            sleeper(delay)
            continue
        if use_resilience:
            brk.record_success(key)
        return result, attempt
    raise ProviderError(
        "模型调用失败", provider=provider, model=model, code="retry_exhausted"
    )


#: 降级阶段 → 失败后的回退通道（契约 §8.2）
_STAGE_FALLBACK = {
    "chat": "unavailable",
    "embed": "fts_only",
    "rerank": "rrf",
    "vision": "text_only",
}


def fallback_for(stage: str, exc: BaseException | None = None) -> dict[str, Any]:
    """给定失败阶段与异常，返回统一的降级描述（供 B2/C2 在各自管线里接线）。

    - `chat`（DeepSeek 问答）→ `unavailable`（中文可读 503/降级提示，不返回半成品）；
    - `embed` → `fts_only`（回退 FTS5，`mode="fts"`，`degraded=true`）；
    - `rerank` → `rrf`（回退 RRF 顺序）；
    - `vision` → `text_only`（跳过视觉，保留文本/OCR 证据，标 `visual_unavailable`）。
    """
    normalized = str(stage or "").strip().lower()
    fallback = _STAGE_FALLBACK.get(normalized, "unavailable")
    error: ProviderError | None = exc if isinstance(exc, ProviderError) else None
    return {
        "stage": normalized or "unknown",
        "fallback": fallback,
        "degraded": True,
        "error_code": error.code if error else "",
        "provider": error.provider if error else "",
        "retryable": bool(error.retryable) if error else False,
        "message": error.user_message if error else "",
    }
