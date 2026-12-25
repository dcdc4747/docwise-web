"""Embedding 持久化缓存（`embedding_cache.v2`，契约 §5 / §15.4）。

纯缓存适配层：
- 规范化文本（NFC + CRLF/CR→LF + strip）、内容 hash、模型版本与缓存主键；
- `embedding_cache` 表读写（float32 小端 BLOB；读校验 dim/长度，坏行按 miss）；
- 表缺失/未迁移/读写异常自动退化进程内 LRU，调用方按 `persisted=false` 标记；
- 不存原文/Key；不缓存失败/空文本/异常向量。
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import struct
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from .contracts import (
    EMBEDDING_INPUT_VERSION,
    embedding_cache_key,
    embedding_model_version,
)

logger = logging.getLogger(__name__)

CACHE_TABLE = "embedding_cache"
_MEM_MAX_DEFAULT = 1024
_MEM_MAX_ENV = "DOCWISE_EMBEDDING_MEMORY_CACHE_MAX"
_SQLITE_TS_FMT = "%Y-%m-%d %H:%M:%S"

_MEM_LOCK = threading.Lock()
_MEM_CACHE: OrderedDict[tuple[str, str, str], list[float]] = OrderedDict()


def canonical_text(text: str | None) -> str:
    """规范化：Unicode NFC → CRLF/CR 统一为 LF → 去首尾空白；内部空白不动。"""
    raw = "" if text is None else str(text)
    normalized = unicodedata.normalize("NFC", raw)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.strip()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_sha256(text: str | None) -> str:
    return text_sha256(canonical_text(text))


def model_version_for(
    model: str, input_version: str | None = None
) -> str:
    version = (
        str(input_version)
        if input_version is not None
        else str(
            getattr(
                settings,
                "docwise_embedding_input_version",
                EMBEDDING_INPUT_VERSION,
            )
            or EMBEDDING_INPUT_VERSION
        )
    )
    return embedding_model_version(model, version)


def cache_key_for(model: str, model_version: str, text_sha256_value: str) -> str:
    return embedding_cache_key(model, model_version, text_sha256_value)


def embed_input_text(
    *,
    text: str | None,
    heading_path: Sequence[str] | None = None,
    translation: str | None = None,
    separator: str = " > ",
) -> str:
    """embed-input-v2：面包屑（如有）+ 正文 + 译文（如有），不改 chunk.text。"""
    body = (text or "").strip()
    translated = (translation or "").strip()
    combined = body + ("\n" + translated if translated else "")
    if not combined.strip():
        return ""
    path = separator.join(
        str(item).strip()
        for item in (heading_path or [])
        if str(item).strip()
    )
    return f"{path}\n{combined}" if path else combined


def pack_vector(vec: Sequence[float]) -> tuple[int, bytes]:
    values = [float(x) for x in vec]
    dim = len(values)
    return dim, struct.pack(f"<{dim}f", *values)


def unpack_vector(blob: Any, dim: Any) -> list[float] | None:
    try:
        dim_int = int(dim)
    except (TypeError, ValueError):
        return None
    if dim_int <= 0 or not isinstance(blob, (bytes, bytearray, memoryview)):
        return None
    raw = bytes(blob)
    if len(raw) != dim_int * 4:
        return None
    try:
        values = list(struct.unpack(f"<{dim_int}f", raw))
    except struct.error:
        return None
    if not all(math.isfinite(x) for x in values):
        return None
    return values


# ---- 进程内 LRU（表缺失/读写异常的退化路径，以及同进程加速） ----


def _mem_max() -> int:
    raw = os.environ.get(_MEM_MAX_ENV, "").strip()
    try:
        value = int(raw)
    except ValueError:
        return _MEM_MAX_DEFAULT
    return max(1, min(value, 100_000))


def mem_get(model: str, model_version: str, sha: str) -> list[float] | None:
    key = (model, model_version, sha)
    with _MEM_LOCK:
        vec = _MEM_CACHE.get(key)
        if vec is None:
            return None
        _MEM_CACHE.move_to_end(key)
        return list(vec)


def mem_put(
    model: str, model_version: str, sha: str, vec: Sequence[float]
) -> None:
    key = (model, model_version, sha)
    values = [float(x) for x in vec]
    with _MEM_LOCK:
        _MEM_CACHE[key] = values
        _MEM_CACHE.move_to_end(key)
        while len(_MEM_CACHE) > _mem_max():
            _MEM_CACHE.popitem(last=False)


def clear_memory_cache() -> None:
    with _MEM_LOCK:
        _MEM_CACHE.clear()


# ---- 表可用性 / 读写 ----


def table_available(db: Session) -> bool:
    """探测 `embedding_cache` 表是否存在（不执行 DDL、不抛错）。"""
    try:
        bind = db.get_bind()
        if bind is None or getattr(bind.dialect, "name", "") != "sqlite":
            return False
        row = db.execute(
            text(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = :name"
            ),
            {"name": CACHE_TABLE},
        ).first()
        return row is not None
    except Exception:  # noqa: BLE001 - 探测失败按表缺失处理
        return False


def _chunks(items: Sequence[str], size: int = 400) -> Iterable[Sequence[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def load_vectors(
    db: Session,
    *,
    model: str,
    model_version: str,
    text_hashes: Sequence[str],
) -> dict[str, list[float]]:
    """按内容 hash 批量读 DB 缓存；坏行/缺失按 miss 返回（不抛错）。"""
    unique = list(dict.fromkeys(str(h) for h in text_hashes if h))
    if not unique:
        return {}
    found: dict[str, list[float]] = {}
    for batch in _chunks(unique):
        keys = [
            cache_key_for(model, model_version, sha) for sha in batch
        ]
        placeholders = ", ".join(f":k{i}" for i in range(len(keys)))
        params = {f"k{i}": key for i, key in enumerate(keys)}
        params["model"] = model
        params["mv"] = model_version
        rows = db.execute(
            text(
                "SELECT text_sha256, dim, vector FROM embedding_cache "
                f"WHERE cache_key IN ({placeholders}) "
                "AND model = :model AND model_version = :mv"
            ),
            params,
        ).fetchall()
        for sha, dim, blob in rows:
            vec = unpack_vector(blob, dim)
            if vec is not None and str(sha) in batch:
                found[str(sha)] = vec
    return found


def store_vectors(
    db: Session,
    *,
    model: str,
    model_version: str,
    entries: dict[str, Sequence[float]],
    hit_keys: Sequence[str] | None = None,
) -> bool:
    """冲突安全写回；调用方负责提交事务。任何异常返回 False 不抛出。"""
    try:
        now = datetime.now(UTC).strftime(_SQLITE_TS_FMT)
        for sha, vec in entries.items():
            if not sha:
                continue
            try:
                dim, blob = pack_vector(vec)
            except (TypeError, ValueError, struct.error):
                continue
            if dim <= 0:
                continue
            key = cache_key_for(model, model_version, sha)
            db.execute(
                text(
                    "INSERT INTO embedding_cache("
                    "cache_key, model, model_version, text_sha256, dim, vector, "
                    "created_at, last_used_at, hit_count) "
                    "VALUES (:key, :model, :mv, :sha, :dim, :vector, "
                    ":created, :used, 0) "
                    "ON CONFLICT(model, model_version, text_sha256) DO UPDATE SET "
                    "dim = excluded.dim, vector = excluded.vector, "
                    "last_used_at = excluded.last_used_at"
                ),
                {
                    "key": key,
                    "model": model,
                    "mv": model_version,
                    "sha": sha,
                    "dim": dim,
                    "vector": blob,
                    "created": now,
                    "used": now,
                },
            )
        keys = [
            str(k) for k in (hit_keys or []) if k
        ]
        for batch in _chunks(keys):
            placeholders = ", ".join(f":h{i}" for i in range(len(batch)))
            params = {f"h{i}": key for i, key in enumerate(batch)}
            db.execute(
                text(
                    "UPDATE embedding_cache "
                    "SET hit_count = hit_count + 1, last_used_at = :now "
                    f"WHERE cache_key IN ({placeholders})"
                ),
                {**params, "now": now},
            )
        return True
    except Exception:  # noqa: BLE001 - 缓存写失败不阻断检索
        logger.warning("embedding_cache 写入失败（已忽略）", exc_info=False)
        return False


def cache_stats(
    *,
    persisted: bool,
    query_embed_calls: int,
    candidate_total: int,
    cache_hits: int,
    cache_misses: int,
    embedded_texts: int,
) -> dict[str, Any]:
    """契约 §15.4.1 固定六键。"""
    return {
        "persisted": bool(persisted),
        "query_embed_calls": int(query_embed_calls),
        "candidate_total": int(candidate_total),
        "cache_hits": int(cache_hits),
        "cache_misses": int(cache_misses),
        "embedded_texts": int(embedded_texts),
    }


__all__ = [
    "CACHE_TABLE",
    "cache_key_for",
    "cache_stats",
    "canonical_sha256",
    "canonical_text",
    "clear_memory_cache",
    "embed_input_text",
    "load_vectors",
    "mem_get",
    "mem_put",
    "model_version_for",
    "pack_vector",
    "store_vectors",
    "table_available",
    "text_sha256",
    "unpack_vector",
]
