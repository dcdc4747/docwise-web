"""W3-B1：视觉草稿/表格落库口径、状态封顶与检索表号边界测试。"""

from __future__ import annotations

from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.contracts import (
    ParseArtifact,
    ParsePage,
    RetrievalQuery,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.parsers.evidence_draft import EvidenceDraft
from app.decouple.retrieval_backend import ChunksRetrievalService

USER_ID = 1


def _block(
    block_id: str,
    text: str,
    *,
    block_type: str = "body",
    source_channel: str = "vision",
    evidence_status: str | None = None,
    table_key: str | None = None,
) -> dict:
    block = {
        "block_id": block_id,
        "text": text,
        "bbox": [60.0, 150.0, 460.0, 250.0],
        "block_type": block_type,
        "source_channel": source_channel,
        "table_key": table_key,
        "heading_path": [],
    }
    if evidence_status is not None:
        block["evidence_status"] = evidence_status
    return block


def _seed_document(db, *, doc_id: int | None = None) -> tuple[int, int]:
    doc = models.Document(
        user_id=USER_ID,
        filename="vision.pdf",
        source_path="D:/fake/vision.pdf",
        status="active",
    )
    if doc_id is not None:
        doc.document_id = doc_id
    db.add(doc)
    db.flush()
    artifact = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=3,
        pages=[],
    )
    db.add(artifact)
    db.flush()
    db.commit()
    return doc.document_id, artifact.parse_artifact_id


def _draft(
    document_id: int,
    parse_artifact_id: int,
    *,
    block_id: str,
    text: str,
    status: str,
    table_key: str | None = None,
    ordinal: int = 1,
    page: int = 3,
) -> EvidenceDraft:
    return EvidenceDraft(
        document_id=document_id,
        parse_artifact_id=parse_artifact_id,
        evidence_key=f"ev:{document_id}:{block_id}",
        text=text,
        legacy_block_id=block_id,
        block_id=block_id,
        page=page,
        source_channel="vision",
        evidence_status=status,
        table_key=table_key,
        table_number=None,
        ordinal=ordinal,
        draft_kind="vision",
        vision={"model": "glm-4v-flash", "status": "ok"},
    )


def test_builder_preserves_vision_statuses_and_caps_table() -> None:
    pages = [
        ParsePage(
            page=3,
            blocks=[
                _block(
                    "p2_v1",
                    "Method Acc A 0.9",
                    block_type="table",
                    evidence_status="visual_only",
                    table_key="tbl:7:p3:v1",
                ),
                _block("p2_v2", "Vision conflict note", evidence_status="conflict"),
                _block("p2_v3", "Vision default status"),
                _block(
                    "p2_v4",
                    "Vision cross checked note",
                    evidence_status="verified_cross_modal",
                ),
            ],
        )
    ]
    artifact = ParseArtifact(
        document_id=7,
        parse_artifact_id=701,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=pages,
    )
    table = Table(
        document_id=7,
        parse_artifact_id=701,
        table_key="tbl:7:p3:v1",
        page=3,
        table_number="P3:V1",  # 脏值：自动键尾不得当表号
        header_rows=[["Method", "Acc"]],
        rows=[["A", "0.9"]],
        n_rows=1,
        n_cols=2,
        source_channel="vision",
        evidence_status="verified_cross_modal",  # 视觉表封顶 visual_only
    )
    result = EvidenceBuilder().build(artifact, [table])
    by_block = {ev.legacy_block_id: ev for ev in result.evidence}
    assert by_block["p2_v1"].source_channel == "vision"
    assert by_block["p2_v1"].evidence_status == "visual_only"
    assert by_block["p2_v1"].table_key == "tbl:7:p3:v1"
    assert by_block["p2_v1"].table_number is None
    assert by_block["p2_v2"].evidence_status == "conflict"
    assert by_block["p2_v3"].evidence_status == "visual_only"
    assert by_block["p2_v4"].evidence_status == "verified_cross_modal"

    out_table = result.tables[0]
    assert out_table.table_key == "tbl:7:p3:v1"
    assert out_table.table_number is None
    assert out_table.source_channel == "vision"
    assert out_table.evidence_status == "visual_only"


