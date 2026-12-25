"""W2-B：generation 生命周期（建代/原子激活/失败回滚/唯一 active/回滚指针）。"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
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
from app.decouple import chunk_store, chunker, generation
from app.decouple.contracts import (
    ChunkGenerationNotFoundError,
    ChunkInvalidRequestError,
    FeatureDisabledError,
)

STATS_KEYS = {
    "chunk_count",
    "section_count",
    "paragraph_count",
    "table_count",
    "table_row_count",
    "carried_edits",
    "carried_locked",
    "carried_orphaned",
    "archived_old",
    "warnings_count",
}


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)


def _setup(db, *, version=1, is_current=True, blocks=None, tables=None):
    doc = seed_document(db)
    b, t = standard_blocks(doc.document_id)
    row = add_v2_artifact(
        db,
        doc,
        blocks if blocks is not None else b,
        tables=tables if tables is not None else t,
        version=version,
        is_current=is_current,
    )
    return doc, row


def test_build_generation_atomic_activation_and_stats(v2_on) -> None:
    with SessionLocal() as db:
        doc, _ = _setup(db)
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        report = build_gen(db, doc_id)
        assert report.generation == "g1"
        assert report.created > 0
        gen = db.scalar(
            select(models.ChunkGeneration).where(
                models.ChunkGeneration.document_id == doc_id
            )
        )
        assert gen.status == "active"
        assert gen.chunker_version == "weknora-chunker-2.0.0"
        assert gen.activated_at is not None
        assert set(gen.stats) == STATS_KEYS
        assert gen.stats["chunk_count"] == report.created
        assert gen.stats["table_row_count"] >= 1
        assert gen.stats["warnings_count"] == 0
        doc_row = db.get(models.Document, doc_id)
        assert doc_row.active_generation == "g1"
        rows = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id
            )
        ).all()
        assert len(rows) == report.created
        assert all(r.generation == "g1" for r in rows)
        assert all(r.chunker_version == "weknora-chunker-2.0.0" for r in rows)
        assert all(r.logical_key for r in rows)
        assert all(r.chunk_key.startswith("chk2:") for r in rows)
        revs = db.scalars(
            select(models.RetrievalChunkRevision).where(
                models.RetrievalChunkRevision.generation == "g1"
            )
        ).all()
        assert len(revs) == len(rows)
        assert {r.action for r in revs} == {"create"}
        fts_count = db.execute(
            __import__("sqlalchemy").text(
                "SELECT count(*) FROM retrieval_chunks_fts"
            )
        ).scalar()
        assert fts_count == len(rows)


def test_second_generation_supersedes_without_touching_old_chunk_rows(
    v2_on,
) -> None:
    with SessionLocal() as db:
        doc, art1 = _setup(db)
        db.commit()
        doc_id = doc.document_id
        art1_id = art1.parse_artifact_id
    with SessionLocal() as db:
        first = build_gen(db, doc_id)
        old_rows = db.scalars(
            select(models.RetrievalChunk)
            .where(models.RetrievalChunk.generation == "g1")
            .order_by(models.RetrievalChunk.ordinal)
        ).all()
        old_snapshot = [
            (r.chunk_id, r.text, r.status, r.revision) for r in old_rows
        ]
    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        art1 = db.get(models.ParseArtifact, art1_id)
        art1.is_current = False
        b, t = standard_blocks(doc_id)
        b = [dict(item) for item in b]
        for item in b:
            if item["block_id"] == "b2":
                item["text"] = "Beta paragraph updated in generation two."
        add_v2_artifact(db, doc, b, tables=t, version=2, is_current=True)
        db.commit()
    with SessionLocal() as db:
        second = build_gen(db, doc_id)
        assert second.generation == "g2"
        gens = {
            g.generation: g
            for g in db.scalars(
                select(models.ChunkGeneration).where(
                    models.ChunkGeneration.document_id == doc_id
                )
            ).all()
        }
        assert gens["g1"].status == "superseded"
        assert gens["g1"].superseded_at is not None
        assert gens["g2"].status == "active"
        # 旧代块行原样保留（不软归档、不改 status）
        new_old_rows = db.scalars(
            select(models.RetrievalChunk)
            .where(models.RetrievalChunk.generation == "g1")
            .order_by(models.RetrievalChunk.ordinal)
        ).all()
        assert [
            (r.chunk_id, r.text, r.status, r.revision) for r in new_old_rows
        ] == old_snapshot
        assert db.get(models.Document, doc_id).active_generation == "g2"
        assert first.generation == "g1"


def test_failed_build_rolls_back_old_active_and_records_failed_audit(
    v2_on, monkeypatch
) -> None:
    with SessionLocal() as db:
        doc, _ = _setup(db)
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
        before = db.scalars(
            select(models.RetrievalChunk).order_by(
                models.RetrievalChunk.chunk_id
            )
        ).all()
        before_ids = [r.chunk_id for r in before]
    monkeypatch.setattr(
        chunker.ChunkerV2,
        "build",
        staticmethod(lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))),
    )
    with SessionLocal() as db:
        with pytest.raises(generation.GenerationBuildError):
            build_gen(db, doc_id)
    with SessionLocal() as db:
        doc_row = db.get(models.Document, doc_id)
        assert doc_row.active_generation == "g1"
        gens = db.scalars(
            select(models.ChunkGeneration)
            .where(models.ChunkGeneration.document_id == doc_id)
            .order_by(models.ChunkGeneration.generation_id)
        ).all()
        assert [g.generation for g in gens] == ["g1", "g2"]
        assert gens[0].status == "active"
        assert gens[1].status == "failed"
        assert gens[1].activated_at is None
        assert set(gens[1].stats) == STATS_KEYS
        # 新代没有残留 chunk 行
        after_ids = [
            r.chunk_id
            for r in db.scalars(
                select(models.RetrievalChunk).order_by(
                    models.RetrievalChunk.chunk_id
                )
            ).all()
        ]
        assert after_ids == before_ids
        assert all(
            r.generation == "g1"
            for r in db.scalars(select(models.RetrievalChunk)).all()
        )


def test_partial_unique_index_blocks_two_active_generations(v2_on) -> None:
    with SessionLocal() as db:
        doc, row = _setup(db)
        db.commit()
        doc_id = doc.document_id
        art_id = row.parse_artifact_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
        g2 = models.ChunkGeneration(
            document_id=doc_id,
            parse_artifact_id=art_id,
            schema_version="chunk_generation.v2",
            generation="g9",
            chunker_version="weknora-chunker-2.0.0",
            status="active",
        )
        db.add(g2)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_rollback_generation_flips_pointer_without_deleting_rows(v2_on) -> None:
    with SessionLocal() as db:
        doc, art1 = _setup(db)
        db.commit()
        doc_id = doc.document_id
        art1_id = art1.parse_artifact_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        db.get(models.ParseArtifact, art1_id).is_current = False
        b, t = standard_blocks(doc_id)
        add_v2_artifact(db, doc, b, tables=t, version=2, is_current=True)
        db.commit()
    with SessionLocal() as db:
        build_gen(db, doc_id)
        count_before = db.execute(
            __import__("sqlalchemy").text(
                "SELECT count(*) FROM retrieval_chunks"
            )
        ).scalar()
        rev_before = db.execute(
            __import__("sqlalchemy").text(
                "SELECT count(*) FROM retrieval_chunk_revisions"
            )
        ).scalar()
        rolled = generation.rollback_generation(
            db, document_id=doc_id, target_generation="g1", user_id=USER_ID
        )
        assert rolled.generation == "g1"
        assert rolled.status == "active"
        assert db.get(models.Document, doc_id).active_generation == "g1"
        gens = {
            g.generation: g
            for g in db.scalars(
                select(models.ChunkGeneration).where(
                    models.ChunkGeneration.document_id == doc_id
                )
            ).all()
        }
        assert gens["g1"].status == "active"
        assert gens["g2"].status == "superseded"
        assert db.execute(
            __import__("sqlalchemy").text(
                "SELECT count(*) FROM retrieval_chunks"
            )
        ).scalar() == count_before
        assert db.execute(
            __import__("sqlalchemy").text(
                "SELECT count(*) FROM retrieval_chunk_revisions"
            )
        ).scalar() == rev_before
        # 未知代 / 失败代拒绝
        with pytest.raises(ChunkGenerationNotFoundError):
            generation.rollback_generation(
                db, document_id=doc_id, target_generation="g404",
                user_id=USER_ID,
            )
        g3 = models.ChunkGeneration(
            document_id=doc_id,
            parse_artifact_id=art1_id,
            generation="g3",
            chunker_version="weknora-chunker-2.0.0",
            status="failed",
        )
        db.add(g3)
        db.commit()
        with pytest.raises(ChunkInvalidRequestError):
            generation.rollback_generation(
                db, document_id=doc_id, target_generation="g3",
                user_id=USER_ID,
            )


def test_list_generations_and_ownership(v2_on) -> None:
    from test_weknora_b_helpers import OTHER_USER_ID, seed_second_user

    with SessionLocal() as db:
        seed_second_user(db)
        doc, _ = _setup(db)
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
        gens = generation.list_generations(
            db, user_id=USER_ID, document_id=doc_id
        )
        assert len(gens) == 1
        assert gens[0].generation == "g1"
        assert gens[0].to_dict()["schema_version"] == "chunk_generation.v2"
        from app.decouple.chunk_edit import ChunkNotFoundError

        with pytest.raises(ChunkNotFoundError):
            generation.list_generations(
                db, user_id=OTHER_USER_ID, document_id=doc_id
            )
        with pytest.raises(ChunkNotFoundError):
            build_gen(db, doc_id, user_id=OTHER_USER_ID)


def test_build_generation_requires_switch(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    with SessionLocal() as db:
        doc, _ = _setup(db)
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        with pytest.raises(FeatureDisabledError):
            build_gen(db, doc_id)


def test_rollback_to_legacy_g1_when_only_v1_rows_exist(monkeypatch) -> None:
    """v1 行没有 chunk_generations(g1) 记录时，回滚到 g1 翻回 legacy 回退。"""
    from app.decouple.contracts import IndexOptions
    from app.decouple.evidence_builder import EvidenceBuilder
    from app.decouple.indexer import Indexer

    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    if True:
        with SessionLocal() as db:
            doc = seed_document(db, task_id=61)
            pages = [{
                "page": 1,
                "blocks": [{
                    "block_id": "b1", "text": "Legacy v1 paragraph text.",
                    "block_type": "body", "bbox": None,
                    "source_channel": "text-layer", "table_key": None,
                    "heading_path": [],
                }],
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
            doc_id = doc.document_id
        with SessionLocal() as db:
            doc = db.get(models.Document, doc_id)
            art1 = db.scalar(
                select(models.ParseArtifact).where(
                    models.ParseArtifact.document_id == doc_id
                )
            )
            art1.is_current = False
            b, t = standard_blocks(doc_id)
            add_v2_artifact(db, doc, b, tables=t, version=2, is_current=True)
            db.commit()
        with SessionLocal() as db:
            report = build_gen(db, doc_id)
            assert report.generation == "g2"
        with SessionLocal() as db:
            rolled = generation.rollback_generation(
                db, document_id=doc_id, target_generation="g1",
                user_id=USER_ID,
            )
            assert rolled.generation == "g1"
            assert rolled.status == "active"
            assert db.get(models.Document, doc_id).active_generation is None
