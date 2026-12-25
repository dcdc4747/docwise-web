"""API 兼容适配器（D，W2-D1）：`RetrievalResult` → 旧 `/ask` 响应字段（只追加）。

原则：
- **旧字段语义不变**：`retrieval.used` 仍用旧词表（`hybrid_rerank` / `hybrid_rrf` /
  `fts`），`mode` 仍按 `used` 推导；`stages` 原样透传（dual 影子对比的
  `dual_compare` 阶段就在其中）；
- **只追加**：`evidence[]` / `chunks[]` 是可选新字段，映射自 `RetrievalHit`，
  保留 `legacy_block_id` 兼容别名；不含内部原始分（`scores/ranks` 不追加）；
- 不绕过引用/表号校验：`table_verification_info()` 把 chunk 命中的表号/表体信息
  补进旧校验字典，未命中项仍走原 `block_info`。
"""

from __future__ import annotations

import re
from typing import Any

from ..contracts import (
    RetrievalChunk,
    RetrievalHit,
    RetrievalResult,
    SourceLocator,
)

# RetrievalService 的 used 枚举 → 旧 /ask 响应的 used 词表（只做展示/兼容映射）
_USED_TO_LEGACY = {
    "legacy_hybrid_rerank": "hybrid_rerank",
    "legacy_hybrid_rrf": "hybrid_rrf",
    "legacy_fts": "fts",
    "chunk_hybrid_rerank": "hybrid_rerank",
    "chunk_hybrid_rrf": "hybrid_rrf",
    "chunk_fts": "fts",
}
_LEGACY_USED_VALUES = {"hybrid_rerank", "hybrid_rrf", "fts", "full_context"}


def legacy_used(used: str | None) -> str:
    """把新 `used` 映射回旧 `/ask` 词表；未知值如实回落 `fts`。"""
    value = str(used or "").strip()
    if value in _USED_TO_LEGACY:
        return _USED_TO_LEGACY[value]
    if value in _LEGACY_USED_VALUES:
        return value
    return "fts"


def ask_mode(result: RetrievalResult) -> str:
    """旧 `/ask` 的 `mode`：命中混合排序才算 `hybrid`，其余 `fts`。"""
    hybrid = legacy_used(result.used) in {"hybrid_rerank", "hybrid_rrf"}
    return "hybrid" if hybrid else "fts"


def _normalize_ws(value: Any) -> str:
    """父块上下文比较用：折叠所有空白并去首尾（不改原文本）。"""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def compose_hit_context(hit: RetrievalHit) -> str:
    """契约 §16.2：v2 命中父块上下文组装。

    - `parent_text` 为空 → 返回 `hit.text`（旧/无父块命中语义不变）；
    - 去空白规范化后 `parent_text` 包含 `hit.text` → 用 `parent_text`；
    - 否则 `hit.text + "\n" + parent_text`（空文本不拼空行）。
    """
    base = str(hit.text or "").strip()
    parent = str(hit.parent_text or "").strip()
    if not parent:
        return base
    norm_base = _normalize_ws(base)
    norm_parent = _normalize_ws(parent)
    if norm_base and norm_base in norm_parent:
        return parent
    if not base:
        return parent
    return base + "\n" + parent


def _has_v2_meta(result: RetrievalResult) -> bool:
    return bool(
        result.generation is not None
        or result.chunker_version is not None
        or result.embedding_cache
        or int(result.context_expanded or 0) != 0
    )


def result_to_ask_retrieval(result: RetrievalResult) -> dict[str, Any]:
    """`RetrievalResult` → 旧 `/ask` 的 `retrieval` 字段。

    旧 6 键名称与语义不变；v2 结果追加可选 4 键（legacy/缺省结果不追加，
    保持既有 `/ask` 响应形状；有任一 v2 标记时四键齐出，缺省值为 None/空/0）。
    """
    info: dict[str, Any] = {
        "requested": result.requested or "auto",
        "used": legacy_used(result.used),
        "degraded": bool(result.degraded),
        "fallback_reason": result.fallback_reason,
        "stages": [dict(stage) for stage in (result.stages or [])],
        "error": result.error,
    }
    if _has_v2_meta(result):
        info["generation"] = result.generation
        info["chunker_version"] = result.chunker_version
        info["embedding_cache"] = dict(result.embedding_cache or {})
        info["context_expanded"] = int(result.context_expanded or 0)
    return info


