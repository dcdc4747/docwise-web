"""W1-B1：chunks 检索后端（FTS-only）测试。"""

from __future__ import annotations

from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParsePage,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.retrieval_backend import (
    ChunksRetrievalService,
    DualRetrievalService,
)
from app.decouple.retrieval_service import RetrievalService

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


def _pages() -> list[dict]:
    return [
        {
            "page": 1,
            "blocks": [
                _block("p0_b1", "1 Introduction", "heading"),
                _block(
                    "p0_b2",
                    "Chiral molecules rotate in a chiral time structure.",
                    "body",
                ),
                _block(
                    "p0_b3",
                    "Table 1: Alpha values.",
                    "caption",
                    bbox=[72.0, 200.0, 400.0, 212.0],
                ),
                _block(
                    "p0_b4",
                    "Alpha Beta Gamma 1.0 2.0 3.0",
                    "table",
                    bbox=[72.0, 220.0, 400.0, 280.0],
                ),
                _block(
                    "p0_b5",
                    "Table E.5: Neutral PAH flux ratios.",
                    "caption",
                    bbox=[72.0, 300.0, 400.0, 312.0],
                ),
                _block(
                    "p0_b6",
                    "Size Ionization 3.3/6.2 small low 1.771 0.374",
                    "table",
                    bbox=[72.0, 320.0, 400.0, 380.0],
                ),
            ],
        }
    ]


def _seed_indexed(db, *, user_id: int = USER_ID, task_id: int = 50):
    task = models.Task(
        id=task_id,
        user_id=user_id,
        filename="paper.pdf",
        status="completed",
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=task_id,
        user_id=user_id,
        filename="paper.pdf",
        source_path="D:/fake/paper.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    artifact_row = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=_pages(),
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
        pages=[ParsePage(**page) for page in _pages()],
    )
    tables = [
        Table(
            document_id=doc.document_id,
            parse_artifact_id=artifact_row.parse_artifact_id,
            table_key=f"tbl:{doc.document_id}:1",
            page=1,
            table_number="1",
            header_rows=[["Alpha", "Beta", "Gamma"]],
            rows=[["1.0", "2.0", "3.0"]],
            raw_text="Alpha Beta Gamma 1.0 2.0 3.0",
            n_rows=1,
            n_cols=3,
            source_channel="text-layer",
        ),
        Table(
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
        ),
    ]
    build = EvidenceBuilder().build(artifact, tables)
    chunk_store.persist_evidence(
        db,
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        result=build,
    )
    document = chunk_store.document_to_contract(doc)
    report = Indexer(db=db).index(
        document, artifact, build.evidence, build.tables, IndexOptions()
    )
    db.commit()
    return doc.document_id, artifact_row.parse_artifact_id, report


def test_retrieve_fts_hit_fields_and_user_scope() -> None:
    with SessionLocal() as db:
        document_id, _, _ = _seed_indexed(db)
    service = ChunksRetrievalService()
    assert isinstance(service, RetrievalService)

    result = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time structure")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is False
    assert result.error is None
    assert result.trace_id
    assert result.stages and result.stages[0]["name"] == "fts"
    assert result.stages[0]["ok"] is True
    hits = [hit for hit in result.items if hit.chunk_type == "paragraph"]
    assert hits
    hit = hits[0]
    assert hit.legacy_block_id == "p0_b2"
    assert hit.evidence_key == "ev:1:p0_b2" or hit.evidence_key.endswith(":p0_b2")
    assert hit.legacy_task_id == 50
    assert hit.document_id == document_id
    assert hit.page == 1
    assert hit.heading_path == ["1 Introduction"]
    assert hit.source_locator["page"] == 1
    assert hit.scores.get("fts") is not None
    assert hit.ranks.get("fts") is not None

    table_result = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="1.771 flux ratios")
    )
    table_hits = [
        item for item in table_result.items if item.chunk_type == "table"
    ]
    assert table_hits
    table_hit = table_hits[0]
    assert table_hit.table_key.endswith(":E.5")
    assert table_hit.table_number == "E.5"
    assert table_hit.legacy_block_id == "p0_b6"
    assert "table_body" in table_hit.flags
    assert "table_protected" in table_hit.flags
    row_hits = [
        item for item in table_result.items if item.chunk_type == "table_row"
    ]
    assert row_hits
    assert row_hits[0].parent_chunk_key is not None
    assert "table_row" in row_hits[0].flags
    assert "table_protected" in row_hits[0].flags

    # 按用户收口：别的用户查不到
    other = service.retrieve(
        RetrievalQuery(user_id=OTHER_USER_ID, query="chiral time structure")
    )
    assert other.items == []
    assert other.error is None

    # 文档归档/删除后不返回
    with SessionLocal() as db:
        doc = db.scalar(
            select(models.Document).where(
                models.Document.document_id == document_id
            )
        )
        doc.archived_at = models.utc_now()
        db.commit()
    archived = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time structure")
    )
    assert archived.items == []


