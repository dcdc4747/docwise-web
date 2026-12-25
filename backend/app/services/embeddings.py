"""SiliconFlow 嵌入 / 重排客户端（阶段1 B2 混合检索）。

只读 ``settings.siliconflow_api_key`` / ``settings.siliconflow_base_url``；
**任何日志与异常都不包含 Key**。失败按固定错误码分类，供 retrieval 降级矩阵映射：

- embedding: ``embedding_config_missing`` / ``embedding_rate_limited`` /
  ``embedding_timeout`` / ``embedding_unavailable``
- rerank:    ``rerank_config_missing`` / ``rerank_rate_limited`` /
  ``rerank_timeout`` / ``rerank_unavailable``

约束（契约 §3.2 / §3.3）：
- 超时 + 有限重试（仅 429 / 5xx / 超时，指数退避，最多 ``MAX_RETRIES`` 次）；
- 连续失败触发熔断，冷却期内快速失败（不发 HTTP）；
- 向量缓存零迁移：进程内 LRU（键含模型名 + 文本 sha256），可选外部缓存目录
  （环境变量 ``DOCWISE_STAGE1_HYBRID_CACHE_DIR``）；失败不缓存；
- 无 numpy：纯 Python L2 归一化 + 余弦（点积 / 模长）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import httpx

from ..config import settings

logger = logging.getLogger(__name__)

PROVIDER = "siliconflow"
EMBEDDING_BATCH_SIZE = 32
# 首次调用之外最多重试次数（仅 429 / 5xx / 超时）
MAX_RETRIES = 2
_BACKOFF_BASE = 0.5
_BACKOFF_CAP = 4.0
# 熔断：连续失败次数达到阈值后进入冷却期，期间快速失败
CIRCUIT_THRESHOLD = 3
CIRCUIT_COOLDOWN_SECONDS = 30.0
DEFAULT_CACHE_MAX = 512

CACHE_DIR_ENV = "DOCWISE_STAGE1_HYBRID_CACHE_DIR"
CACHE_MAX_ENV = "DOCWISE_STAGE1_HYBRID_CACHE_MAX"

# 可被测试 monkeypatch 的时间 / 休眠入口（避免单测真实 sleep）
_sleep = time.sleep
_now = time.monotonic


class ProviderCallError(Exception):
    """外部检索服务调用失败（错误码见模块文档）。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


class EmbeddingError(ProviderCallError):
    """嵌入调用失败。"""


class RerankError(ProviderCallError):
    """重排调用失败。"""


def _make_error(kind: str, code: str, message: str = "") -> ProviderCallError:
    cls = EmbeddingError if kind == "embedding" else RerankError
    return cls(code, message or code)


# ---- 统计（仅进程内计数，供评测/性能报告读取；不落日志、不含敏感信息） ----

_STATS_LOCK = threading.Lock()
_STATS: dict[str, int] = {
    "embedding_http_requests": 0,
    "embedding_calls": 0,
    "embedding_tokens": 0,
    "embedding_retries": 0,
    "embedding_cache_hits": 0,
    "embedding_cache_misses": 0,
    "rerank_http_requests": 0,
    "rerank_calls": 0,
    "rerank_tokens": 0,
    "rerank_retries": 0,
}


def _bump(key: str, amount: int = 1) -> None:
    with _STATS_LOCK:
        _STATS[key] = _STATS.get(key, 0) + int(amount)


def usage_snapshot() -> dict[str, int]:
    """返回调用量快照（调用次数 / tokens / 重试 / 缓存命中）。"""
    with _STATS_LOCK:
        return dict(_STATS)


def reset_usage_stats() -> None:
    with _STATS_LOCK:
        for key in _STATS:
            _STATS[key] = 0


# ---- 熔断 ----

class _CircuitBreaker:
    def __init__(self, threshold: int, cooldown: float) -> None:
        self.threshold = threshold
        self.cooldown = cooldown
        self._lock = threading.Lock()
        self._failures = 0
        self._open_until = 0.0
        self._last_code = ""

    def allow(self) -> tuple[bool, str]:
        with self._lock:
            if self._failures >= self.threshold and _now() < self._open_until:
                return False, self._last_code
            return True, ""

    def success(self) -> None:
        with self._lock:
            self._failures = 0
            self._open_until = 0.0
            self._last_code = ""

    def failure(self, code: str) -> None:
        with self._lock:
            self._failures += 1
            self._last_code = code
            if self._failures >= self.threshold:
                self._open_until = _now() + self.cooldown

    def reset(self) -> None:
        with self._lock:
            self._failures = 0
            self._open_until = 0.0
            self._last_code = ""


