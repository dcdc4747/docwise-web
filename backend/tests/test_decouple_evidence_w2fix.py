"""W2-B1-fix：C→B 续表表头/表键边界与不反推表头测试。

覆盖：
- `table_number_from_key`：自动键 `tbl:{doc}:p{page}:{seq}` 不把页码当表号；
  续表键 `tbl:{doc}:{number}:p{page}`（含 `:suffix`）解析为 `{number}`；
- `EvidenceBuilder` 缺表头时不从表体文本反推表头（不编造）；
- 续表 `header_rows=[]` 沿 `parent_table_key` 继承根表表头（C 的
  `resolve_header_rows` 口径），表号映射优先根表，同页续表表题绑定该页续表；
- C→B 端到端（mock 阶段1 payload）：`parse_document → extract_tables →
  EvidenceBuilder → Indexer → ChunksRetrievalService.retrieve`，含同表号续表、
  无表题跨页续表（自动 key）与无父表无表头表。
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParseOptions,
    ParsePage,
    RetrievalQuery,
    Table,
)
from app.decouple.evidence_builder import (
    EvidenceBuilder,
    table_number_from_key,
)
from app.decouple.indexer import Indexer
from app.decouple.parsers import extract_tables, parse_document
from app.decouple.retrieval_backend import ChunksRetrievalService
from app.services import structured_parser as sp

USER_ID = 1
TASK_ID = 50
ROOT_HEADER = ["Method", "Acc", "Time"]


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


def _artifact(
    pages: list[ParsePage], *, document_id: int = 7, artifact_id: int = 701
) -> ParseArtifact:
    return ParseArtifact(
        document_id=document_id,
        parse_artifact_id=artifact_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=len(pages),
        pages=pages,
    )


def test_table_number_from_key_handles_auto_and_continued_keys() -> None:
    assert table_number_from_key("tbl:7:p3:1") is None
    assert table_number_from_key("tbl:7:p12:1") is None
    assert table_number_from_key("tbl:7:1") == "1"
    assert table_number_from_key("tbl:7:E.5") == "E.5"
    assert table_number_from_key("tbl:7:E.5:p2") == "E.5"
    assert table_number_from_key("tbl:7:1:p2") == "1"
    assert table_number_from_key("tbl:7:1:p2:2") == "1"
    assert table_number_from_key("tbl:7:A.1:p12") == "A.1"
    assert table_number_from_key("") is None
    assert table_number_from_key(None) is None


def test_builder_never_infers_header_from_table_body_text() -> None:
    pages = [
        ParsePage(
            page=1,
            blocks=[
                _block("p0_b1", "Table 2: Flux ratios.", "caption"),
                _block(
                    "p0_b2",
                    "Size Ionization 3.3/6.2 6.2/7.7 small low 1.771 0.374",
                    "table",
                    bbox=[72.0, 220.0, 500.0, 300.0],
                ),
            ],
        )
    ]
    artifact = _artifact(pages)
    tables = [
        Table(
            document_id=7,
            parse_artifact_id=701,
            table_key="tbl:7:2",
            page=1,
            table_number="2",
            header_rows=[],
            rows=[],
        )
    ]
    result = EvidenceBuilder().build(artifact, tables)
    table = result.tables[0]
    assert table.header_rows == []
    assert any(
        "缺少表头（未编造）" in warning for warning in result.warnings
    )
    body = next(ev for ev in result.evidence if ev.legacy_block_id == "p0_b2")
    assert body.table_key == "tbl:7:2"
    assert body.table_number == "2"


def test_builder_continued_table_inherits_root_header_and_prefers_root_number() -> None:
    pages = [
        ParsePage(
            page=1,
            blocks=[
                _block("p0_b0", "Table 1: Root results.", "caption"),
                _block("p0_b1", "Root body text.", "body"),
            ],
        ),
        ParsePage(
            page=2,
            blocks=[
                _block(
                    "p1_b0",
                    "Table 1 (continued): Root results.",
                    "caption",
                ),
                _block("p1_b1", "Continued body text.", "body"),
            ],
        ),
        ParsePage(
            page=3,
            blocks=[_block("p2_b0", "Unlabelled continuation body.", "body")],
        ),
    ]
    artifact = _artifact(pages)
    tables = [
        Table(
            document_id=7,
            parse_artifact_id=701,
            table_key="tbl:7:1",
            page=1,
            table_number="1",
            caption="Table 1: Root results.",
            header_rows=[list(ROOT_HEADER)],
            rows=[["A", "0.9", "3s"]],
        ),
        Table(
            document_id=7,
            parse_artifact_id=701,
            table_key="tbl:7:1:p2",
            page=2,
            table_number="1",
            parent_table_key="tbl:7:1",
            caption="Table 1 (continued): Root results.",
            header_rows=[],
            rows=[["B", "0.8", "4s"]],
        ),
        Table(
            document_id=7,
            parse_artifact_id=701,
            table_key="tbl:7:p3:1",
            page=3,
            table_number=None,
            parent_table_key="tbl:7:1",
            header_rows=[],
            rows=[["C", "0.7", "5s"]],
        ),
    ]
    result = EvidenceBuilder().build(artifact, tables)
    by_key = {table.table_key: table for table in result.tables}
    root = by_key["tbl:7:1"]
    continued = by_key["tbl:7:1:p2"]
    auto_cont = by_key["tbl:7:p3:1"]

    # 续表表头不写回伪造值，但不会误报缺少表头（沿 parent 继承根表表头）
    assert continued.header_rows == []
    assert auto_cont.header_rows == []
    assert not any(
        "tbl:7:1:p2" in warning and "缺少表头" in warning
        for warning in result.warnings
    )
    assert not any(
        "tbl:7:p3:1" in warning and "缺少表头" in warning
        for warning in result.warnings
    )
    # 无表题续表自动键不把 p3:1 当表号，继承根表真实表号（key 保持唯一）
    assert auto_cont.table_key == "tbl:7:p3:1"
    assert auto_cont.table_number == "1"
    assert auto_cont.table_label == "Table 1"

    # 表题绑定：同页续表页上的表题绑定到该页续表，根表保持根表题
    assert root.caption_evidence_key == "ev:7:p0_b0"
    assert continued.caption_evidence_key == "ev:7:p1_b0"
    by_block = {ev.legacy_block_id: ev for ev in result.evidence}
    assert by_block["p0_b0"].table_key == "tbl:7:1"
    assert by_block["p1_b0"].table_key == "tbl:7:1:p2"
    assert by_block["p1_b0"].table_number == "1"


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "continued.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _enable_pymupdf(monkeypatch, tmp_path: Path) -> None:
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(exe))


def _layout(y0: float, unit_h: float = 11.0, x1: float = 500.0) -> dict:
    return {
        "unit_h": unit_h,
        "bold": 0.0,
        "x0": 60.0,
        "y0": y0,
        "x1": x1,
        "y1": y0 + unit_h,
        "page_h": 842.0,
    }


def _payload_block(
    block_id: str, text: str, y0: float, unit_h: float = 11.0
) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "layout": _layout(y0, unit_h),
        "bbox": [60.0, y0, 500.0, y0 + unit_h],
    }


def _table_payload(
    table_id: str,
    bbox: list[float],
    header_rows: list[list[str]],
    rows: list[list[str]],
) -> dict:
    return {
        "table_id": table_id,
        "bbox": bbox,
        "header_rows": header_rows,
        "rows": rows,
        "n_rows": len(rows),
        "n_cols": max([len(r) for r in header_rows + rows] or [0]),
        "markdown": "",
    }


def _continued_payload() -> dict:
    pages = [
        {
            "page": 1,
            "width": 595.0,
            "height": 842.0,
            "blocks": [
                _payload_block("p0_b0", "1. Introduction", 52.8),
                _payload_block("p0_b1", "Body before table.", 88.2),
                _payload_block("p0_b2", "Table 1: Results", 128.2),
            ],
            "tables": [
                _table_payload(
                    "p0_t0",
                    [60.0, 150.0, 460.0, 250.0],
                    [list(ROOT_HEADER)],
                    [["A", "0.9", "3s"]],
                )
            ],
        },
        {
            "page": 2,
            "width": 595.0,
            "height": 842.0,
            "blocks": [
                _payload_block(
                    "p1_b0", "Table 1 (continued): Results", 660.0
                )
            ],
            "tables": [
                _table_payload(
                    "p1_t0",
                    [60.0, 680.0, 460.0, 800.0],
                    [],
                    [["B", "0.8", "4s"]],
                )
            ],
        },
        {
            "page": 3,
            "width": 595.0,
            "height": 842.0,
            "blocks": [_payload_block("p2_b0", "Page three body.", 200.0)],
            "tables": [
                _table_payload(
                    "p2_t0",
                    [60.0, 40.0, 460.0, 120.0],
                    [],
                    [["C", "0.7", "5s"]],
                )
            ],
        },
        {
            "page": 4,
            "width": 595.0,
            "height": 842.0,
            "blocks": [_payload_block("p3_b0", "Page four body.", 100.0)],
            "tables": [
                _table_payload(
                    "p3_t0",
                    [60.0, 300.0, 460.0, 380.0],
                    [],
                    [["1", "2", "3"]],
                )
            ],
        },
    ]
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": pages,
        "errors": {},
        "elapsed_ms": 12,
        "peak_rss_mb": 40.0,
    }


def _seed_continued_e2e(tmp_path: Path, monkeypatch) -> int:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    monkeypatch.setattr(sp, "_run_engine", lambda *args, **kwargs: _continued_payload())
    with SessionLocal() as db:
        db.add(
            models.Task(
                id=TASK_ID,
                user_id=USER_ID,
                filename="continued.pdf",
                status="completed",
            )
        )
        db.flush()
        doc_row = models.Document(
            legacy_task_id=TASK_ID,
            user_id=USER_ID,
            filename="continued.pdf",
            source_path=str(pdf),
            status="active",
        )
        db.add(doc_row)
        db.flush()
        document = chunk_store.document_to_contract(doc_row)
        artifact = parse_document(document, str(pdf), ParseOptions())
        assert artifact.status == "ok"
        art_data = artifact.to_dict()
        artifact_row = models.ParseArtifact(
            document_id=doc_row.document_id,
            version=1,
            is_current=True,
            schema_version=artifact.schema_version,
            parser=artifact.parser,
            parser_version=artifact.parser_version,
            mode=artifact.mode,
            status=artifact.status,
            page_count=artifact.page_count,
            source_sha256=artifact.source_sha256,
            markdown=artifact.markdown,
            pages=art_data["pages"],
            structure=artifact.structure,
            warnings=list(artifact.warnings),
        )
        db.add(artifact_row)
        db.flush()
        artifact.parse_artifact_id = artifact_row.parse_artifact_id

        tables = extract_tables(
            artifact, parse_artifact_id=artifact_row.parse_artifact_id
        )
        by_key = {table.table_key: table for table in tables}
        root_key = f"tbl:{doc_row.document_id}:1"
        cont_key = f"tbl:{doc_row.document_id}:1:p2"
        auto_key = f"tbl:{doc_row.document_id}:p3:1"
        lone_key = f"tbl:{doc_row.document_id}:p4:1"
        assert set(by_key) == {root_key, cont_key, auto_key, lone_key}
        assert by_key[root_key].header_rows == [list(ROOT_HEADER)]
        assert by_key[cont_key].parent_table_key == root_key
        assert by_key[cont_key].header_rows == []
        assert by_key[auto_key].parent_table_key == root_key
        assert by_key[auto_key].table_number is None
        assert by_key[lone_key].parent_table_key is None

        build = EvidenceBuilder().build(artifact, tables)
        built = {table.table_key: table for table in build.tables}
        assert built[auto_key].table_number == "1"
        assert built[auto_key].table_key == auto_key
        assert not any(
            auto_key in warning and "缺少表头" in warning
            for warning in build.warnings
        )
        assert any(
            lone_key in warning and "缺少表头（未编造）" in warning
            for warning in build.warnings
        )

        chunk_store.persist_evidence(
            db,
            document_id=doc_row.document_id,
            parse_artifact_id=artifact_row.parse_artifact_id,
            result=build,
        )
        report = Indexer(db=db).index(
            document,
            artifact,
            build.evidence,
            build.tables,
            IndexOptions(),
        )
        assert report.created > 0
        assert report.errors == []
        db.commit()
        return doc_row.document_id


def test_continued_tables_parser_to_chunks_retrieval_e2e(
    tmp_path, monkeypatch
) -> None:
    document_id = _seed_continued_e2e(tmp_path, monkeypatch)
    root_key = f"tbl:{document_id}:1"
    cont_key = f"tbl:{document_id}:1:p2"
    auto_key = f"tbl:{document_id}:p3:1"
    lone_key = f"tbl:{document_id}:p4:1"
    expected_header = " | ".join(ROOT_HEADER)

    with SessionLocal() as db:
        rows = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == document_id
            )
        ).all()
        table_chunks = {
            row.table_key: row for row in rows if row.chunk_type == "table"
        }
        assert set(table_chunks) == {root_key, cont_key, auto_key, lone_key}
        assert table_chunks[root_key].header_context == expected_header
        assert table_chunks[cont_key].header_context == expected_header
        assert table_chunks[cont_key].table_number == "1"
        assert table_chunks[cont_key].table_key == cont_key
        assert expected_header in table_chunks[cont_key].text
        assert "B | 0.8 | 4s" in table_chunks[cont_key].text
        assert table_chunks[auto_key].header_context == expected_header
        assert table_chunks[auto_key].table_number == "1"
        assert table_chunks[auto_key].table_key == auto_key
        assert expected_header in table_chunks[auto_key].text
        # 无父表且无表头的表：header_context=None，不编造表头
        assert table_chunks[lone_key].header_context is None
        assert table_chunks[lone_key].table_number is None
        assert not table_chunks[lone_key].text.startswith(expected_header)
        assert "Method | Acc | Time" not in table_chunks[lone_key].text

        cont_rows = [
            row
            for row in rows
            if row.chunk_type == "table_row"
            and row.table_key == cont_key
        ]
        assert cont_rows
        assert all(row.header_context == expected_header for row in cont_rows)
        assert any("B | 0.8 | 4s" in row.text for row in cont_rows)
        assert all(row.text.startswith(expected_header) for row in cont_rows)

        auto_rows = [
            row
            for row in rows
            if row.chunk_type == "table_row" and row.table_key == auto_key
        ]
        assert auto_rows
        assert all(row.header_context == expected_header for row in auto_rows)
        assert all(row.text.startswith(expected_header) for row in auto_rows)

        lone_rows = [
            row
            for row in rows
            if row.chunk_type == "table_row" and row.table_key == lone_key
        ]
        assert lone_rows
        assert all(row.header_context is None for row in lone_rows)
        assert all(not row.text.startswith(expected_header) for row in lone_rows)

    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="Table 1 Results", mode="fts", top_k=12
        )
    )
    assert result.used == "chunk_fts"
    assert result.degraded is False
    assert result.items
    assert all(item.table_number in (None, "1") for item in result.items)
    assert not any(item.table_number == "p3:1" for item in result.items)
    by_table_key = {
        item.table_key: item for item in result.items if item.table_key
    }
    assert cont_key in by_table_key
    assert by_table_key[cont_key].table_number == "1"
    assert auto_key in by_table_key
    assert by_table_key[auto_key].table_number == "1"
    assert by_table_key[auto_key].table_key == auto_key
