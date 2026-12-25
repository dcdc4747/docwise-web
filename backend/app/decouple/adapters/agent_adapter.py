"""Agent 工具适配器（D，W2-D1 / W3-D1）：packs 的检索/读段/块流改走 RetrievalService。

- ``search_library`` → ``RetrievalService.retrieve``（``mode="fts"``，等价旧
  ``services.search.search_blocks`` 的 FTS 口径）；输出仍是旧形状
  ``[{task_id, filename, block_id, snippet}]``，默认 legacy 后端与旧输出等价；
  带 ``task_id`` 时按 A 的口径先解析 ``documents.legacy_task_id → document_id``
  （未迁移按同号兼容），区分跨库/篇内两种 scope。
- ``read_blocks`` → ``RetrievalService`` 块视图（legacy 走 ``list_chunks``，
  chunks 后端先只读发现 ``chunk_key`` 再 ``get_chunks``）；输出仍是旧形状
  ``[{block_id, text}]``（旧块命中时优先译文，与 ``blocks_of`` 等价）。
- ``document_blocks`` / ``task_meta`` → 剩余 packs（figures/outline/materials/
  translate/cite）经本适配器读取块流与任务元信息（不直读 ``task_blocks``）；
  legacy 后端按旧块补齐 ``translated/layout`` 保持输出等价，chunks 后端用
  ``TranslationBinding`` 只读译文视图补齐 ``translated``。
- ``collect_retrieval_results`` → 供 ``agent/runtime`` 收集本轮真实检索结果与
  块视图，``/api/agent/chat*`` 据此只追加可选 ``retrieval/evidence/chunks``。

范围：按 ``user_id`` 收口；已删除/归档文献不可检索/读取（契约 §9 口径）。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ...db import SessionLocal
from ...models import (
    Document,
    ParseArtifact,
    Task,
    TaskBlock,
    TranslationArtifact,
    TranslationBinding,
)
from ...models import (
    RetrievalChunk as RetrievalChunkRow,
)
from ..contracts import (
    RetrievalChunk,
    RetrievalQuery,
    RetrievalResult,
    SourceLocator,
)
from ..retrieval_service import get_retrieval_service
from .api_adapter import compose_hit_context

_DEFAULT_LIMIT = 6
_MAX_LIMIT = 20
_SNIPPET_CHARS = 240

# 本轮真实检索/块视图收集器（runtime 在每次对话外开一个 context；工具在线程池里
# 通过 contextvars 继承同一个 bucket）。未开启时 None（零开销）。
_COLLECTOR: ContextVar[dict[str, list[Any]] | None] = ContextVar(
    "agent_retrieval_collector", default=None
)


@contextmanager
def collect_retrieval_results() -> Iterator[dict[str, list[Any]]]:
    """收集本轮工具调用产生的 ``RetrievalResult`` 与 ``RetrievalChunk`` 视图。"""
    bucket: dict[str, list[Any]] = {"results": [], "chunks": []}
    token = _COLLECTOR.set(bucket)
    try:
        yield bucket
    finally:
        _COLLECTOR.reset(token)


def _record_result(result: RetrievalResult) -> None:
    bucket = _COLLECTOR.get()
    if bucket is not None:
        bucket["results"].append(result)


def _record_chunks(chunks: list[RetrievalChunk]) -> None:
    bucket = _COLLECTOR.get()
    if bucket is not None and chunks:
        bucket["chunks"].extend(chunks)


@dataclass
class AgentBlock:
    """packs 读块流用的统一块视图（不暴露 ORM 行；兼容旧 ``TaskBlock`` 属性名）。"""

    block_id: str
    text: str
    translated: str | None = None
    layout: dict | None = None
    page: int | None = None
    chunk_key: str = ""
    evidence_key: str | None = None
    chunk_type: str = "paragraph"
    heading_path: list[str] = field(default_factory=list)
    table_number: str | None = None
    table_key: str | None = None
    source_locator: dict[str, Any] = field(default_factory=dict)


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


def _locator_dict(locator: Any) -> dict[str, Any]:
    if isinstance(locator, SourceLocator):
        return locator.to_dict()
    if isinstance(locator, dict):
        return dict(locator)
    return {}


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
    visible = or_(
        and_(
            RetrievalChunkRow.chunk_key.like("chk2:%"),
            Document.active_generation.isnot(None),
            RetrievalChunkRow.generation == Document.active_generation,
        ),
        and_(
            ~RetrievalChunkRow.chunk_key.like("chk2:%"),
            RetrievalChunkRow.generation == "g1",
            ParseArtifact.is_current.is_(True),
        ),
    )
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
            visible,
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
        from ..chunk_edit import ChunkNotFoundError as _ChunkNotFoundError

        try:
            page = list_chunks(user_id=user_id, document_id=document_id)
            if hasattr(page, "items"):
                # ChunkAdminService 分页：逐页取全（每页上限 200）
                chunks = list(page.items)
                seen_pages = 0
                next_cursor = getattr(page, "next_cursor", None)
                while next_cursor and seen_pages < 500:
                    seen_pages += 1
                    page = list_chunks(
                        user_id=user_id,
                        document_id=document_id,
                        cursor=next_cursor,
                        limit=200,
                    )
                    chunks.extend(list(getattr(page, "items", []) or []))
                    next_cursor = getattr(page, "next_cursor", None)
                return chunks
            return list(page or [])
        except _ChunkNotFoundError:
            # 非本人/文档不存在：旧行为返回空列表（不暴露存在性）
            return []
    keys = _discover_chunk_keys(db, user_id=user_id, document_id=document_id)
    if not keys:
        return []
    return list(
        service.get_chunks(
            user_id=user_id, chunk_keys=keys, include_parent=False
        )
    )


def _translated_map(
    db: Session, *, document_id: int, evidence_keys: set[str]
) -> dict[str, str]:
    """chunks 后端：从 TranslationBinding 只读补齐译文展示视图（无则空）。"""
    if not evidence_keys:
        return {}
    rows = db.execute(
        select(
            TranslationBinding.evidence_key,
            TranslationBinding.translated_text,
        )
        .join(
            TranslationArtifact,
            TranslationArtifact.translation_artifact_id
            == TranslationBinding.translation_artifact_id,
        )
        .where(
            TranslationArtifact.document_id == document_id,
            TranslationBinding.status == "ok",
            TranslationBinding.evidence_key.in_(evidence_keys),
        )
        .order_by(TranslationBinding.binding_id.asc())
    ).all()
    return {str(key): str(text or "") for key, text in rows}


def task_meta(
    *, user_id: int, task_id: int, db: Session | None = None
) -> dict[str, Any] | None:
    """旧 ``task`` 的只读元信息（归属校验：非本人/不存在一律 None）。"""
    if not isinstance(task_id, int):
        return None
    own_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        task = session.get(Task, task_id)
        if task is None or task.user_id != user_id:
            return None
        return {
            "task_id": task.id,
            "id": task.id,
            "filename": task.filename,
            "status": task.status,
            "progress": float(task.progress or 0.0),
            "stage": task.stage,
            "eta_seconds": task.eta_seconds,
            "source_lang": task.source_lang,
            "target_lang": task.target_lang,
            "tier": task.tier,
            "error_message": task.error_message,
            "regions": task.regions,
            "archived_at": task.archived_at,
            "deleted_at": task.deleted_at,
        }
    finally:
        if own_session:
            session.close()


def document_blocks(
    *,
    user_id: int,
    task_id: int,
    db: Session | None = None,
    service: Any = None,
) -> list[AgentBlock] | None:
    """经 ``RetrievalService`` 读某篇的块流（顺序同旧 ``task_blocks.id`` 升序）。

    - 归属/存在性：任务不存在或不是本人的返回 ``None``（调用方说"找不到"）；
    - 归档/回收站：返回 ``[]``（契约 §9 范围，与旧 ``blocks_of`` 的唯一有意收紧）；
    - legacy 后端：块视图 + 旧块行补齐 ``text/translated/layout``（输出与旧等价）；
    - chunks 后端：块视图 + ``TranslationBinding`` 只读译文视图。
    """
    if not isinstance(task_id, int):
        return None
    own_session = db is None
    session = db if db is not None else SessionLocal()
    try:
        task = session.get(Task, task_id)
        legacy_rows: dict[str, TaskBlock] = {}
        if task is not None:
            if task.user_id != user_id:
                return None
            if task.deleted_at is not None or task.archived_at is not None:
                return []
            for row in session.scalars(
                select(TaskBlock)
                .where(TaskBlock.task_id == task_id)
                .order_by(TaskBlock.id)
            ).all():
                legacy_rows[row.block_id] = row
        else:
            doc = session.scalar(
                select(Document).where(Document.legacy_task_id == task_id)
            )
            if doc is None or doc.user_id != user_id:
                return None
            if (
                doc.archived_at is not None
                or doc.deleted_at is not None
                or doc.status != "active"
            ):
                return []

        document_id = _document_id_for_task(session, task_id)
        retrieval_service = service or get_retrieval_service()
        chunks = _load_document_chunks(
            db=session,
            service=retrieval_service,
            user_id=int(user_id),
            document_id=document_id,
        )
        if not chunks:
            return []
        _record_chunks(chunks)
        evidence_keys = {c.evidence_key for c in chunks if c.evidence_key}
        translations = _translated_map(
            session, document_id=document_id, evidence_keys=evidence_keys
        )
        blocks: list[AgentBlock] = []
        for chunk in chunks:
            block_id = _block_id_of_chunk(chunk)
            row = legacy_rows.get(block_id)
            if row is not None:
                text = row.text or ""
                translated = row.translated
                layout = row.layout if isinstance(row.layout, dict) else None
            else:
                text = chunk.text or ""
                translated = (
                    translations.get(chunk.evidence_key)
                    if chunk.evidence_key
                    else None
                )
                layout = None
            blocks.append(
                AgentBlock(
                    block_id=block_id,
                    text=text,
                    translated=translated,
                    layout=layout,
                    page=chunk.page,
                    chunk_key=chunk.chunk_key,
                    evidence_key=chunk.evidence_key,
                    chunk_type=chunk.chunk_type,
                    heading_path=list(chunk.heading_path or []),
                    table_number=chunk.table_number,
                    table_key=chunk.table_key,
                    source_locator=_locator_dict(chunk.source_locator),
                )
            )
        return blocks
    finally:
        if own_session:
            session.close()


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
            include_parent=True,
            max_parent_chars=4000,
        )
    )
    _record_result(result)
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
            if str(hit.parent_text or "").strip():
                # 契约 §16.2：v2 命中带父块上下文时按同一规则交给 Agent，
                # 出处 block_id（chunk 身份/定位）保持不变。
                raw = compose_hit_context(hit).strip()
            elif block is not None:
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
        _record_chunks([chunk for _, chunk in selected])

        # 旧块命中优先译文（与旧 blocks_of 的 translated or text 等价）
        block_rows: dict[str, TaskBlock] = {}
        candidate_ids = {block_id for block_id, _ in selected if block_id}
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


__all__ = [
    "AgentBlock",
    "collect_retrieval_results",
    "document_blocks",
    "read_blocks",
    "search_library",
    "task_meta",
]