_BREAKERS: dict[str, _CircuitBreaker] = {
    "embedding": _CircuitBreaker(CIRCUIT_THRESHOLD, CIRCUIT_COOLDOWN_SECONDS),
    "rerank": _CircuitBreaker(CIRCUIT_THRESHOLD, CIRCUIT_COOLDOWN_SECONDS),
}


def reset_circuit_breakers() -> None:
    for breaker in _BREAKERS.values():
        breaker.reset()


# ---- 向量缓存（进程内 LRU + 可选磁盘目录） ----

_CACHE: OrderedDict[tuple[str, str], list[float]] = OrderedDict()
_CACHE_LOCK = threading.Lock()


def _cache_dir() -> Path | None:
    raw = os.environ.get(CACHE_DIR_ENV, "").strip()
    if not raw:
        return None
    return Path(raw)


def _cache_max() -> int:
    raw = os.environ.get(CACHE_MAX_ENV, "").strip()
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_CACHE_MAX
    return max(1, min(value, 100_000))


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _disk_path(directory: Path, model: str, text_hash: str) -> Path:
    digest = hashlib.sha256(f"{model}\n{text_hash}".encode()).hexdigest()
    return directory / f"{digest}.json"


def _valid_vector(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(
            isinstance(x, (int, float)) and not isinstance(x, bool) for x in value
        )
    )


def _cache_get(model: str, text: str) -> list[float] | None:
    key = (model, _text_hash(text))
    with _CACHE_LOCK:
        vec = _CACHE.get(key)
        if vec is not None:
            _CACHE.move_to_end(key)
            _bump("embedding_cache_hits")
            return list(vec)
    directory = _cache_dir()
    if directory is not None:
        path = _disk_path(directory, model, key[1])
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if _valid_vector(data):
            vec = [float(x) for x in data]
            _cache_put_memory(key, vec)
            _bump("embedding_cache_hits")
            return list(vec)
    return None


def _cache_put_memory(key: tuple[str, str], vec: list[float]) -> None:
    max_size = _cache_max()
    with _CACHE_LOCK:
        _CACHE[key] = list(vec)
        _CACHE.move_to_end(key)
        while len(_CACHE) > max_size:
            _CACHE.popitem(last=False)


def _cache_put(model: str, text: str, vec: list[float]) -> None:
    key = (model, _text_hash(text))
    _cache_put_memory(key, vec)
    directory = _cache_dir()
    if directory is not None:
        path = _disk_path(directory, model, key[1])
        try:
            directory.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(list(vec)), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            logger.debug("向量磁盘缓存写入失败（已忽略）")


def clear_embedding_cache() -> None:
    """清空进程内向量缓存（测试 / 运维用；不动磁盘目录）。

    同时清理解耦 v2 持久缓存层的进程内 LRU，保持两层内存视图一致。
    """
    with _CACHE_LOCK:
        _CACHE.clear()
    try:
        from ..decouple import embedding_cache

        embedding_cache.clear_memory_cache()
    except Exception:  # noqa: BLE001 - 清理失败不影响旧行为
        pass


def cache_size() -> int:
    with _CACHE_LOCK:
        return len(_CACHE)


# ---- 纯 Python 向量运算（无 numpy） ----

def l2_normalize(vec: list[float] | tuple[float, ...]) -> list[float]:
    """L2 归一化；零向量原样返回全 0。"""
    values = [float(x) for x in vec]
    norm = sum(x * x for x in values) ** 0.5
    if norm <= 1e-12:
        return [0.0 for _ in values]
    return [x / norm for x in values]


def cosine_similarity(
    a: list[float] | tuple[float, ...], b: list[float] | tuple[float, ...]
) -> float:
    """余弦相似度（纯 Python：点积 / 模长）；维度不一致抛 ValueError。"""
    if len(a) != len(b):
        raise ValueError("向量维度不一致")
    na = sum(float(x) * float(x) for x in a) ** 0.5
    nb = sum(float(y) * float(y) for y in b) ** 0.5
    if na <= 1e-12 or nb <= 1e-12:
        return 0.0
    dot = sum(float(x) * float(y) for x, y in zip(a, b))
    return dot / (na * nb)


# ---- HTTP 与重试 ----

def _http_post(
    url: str, payload: dict, timeout: float, api_key: str
) -> httpx.Response:
    """唯一发 HTTP 的入口（测试可 monkeypatch）；Key 只放在请求头，不进日志。"""
    return httpx.post(
        url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=timeout,
    )


