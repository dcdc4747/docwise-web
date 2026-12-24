"""检索块编辑 / 回滚 / 锁定（解耦契约 §7.3）。

- 仅文档所有者可编辑（按 `user_id` 收口，非本人抛 `ChunkNotFoundError`，不暴露存在性）；
- 表格父块 `editable=false`（§13.3），修正走 ParseArtifact 新版本；
- 每次编辑/回滚生成新 `revision` 并追加 `RetrievalChunkRevision`（append-only）；
- 编辑/回滚后 `content_hash` 更新、`index_state="stale"`。
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..timeutil import utc_now
from . import chunk_store
from .contracts import RetrievalChunk


class DecoupleStoreError(RuntimeError):
    """解耦存储/检索错误基类。"""


class ChunkNotFoundError(DecoupleStoreError):
    """块不存在或不属于当前用户。"""


class ChunkNotEditableError(DecoupleStoreError):
    """块不可编辑（表格父块/已归档）。"""


class RevisionNotFoundError(DecoupleStoreError):
    """目标修订不存在。"""


class RollbackError(DecoupleStoreError):
    """非法回滚（如回滚到当前或未来修订）。"""


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _find_owned_chunk(
    db: Session, *, user_id: int, chunk_key: str
) -> models.RetrievalChunk:
    stmt = (
        select(models.RetrievalChunk)
        .join(
            models.Document,
            models.Document.document_id == models.RetrievalChunk.document_id,
        )
        .join(
            models.ParseArtifact,
            models.ParseArtifact.parse_artifact_id
            == models.RetrievalChunk.parse_artifact_id,
        )
        .where(
            models.RetrievalChunk.chunk_key == chunk_key,
            models.Document.user_id == user_id,
            models.Document.status == "active",
            models.Document.archived_at.is_(None),
            models.Document.deleted_at.is_(None),
            models.ParseArtifact.is_current.is_(True),
        )
        .order_by(
            models.ParseArtifact.is_current.desc(),
            models.RetrievalChunk.chunk_id.desc(),
        )
    )
    row = db.scalars(stmt).first()
    if row is None:
        raise ChunkNotFoundError(f"检索块不存在：{chunk_key}")
    return row


def _next_revision(db: Session, chunk_key: str, current: int) -> int:
    return chunk_store._next_revision(db, chunk_key, current)


def _ensure_editable(row: models.RetrievalChunk) -> None:
    if not row.editable:
        raise ChunkNotEditableError("表格块不可编辑，请通过重新解析修正")
    if row.status != "active":
        raise ChunkNotEditableError("已归档的检索块不可编辑")


def edit_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    text: str,
    note: str | None = None,
) -> RetrievalChunk:
    """编辑块文本 → 新 revision（action=edit）；返回最新契约对象。"""
    if text is None:
        raise ValueError("text 不能为空")
    row = _find_owned_chunk(db, user_id=user_id, chunk_key=chunk_key)
    _ensure_editable(row)
    chunk_store.ensure_retrieval_fts(db)
    before = chunk_store.snapshot_chunk(row)
    revision = _next_revision(db, row.chunk_key, row.revision)
    now = utc_now()
    row.text = text
    row.content_hash = _sha256(text)
    row.revision = revision
    row.index_state = "stale"
    row.updated_at = now
    db.flush()
    db.add(
        models.RetrievalChunkRevision(
            chunk_key=row.chunk_key,
            revision=revision,
            action="edit",
            before_json=before,
            after_json=chunk_store.snapshot_chunk(row),
            actor="user",
            actor_user_id=user_id,
            note=note,
            created_at=now,
        )
    )
    db.flush()
    return chunk_store.chunk_to_contract(row)


def rollback_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    revision: int,
) -> RetrievalChunk:
    """回滚到指定 revision → 生成新 revision（action=rollback），历史不删。"""
    row = _find_owned_chunk(db, user_id=user_id, chunk_key=chunk_key)
    _ensure_editable(row)
    target = db.scalar(
        select(models.RetrievalChunkRevision).where(
            models.RetrievalChunkRevision.chunk_key == row.chunk_key,
            models.RetrievalChunkRevision.revision == revision,
        )
    )
    if target is None:
        raise RevisionNotFoundError(f"修订不存在：{chunk_key} r{revision}")
    if revision >= row.revision:
        raise RollbackError("只能回滚到更早的修订")
    after_target: dict[str, Any] = dict(target.after_json or {})
    if "text" not in after_target or after_target.get("text") is None:
        raise RollbackError(f"修订快照缺少 text：r{revision}")
    chunk_store.ensure_retrieval_fts(db)

    before = chunk_store.snapshot_chunk(row)
    new_revision = _next_revision(db, row.chunk_key, row.revision)
    now = utc_now()
    row.text = str(after_target.get("text") or "")
    if "markdown" in after_target:
        row.markdown = after_target.get("markdown")
    if "heading_path" in after_target:
        row.heading_path = list(after_target.get("heading_path") or [])
    if "header_context" in after_target:
        row.header_context = after_target.get("header_context")
    row.content_hash = _sha256(row.text)
    row.revision = new_revision
    row.index_state = "stale"
    row.updated_at = now
    db.flush()
    db.add(
        models.RetrievalChunkRevision(
            chunk_key=row.chunk_key,
            revision=new_revision,
            action="rollback",
            before_json=before,
            after_json=chunk_store.snapshot_chunk(row),
            actor="user",
            actor_user_id=user_id,
            note=f"rollback to r{revision}",
            created_at=now,
        )
    )
    db.flush()
    return chunk_store.chunk_to_contract(row)


def set_chunk_locked(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
    locked: bool,
) -> RetrievalChunk:
    """锁定/解锁块（重建索引时不覆盖 locked 块）。"""
    row = _find_owned_chunk(db, user_id=user_id, chunk_key=chunk_key)
    row.locked = bool(locked)
    row.updated_at = utc_now()
    db.flush()
    return chunk_store.chunk_to_contract(row)


def archive_chunk(
    db: Session,
    *,
    user_id: int,
    chunk_key: str,
) -> RetrievalChunk:
    """软归档块（status="archived", index_state="stale"）；不硬删、保留修订历史。"""
    row = _find_owned_chunk(db, user_id=user_id, chunk_key=chunk_key)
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
) -> RetrievalChunk:
    """恢复软归档块（status="active", index_state="stale"）；不删除历史。"""
    row = _find_owned_chunk(db, user_id=user_id, chunk_key=chunk_key)
    if row.status != "active":
        row.status = "active"
        row.index_state = "stale"
        row.updated_at = utc_now()
        db.flush()
    return chunk_store.chunk_to_contract(row)


__all__ = [
    "ChunkNotEditableError",
    "ChunkNotFoundError",
    "DecoupleStoreError",
    "RevisionNotFoundError",
    "RollbackError",
    "archive_chunk",
    "edit_chunk",
    "restore_chunk",
    "rollback_chunk",
    "set_chunk_locked",
]