def test_persist_vision_drafts_idempotent_preserves_status_and_fields() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed_document(db)
        drafts = [
            _draft(
                document_id,
                artifact_id,
                block_id="p2_v1",
                text="Vision visual only text",
                status="visual_only",
                table_key=f"tbl:{document_id}:p3:v1",
                ordinal=1,
            ),
            _draft(
                document_id,
                artifact_id,
                block_id="p2_v2",
                text="Vision cross modal text",
                status="verified_cross_modal",
                ordinal=2,
            ),
            _draft(
                document_id,
                artifact_id,
                block_id="p2_v3",
                text="Vision conflict text",
                status="conflict",
                ordinal=3,
            ),
            _draft(
                document_id,
                artifact_id,
                block_id="p2_v4",
                text="Draft bad status text",
                status="verified_text",
                ordinal=4,
            ),
        ]
        table = Table(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            table_key=f"tbl:{document_id}:p3:v1",
            page=3,
            table_number="P3:V1",
            header_rows=[["Method", "Acc"]],
            rows=[["A", "0.9"]],
            n_rows=1,
            n_cols=2,
            source_channel="vision",
            evidence_status="verified_cross_modal",
        )
        first = chunk_store.persist_vision_drafts(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            drafts=drafts,
            table=table,
        )
        db.commit()
        assert first["evidence_created"] == 4
        assert first["tables_created"] == 1

        rows = {
            row.legacy_block_id: row
            for row in db.scalars(select(models.EvidenceItem)).all()
        }
        assert rows["p2_v1"].source_channel == "vision"
        assert rows["p2_v1"].evidence_status == "visual_only"
        assert rows["p2_v2"].evidence_status == "verified_cross_modal"
        assert rows["p2_v3"].evidence_status == "conflict"
        assert rows["p2_v4"].evidence_status == "visual_only"
        assert rows["p2_v1"].evidence_key == f"ev:{document_id}:p2_v1"
        assert rows["p2_v1"].table_number is None
        # 草稿专用字段不在 evidence_items 表列里
        columns = set(models.EvidenceItem.__table__.columns.keys())
        assert not ({"draft_kind", "block_type", "vision"} & columns)

        table_row = db.scalar(select(models.ParsedTable))
        assert table_row is not None
        assert table_row.source_channel == "vision"
        assert table_row.evidence_status == "visual_only"
        assert table_row.table_number is None
        assert table_row.table_key == f"tbl:{document_id}:p3:v1"
        assert db.scalar(select(func.count(models.TaskBlock.id))) == 0

        # 同内容重跑：幂等跳过，不产生重复证据/表
        second = chunk_store.persist_vision_drafts(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            drafts=drafts,
            table=table,
        )
        db.commit()
        assert second["evidence_created"] == 0
        assert second["evidence_updated"] == 0
        assert second["evidence_skipped"] == 4
        assert second["tables_created"] == 0
        assert second["tables_updated"] == 0
        assert len(db.scalars(select(models.EvidenceItem)).all()) == 4
        assert len(db.scalars(select(models.ParsedTable)).all()) == 1


