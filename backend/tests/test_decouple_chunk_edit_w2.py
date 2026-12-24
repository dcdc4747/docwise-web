"""W2-B2：检索块编辑 / 回滚 / 锁定 / 归档 / 权限边界测试。"""

from __future__ import annotations

import hashlib
import time

import pytest
from sqlalchemy import select, text

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.chunk_edit import (
    ChunkNotEditableError,
    ChunkNotFoundError,
    RevisionNotFoundError,
    RollbackError,
    archive_chunk,
    edit_chunk,
    restore_chunk,
    rollback_chunk,
    set_chunk_locked,
)
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParsePage,
    RetrievalQuery,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.retrieval_backend import ChunksRetrievalService

USER_ID = 1
OTHER_USER_ID = 2


def _block(
    block_id: str,
    text: str,
    block_type: str = "body",
    bbox: list[float] | None = None,
) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "bbox": bbox,
        "block_type": block_type,
        "source_channel": "text-layer",
        "table_key": None,
        "heading_path": [],
    }


def _seed(db):
    task = models.Task(
        id=50, user_id=USER_ID, filename="paper.pdf", status="completed"
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=50,
        user_id=USER_ID,
        filename="paper.pdf",
        source_path="D:/fake/paper.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    pages = [
        {
            "page": 1,
            "blocks": [
                _block("p0_b1", "1 Introduction", "heading"),
                _block("p0_b2", "Original paragraph text.", "body"),
                _block(
                    "p0_b3",
                    "Table E.5: Neutral PAH flux ratios.",
                    "caption",
                    bbox=[72.0, 300.0, 400.0, 312.0],
                ),
                _block(
                    "p0_b4",
                    "Size Ionization 3.3/6.2 small low 1.771 0.374",
                    "table",
                    bbox=[72.0, 320.0, 400.0, 380.0],
                ),
            ],
        }
    ]
    artifact_row = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=pages,
    )
    db.add(artifact_row)
    db.flush()
    artifact = ParseArtifact(
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=[ParsePage(**page) for page in pages],
    )
    table = Table(
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        table_key=f"tbl:{doc.document_id}:E.5",
        page=1,
        table_number="E.5",
        header_rows=[["Size", "Ionization", "3.3/6.2"]],
        rows=[["small", "low", "1.771"]],
        raw_text="Size Ionization 3.3/6.2 small low 1.771 0.374",
        n_rows=1,
        n_cols=3,
        source_channel="text-layer",
    )
    build = EvidenceBuilder().build(artifact, [table])
    chunk_store.persist_evidence(
        db,
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        result=build,
    )
    document = chunk_store.document_to_contract(doc)
    Indexer(db=db).index(
        document, artifact, build.evidence, build.tables, IndexOptions()
    )
    db.commit()
    chunks: dict[str, models.RetrievalChunk] = {}
    for row in db.scalars(
        select(models.RetrievalChunk).order_by(models.RetrievalChunk.ordinal)
    ).all():
        chunks.setdefault(row.chunk_type, row)
    return doc, chunks


def _revisions(db, key: str) -> list[models.RetrievalChunkRevision]:
    return list(
        db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == key)
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
    )


def test_edit_ownership_document_state_and_archived_chunk() -> None:
    with SessionLocal() as db:
        doc, chunks = _seed(db)
        paragraph = chunks["paragraph"]
        key = paragraph.chunk_key

        with pytest.raises(ChunkNotFoundError):
            edit_chunk(
                db, user_id=OTHER_USER_ID, chunk_key=key, text="not mine"
            )
        with pytest.raises(ChunkNotFoundError):
            edit_chunk(db, user_id=USER_ID, chunk_key="chk:missing", text="x")
        with pytest.raises(ValueError):
            edit_chunk(db, user_id=USER_ID, chunk_key=key, text=None)  # type: ignore[arg-type]

        # 块软归档后不可编辑（软删可恢复）
        archived = archive_chunk(db, user_id=USER_ID, chunk_key=key)
        db.commit()
        assert archived.status == "archived"
        assert archived.index_state == "stale"
        with pytest.raises(ChunkNotEditableError):
            edit_chunk(db, user_id=USER_ID, chunk_key=key, text="after archive")
        with pytest.raises(ChunkNotEditableError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=1)
        restored = restore_chunk(db, user_id=USER_ID, chunk_key=key)
        db.commit()
        assert restored.status == "active"
        assert restored.index_state == "stale"
        edited = edit_chunk(db, user_id=USER_ID, chunk_key=key, text="restored edit")
        db.commit()
        assert edited.revision == 2

        # 文档归档 / 软删后归属查询收口为 NotFound（不暴露存在性）
        doc_row = db.scalar(
            select(models.Document).where(
                models.Document.document_id == doc.document_id
            )
        )
        doc_row.status = "archived"
        db.commit()
        with pytest.raises(ChunkNotFoundError):
            edit_chunk(db, user_id=USER_ID, chunk_key=key, text="archived doc")
        doc_row.status = "active"
        doc_row.deleted_at = chunk_store.utc_now()
        db.commit()
        with pytest.raises(ChunkNotFoundError):
            edit_chunk(db, user_id=USER_ID, chunk_key=key, text="deleted doc")
        with pytest.raises(ChunkNotFoundError):
            archive_chunk(db, user_id=USER_ID, chunk_key=key)
        with pytest.raises(ChunkNotFoundError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=1)