def _parse_embedding_response(
    data: dict, expected: int
) -> tuple[list[list[float]], int]:
    rows = data.get("data")
    if not isinstance(rows, list) or len(rows) != expected:
        raise _make_error("embedding", "embedding_unavailable", "嵌入响应数量不符")
    indexed: list[tuple[int, list[float]]] = []
    for pos, row in enumerate(rows):
        if not isinstance(row, dict):
            raise _make_error("embedding", "embedding_unavailable", "嵌入响应结构不符")
        idx = row.get("index", pos)
        if isinstance(idx, bool) or not isinstance(idx, int):
            raise _make_error("embedding", "embedding_unavailable", "嵌入响应索引不符")
        emb = row.get("embedding")
        if not _valid_vector(emb):
            raise _make_error("embedding", "embedding_unavailable", "嵌入向量结构不符")
        indexed.append((idx, [float(x) for x in emb]))
    indexed.sort(key=lambda item: item[0])
    if [idx for idx, _ in indexed] != list(range(expected)):
        raise _make_error("embedding", "embedding_unavailable", "嵌入响应索引不符")
    dim = len(indexed[0][1])
    if any(len(vec) != dim for _, vec in indexed):
        raise _make_error("embedding", "embedding_unavailable", "嵌入向量维度不一致")
    usage = data.get("usage")
    tokens = 0
    if isinstance(usage, dict):
        raw_tokens = usage.get("total_tokens") or usage.get("prompt_tokens") or 0
        if isinstance(raw_tokens, (int, float)) and not isinstance(raw_tokens, bool):
            tokens = int(raw_tokens)
    return [vec for _, vec in indexed], tokens


def _parse_rerank_response(data: dict, expected: int) -> tuple[list[float], int]:
    results = data.get("results")
    if not isinstance(results, list) or len(results) != expected:
        raise _make_error("rerank", "rerank_unavailable", "重排响应数量不符")
    scores: dict[int, float] = {}
    for item in results:
        if not isinstance(item, dict):
            raise _make_error("rerank", "rerank_unavailable", "重排响应结构不符")
        idx = item.get("index")
        if (
            isinstance(idx, bool)
            or not isinstance(idx, int)
            or not 0 <= idx < expected
            or idx in scores
        ):
            raise _make_error("rerank", "rerank_unavailable", "重排响应索引不符")
        raw = item.get("relevance_score")
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise _make_error("rerank", "rerank_unavailable", "重排分数字段不符")
        scores[idx] = float(raw)
    if len(scores) != expected:
        raise _make_error("rerank", "rerank_unavailable", "重排响应不完整")
    tokens = 0
    meta = data.get("meta")
    if isinstance(meta, dict):
        meta_tokens = meta.get("tokens")
        if isinstance(meta_tokens, dict):
            raw = meta_tokens.get("input_tokens")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                tokens = int(raw)
    if not tokens:
        usage = data.get("usage")
        if isinstance(usage, dict):
            raw = usage.get("total_tokens")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                tokens = int(raw)
    return [scores[i] for i in range(expected)], tokens


