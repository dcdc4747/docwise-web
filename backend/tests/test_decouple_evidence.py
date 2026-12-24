"""W1-B1：EvidenceBuilder 绑定 / 面包屑 / 父子 / 状态 / 幂等落库测试。"""

from __future__ import annotations

from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.contracts import (
    Document,
    EvidenceStatus,
    ParseArtifact,
    ParsePage,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder

USER_ID = 1


def _artifact(
    *,
    document_id: int = 50,
    artifact_id: int = 501,
    status: str = "ok",
    parser: str = "pymupdf",
    mode: str = "text-layer",
    pages: list[ParsePage] | None = None,
    structure: dict | None = None,
    markdown: str | None = None,
) -> ParseArtifact:
    return ParseArtifact(
        document_id=document_id,
        parse_artifact_id=artifact_id,
        parser=parser,
        parser_version=f"{parser}-parser-1.0.0",
        mode=mode,
        status=status,
        page_count=len(pages or []),
        markdown=markdown,
        pages=pages or [],
        structure=structure,
    )


def _block(
    block_id: str,
    text: str,
    block_type: str = "body",
    bbox: list[float] | None = None,
    **extra,
) -> dict:
    block = {
        "block_id": block_id,
        "text": text,
        "bbox": bbox,
        "block_type": block_type,
        "source_channel": "text-layer",
        "table_key": None,
        "heading_path": [],
    }
    block.update(extra)
    return block


def test_builder_table_binding_breadcrumbs_and_parents() -> None:
    pages = [
        ParsePage(
            page=1,
            blocks=[
                _block("p0_b1", "Molecular Chiral Dynamics", "title"),
                _block(
                    "p0_b2",
                    "1 Introduction",
                    "heading",
                    bbox=[72.0, 100.0, 300.0, 115.0],
                ),
                _block(
                    "p0_b3",
                    "Chiral molecules rotate in a chiral time structure.",
                    "body",
                    bbox=[72.0, 120.0, 520.0, 160.0],
                ),
                _block("p0_b4", "1.2 Method", "heading"),
                _block("p0_b5", "We measure the flux ratios.", "body"),
                _block(
                    "p0_b6",
                    "Table E.5: Neutral PAH flux ratios.",
                    "caption",
                    bbox=[72.0, 300.0, 500.0, 315.0],
                ),
                _block(
                    "p0_b7",
                    "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 "
                    "small low 1.771 0.374 4.314",
                    "table",
                    bbox=[72.0, 320.0, 500.0, 400.0],
                ),
            ],
        )
    ]
    artifact = _artifact(pages=pages, markdown="# page 1")
    tables = [
        Table(
            document_id=50,
            parse_artifact_id=501,
            table_key="tbl:50:E.5",
            page=1,
            table_number="E.5",
            caption=None,
            header_rows=[],
            rows=[],
        )
    ]

    result = EvidenceBuilder().build(artifact, tables)
    by_block = {ev.legacy_block_id: ev for ev in result.evidence}
    assert len(result.evidence) == 7
    assert [ev.ordinal for ev in result.evidence] == list(range(1, 8))

    title = by_block["p0_b1"]
    assert title.evidence_key == "ev:50:p0_b1"
    assert title.heading_path == []
    assert title.parent_evidence_key is None

    heading = by_block["p0_b2"]
    assert heading.evidence_key == "ev:50:p0_b2"
    assert heading.heading_path == ["1 Introduction"]
    assert heading.parent_evidence_key == title.evidence_key

    body = by_block["p0_b3"]
    assert body.heading_path == ["1 Introduction"]
    assert body.parent_evidence_key == heading.evidence_key
    assert body.source_channel == "text-layer"
    assert body.evidence_status == EvidenceStatus.UNVERIFIED.value
    locator = body.source_locator
    assert locator["document_id"] == 50
    assert locator["parse_artifact_id"] == 501
    assert locator["page"] == 1
    assert locator["bbox"] == [72.0, 120.0, 520.0, 160.0]
    assert locator["block_id"] == "p0_b3"

    method = by_block["p0_b4"]
    assert method.heading_path == ["1 Introduction", "1.2 Method"]
    assert method.parent_evidence_key == heading.evidence_key
    assert by_block["p0_b5"].heading_path == ["1 Introduction", "1.2 Method"]
    assert by_block["p0_b5"].parent_evidence_key == method.evidence_key

    caption = by_block["p0_b6"]
    assert caption.table_key == "tbl:50:E.5"
    assert caption.table_number == "E.5"

    table_body = by_block["p0_b7"]
    assert table_body.table_key == "tbl:50:E.5"
    assert table_body.table_number == "E.5"
    assert table_body.parent_evidence_key == caption.evidence_key
    assert table_body.heading_path == ["1 Introduction", "1.2 Method"]
    assert table_body.source_locator["markdown_anchor"] == "page-1-table-E.5"

    table = result.tables[0]
    assert table.caption_evidence_key == caption.evidence_key
    assert table.caption_block_id == "p0_b6"
    assert table.caption == "Table E.5: Neutral PAH flux ratios."
    # 缺表头时不从表体文本反推表头（不编造；由 C 的 Table.header_rows 提供）
    assert table.header_rows == []
    assert any("缺少表头" in warning for warning in result.warnings)
    assert table.raw_text and "1.771" in table.raw_text
    assert table.bbox == [72.0, 320.0, 500.0, 400.0]


def test_builder_binds_multiple_tables_by_nearest_caption() -> None:
    pages = [
        ParsePage(
            page=2,
            blocks=[
                _block(
                    "p1_b1",
                    "Table 1: First table.",
                    "caption",
                    bbox=[72.0, 100.0, 400.0, 112.0],
                ),
                _block(
                    "p1_b2",
                    "A B C 1.0 2.0 3.0",
                    "body",
                    bbox=[72.0, 120.0, 400.0, 180.0],
                ),
                _block(
                    "p1_b3",
                    "Table 2: Second table.",
                    "caption",
                    bbox=[72.0, 300.0, 400.0, 312.0],
                ),
                _block(
                    "p1_b4",
                    "D E F 4.0 5.0 6.0",
                    "body",
                    bbox=[72.0, 320.0, 400.0, 380.0],
                ),
            ],
        )
    ]
    artifact = _artifact(pages=pages)
    tables = [
        Table(
            document_id=50,
            parse_artifact_id=501,
            table_key="tbl:50:1",
            page=2,
            table_number="1",
        ),
        Table(
            document_id=50,
            parse_artifact_id=501,
            table_key="tbl:50:2",
            page=2,
            table_number="2",
        ),
    ]
    result = EvidenceBuilder().build(artifact, tables)
    by_block = {ev.legacy_block_id: ev for ev in result.evidence}
    assert by_block["p1_b2"].table_number == "1"
    assert by_block["p1_b4"].table_number == "2"
    assert by_block["p1_b2"].parent_evidence_key == by_block["p1_b1"].evidence_key
    assert by_block["p1_b4"].parent_evidence_key == by_block["p1_b3"].evidence_key


def test_builder_ocr_status_and_unavailable_artifact() -> None:
    ocr_pages = [
        ParsePage(
            page=1,
            blocks=[
                _block(
                    "p0_b1",
                    "扫描件识别文本",
                    "body",
                    source_channel="ocr",
                )
            ],
        )
    ]
    ocr_artifact = _artifact(
        parser="ocr", mode="ocr", pages=ocr_pages, artifact_id=502
    )
    ocr_result = EvidenceBuilder().build(ocr_artifact, [])
    assert len(ocr_result.evidence) == 1
    assert ocr_result.evidence[0].source_channel == "ocr"
    assert ocr_result.evidence[0].evidence_status == "ocr_unverified"

    failed = _artifact(status="unavailable", pages=ocr_pages)
    failed_result = EvidenceBuilder().build(failed, [])
    assert failed_result.evidence == []
    assert failed_result.warnings and "unavailable" in failed_result.warnings[0]

    no_text = _artifact(pages=[ParsePage(page=1, blocks=[])])
    empty_result = EvidenceBuilder().build(no_text, [])
    assert empty_result.evidence == []
    assert empty_result.warnings


def test_builder_persist_is_idempotent_and_versions_evidence() -> None:
    with SessionLocal() as db:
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
        artifact_row = models.ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="text-layer",
            status="ok",
            page_count=1,
            pages=[
                {
                    "page": 1,
                    "blocks": [
                        {
                            "block_id": "p0_b1",
                            "text": "First paragraph text.",
                            "bbox": [72.0, 100.0, 500.0, 140.0],
                            "block_type": "body",
                            "source_channel": "text-layer",
                            "table_key": None,
                            "heading_path": [],
                        }
                    ],
                }
            ],
        )
        db.add(artifact_row)
        db.commit()
        document_id = doc.document_id
        artifact_id = artifact_row.parse_artifact_id

        artifact = ParseArtifact(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            parser="pymupdf",
            mode="text-layer",
            status="ok",
            page_count=1,
            pages=[
                ParsePage(
                    page=1,
                    blocks=[
                        _block(
                            "p0_b1",
                            "First paragraph text.",
                            bbox=[72.0, 100.0, 500.0, 140.0],
                        )
                    ],
                )
            ],
        )
        result = EvidenceBuilder().build(artifact, [])
        first = chunk_store.persist_evidence(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            result=result,
        )
        assert first["evidence_created"] == 1
        db.commit()

        again = EvidenceBuilder().build(artifact, [])
        second = chunk_store.persist_evidence(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            result=again,
        )
        assert second["evidence_skipped"] == 1
        assert second["evidence_created"] == 0
        db.commit()

        rows = db.scalars(select(models.EvidenceItem)).all()
        assert len(rows) == 1
        assert rows[0].legacy_block_id == "p0_b1"
        assert rows[0].version == 1

        # 新 ParseArtifact（v2）文本变化 → 同 evidence_key 新版本，旧证据保留
        artifact_v2 = models.ParseArtifact(
            document_id=document_id,
            version=2,
            is_current=False,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="text-layer",
            status="ok",
            page_count=1,
            pages=artifact_row.pages,
        )
        db.add(artifact_v2)
        db.flush()
        artifact2 = ParseArtifact(
            document_id=document_id,
            parse_artifact_id=artifact_v2.parse_artifact_id,
            parser="pymupdf",
            mode="text-layer",
            status="ok",
            page_count=1,
            pages=[
                ParsePage(
                    page=1,
                    blocks=[_block("p0_b1", "Corrected paragraph text.")],
                )
            ],
        )
        result2 = EvidenceBuilder().build(artifact2, [])
        third = chunk_store.persist_evidence(
            db,
            document_id=document_id,
            parse_artifact_id=artifact_v2.parse_artifact_id,
            result=result2,
        )
        assert third["evidence_created"] == 1
        db.commit()

        rows = db.scalars(
            select(models.EvidenceItem).order_by(models.EvidenceItem.version)
        ).all()
        assert len(rows) == 2
        assert rows[0].version == 1 and rows[0].text == "First paragraph text."
        assert rows[1].version == 2
        assert rows[1].supersedes_id == rows[0].evidence_id
        assert rows[1].parse_artifact_id == artifact_v2.parse_artifact_id


def test_builder_does_not_require_translation_or_mutate_artifact() -> None:
    document = Document(
        document_id=7, user_id=1, filename="a.pdf", source_path=None
    )
    assert document.legacy_task_id is None
    pages = [
        ParsePage(
            page=1,
            blocks=[
                _block("p0_b1", "Body text", "body"),
            ],
        )
    ]
    artifact = _artifact(document_id=7, artifact_id=701, pages=pages)
    before = artifact.to_dict()
    result = EvidenceBuilder().build(artifact, [])
    assert artifact.to_dict() == before
    assert all(ev.translated_text is None for ev in result.evidence)
