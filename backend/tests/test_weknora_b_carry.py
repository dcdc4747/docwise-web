"""W2-B：编辑/锁定块 carry（v2→v2 与 g1→v2 只读来源，修订历史复制/孤块）。"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from test_weknora_b_helpers import (
    USER_ID,
    add_v2_artifact,
    build_gen,
    seed_document,
    standard_blocks,
)

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import chunk_edit, chunk_store
from app.decouple.contracts import IndexOptions
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)


def _find_chunk(db, doc_id, evidence_key):
    return db.scalar(
        select(models.RetrievalChunk).where(
            models.RetrievalChunk.document_id == doc_id,
            models.RetrievalChunk.evidence_key == evidence_key,
            models.RetrievalChunk.chunk_key.like("chk2:%"),
        ).order_by(models.RetrievalChunk.chunk_id.desc())
    )


def _setup_v2_doc(db):
    doc = seed_document(db, task_id=70)
    blocks, tables = standard_blocks(doc.document_id)
    row = add_v2_artifact(
        db, doc, blocks, tables=tables, version=1, is_current=True
    )
    db.commit()
    return doc, row


def test_v2_to_v2_carry_copies_history_and_rollback_works(v2_on) -> None:
    with SessionLocal() as db:
        doc, art1 = _setup_v2_doc(db)
        doc_id, art1_id = doc.document_id, art1.parse_artifact_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    with SessionLocal() as db:
        b2 = _find_chunk(db, doc_id, f"ev:{doc_id}:b2")
        b1 = _find_chunk(db, doc_id, f"ev:{doc_id}:b1")
        old_b2_key = b2.chunk_key
        original_text = b2.text
        edited = chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=b2.chunk_key,
            text="User edited beta paragraph.", reindex=False,
        )
        db.commit()
        assert edited.revision == 2
        locked = chunk_edit.set_chunk_locked(
            db, user_id=USER_ID, chunk_key=b1.chunk_key, locked=True
        )
        db.commit()
        assert locked.locked is True
        b1_text = b1.text

    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        db.get(models.ParseArtifact, art1_id).is_current = False
        blocks, tables = standard_blocks(doc_id)
        add_v2_artifact(
            db, doc, blocks, tables=tables, version=2, is_current=True
        )
        db.commit()
    with SessionLocal() as db:
        report = build_gen(db, doc_id)
        assert report.generation == "g2"
        assert report.errors == []
        new_b2 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.generation == "g2",
                models.RetrievalChunk.evidence_key == f"ev:{doc_id}:b2",
            )
        )
        assert new_b2 is not None
        assert new_b2.chunk_key != old_b2_key
        assert new_b2.chunk_key.startswith(f"chk2:{doc_id}:g2:")
        assert new_b2.text == "User edited beta paragraph."
        assert new_b2.carried_from_generation == "g1"
        assert new_b2.source_orphaned is False
        assert new_b2.content_hash
        # 修订历史完整复制 + 追加 carry（编号连续）
        revs = db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == new_b2.chunk_key)
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
        assert [r.revision for r in revs] == [1, 2, 3]
        assert [r.action for r in revs] == ["create", "edit", "carry"]
        assert revs[2].generation == "g2"
        assert revs[1].actor == "user"
        assert revs[2].before_json["text"] == original_text
        assert revs[2].after_json["text"] == "User edited beta paragraph."
        assert revs[2].note == "carried from g1"
        assert new_b2.revision == 3
        # 锁定未编辑块：保留文本与 locked
        new_b1 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.generation == "g2",
                models.RetrievalChunk.evidence_key == f"ev:{doc_id}:b1",
            )
        )
        assert new_b1.locked is True
        assert new_b1.text == b1_text
        assert new_b1.upstream_changed is False
        assert new_b1.index_state == "fresh"
        gen2 = db.scalar(
            select(models.ChunkGeneration).where(
                models.ChunkGeneration.document_id == doc_id,
                models.ChunkGeneration.generation == "g2",
            )
        )
        assert gen2.stats["carried_edits"] == 1
        assert gen2.stats["carried_locked"] == 1
        assert gen2.stats["carried_orphaned"] == 0
        # 旧代行完整保留（不被覆盖/归档）
        old_b2 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_key == old_b2_key
            )
        )
        assert old_b2 is not None
        assert old_b2.status == "active"
        assert old_b2.text == "User edited beta paragraph."
        assert old_b2.revision == 2
        # 新代编辑/回滚可用：回滚到修订 1 恢复上游原文
        listed = chunk_edit.list_chunk_revisions(
            db, user_id=USER_ID, chunk_key=new_b2.chunk_key, limit=10
        )
        assert [r.revision for r in listed] == [3, 2, 1]
        rolled = chunk_edit.rollback_chunk(
            db, user_id=USER_ID, chunk_key=new_b2.chunk_key,
            revision=1, reindex=False,
        )
        db.commit()
        assert rolled.text == original_text
        assert rolled.revision == 4
        rev4 = db.scalar(
            select(models.RetrievalChunkRevision).where(
                models.RetrievalChunkRevision.chunk_key == new_b2.chunk_key,
                models.RetrievalChunkRevision.revision == 4,
            )
        )
        assert rev4.action == "rollback"
        assert rev4.generation == "g2"


def test_carry_upstream_changed_keeps_user_text_and_marks_stale(v2_on) -> None:
    with SessionLocal() as db:
        doc, art1 = _setup_v2_doc(db)
        doc_id, art1_id = doc.document_id, art1.parse_artifact_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    with SessionLocal() as db:
        b2 = _find_chunk(db, doc_id, f"ev:{doc_id}:b2")
        chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=b2.chunk_key,
            text="User edited beta paragraph.", reindex=False,
        )
        db.commit()
    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        db.get(models.ParseArtifact, art1_id).is_current = False
        blocks, tables = standard_blocks(doc_id)
        for item in blocks:
            if item["block_id"] == "b2":
                item["text"] = "Beta paragraph CHANGED upstream in new parse."
        add_v2_artifact(
            db, doc, blocks, tables=tables, version=2, is_current=True
        )
        db.commit()
    with SessionLocal() as db:
        report = build_gen(db, doc_id)
        assert report.carried_edits == 1
        new_b2 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.generation == "g2",
                models.RetrievalChunk.evidence_key == f"ev:{doc_id}:b2",
            )
        )
        assert new_b2.text == "User edited beta paragraph."
        assert new_b2.upstream_changed is True
        assert new_b2.index_state == "stale"
        assert new_b2.carried_from_generation == "g1"
        revs = db.scalars(
            select(models.RetrievalChunkRevision)
            .where(models.RetrievalChunkRevision.chunk_key == new_b2.chunk_key)
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
        carry = revs[-1]
        assert carry.action == "carry"
        assert "CHANGED upstream" in carry.before_json["text"]
        assert carry.after_json["text"] == "User edited beta paragraph."


def test_unmatched_edit_becomes_orphaned_chunk_and_old_gen_kept(v2_on) -> None:
    with SessionLocal() as db:
        doc, art1 = _setup_v2_doc(db)
        doc_id, art1_id = doc.document_id, art1.parse_artifact_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    with SessionLocal() as db:
        b2 = _find_chunk(db, doc_id, f"ev:{doc_id}:b2")
        old_b2_key = b2.chunk_key
        chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=b2.chunk_key,
            text="User edited beta to keep.", reindex=False,
        )
        db.commit()
    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        db.get(models.ParseArtifact, art1_id).is_current = False
        blocks, tables = standard_blocks(doc_id)
        blocks = [b for b in blocks if b["block_id"] != "b2"]
        add_v2_artifact(
            db, doc, blocks, tables=tables, version=2, is_current=True
        )
        db.commit()
    with SessionLocal() as db:
        report = build_gen(db, doc_id)
        assert report.carried_orphaned == 1
        orphans = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.generation == "g2",
                models.RetrievalChunk.source_orphaned.is_(True),
            )
        ).all()
        assert len(orphans) == 1
        orphan = orphans[0]
        assert orphan.text == "User edited beta to keep."
        assert orphan.carried_from_generation == "g1"
        assert orphan.index_state == "stale"
        assert orphan.chunk_key.startswith(f"chk2:{doc_id}:g2:paragraph:")
        # 旧代原行仍在且内容/状态未动
        old_row = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_key == old_b2_key
            )
        )
        assert old_row is not None
        assert old_row.status == "active"
        assert old_row.text == "User edited beta to keep."
        # 孤块修订历史已复制可查询
        revs = chunk_edit.list_chunk_revisions(
            db, user_id=USER_ID, chunk_key=orphan.chunk_key, limit=10
        )
        assert [r.action for r in revs][0] == "carry"
        assert revs[0].note == "carried from g1"
        gen2 = db.scalar(
            select(models.ChunkGeneration).where(
                models.ChunkGeneration.document_id == doc_id,
                models.ChunkGeneration.generation == "g2",
            )
        )
        assert gen2.stats["carried_orphaned"] == 1


def test_g1_to_v2_carry_readonly_source(v2_on) -> None:
    with SessionLocal() as db:
        doc = seed_document(db, task_id=71)
        pages = [{
            "page": 1,
            "blocks": [
                {
                    "block_id": "b1", "text": "Legacy paragraph one.",
                    "block_type": "body", "bbox": None,
                    "source_channel": "text-layer", "table_key": None,
                    "heading_path": [],
                },
                {
                    "block_id": "b2", "text": "Legacy paragraph two.",
                    "block_type": "body", "bbox": None,
                    "source_channel": "text-layer", "table_key": None,
                    "heading_path": [],
                },
            ],
        }]
        art_row = models.ParseArtifact(
            document_id=doc.document_id, version=1, is_current=True,
            parser="pymupdf", parser_version="v1", mode="text-layer",
            status="ok", page_count=1, pages=pages, structure={},
        )
        db.add(art_row)
        db.flush()
        art = chunk_store.artifact_to_contract(art_row)
        build = EvidenceBuilder().build(art, [])
        chunk_store.persist_evidence(
            db, document_id=doc.document_id,
            parse_artifact_id=art_row.parse_artifact_id, result=build,
        )
        Indexer(db=db).index(
            chunk_store.document_to_contract(doc),
            art, build.evidence, build.tables, IndexOptions(),
        )
        db.commit()
        doc_id, v1_art_id = doc.document_id, art_row.parse_artifact_id
        g1_rows = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id
            )
        ).all()
        assert g1_rows and all(r.chunk_key.startswith("chk:") for r in g1_rows)
        b1_key = next(
            r.chunk_key for r in g1_rows
            if r.evidence_key == f"ev:{doc_id}:b1"
        )
        b2_key = next(
            r.chunk_key for r in g1_rows
            if r.evidence_key == f"ev:{doc_id}:b2"
        )
        chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=b1_key,
            text="User edited legacy one.", reindex=False,
        )
        chunk_edit.set_chunk_locked(
            db, user_id=USER_ID, chunk_key=b2_key, locked=True
        )
        db.commit()
        g1_count = len(g1_rows)
    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        db.get(models.ParseArtifact, v1_art_id).is_current = False
        blocks = [
            {"block_id": "b1", "block_type": "body",
             "text": "Legacy paragraph one.", "bbox": None},
            {"block_id": "b2", "block_type": "body",
             "text": "Legacy paragraph two.", "bbox": None},
        ]
        add_v2_artifact(db, doc, blocks, version=2, is_current=True)
        db.commit()
    with SessionLocal() as db:
        report = build_gen(db, doc_id)
        assert report.generation == "g2"
        assert report.carried_edits >= 1
        carried_locked = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.generation == "g2",
                models.RetrievalChunk.carried_from_generation == "g1",
            )
        ).all()
        texts = {c.text: c for c in carried_locked}
        assert "User edited legacy one." in texts
        edited_chunk = texts["User edited legacy one."]
        assert edited_chunk.evidence_key == f"ev:{doc_id}:b1"
        assert edited_chunk.locked is False
        locked_chunk = texts["Legacy paragraph two."]
        assert locked_chunk.locked is True
        assert locked_chunk.evidence_key == f"ev:{doc_id}:b2"
        # 修订历史由 g1 复制到新键（含 edit 动作）
        revs = db.scalars(
            select(models.RetrievalChunkRevision)
            .where(
                models.RetrievalChunkRevision.chunk_key
                == edited_chunk.chunk_key
            )
            .order_by(models.RetrievalChunkRevision.revision)
        ).all()
        assert [r.action for r in revs] == ["create", "edit", "carry"]
        assert all(r.generation == "g2" for r in revs)
        # g1 行原样保留、不改不删
        old_rows = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.chunk_key.not_like("chk2:%"),
            )
        ).all()
        assert len(old_rows) == g1_count
        assert all(r.generation == "g1" for r in old_rows)
        old_b1 = next(
            r for r in old_rows if r.chunk_key == b1_key
        )
        assert old_b1.text == "User edited legacy one."
        gen2 = db.scalar(
            select(models.ChunkGeneration).where(
                models.ChunkGeneration.document_id == doc_id,
                models.ChunkGeneration.generation == "g2",
            )
        )
        assert gen2.parent_generation == "g1"
        assert gen2.stats["carried_locked"] >= 1