def resolve_document_id(db: Any, task_id: int) -> int:
    """旧 ``task_id`` → 新 ``document_id``（已迁移走 documents.legacy_task_id；
    未迁移按同号兼容，与 legacy 适配器口径一致）。"""
    from sqlalchemy import select

    from ...models import Document

    doc_id = db.scalar(
        select(Document.document_id).where(Document.legacy_task_id == task_id)
    )
    return int(doc_id) if doc_id is not None else int(task_id)


def source_id_of(hit: RetrievalHit) -> str:
    """出处编号：优先旧 `block_id`（兼容别名），否则新 `chunk_key`。"""
    return hit.legacy_block_id or hit.chunk_key


def _locator_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, SourceLocator):
        return value.to_dict()
    if isinstance(value, dict):
        return dict(value)
    return {}


def _annotate_layout(text: str, layout: Any) -> str:
    """与旧 `ask._annotate_text` 同口径：表体前置表号/表题/表头。"""
    if not isinstance(layout, dict):
        return text
    table_id = layout.get("table_id")
    if not table_id:
        return text
    label = layout.get("table_label") or f"Table {table_id}"
    parts = [f"【{label} 表体】"]
    if layout.get("table_caption"):
        parts.append(f"表题: {layout['table_caption']}")
    if layout.get("table_header"):
        parts.append(f"表头: {layout['table_header']}")
    return " ".join(parts) + "\n" + text


def _annotate_hit(hit: RetrievalHit, text: str) -> str:
    if hit.chunk_type == "table" and hit.table_number:
        return f"【Table {hit.table_number} 表体】\n{text}"
    return text


def hits_to_ask_items(
    result: RetrievalResult, *, block_by_id: dict[str, Any] | None = None
) -> list[tuple[str, str]]:
    """把命中映射成给模型/用户的上下文 `(source_id, annotated_text)`。

    - 旧块命中（有 `legacy_block_id` 且能查到块）：沿用旧口径
      `translated or text` + 表体标注（保证 legacy 后端与现网等价）；
    - 新 chunk 命中（无旧块）：用 `hit.text`（检索文本），表格块前置表号。
    """
    items: list[tuple[str, str]] = []
    for hit in result.items or []:
        source_id = source_id_of(hit)
        if str(hit.parent_text or "").strip():
            # 契约 §16.2：v2 命中（有 parent_text）走父块上下文组装，不因旧块
            # 或命中侧旧块别名而跳过；出处 id 仍取原 hit。
            text = compose_hit_context(hit).strip()
            if not text:
                continue
            items.append((source_id, text))
            continue
        block = None
        if hit.legacy_block_id and block_by_id:
            block = block_by_id.get(hit.legacy_block_id)
        if block is not None:
            raw = getattr(block, "translated", None) or getattr(block, "text", None)
            text = str(raw or "").strip()
            if not text:
                text = (hit.text or "").strip()
            text = _annotate_layout(text, getattr(block, "layout", None))
        else:
            text = (hit.text or "").strip()
            text = _annotate_hit(hit, text)
        if not text:
            continue
        items.append((source_id, text))
    return items


