"""W1-B1：检索块编辑 / 回滚 / 锁定 / 权限测试。"""

from __future__ import annotations

import hashlib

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
    edit_chunk,
    rollback_chunk,
    set_chunk_locked,
)
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParsePage,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer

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
    chunks = {
        row.chunk_type: row
        for row in db.scalars(
            select(models.RetrievalChunk).order_by(
                models.RetrievalChunk.ordinal
            )
        ).all()
    }
    return chunks


def test_edit_chunk_creates_revision_and_updates_fts() -> None:
    with SessionLocal() as db:
        chunks = _seed(db)
        paragraph = chunks["paragraph"]
        key = paragraph.chunk_key
        original_text = paragraph.text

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

        revisions = db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == key)
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
        assert [r.revision for r in revisions] == [1, 2]
        assert revisions[1].action == "edit"
        assert revisions[1].actor == "user"
        assert revisions[1].actor_user_id == USER_ID
        assert revisions[1].note == "manual fix"
        assert revisions[1].before_json["text"] == original_text
        assert revisions[1].after_json["text"] == "Edited paragraph text."

        hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                'WHERE retrieval_chunks_fts MATCH \'"Edited"\''
            )
        ).fetchall()
        assert any(row[0] == key for row in hit)


def test_edit_table_chunk_forbidden_and_ownership_checked() -> None:
    with SessionLocal() as db:
        chunks = _seed(db)
        table_key = chunks["table"].chunk_key
        paragraph_key = chunks["paragraph"].chunk_key

        with pytest.raises(ChunkNotEditableError):
            edit_chunk(
                db, user_id=USER_ID, chunk_key=table_key, text="cannot edit"
            )
        with pytest.raises(ChunkNotFoundError):
            edit_chunk(
                db,
                user_id=OTHER_USER_ID,
                chunk_key=paragraph_key,
                text="not mine",
            )
        with pytest.raises(ChunkNotFoundError):
            edit_chunk(
                db, user_id=USER_ID, chunk_key="chk:missing", text="x"
            )


def test_rollback_chunk_restores_text_and_keeps_history() -> None:
    with SessionLocal() as db:
        chunks = _seed(db)
        key = chunks["paragraph"].chunk_key
        original_text = chunks["paragraph"].text
        original_hash = chunks["paragraph"].content_hash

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

        revisions = db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == key)
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
        assert [r.revision for r in revisions] == [1, 2, 3, 4]
        assert [r.action for r in revisions] == [
            "create",
            "edit",
            "edit",
            "rollback",
        ]
        assert revisions[3].actor == "user"
        assert revisions[3].note == "rollback to r1"
        assert revisions[3].before_json["text"] == "Edited twice."
        assert revisions[3].after_json["text"] == original_text

        with pytest.raises(RollbackError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=4)
        with pytest.raises(RevisionNotFoundError):
            rollback_chunk(db, user_id=USER_ID, chunk_key=key, revision=99)
        with pytest.raises(ChunkNotFoundError):
            rollback_chunk(
                db, user_id=OTHER_USER_ID, chunk_key=key, revision=1
            )


def test_lock_chunk_flag_roundtrip() -> None:
    with SessionLocal() as db:
        chunks = _seed(db)
        key = chunks["paragraph"].chunk_key
        locked = set_chunk_locked(
            db, user_id=USER_ID, chunk_key=key, locked=True
        )
        db.commit()
        assert locked.locked is True
        unlocked = set_chunk_locked(
            db, user_id=USER_ID, chunk_key=key, locked=False
        )
        db.commit()
        assert unlocked.locked is False
        with pytest.raises(ChunkNotFoundError):
            set_chunk_locked(
                db, user_id=OTHER_USER_ID, chunk_key=key, locked=True
            )
