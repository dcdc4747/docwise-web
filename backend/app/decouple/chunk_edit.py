"""检索块编辑 / 回滚 / 锁定 / 归档 / 管理读取（契约 §9 / §15.6）。

- 仅文档所有者可操作（非本人/不存在一律 `ChunkNotFoundError`，不暴露存在性）；
- v2 块按 `documents.active_generation` / 显式 generation + 所有权定位，
  **不要求 `ParseArtifact.is_current`**；v1(`chk:`/g1) 沿用 `is_current=true`；
- 表格父块/受保护块 edit/rollback/archive → `ChunkNotEditableError`；lock 允许；
- `expected_revision` 仅显式传入时校验，不匹配 → `ChunkRevisionConflictError`；
- 编辑/回滚同事务更新 text/content_hash/revision/FTS/修订历史（append-only）；
- `reindex=true` 同步尝试新向量（成功 fresh，失败/无配置 stale 不抛错）；
  `reindex=false` 不动 embedding，保持 stale。
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..services import embeddings
from ..timeutil import utc_now
from . import chunk_store, embedding_cache
from .contracts import (
    ChunkGenerationNotFoundError,
    ChunkInvalidRequestError,
    ChunkListPage,
    RetrievalChunk,
    RetrievalChunkRevision,
)


class DecoupleStoreError(RuntimeError):
    """解耦存储/检索错误基类。"""


class ChunkNotFoundError(DecoupleStoreError):
    """块/文档不存在或不属于当前用户。"""

    error_code = "chunk_not_found"


class ChunkNotEditableError(DecoupleStoreError):
    """块不可编辑/不可归档（表格父块、受保护块、已归档）。"""

    error_code = "chunk_not_editable"


class RevisionNotFoundError(DecoupleStoreError):
    """目标修订不存在。"""

    error_code = "revision_not_found"


class RollbackError(DecoupleStoreError):
    """非法回滚（回滚到当前或未来修订）。"""

    error_code = "invalid_rollback"


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _is_v2_row(row: Any) -> bool:
    key = str(getattr(row, "chunk_key", "") or "")
    if key.startswith("chk2:"):
        return True
    return str(getattr(row, "schema_version", "") or "") == "retrieval_chunk.v2"


def _owned_document(
    db: Session, *, user_id: int, document_id: int
) -> models.Document:
    doc = db.scalar(
        select(models.Document).where(
            models.Document.document_id == int(document_id),
            models.Document.user_id == int(user_id),
            models.Document.status == "active",
            models.Document.archived_at.is_(None),
            models.Document.deleted_at.is_(None),
        )
    )
    if doc is None:
        error = ChunkNotFoundError(f"文档不存在：{document_id}")
        error.error_code = "document_not_found"
        raise error
    return doc


def _resolve_owned_row(
    db: Session, *, user_id: int, chunk_key: str, generation: str | None = None
) -> models.RetrievalChunk:
    rows = list(
        db.scalars(
            select(models.RetrievalChunk)
            .join(
                models.Document,
                models.Document.document_id
                == models.RetrievalChunk.document_id,
            )
            .where(
                models.RetrievalChunk.chunk_key == chunk_key,
                models.Document.user_id == int(user_id),
                models.Document.status == "active",
                models.Document.archived_at.is_(None),
                models.Document.deleted_at.is_(None),
            )
            .order_by(models.RetrievalChunk.chunk_id.desc())
        ).all()
    )
    if not rows:
        raise ChunkNotFoundError(f"检索块不存在：{chunk_key}")
    doc = db.scalar(
        select(models.Document).where(
            models.Document.document_id == rows[0].document_id
        )
    )
    active_generation = doc.active_generation if doc is not None else None
    for row in rows:
        if _is_v2_row(row):
            if generation is not None:
                if str(row.generation or "") == str(generation):
                    return row
                continue
            if active_generation is not None and str(
                row.generation or ""
            ) == str(active_generation):
                return row
            continue
        if generation is not None and str(generation) != "g1":
            continue
        if str(row.generation or "g1") != "g1":
            continue
        artifact_current = db.scalar(
            select(models.ParseArtifact.is_current).where(
                models.ParseArtifact.parse_artifact_id
                == row.parse_artifact_id
            )
        )
        if bool(artifact_current):
            return row
    raise ChunkNotFoundError(f"检索块不存在：{chunk_key}")


def _find_owned_chunk(
    db: Session, *, user_id: int, chunk_key: str, generation: str | None = None
) -> models.RetrievalChunk:
    return _resolve_owned_row(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )


def _next_revision(db: Session, chunk_key: str, current: int) -> int:
    return chunk_store._next_revision(db, chunk_key, current)


def _is_protected(row: models.RetrievalChunk) -> bool:
    return (
        not bool(row.editable)
        or bool(row.table_protected)
        or str(row.chunk_type or "") in ("table", "table_row")
    )


def _ensure_editable(row: models.RetrievalChunk) -> None:
    if _is_protected(row):
        raise ChunkNotEditableError("表格块不可编辑，请通过重新解析修正")
    if row.status != "active":
        raise ChunkNotEditableError("已归档的检索块不可编辑")


def _sanitize_note(note: str | None) -> str | None:
    if note is None:
        return None
    text = "".join(
        ch for ch in str(note) if ch in ("\n", "\t") or ord(ch) >= 32
    ).strip()
    return text[:500] or None


def _translation_for_row(db: Session, row: models.RetrievalChunk) -> str | None:
    keys: list[str] = []
    for key in list(row.evidence_keys or []) + [row.evidence_key]:
        if key and str(key) not in keys:
            keys.append(str(key))
    if not keys:
        return None
    bindings = db.scalars(
        select(models.TranslationBinding)
        .join(
            models.TranslationArtifact,
            models.TranslationArtifact.translation_artifact_id
            == models.TranslationBinding.translation_artifact_id,
        )
        .where(
            models.TranslationArtifact.document_id == row.document_id,
            models.TranslationBinding.status == "ok",
            models.TranslationBinding.evidence_key.in_(keys),
        )
        .order_by(
            models.TranslationBinding.translation_artifact_id.desc(),
            models.TranslationBinding.binding_id.desc(),
        )
    ).all()
    by_key: dict[str, str] = {}
    for binding in bindings:
        text = (binding.translated_text or "").strip()
        if text and str(binding.evidence_key) not in by_key:
            by_key[str(binding.evidence_key)] = text
    parts: list[str] = []
    for key in keys:
        text = by_key.get(key)
        if text and text not in parts:
            parts.append(text)
    return "\n".join(parts) if parts else None


def _reindex_embedding(db: Session, row: models.RetrievalChunk) -> bool:
    """同步尝试新向量（成功写缓存/内存返回 True；任何失败返回 False 不抛错）。"""
    try:
        model = str(settings.docwise_stage1_hybrid_embedding_model)
        model_version = embedding_cache.model_version_for(model)
        translation = _translation_for_row(db, row)
        embed_text = embedding_cache.embed_input_text(
            text=row.text or "",
            heading_path=list(row.heading_path or []),
            translation=translation,
        )
        canonical = embedding_cache.canonical_text(embed_text)
        if not canonical:
            return False
        vectors = embeddings.embed_texts([canonical])
        if not vectors or not isinstance(vectors[0], (list, tuple)):
            return False
        vec = [float(x) for x in vectors[0]]
        if not vec:
            return False
        sha = embedding_cache.text_sha256(canonical)
        embedding_cache.mem_put(model, model_version, sha, vec)
        if embedding_cache.table_available(db):
            embedding_cache.store_vectors(
                db,
                model=model,
                model_version=model_version,
                entries={sha: vec},
            )
        return True
    except Exception:  # noqa: BLE001 - 嵌入不可用按 deferred 处理，不影响提交
        return False


def _apply_edit_update(
    db: Session,
    row: models.RetrievalChunk,
    *,
    user_id: int,
    text: str,
    note: str | None,
    action: str,
    extra_fields: dict[str, Any] | None = None,
) -> int:
    chunk_store.ensure_retrieval_fts(db)
    before = chunk_store.snapshot_chunk(row)
    revision = _next_revision(db, row.chunk_key, row.revision)
    now = utc_now()
    row.text = text
    if extra_fields:
        for key, value in extra_fields.items():
            setattr(row, key, value)
    row.content_hash = _sha256(text)
    row.revision = revision
    row.index_state = "stale"
    row.updated_at = now
    db.flush()
    db.add(
        models.RetrievalChunkRevision(
            chunk_key=row.chunk_key,
            revision=revision,
            action=action,
            before_json=before,
            after_json=chunk_store.snapshot_chunk(row),
            actor="user",
            actor_user_id=user_id,
            note=_sanitize_note(note),
            created_at=now,
            generation=row.generation,
        )
    )
    db.flush()
    return revision


def edit_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    text: str,
    note: str | None = None,
    expected_revision: int | None = None,
    reindex: bool = True,
    generation: str | None = None,
) -> RetrievalChunk:
    """编辑块文本 → 新 revision（action=edit）；reindex 可按需同步向量。"""
    if text is None:
        raise ValueError("text 不能为空")
    if not isinstance(text, str) or not text.strip():
        error = ChunkInvalidRequestError("text 不能为空")
        error.error_code = "invalid_text"
        raise error
    row = _find_owned_chunk(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )
    _ensure_editable(row)
    chunk_store.validate_revision_expectation(row, expected_revision)
    _apply_edit_update(
        db,
        row,
        user_id=user_id,
        text=text,
        note=note,
        action="edit",
    )
    if bool(reindex) and _reindex_embedding(db, row):
        row.index_state = "fresh"
        row.updated_at = utc_now()
        db.flush()
    return chunk_store.chunk_to_contract(row)


def rollback_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    revision: int,
    expected_revision: int | None = None,
    reindex: bool = True,
    generation: str | None = None,
) -> RetrievalChunk:
    """回滚到指定 revision → 生成新 revision（action=rollback），历史不删。"""
    row = _find_owned_chunk(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )
    _ensure_editable(row)
    chunk_store.validate_revision_expectation(row, expected_revision)
    target = db.scalar(
        select(models.RetrievalChunkRevision).where(
            models.RetrievalChunkRevision.chunk_key == row.chunk_key,
            models.RetrievalChunkRevision.revision == int(revision),
        )
    )
    if target is None:
        raise RevisionNotFoundError(f"修订不存在：{chunk_key} r{revision}")
    if int(revision) >= int(row.revision):
        raise RollbackError("只能回滚到更早的修订")
    after_target: dict[str, Any] = dict(target.after_json or {})
    if "text" not in after_target or after_target.get("text") is None:
        raise RollbackError(f"修订快照缺少 text：r{revision}")
    extra: dict[str, Any] = {}
    if "markdown" in after_target:
        extra["markdown"] = after_target.get("markdown")
    if "heading_path" in after_target:
        extra["heading_path"] = list(after_target.get("heading_path") or [])
    if "header_context" in after_target:
        extra["header_context"] = after_target.get("header_context")
    _apply_edit_update(
        db,
        row,
        user_id=user_id,
        text=str(after_target.get("text") or ""),
        note=f"rollback to r{int(revision)}",
        action="rollback",
        extra_fields=extra,
    )
    if bool(reindex) and _reindex_embedding(db, row):
        row.index_state = "fresh"
        row.updated_at = utc_now()
        db.flush()
    return chunk_store.chunk_to_contract(row)


def set_chunk_locked(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    locked: bool,
    generation: str | None = None,
) -> RetrievalChunk:
    """锁定/解锁块（重建/carry 时保护；不产生新修订）。"""
    row = _find_owned_chunk(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )
    row.locked = bool(locked)
    row.updated_at = utc_now()
    db.flush()
    return chunk_store.chunk_to_contract(row)


def archive_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    generation: str | None = None,
) -> RetrievalChunk:
    """软归档块（status=archived, index_state=stale）；表格/受保护块拒绝。"""
    row = _find_owned_chunk(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )
    if _is_protected(row):
        raise ChunkNotEditableError("表格块/受保护块不可归档")
    if row.status != "archived":
        row.status = "archived"
        row.index_state = "stale"
        row.updated_at = utc_now()
        db.flush()
    return chunk_store.chunk_to_contract(row)


def restore_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    generation: str | None = None,
) -> RetrievalChunk:
    """恢复软归档块（status=active, index_state=stale）；不删除历史。"""
    row = _find_owned_chunk(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )
    if row.status != "active":
        row.status = "active"
        row.index_state = "stale"
        row.updated_at = utc_now()
        db.flush()
    return chunk_store.chunk_to_contract(row)


# ---------------------------------------------------------------------------
# ChunkAdminService 读取/列表（供 RetrievalService facade 调用）
# ---------------------------------------------------------------------------


def get_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    generation: str | None = None,
) -> RetrievalChunk:
    row = _find_owned_chunk(
        db, user_id=user_id, chunk_key=chunk_key, generation=generation
    )
    return chunk_store.chunk_to_contract(row)


def list_chunk_revisions(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    limit: int = 200,
) -> list[RetrievalChunkRevision]:
    try:
        limit_int = int(limit)
    except (TypeError, ValueError):
        raise ChunkInvalidRequestError("limit 非法") from None
    if limit_int < 1 or limit_int > 200:
        raise ChunkInvalidRequestError("limit 需在 1..200 之间")
    row = _find_owned_chunk(db, user_id=user_id, chunk_key=chunk_key)
    rows = db.scalars(
        select(models.RetrievalChunkRevision)
        .where(models.RetrievalChunkRevision.chunk_key == row.chunk_key)
        .order_by(
            models.RetrievalChunkRevision.revision.desc(),
            models.RetrievalChunkRevision.revision_id.desc(),
        )
        .limit(limit_int)
    ).all()
    return [chunk_store.revision_to_contract(item) for item in rows]


def _resolve_list_generation(
    db: Session, doc: models.Document, generation: str | None
) -> str | None:
    if generation is not None and str(generation).strip():
        gen = str(generation).strip()
        exists = db.scalar(
            select(models.ChunkGeneration.generation_id).where(
                models.ChunkGeneration.document_id == doc.document_id,
                models.ChunkGeneration.generation == gen,
            )
        )
        if exists is not None:
            return gen
        if gen == "g1" and chunk_store.has_v1_chunks(db, doc.document_id):
            return "g1"
        raise ChunkGenerationNotFoundError(
            f"generation 不存在或不属于当前文档：{gen}"
        )
    if doc.active_generation:
        return str(doc.active_generation)
    if chunk_store.has_v1_chunks(db, doc.document_id):
        return "g1"
    return None


def list_chunks(
    db: Session,
    *,
    user_id: int,
    document_id: int,
    generation: str | None = None,
    chunk_type: str | None = None,
    status: str | None = None,
    page: int | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> ChunkListPage:
    doc = _owned_document(db, user_id=user_id, document_id=document_id)
    chunk_store.require_v2_schema(db)
    try:
        limit_int = int(limit)
    except (TypeError, ValueError):
        raise ChunkInvalidRequestError("limit 非法") from None
    if limit_int < 1 or limit_int > 200:
        raise ChunkInvalidRequestError("limit 需在 1..200 之间")
    if page is not None and (
        isinstance(page, bool) or not isinstance(page, int) or page < 1
    ):
        raise ChunkInvalidRequestError("page 非法")
    cursor_pair = chunk_store.decode_cursor(cursor)
    resolved_generation = _resolve_list_generation(db, doc, generation)
    if resolved_generation is None:
        return ChunkListPage(items=[], next_cursor=None, generation=None)
    stmt = select(models.RetrievalChunk).where(
        models.RetrievalChunk.document_id == doc.document_id,
        models.RetrievalChunk.generation == resolved_generation,
    )
    if chunk_type:
        stmt = stmt.where(models.RetrievalChunk.chunk_type == str(chunk_type))
    if status:
        stmt = stmt.where(models.RetrievalChunk.status == str(status))
    if page is not None:
        stmt = stmt.where(models.RetrievalChunk.page == int(page))
    if cursor_pair is not None:
        cursor_ordinal, cursor_chunk_id = cursor_pair
        stmt = stmt.where(
            or_(
                models.RetrievalChunk.ordinal > cursor_ordinal,
                and_(
                    models.RetrievalChunk.ordinal == cursor_ordinal,
                    models.RetrievalChunk.chunk_id > cursor_chunk_id,
                ),
            )
        )
    stmt = stmt.order_by(
        models.RetrievalChunk.ordinal.asc(),
        models.RetrievalChunk.chunk_id.asc(),
    ).limit(limit_int + 1)
    rows = list(db.scalars(stmt).all())
    has_more = len(rows) > limit_int
    rows = rows[:limit_int]
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = chunk_store.encode_cursor(last.ordinal, last.chunk_id)
    return ChunkListPage(
        items=[chunk_store.chunk_to_contract(row) for row in rows],
        next_cursor=next_cursor,
        generation=resolved_generation,
    )


__all__ = [
    "ChunkNotFoundError",
    "ChunkNotEditableError",
    "DecoupleStoreError",
    "RevisionNotFoundError",
    "RollbackError",
    "archive_chunk",
    "edit_chunk",
    "get_chunk",
    "list_chunk_revisions",
    "list_chunks",
    "restore_chunk",
    "rollback_chunk",
    "set_chunk_locked",
]