def _request(
    kind: str,
    path: str,
    payload: dict,
    timeout: float,
    model: str,
    parse,
):
    """发请求 + 重试 + 熔断 + 失败分类；返回 parse(data) 的结果。"""
    api_key = (settings.siliconflow_api_key or "").strip()
    base_url = (settings.siliconflow_base_url or "").strip().rstrip("/")
    if not api_key or not base_url:
        code = f"{kind}_config_missing"
        logger.warning(
            "provider=%s kind=%s model=%s status=none retries=0 degraded=true "
            "code=%s",
            PROVIDER,
            kind,
            model,
            code,
        )
        raise _make_error(kind, code, "缺少 SiliconFlow 配置（未调用外部服务）")

    breaker = _BREAKERS[kind]
    allowed, last_code = breaker.allow()
    if not allowed:
        code = last_code or f"{kind}_unavailable"
        logger.warning(
            "provider=%s kind=%s model=%s status=none retries=0 degraded=true "
            "code=%s note=circuit_open",
            PROVIDER,
            kind,
            model,
            code,
        )
        raise _make_error(kind, code, "检索外部服务熔断中，已快速降级")

    url = f"{base_url}{path}"
    started = _now()
    retries = 0
    code = f"{kind}_unavailable"
    status: int | None = None

    for attempt in range(MAX_RETRIES + 1):
        retryable = False
        data: dict | None = None
        try:
            _bump(f"{kind}_http_requests")
            resp = _http_post(url, payload, timeout, api_key)
        except (httpx.TimeoutException, TimeoutError):
            code = f"{kind}_timeout"
            retryable = True
        except httpx.HTTPError:
            code = f"{kind}_unavailable"
            retryable = False
        except Exception:  # noqa: BLE001 - 外部调用任何异常都按不可用处理
            code = f"{kind}_unavailable"
            retryable = False
        else:
            status = int(getattr(resp, "status_code", 0) or 0)
            if 200 <= status < 300:
                try:
                    raw = resp.json()
                except ValueError:
                    code = f"{kind}_unavailable"
                else:
                    if isinstance(raw, dict):
                        data = raw
                    else:
                        code = f"{kind}_unavailable"
            elif status == 429:
                code = f"{kind}_rate_limited"
                retryable = True
            elif status >= 500:
                code = f"{kind}_unavailable"
                retryable = True
            else:
                code = f"{kind}_unavailable"
                retryable = False

        if data is not None:
            try:
                parsed, tokens = parse(data)
            except ProviderCallError as exc:
                breaker.failure(exc.code)
                _log_failure(kind, model, status, started, retries, exc.code)
                raise
            breaker.success()
            _bump(f"{kind}_calls")
            if tokens:
                _bump(f"{kind}_tokens", tokens)
            logger.debug(
                "provider=%s kind=%s model=%s status=%s elapsed_ms=%.0f "
                "retries=%d degraded=false",
                PROVIDER,
                kind,
                model,
                status,
                (_now() - started) * 1000,
                retries,
            )
            return parsed

        if retryable and attempt < MAX_RETRIES:
            retries += 1
            _bump(f"{kind}_retries")
            delay = min(_BACKOFF_CAP, _BACKOFF_BASE * (2**attempt))
            _sleep(delay)
            continue
        break

    breaker.failure(code)
    _log_failure(kind, model, status, started, retries, code)
    raise _make_error(kind, code, f"{kind} 外部调用失败（{code}）")


def _log_failure(
    kind: str, model: str, status: int | None, started: float, retries: int, code: str
) -> None:
    logger.warning(
        "provider=%s kind=%s model=%s status=%s elapsed_ms=%.0f retries=%d "
        "degraded=true code=%s",
        PROVIDER,
        kind,
        model,
        status,
        (_now() - started) * 1000,
        retries,
        code,
    )


# ---- 对外接口 ----

def embed_texts(
    texts: list[str],
    *,
    model: str | None = None,
    timeout: float | None = None,
) -> list[list[float]]:
    """批量嵌入（每批 32；命中缓存不调 API）；返回 L2 归一化后的向量列表。"""
    if not texts:
        return []
    model = model or settings.docwise_stage1_hybrid_embedding_model
    timeout = float(timeout or settings.docwise_stage1_hybrid_timeout_seconds)

    resolved: dict[str, list[float]] = {}
    missing: list[str] = []
    missing_set: set[str] = set()
    for raw in texts:
        text = raw or ""
        if text in resolved:
            _bump("embedding_cache_hits")
            continue
        cached = _cache_get(model, text)
        if cached is not None:
            resolved[text] = cached
            continue
        _bump("embedding_cache_misses")
        if text not in missing_set:
            missing_set.add(text)
            missing.append(text)

    for start in range(0, len(missing), EMBEDDING_BATCH_SIZE):
        batch = missing[start : start + EMBEDDING_BATCH_SIZE]
        payload = {"model": model, "input": batch}
        vectors = _request(
            "embedding",
            "/embeddings",
            payload,
            timeout,
            model,
            lambda data, n=len(batch): _parse_embedding_response(data, n),
        )
        normalized = [l2_normalize(vec) for vec in vectors]
        for text, vec in zip(batch, normalized):
            resolved[text] = vec
            _cache_put(model, text, vec)

    return [list(resolved.get(raw or "", [])) for raw in texts]


def rerank(
    query: str,
    docs: list[str],
    *,
    model: str | None = None,
    timeout: float | None = None,
) -> list[float]:
    """重排：返回与 ``docs`` 顺序一一对应的相关性分（越大越相关）。"""
    if not docs:
        return []
    model = model or settings.docwise_stage1_hybrid_rerank_model
    timeout = float(timeout or settings.docwise_stage1_hybrid_timeout_seconds)
    payload = {
        "model": model,
        "query": query or "",
        "documents": [doc or "" for doc in docs],
        "top_n": len(docs),
        "return_documents": False,
    }
    return _request(
        "rerank",
        "/rerank",
        payload,
        timeout,
        model,
        lambda data: _parse_rerank_response(data, len(docs)),
    )