def _v2_hit_extra(hit: RetrievalHit) -> dict[str, Any]:
    """可选追加的 v2 字段（v1/legacy 命中不输出，保持旧响应形状不变）。"""
    extra: dict[str, Any] = {}
    if hit.generation is not None:
        extra["generation"] = hit.generation
    if hit.chunker_version is not None:
        extra["chunker_version"] = hit.chunker_version
    if hit.logical_key is not None:
        extra["logical_key"] = hit.logical_key
    if hit.node_id is not None:
        extra["node_id"] = hit.node_id
    if hit.protected_kinds:
        extra["protected_kinds"] = list(hit.protected_kinds)
    if str(hit.parent_text or "").strip():
        extra["parent_text"] = hit.parent_text
        extra["parent_heading_path"] = list(hit.parent_heading_path or [])
        extra["parent_page"] = hit.parent_page
        extra["parent_truncated"] = bool(hit.parent_truncated)
    return extra


def _evidence_row(hit: RetrievalHit) -> dict[str, Any]:
    source_id = source_id_of(hit)
    row = {
        "block_id": source_id,
        "legacy_block_id": hit.legacy_block_id,
        "chunk_key": hit.chunk_key,
        "evidence_key": hit.evidence_key,
        "page": hit.page,
        "source": hit.source_channel,
        "source_channel": hit.source_channel,
        "evidence_status": hit.evidence_status,
        "table_key": hit.table_key,
        "table_number": hit.table_number,
        "chunk_type": hit.chunk_type,
        "heading_path": list(hit.heading_path or []),
    }
    row.update(_v2_hit_extra(hit))
    return row


def _chunk_row(hit: RetrievalHit) -> dict[str, Any]:
    row = {
        "chunk_key": hit.chunk_key,
        "chunk_id": hit.chunk_id,
        "document_id": hit.document_id,
        "legacy_task_id": hit.legacy_task_id,
        "legacy_block_id": hit.legacy_block_id,
        "evidence_key": hit.evidence_key,
        "chunk_type": hit.chunk_type,
        "chunk_level": hit.chunk_level,
        "parent_chunk_key": hit.parent_chunk_key,
        "page": hit.page,
        "table_key": hit.table_key,
        "table_number": hit.table_number,
        "heading_path": list(hit.heading_path or []),
        "text": hit.text or "",
        "markdown": hit.markdown,
        "revision": hit.revision,
        "source_locator": _locator_dict(hit.source_locator),
        "source_channel": hit.source_channel,
        "evidence_status": hit.evidence_status,
        "flags": list(hit.flags or []),
    }
    row.update(_v2_hit_extra(hit))
    return row


def hits_to_evidence(result: RetrievalResult) -> list[dict[str, Any]]:
    """`RetrievalHit[]` → 可选追加字段 `evidence[]`（保留 `legacy_block_id`）。"""
    return [_evidence_row(hit) for hit in (result.items or [])]


def hits_to_chunks(result: RetrievalResult) -> list[dict[str, Any]]:
    """`RetrievalHit[]` → 可选追加字段 `chunks[]`（只追加、保留兼容别名）。"""
    return [_chunk_row(hit) for hit in (result.items or [])]


def _hit_from_chunk(chunk: RetrievalChunk) -> RetrievalHit:
    """`RetrievalChunk` 视图 → `RetrievalHit`（仅用于只追加字段映射）。"""
    locator = _locator_dict(chunk.source_locator)
    block_id = locator.get("block_id")
    if not block_id and chunk.evidence_key:
        parts = chunk.evidence_key.split(":", 2)
        if len(parts) == 3 and parts[0] == "ev" and parts[2]:
            block_id = parts[2]
    legacy_block_id = str(block_id) if block_id else None
    return RetrievalHit(
        chunk_key=chunk.chunk_key,
        document_id=chunk.document_id,
        text=chunk.text or "",
        chunk_id=chunk.chunk_id,
        legacy_block_id=legacy_block_id,
        evidence_key=chunk.evidence_key,
        table_key=chunk.table_key,
        table_number=chunk.table_number,
        page=chunk.page,
        markdown=chunk.markdown,
        heading_path=list(chunk.heading_path or []),
        chunk_type=chunk.chunk_type,
        chunk_level=chunk.chunk_level,
        parent_chunk_key=chunk.parent_chunk_key,
        source_locator=chunk.source_locator,
        source_channel=chunk.source_channel,
        evidence_status=chunk.evidence_status,
        revision=chunk.revision,
        flags=[],
        generation=(chunk.generation or None),
        chunker_version=(chunk.chunker_version or None),
        logical_key=chunk.logical_key,
        node_id=(chunk.node_ids[0] if chunk.node_ids else None),
        protected_kinds=list(chunk.protected_kinds or []),
    )