def test_table_parent_and_table_row_are_not_editable() -> None:
    with SessionLocal() as db:
        _doc, chunks = _seed(db)
        table_key = chunks["table"].chunk_key
        row = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_type == "table_row"
            )
        )
        assert row is not None
        row_key = row.chunk_key
        assert chunks["table"].editable is False
        assert row.editable is False

        for key in (table_key, row_key):
            with pytest.raises(ChunkNotEditableError):
                edit_chunk(
                    db, user_id=USER_ID, chunk_key=key, text="cannot edit table"
                )
            with pytest.raises(ChunkNotEditableError):
                rollback_chunk(
                    db, user_id=USER_ID, chunk_key=key, revision=1
                )


def test_edit_updates_hash_timestamp_revision_and_fts() -> None:
    with SessionLocal() as db:
        _doc, chunks = _seed(db)
        paragraph = chunks["paragraph"]
        key = paragraph.chunk_key
        original_text = paragraph.text
        original_updated = paragraph.updated_at

        time.sleep(0.005)
        updated = edit_chunk(
            db,
            user_id=USER_ID,
            chunk_key=key,
            text="Edited paragraph text.",
            note="manual fix",
        )
        db.commit()
        assert updated.revision == 2
        assert updated.text == "Edited paragraph text."
        assert updated.content_hash == hashlib.sha256(
            b"Edited paragraph text."
        ).hexdigest()
        assert updated.index_state == "stale"
        assert updated.updated_at != chunk_store.iso_utc(original_updated)

        revisions = _revisions(db, key)
        assert [r.revision for r in revisions] == [1, 2]
        assert revisions[1].action == "edit"
        assert revisions[1].actor == "user"
        assert revisions[1].actor_user_id == USER_ID
        assert revisions[1].before_json["text"] == original_text
        assert revisions[1].after_json["text"] == "Edited paragraph text."
        assert revisions[1].after_json["content_hash"] == updated.content_hash

        # FTS：新文本命中、旧文本不再命中
        new_hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                "WHERE retrieval_chunks_fts MATCH '\"Edited\"'"
            )
        ).fetchall()
        assert any(row[0] == key for row in new_hit)
        old_hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                "WHERE retrieval_chunks_fts MATCH '\"Original\"'"
            )
        ).fetchall()
        assert all(row[0] != key for row in old_hit)


def test_rollback_restores_snapshot_fields_and_fts_and_errors() -> None:
    with SessionLocal() as db:
        _doc, chunks = _seed(db)
        paragraph = chunks["paragraph"]
        key = paragraph.chunk_key
        original_text = paragraph.text
        original_hash = paragraph.content_hash

        edit_chunk(db, user_id=USER_ID, chunk_key=key, text="Edited once.")
        db.commit()
        edit_chunk(db, user_id=USER_ID, chunk_key=key, text="Edited twice.")
        db.commit()

        restored = rollback_chunk(
            db, user_id=USER_ID, chunk_key=key, revision=1
        )
        db.commit()
        assert restored.revision == 4
        assert restored.text == original_text
        assert restored.content_hash == original_hash
        assert restored.index_state == "stale"
        assert restored.heading_path == ["1 Introduction"]

        revisions = _revisions(db, key)
        assert [r.revision for r in revisions] == [1, 2, 3, 4]
        assert [r.action for r in revisions] == [
            "create",
            "edit",
            "edit",
            "rollback",
        ]
        assert revisions[3].note == "rollback to r1"
        assert revisions[3].before_json["text"] == "Edited twice."
        assert revisions[3].after_json["text"] == original_text

        # FTS：回滚后恢复旧文本，编辑文本不再命中
        old_hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                "WHERE retrieval_chunks_fts MATCH '\"Original\"'"
            )
        ).fetchall()
        assert any(row[0] == key for row in old_hit)
        new_hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                "WHERE retrieval_chunks_fts MATCH '\"Edited\"'"
            )
        ).fetchall()
        assert all(row[0] != key for row in new_hit)

        # 非法回滚：当前修订 / 未来已存在修订 / 不存在修订
        with pytest.raises(RollbackError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=4)
        db.add(
            models.RetrievalChunkRevision(
                chunk_key=key,
                revision=9,
                action="edit",
                before_json={},
                after_json={"text": "future"},
                actor="user",
                actor_user_id=USER_ID,
            )
        )
        db.commit()
        with pytest.raises(RollbackError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=9)
        with pytest.raises(RevisionNotFoundError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=99)
        with pytest.raises(ChunkNotFoundError):
            rollback_chunk(
                db, user_id=OTHER_USER_ID, chunk_key=key, revision=1
            )

        # 目标快照缺 text 字段 → RollbackError
        first = db.scalar(
            select(models.RetrievalChunkRevision).where(
                models.RetrievalChunkRevision.chunk_key == key,
                models.RetrievalChunkRevision.revision == 1,
            )
        )
        first.after_json = {"markdown": "no text field"}
        db.commit()
        with pytest.raises(RollbackError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=1)


