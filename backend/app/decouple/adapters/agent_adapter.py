"""Agent 工具适配器（D，W2-D1）：packs/library 的检索/读段改走 RetrievalService。

- ``search_library`` → ``RetrievalService.retrieve``（``mode="fts"``，等价旧
  ``services.search.search_blocks`` 的 FTS 口径）；输出仍是旧形状
  ``[{task_id, filename, block_id, snippet}]``，默认 legacy 后端与旧输出等价。
- ``read_blocks`` → ``RetrievalService`` 块视图（legacy 走 ``list_chunks``，
  chunks 后端先只读发现 ``chunk_key`` 再 ``get_chunks``）；输出仍是旧形状
  ``[{block_id, text}]``（旧块命中时优先译文，与 ``blocks_of`` 等价）。

范围与旧服务一致：按 ``user_id`` 收口；已删除/归档文献不可检索/读取
（归档文献旧 ``blocks_of`` 可读，新口径按契约 §9 排除，已在交付单说明）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...db import SessionLocal
from ...models import (
    Document,
    ParseArtifact,
    Task,
    TaskBlock,
)
from ...models import (
    RetrievalChunk as RetrievalChunkRow,
)
from ..contracts import RetrievalChunk, RetrievalQuery, SourceLocator
from ..retrieval_service import get_retrieval_service

_DEFAULT_LIMIT = 6
_MAX_LIMIT = 20
_SNIPPET_CHARS = 240


def _clamp_limit(limit: int | None) -> int:
    try:
        value = int(limit or _DEFAULT_LIMIT)
    except (TypeError, ValueError):
        value = _DEFAULT_LIMIT
    return max(1, min(value, _MAX_LIMIT))


def _document_id_for_task(db: Session, task_id: int) -> int:
    doc_id = db.scalar(
        select(Document.document_id).where(Document.legacy_task_id == task_id)
    )
    return int(doc_id) if doc_id is not None else int(task_id)


def _task_id_for_document(db: Session, document_id: int) -> int:
    doc = db.get(Document, document_id)
    if doc is not None and doc.legacy_task_id is not None:
        return int(doc.legacy_task_id)
    return int(document_id)


def _block_id_of_chunk(chunk: RetrievalChunk) -> str:
    locator = chunk.source_locator
    block_id: str | None = None
    if isinstance(locator, SourceLocator):
        block_id = locator.block_id
    elif isinstance(locator, dict):
        raw = locator.get("block_id")
        block_id = str(raw) if raw else None
    if not block_id and chunk.evidence_key:
        parts = chunk.evidence_key.split(":", 2)
        if len(parts) == 3 and parts[0] == "ev" and parts[2]:
            block_id = parts[2]
    return block_id or chunk.chunk_key


def _discover_chunk_keys(
    db: Session, *, user_id: int, document_id: int
) -> list[str]:
    """chunks 后端：从 retrieval_chunks 只读发现文档的 chunk_key 列表。"""
    rows = db.scalars(
        select(RetrievalChunkRow.chunk_key)
        .join(Document, Document.document_id == RetrievalChunkRow.document_id)
        .join(
            ParseArtifact,
            ParseArtifact.parse_artifact_id == RetrievalChunkRow.parse_artifact_id,
        )
        .where(
            RetrievalChunkRow.document_id == document_id,
            RetrievalChunkRow.status == "active",
            Document.user_id == user_id,
            Document.status == "active",
            Document.archived_at.is_(None),
            Document.deleted_at.is_(None),
            ParseArtifact.is_current.is_(True),
        )
        .order_by(RetrievalChunkRow.ordinal.asc(), RetrievalChunkRow.chunk_id.asc())
    ).all()
    return [str(key) for key in rows]


def _load_document_chunks(
    *,
    db: Session,
    service: Any,
    user_id: int,
    document_id: int,
) -> list[RetrievalChunk]:
    backend = getattr(service, "backend", service)
    list_chunks = getattr(backend, "list_chunks", None)
    if callable(list_chunks):
        return list(list_chunks(user_id=user_id, document_id=document_id))
    keys = _discover_chunk_keys(db, user_id=user_id, document_id=document_id)
    if not keys:
        return []
    return list(
        service.get_chunks(
            user_id=user_id, chunk_keys=keys, include_parent=False
        )
    )


def search_library(
    *,
    user_id: int,
    query: str,
    limit: int = _DEFAULT_LIMIT,
    task_id: int | None = None,
    db: Session | None = None,
    service: Any = None,
) -> list[dict[str, Any]]:
    """跨库/篇内检索段落 → 旧 ``search_blocks`` 形状（默认 legacy 等价）。"""
    text = str(query or "").strip()
    if not text:
        return []
    top_k = _clamp_limit(limit)
    if isinstance(task_id, int):
        # 旧 task_id → 新 document_id：已迁移走 documents.legacy_task_id，
        # 未迁移按同号兼容（chunks 后端按 document_id 过滤，必须映射）。
        if db is not None:
            document_ids = [_document_id_for_task(db, task_id)]
        else:
            with SessionLocal() as probe:
                document_ids = [_document_id_for_task(probe, task_id)]
    else:
        document_ids = []
    retrieval_service = service or get_retrieval_service()
    result = retrieval_service.retrieve(
        RetrievalQuery(
            user_id=int(user_id),
            query=text,
            document_ids=document_ids,
            mode="fts",
            top_k=top_k,
        )
    )
    if not result.items:
        return []

    own_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        task_ids: set[int] = set()
        doc_ids: set[int] = set()
        resolved: list[tuple[Any, int, str]] = []
        for hit in result.items:
            tid = hit.legacy_task_id
            if tid is None:
                tid = _task_id_for_document(session, hit.document_id)
            block_id = hit.legacy_block_id or hit.chunk_key
            resolved.append((hit, int(tid), block_id))
            task_ids.add(int(tid))
            doc_ids.add(int(hit.document_id))

        tasks = {
            row.id: row
            for row in session.scalars(
                select(Task).where(Task.id.in_(task_ids))
            ).all()
        } if task_ids else {}
        docs = {
            row.document_id: row
            for row in session.scalars(
                select(Document).where(Document.document_id.in_(doc_ids))
            ).all()
        } if doc_ids else {}
        legacy_pairs = {
            (tid, hit.legacy_block_id)
            for hit, tid, _ in resolved
            if hit.legacy_block_id
        }
        blocks: dict[tuple[int, str], TaskBlock] = {}
        if legacy_pairs:
            wanted_task_ids = {tid for tid, _ in legacy_pairs}
            wanted_block_ids = {bid for _, bid in legacy_pairs}
            for row in session.scalars(
                select(TaskBlock).where(
                    TaskBlock.task_id.in_(wanted_task_ids),
                    TaskBlock.block_id.in_(wanted_block_ids),
                )
            ).all():
                blocks[(row.task_id, row.block_id)] = row

        rows: list[dict[str, Any]] = []
        for hit, tid, block_id in resolved:
            task = tasks.get(tid)
            doc = docs.get(int(hit.document_id))
            filename = (
                task.filename
                if task is not None
                else (doc.filename if doc is not None else "")
            )
            block = (
                blocks.get((tid, hit.legacy_block_id))
                if hit.legacy_block_id
                else None
            )
            if block is not None:
                raw = (block.translated or block.text or "").strip()
            else:
                raw = (hit.text or "").strip()
            rows.append(
                {
                    "task_id": tid,
                    "filename": filename,
                    "block_id": block_id,
                    "snippet": raw[:_SNIPPET_CHARS],
                }
            )
        return rows
    finally:
        if own_session:
            session.close()


def read_blocks(
    *,
    user_id: int,
    task_id: int,
    block_ids: list[str] | None = None,
    db: Session | None = None,
    service: Any = None,
) -> list[dict[str, Any]]:
    """读某篇段落（可指定 block_ids）→ 旧 ``blocks_of`` 形状 ``[{block_id, text}]``。"""
    if not isinstance(task_id, int):
        return []
    retrieval_service = service or get_retrieval_service()
    own_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        document_id = _document_id_for_task(session, task_id)
        chunks = _load_document_chunks(
            db=session,
            service=retrieval_service,
            user_id=int(user_id),
            document_id=document_id,
        )
        if not chunks:
            return []
        wanted = (
            {str(item) for item in block_ids}
            if isinstance(block_ids, list) and block_ids
            else None
        )
        selected: list[tuple[str, RetrievalChunk]] = []
        for chunk in chunks:
            block_id = _block_id_of_chunk(chunk)
            if wanted is not None and (
                block_id not in wanted and chunk.chunk_key not in wanted
            ):
                continue
            selected.append((block_id, chunk))
        if not selected:
            return []

        # 旧块命中优先译文（与旧 blocks_of 的 translated or text 等价）
        block_rows: dict[str, TaskBlock] = {}
        candidate_ids = {
            block_id for block_id, _ in selected if block_id
        }
        if candidate_ids:
            for row in session.scalars(
                select(TaskBlock).where(
                    TaskBlock.task_id == task_id,
                    TaskBlock.block_id.in_(candidate_ids),
                )
            ).all():
                block_rows[row.block_id] = row

        out: list[dict[str, Any]] = []
        for block_id, chunk in selected:
            block = block_rows.get(block_id)
            if block is not None:
                text_value = (block.translated or block.text or "").strip()
            else:
                text_value = (chunk.text or "").strip()
            out.append({"block_id": block_id, "text": text_value})
        return out
    finally:
        if own_session:
            session.close()


__all__ = ["read_blocks", "search_library"]