def test_retrieve_table_number_priority_and_filtering() -> None:
    with SessionLocal() as db:
        _seed_indexed(db)
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="Table 1 alpha values")
    )
    assert result.items
    first = result.items[0]
    assert first.chunk_type == "table"
    assert first.table_number == "1"
    assert all(
        item.table_number in (None, "1") for item in result.items
    )

    explicit = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="flux ratios",
            table_numbers=["E.5"],
        )
    )
    assert explicit.items
    assert explicit.items[0].table_number == "E.5"
    assert all(
        item.table_number in (None, "E.5") for item in explicit.items
    )


def test_retrieve_modes_empty_and_get_chunks_with_parent() -> None:
    with SessionLocal() as db:
        _seed_indexed(db)
        paragraph_key = db.scalar(
            select(models.RetrievalChunk.chunk_key).where(
                models.RetrievalChunk.chunk_type == "paragraph"
            )
        )
    service = ChunksRetrievalService()

    # 阶段1 开关关闭（conftest 默认）：auto/hybrid 如实走 chunk_fts，不标降级
    hybrid = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral", mode="hybrid")
    )
    assert hybrid.degraded is False
    assert hybrid.fallback_reason is None
    assert hybrid.used == "chunk_fts"
    assert [stage["name"] for stage in hybrid.stages] == ["fts"]

    fts_only = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral", mode="fts")
    )
    assert fts_only.degraded is False

    empty = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="zzzznotfoundterm")
    )
    assert empty.items == []
    assert empty.error is None

    chunks = service.get_chunks(user_id=USER_ID, chunk_keys=[paragraph_key])
    assert len(chunks) == 1
    assert chunks[0].chunk_key == paragraph_key
    assert chunks[0].parent_chunk_key is not None

    with_parent = service.get_chunks(
        user_id=USER_ID, chunk_keys=[paragraph_key], include_parent=True
    )
    keys = [chunk.chunk_key for chunk in with_parent]
    assert paragraph_key in keys
    assert chunks[0].parent_chunk_key in keys

    assert service.get_chunks(
        user_id=OTHER_USER_ID, chunk_keys=[paragraph_key]
    ) == []


def test_dual_retrieval_prefers_legacy_and_falls_back_to_chunks() -> None:
    with SessionLocal() as db:
        _seed_indexed(db)

    class _FakeLegacy:
        def retrieve(self, query):
            return RetrievalResult(
                requested=query.mode,
                used="legacy_fts",
                items=[
                    RetrievalHit(
                        chunk_key="legacy:1",
                        document_id=1,
                        text="legacy hit",
                    )
                ],
                stages=[{"name": "fts", "ok": True, "n_in": 0, "n_out": 1, "ms": 0.0}],
            )

    service = ChunksRetrievalService()
    dual = DualRetrievalService(legacy=_FakeLegacy(), chunks=service)
    result = dual.retrieve(RetrievalQuery(user_id=USER_ID, query="chiral"))
    assert result.used == "legacy_fts"
    assert result.items[0].chunk_key == "legacy:1"
    compare = [s for s in result.stages if s["name"] == "dual_compare"]
    assert compare and compare[0]["ok"] is True
    assert compare[0]["n_out"] >= 1

    fallback = DualRetrievalService(chunks=service)
    fallback._legacy_service = lambda: None
    fallback_result = fallback.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral")
    )
    assert fallback_result.used == "chunk_fts"
    assert fallback_result.degraded is True
    assert fallback_result.fallback_reason == "legacy_adapter_unavailable"
    assert fallback_result.items