def test_rollback_restores_markdown_header_context_when_present() -> None:
    with SessionLocal() as db:
        _doc, chunks = _seed(db)
        paragraph = chunks["paragraph"]
        key = paragraph.chunk_key
        row = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_id == paragraph.chunk_id
            )
        )
        row.markdown = "**Original**"
        row.header_context = "H | 1"
        db.commit()
        edit_chunk(db, user_id=USER_ID, chunk_key=key, text="Changed text")
        db.commit()
        edit_chunk(db, user_id=USER_ID, chunk_key=key, text="Changed again")
        db.commit()
        restored = rollback_chunk(
            db, user_id=USER_ID, chunk_key=key, revision=2
        )
        db.commit()
        assert restored.text == "Changed text"
        assert restored.markdown == "**Original**"
        assert restored.header_context == "H | 1"
        assert restored.heading_path == ["1 Introduction"]


def test_archive_restore_soft_delete_and_retrieval_scope() -> None:
    with SessionLocal() as db:
        _doc, chunks = _seed(db)
        paragraph = chunks["paragraph"]
        key = paragraph.chunk_key
        revision_count = len(_revisions(db, key))

        archived = archive_chunk(db, user_id=USER_ID, chunk_key=key)
        db.commit()
        assert archived.status == "archived"
        assert archived.index_state == "stale"
        # 软归档不硬删、不改写历史
        row = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_id == paragraph.chunk_id
            )
        )
        assert row is not None
        assert len(_revisions(db, key)) == revision_count

        service = ChunksRetrievalService()
        hidden = service.retrieve(
            RetrievalQuery(user_id=USER_ID, query="Original paragraph")
        )
        assert all(item.chunk_key != key for item in hidden.items)

        with pytest.raises(ChunkNotFoundError):
            archive_chunk(db, user_id=OTHER_USER_ID, chunk_key=key)
        with pytest.raises(ChunkNotFoundError):
            restore_chunk(db, user_id=OTHER_USER_ID, chunk_key=key)

        restored = restore_chunk(db, user_id=USER_ID, chunk_key=key)
        db.commit()
        assert restored.status == "active"
        assert restored.index_state == "stale"
        visible = service.retrieve(
            RetrievalQuery(user_id=USER_ID, query="Original paragraph")
        )
        assert any(item.chunk_key == key for item in visible.items)


def test_set_chunk_locked_ownership_and_archived_doc() -> None:
    with SessionLocal() as db:
        doc, chunks = _seed(db)
        key = chunks["paragraph"].chunk_key
        locked = set_chunk_locked(
            db, user_id=USER_ID, chunk_key=key, locked=True
        )
        db.commit()
        assert locked.locked is True
        with pytest.raises(ChunkNotFoundError):
            set_chunk_locked(
                db, user_id=OTHER_USER_ID, chunk_key=key, locked=False
            )
        doc_row = db.scalar(
            select(models.Document).where(
                models.Document.document_id == doc.document_id
            )
        )
        doc_row.archived_at = chunk_store.utc_now()
        db.commit()
        with pytest.raises(ChunkNotFoundError):
            set_chunk_locked(
                db, user_id=USER_ID, chunk_key=key, locked=False
            )


def test_rebuild_index_permission_scope() -> None:
    with SessionLocal() as db:
        doc, _chunks = _seed(db)
        doc_id = doc.document_id
        service = ChunksRetrievalService()
        with pytest.raises(ChunkNotFoundError):
            service.rebuild_index(user_id=OTHER_USER_ID, document_id=doc_id)
        doc_row = db.scalar(
            select(models.Document).where(
                models.Document.document_id == doc_id
            )
        )
        doc_row.status = "archived"
        db.commit()
        with pytest.raises(ChunkNotFoundError):
            service.rebuild_index(user_id=USER_ID, document_id=doc_id)
        doc_row.status = "active"
        doc_row.deleted_at = chunk_store.utc_now()
        db.commit()
        with pytest.raises(ChunkNotFoundError):
            service.rebuild_index(user_id=USER_ID, document_id=doc_id)