def chunks_to_append(chunks: list[RetrievalChunk]) -> dict[str, Any]:
    """`RetrievalChunk[]` 块视图 → 只追加字段 `{evidence, chunks}`（无则空）。"""
    if not chunks:
        return {}
    hits = [_hit_from_chunk(chunk) for chunk in chunks]
    return {
        "evidence": [_evidence_row(hit) for hit in hits],
        "chunks": [_chunk_row(hit) for hit in hits],
    }


def agent_decouple_payload(
    results: list[RetrievalResult] | None,
    chunks: list[RetrievalChunk] | None = None,
) -> dict[str, Any]:
    """`/api/agent/chat*` 可选追加字段：`retrieval`（真实检索结果）+ `evidence/chunks`。

    - 没有检索结果时不伪造 `retrieval`；没有命中/块视图时返回空字典；
    - `evidence/chunks` 合并检索命中与工具实际读到的块视图（按 `chunk_key` 去重）。
    """
    results = list(results or [])
    hits: list[RetrievalHit] = []
    for result in results:
        hits.extend(result.items or [])
    for chunk in chunks or []:
        hits.append(_hit_from_chunk(chunk))
    deduped: list[RetrievalHit] = []
    seen: set[str] = set()
    for hit in hits:
        key = hit.chunk_key or source_id_of(hit)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(hit)
    payload: dict[str, Any] = {}
    if results:
        last = results[-1]
        info = result_to_ask_retrieval(last)
        if len(results) > 1:
            info["degraded"] = any(bool(r.degraded) for r in results)
            info["fallback_reason"] = next(
                (r.fallback_reason for r in results if r.fallback_reason), None
            )
            info["error"] = next((r.error for r in results if r.error), None)
            info["stages"] = [
                dict(stage)
                for result in results
                for stage in (result.stages or [])
            ]
        payload["retrieval"] = info
    if deduped:
        payload["evidence"] = [_evidence_row(hit) for hit in deduped]
        payload["chunks"] = [_chunk_row(hit) for hit in deduped]
    return payload


def ask_append_payload(result: RetrievalResult) -> dict[str, Any]:
    """追加字段（无命中时返回空字典，不伪造空证据）。"""
    if not result.items:
        return {}
    return {
        "evidence": hits_to_evidence(result),
        "chunks": hits_to_chunks(result),
    }


def table_verification_info(
    result: RetrievalResult,
) -> dict[str, tuple[str | None, bool]]:
    """命中里的表号/表体信息 → 旧 `_verify_table_citations` 的 `block_info` 形状。

    仅覆盖命中来源编号；旧块编号仍以原 `block_info` 为准（调用方合并）。
    """
    info: dict[str, tuple[str | None, bool]] = {}
    for hit in result.items or []:
        source_id = source_id_of(hit)
        flags = set(hit.flags or [])
        is_body = hit.chunk_type == "table" or "table_body" in flags
        if hit.table_number or is_body:
            info[source_id] = (hit.table_number, is_body)
    return info


__all__ = [
    "agent_decouple_payload",
    "ask_append_payload",
    "ask_mode",
    "chunks_to_append",
    "compose_hit_context",
    "hits_to_ask_items",
    "hits_to_chunks",
    "hits_to_evidence",
    "legacy_used",
    "resolve_document_id",
    "result_to_ask_retrieval",
    "source_id_of",
    "table_verification_info",
]