def test_vision_table_inherits_parent_header_and_indexer_keeps_status() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed_document(db)
        root_key = f"tbl:{document_id}:1"
        db.add(
            models.ParsedTable(
                document_id=document_id,
                parse_artifact_id=artifact_id,
                table_key=root_key,
                table_number="1",
                table_label="Table 1",
                page=1,
                header_rows=[["Method", "Acc"]],
                rows=[["A", "0.9"]],
                raw_text="Method Acc A 0.9",
                n_rows=1,
                n_cols=2,
                source_channel="vision",
                evidence_status="visual_only",
            )
        )
        db.commit()
        vision_table = Table(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            table_key=f"tbl:{document_id}:p3:v1",
            page=3,
            table_number=None,
            header_rows=[],
            rows=[["B", "0.8"]],
            n_rows=1,
            n_cols=2,
            source_channel="vision",
            evidence_status="conflict",
            parent_table_key=root_key,
        )
        draft = _draft(
            document_id,
            artifact_id,
            block_id="p2_v1",
            text="Method Acc B 0.8",
            status="conflict",
            table_key=f"tbl:{document_id}:p3:v1",
            ordinal=1,
        )
        counts = chunk_store.persist_vision_drafts(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            drafts=[draft],
            table=vision_table,
        )
        db.commit()
        assert counts["tables_created"] == 1
        vision_row = db.scalar(
            select(models.ParsedTable).where(
                models.ParsedTable.table_key == f"tbl:{document_id}:p3:v1"
            )
        )
        assert vision_row is not None
        assert vision_row.header_rows == [["Method", "Acc"]]
        assert vision_row.table_number is None
        assert vision_row.evidence_status == "conflict"

        doc = db.scalar(
            select(models.Document).where(
                models.Document.document_id == document_id
            )
        )
        artifact_row = db.scalar(
            select(models.ParseArtifact).where(
                models.ParseArtifact.parse_artifact_id == artifact_id
            )
        )
        evidence = [
            chunk_store.evidence_to_contract(row)
            for row in db.scalars(select(models.EvidenceItem)).all()
        ]
        tables = [
            chunk_store.table_to_contract(row)
            for row in db.scalars(select(models.ParsedTable)).all()
        ]
        report = Indexer(db=db).index(
            chunk_store.document_to_contract(doc),
            chunk_store.artifact_to_contract(artifact_row),
            evidence,
            tables,
        )
        db.commit()
        table_chunk = next(
            chunk
            for chunk in report.chunks
            if chunk.chunk_type == "table"
            and chunk.table_key == f"tbl:{document_id}:p3:v1"
        )
        assert table_chunk.header_context == "Method | Acc"
        assert table_chunk.text.startswith("Method | Acc")
        assert table_chunk.evidence_status == "conflict"
        assert table_chunk.source_channel == "vision"
        assert table_chunk.table_protected is True
        assert table_chunk.table_number is None
        row_chunk = next(
            chunk
            for chunk in report.chunks
            if chunk.chunk_type == "table_row"
            and chunk.table_key == f"tbl:{document_id}:p3:v1"
        )
        assert row_chunk.header_context == "Method | Acc"
        assert row_chunk.evidence_status == "conflict"
        assert not any(
            chunk.evidence_status.startswith("verified_")
            for chunk in report.chunks
        )


def test_retrieval_vision_auto_key_not_table_number() -> None:
    with SessionLocal() as db:
        document_id, artifact_id = _seed_document(db)
        table = Table(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            table_key=f"tbl:{document_id}:p3:v1",
            page=3,
            table_number=None,
            header_rows=[["Method", "Acc"]],
            rows=[["A", "0.9"]],
            raw_text="Method Acc A 0.9",
            markdown="| Method | Acc |\n|---|---|\n| A | 0.9 |",
            n_rows=1,
            n_cols=2,
            source_channel="vision",
            evidence_status="visual_only",
        )
        draft = _draft(
            document_id,
            artifact_id,
            block_id="p2_v1",
            text="Method Acc A 0.9",
            status="visual_only",
            table_key=f"tbl:{document_id}:p3:v1",
            ordinal=1,
        )
        chunk_store.persist_vision_drafts(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            drafts=[draft],
            table=table,
        )
        db.commit()
        doc = db.scalar(
            select(models.Document).where(
                models.Document.document_id == document_id
            )
        )
        artifact_row = db.scalar(
            select(models.ParseArtifact).where(
                models.ParseArtifact.parse_artifact_id == artifact_id
            )
        )
        evidence = [
            chunk_store.evidence_to_contract(row)
            for row in db.scalars(select(models.EvidenceItem)).all()
        ]
        tables = [
            chunk_store.table_to_contract(row)
            for row in db.scalars(select(models.ParsedTable)).all()
        ]
        Indexer(db=db).index(
            chunk_store.document_to_contract(doc),
            chunk_store.artifact_to_contract(artifact_row),
            evidence,
            tables,
        )
        db.commit()

    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="Method Acc 0.9", mode="fts")
    )
    table_hits = [hit for hit in result.items if hit.chunk_type == "table"]
    assert table_hits
    hit = table_hits[0]
    assert hit.table_key == f"tbl:{document_id}:p3:v1"
    assert hit.table_number is None
    assert hit.source_channel == "vision"
    assert hit.evidence_status == "visual_only"
    assert "table_body" in hit.flags
