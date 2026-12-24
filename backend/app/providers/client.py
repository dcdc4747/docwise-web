"""Provider 统一调用客户端（D4，契约 §8.1）：`chat` / `embed` / `rerank`。

- 只发 HTTPS JSON 请求；超时/重试/熔断由 `resilience.call_with_retry` 统一处理；
- 错误统一为 `ProviderError` 子类（中文可读、不含 Key/请求头/提示词）；
- 日志只记 provider/model/状态码/耗时/尝试次数/错误码；
- 开关 `DOCWISE_STAGE1_PROVIDER_RESILIENCE` 关闭时只尝试 1 次（不重试、不熔断）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from ..config import settings
from ..logging_setup import get_logger
from . import resilience
from .errors import (
    ProviderBadResponseError,
    ProviderConfigError,
    ProviderConnectionError,
    ProviderError,
    ProviderTimeoutError,
    from_status,
)

logger = get_logger(__name__)

DEFAULT_DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_SILICONFLOW_BASE_URL = "https://api.siliconflow.cn/v1"


@dataclass
class ProviderResponse:
    content: str
    model: str
    provider: str = "deepseek"
    status: int = 200
    attempts: int = 1
    elapsed_ms: float = 0.0
    degraded: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "model": self.model,
            "provider": self.provider,
            "status": self.status,
            "attempts": self.attempts,
            "elapsed_ms": self.elapsed_ms,
            "degraded": self.degraded,
        }


def _attempts_for(retry: int) -> int:
    """总尝试次数：开关关闭时恒为 1；开启时 1 + retry（有上限）。"""
    if not resilience.resilience_enabled():
        return 1
    return 1 + max(0, min(int(retry or 0), 5))


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    api_key: str,
    timeout: float,
    transport: httpx.BaseTransport | None,
    provider: str,
    model: str,
) -> Any:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            resp = client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderTimeoutError(
            provider=provider, model=model, detail="timeout"
        ) from exc
    except httpx.HTTPError as exc:
        raise ProviderConnectionError(
            provider=provider, model=model, detail=type(exc).__name__
        ) from exc
    if resp.status_code >= 400:
        retry_after = _parse_retry_after(resp.headers.get("retry-after"))
        raise from_status(
            resp.status_code,
            provider=provider,
            model=model,
            retry_after=retry_after,
        )
    try:
        return resp.json()
    except ValueError as exc:
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_json",
            detail="non-json response",
        ) from exc


def _call(
    fn: Any,
    *,
    stage: str,
    provider: str,
    model: str,
    retry: int,
) -> tuple[Any, int, float]:
    started = time.monotonic()
    try:
        body, attempts = resilience.call_with_retry(
            fn,
            provider=provider,
            model=model,
            max_attempts=_attempts_for(retry),
        )
    except ProviderError as exc:
        logger.warning(
            "provider %s failed: provider=%s model=%s code=%s status=%s",
            stage,
            provider,
            model or "-",
            exc.code,
            exc.status if exc.status is not None else "-",
        )
        raise
    elapsed = round((time.monotonic() - started) * 1000.0, 1)
    logger.info(
        "provider %s ok: provider=%s model=%s attempts=%d elapsed_ms=%.1f",
        stage,
        provider,
        model or "-",
        attempts,
        elapsed,
    )
    return body, attempts, elapsed


def chat(
    messages: list[dict[str, Any]],
    *,
    model: str,
    max_tokens: int = 2000,
    temperature: float = 0.2,
    timeout: float = 60.0,
    retry: int = 2,
    json_mode: bool = False,
    provider: str = "deepseek",
    base_url: str | None = None,
    api_key: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> ProviderResponse:
    """OpenAI 兼容 chat/completions（默认 DeepSeek）。"""
    key = api_key if api_key is not None else settings.deepseek_api_key
    if not key:
        raise ProviderConfigError(
            "DeepSeek 未配置 API Key，无法调用模型。", provider=provider, model=model
        )
    base = (
        base_url or settings.deepseek_base_url or DEFAULT_DEEPSEEK_BASE_URL
    ).rstrip("/")
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    def once() -> Any:
        return _post_json(
            f"{base}/chat/completions",
            payload,
            api_key=key,
            timeout=timeout,
            transport=transport,
            provider=provider,
            model=model,
        )

    body, attempts, elapsed = _call(
        once, stage="chat", provider=provider, model=model, retry=retry
    )
    try:
        content = body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_structure",
            detail="missing choices",
        ) from exc
    if not isinstance(content, str):
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_structure",
            detail="content not str",
        )
    return ProviderResponse(
        content=content,
        model=model,
        provider=provider,
        attempts=attempts,
        elapsed_ms=elapsed,
    )


def embed(
    texts: list[str],
    *,
    model: str,
    timeout: float = 30.0,
    retry: int = 2,
    provider: str = "siliconflow",
    base_url: str | None = None,
    api_key: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[list[float]]:
    """文本向量（默认 SiliconFlow `/embeddings`），返回与输入同序的向量列表。"""
    if not texts:
        return []
    key = api_key if api_key is not None else settings.siliconflow_api_key
    if not key:
        raise ProviderConfigError(
            "SiliconFlow 未配置 API Key，无法调用嵌入模型。",
            provider=provider,
            model=model,
        )
    base = (
        base_url or settings.siliconflow_base_url or DEFAULT_SILICONFLOW_BASE_URL
    ).rstrip("/")
    payload = {"model": model, "input": list(texts)}

    def once() -> Any:
        return _post_json(
            f"{base}/embeddings",
            payload,
            api_key=key,
            timeout=timeout,
            transport=transport,
            provider=provider,
            model=model,
        )

    body, _attempts, _elapsed = _call(
        once, stage="embed", provider=provider, model=model, retry=retry
    )
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list) or len(data) != len(texts):
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_structure",
            detail="embedding count mismatch",
        )
    try:
        ordered = sorted(
            data,
            key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0,
        )
    except TypeError as exc:
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_structure",
            detail="bad embedding index",
        ) from exc
    vectors: list[list[float]] = []
    for item in ordered:
        vec = item.get("embedding") if isinstance(item, dict) else None
        if (
            not isinstance(vec, list)
            or not vec
            or not all(isinstance(x, (int, float)) for x in vec)
        ):
            raise ProviderBadResponseError(
                provider=provider,
                model=model,
                code="bad_structure",
                detail="bad embedding vector",
            )
        vectors.append([float(x) for x in vec])
    return vectors


def rerank(
    query: str,
    docs: list[str],
    *,
    model: str,
    timeout: float = 30.0,
    retry: int = 2,
    provider: str = "siliconflow",
    base_url: str | None = None,
    api_key: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> list[float]:
    """相关性重排（默认 SiliconFlow `/rerank`），返回与 `docs` 同序的分数列表。"""
    if not docs:
        return []
    key = api_key if api_key is not None else settings.siliconflow_api_key
    if not key:
        raise ProviderConfigError(
            "SiliconFlow 未配置 API Key，无法调用重排模型。",
            provider=provider,
            model=model,
        )
    base = (
        base_url or settings.siliconflow_base_url or DEFAULT_SILICONFLOW_BASE_URL
    ).rstrip("/")
    payload = {
        "model": model,
        "query": query,
        "documents": list(docs),
        "top_n": len(docs),
    }

    def once() -> Any:
        return _post_json(
            f"{base}/rerank",
            payload,
            api_key=key,
            timeout=timeout,
            transport=transport,
            provider=provider,
            model=model,
        )

    body, _attempts, _elapsed = _call(
        once, stage="rerank", provider=provider, model=model, retry=retry
    )
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, list):
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_structure",
            detail="missing results",
        )
    scores: list[float | None] = [None] * len(docs)
    for item in results:
        if not isinstance(item, dict):
            raise ProviderBadResponseError(
                provider=provider,
                model=model,
                code="bad_structure",
                detail="bad rerank item",
            )
        index = item.get("index")
        score = item.get("relevance_score")
        if (
            not isinstance(index, int)
            or index < 0
            or index >= len(docs)
            or not isinstance(score, (int, float))
        ):
            raise ProviderBadResponseError(
                provider=provider,
                model=model,
                code="bad_structure",
                detail="bad rerank score",
            )
        scores[index] = float(score)
    if any(score is None for score in scores):
        raise ProviderBadResponseError(
            provider=provider,
            model=model,
            code="bad_structure",
            detail="missing rerank score",
        )
    return [float(score) for score in scores if score is not None]
