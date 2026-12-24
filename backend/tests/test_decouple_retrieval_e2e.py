"""W2-B1：C→B 端到端用例（mock 阶段1 payload，不依赖真实 PyMuPDF/网络）。

链路：`parsers.parse_document` → `extract_tables` → `EvidenceBuilder` →
`Indexer`（落新表）→ `ChunksRetrievalService.retrieve`（FTS 模式）。
"""

from __future__ import annotations

from pathlib import Path

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.contracts import IndexOptions, ParseOptions, RetrievalQuery
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.parsers import extract_tables, parse_document
from app.decouple.retrieval_backend import ChunksRetrievalService
from app.services import structured_parser as sp

USER_ID = 1
TASK_ID = 50


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _enable_pymupdf(monkeypatch, tmp_path: Path) -> Path:
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(exe))
    return exe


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


def _block(
    block_id: str,
    text: str,
    y0: float,
    unit_h: float = 11.0,
    x1: float = 500.0,
) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "layout": _layout(y0, unit_h, x1),
        "bbox": [60.0, y0, x1, y0 + unit_h],
    }


def _table_md(header: list[str], rows: list[list[str]]) -> str:
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def _pymupdf_payload_with_tables() -> dict:
    table = {
        "table_id": "p0_t0",
        "bbox": [60.0, 160.0, 420.0, 235.0],
        "header_rows": [["Method", "Accuracy", "Time"]],
        "rows": [["A", "0.91", "12s"], ["B", "0.87", "9s"]],
        "n_rows": 2,
        "n_cols": 3,
        "markdown": _table_md(
            ["Method", "Accuracy", "Time"],
            [["A", "0.91", "12s"], ["B", "0.87", "9s"]],
        ),
    }
    page1 = {
        "page": 1,
        "width": 595.0,
        "height": 842.0,
        "blocks": [
            _block("p0_b0", "1. Introduction", 52.8),
            _block("p0_b1", "This is a body paragraph about chiral measures.", 88.2),
            _block("p0_b2", "Table 1: Experimental results", 128.2),
            _block("p0_b3", "Method Accuracy Time", 166.2, unit_h=10.0, x1=326.2),
            _block("p0_b4", "A 0.91 12s", 191.2, unit_h=10.0, x1=320.1),
            _block("p0_b5", "B 0.87 9s", 216.2, unit_h=10.0, x1=320.1),
            _block("p0_b6", "1.1 Background", 270.0),
            _block("p0_b7", "More body text here.", 300.0),
        ],
        "tables": [table],
    }
    page2 = {
        "page": 2,
        "width": 595.0,
        "height": 842.0,
        "blocks": [
            _block("p1_b0", "2. Methods", 60.0),
            _block("p1_b1", "Second page body.", 100.0),
        ],
        "tables": [],
    }
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": [page1, page2],
        "errors": {},
        "elapsed_ms": 12,
        "peak_rss_mb": 40.0,
    }


def _seed_e2e(tmp_path: Path, monkeypatch) -> int:
    """跑通 C→B 全链路并返回 document_id。"""
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload_with_tables()
    monkeypatch.setattr(sp, "_run_engine", lambda *args, **kwargs: payload)

    with SessionLocal() as db:
        db.add(
            models.Task(
                id=TASK_ID,
                user_id=USER_ID,
                filename="sample.pdf",
                status="completed",
            )
        )
        db.flush()
        doc_row = models.Document(
            legacy_task_id=TASK_ID,
            user_id=USER_ID,
            filename="sample.pdf",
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
        assert len(tables) == 1
        table = tables[0]
        assert table.table_key == f"tbl:{doc_row.document_id}:1"
        assert table.table_number == "1"
        assert table.header_rows == [["Method", "Accuracy", "Time"]]
        assert table.rows == [["A", "0.91", "12s"], ["B", "0.87", "9s"]]

        build = EvidenceBuilder().build(artifact, tables)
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


def test_parser_to_chunks_retrieval_e2e(tmp_path, monkeypatch) -> None:
    document_id = _seed_e2e(tmp_path, monkeypatch)
    service = ChunksRetrievalService()

    # ---- 段落：命中正文 + 表号/表头/面包屑字段 ----
    para = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral measures", mode="fts")
    )
    assert para.used == "chunk_fts"
    assert para.degraded is False
    assert para.error is None
    para_hits = [hit for hit in para.items if hit.chunk_type == "paragraph"]
    assert para_hits
    hit = para_hits[0]
    assert hit.document_id == document_id
    assert hit.legacy_task_id == TASK_ID
    assert hit.legacy_block_id == "p0_b1"
    assert hit.page == 1
    assert hit.heading_path == ["1. Introduction"]
    assert hit.table_number is None
    assert hit.table_key is None
    assert hit.source_channel == "text-layer"
    assert hit.scores.get("fts") is not None
    assert hit.ranks.get("fts") is not None

    # ---- 表体：表号 / 表保护 / 表头补齐 / 面包屑 ----
    table_result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="Method Accuracy Time experimental results",
            mode="fts",
        )
    )
    assert table_result.used == "chunk_fts"
    table_hits = [hit for hit in table_result.items if hit.chunk_type == "table"]
    assert table_hits
    table_hit = table_hits[0]
    assert table_hit.table_number == "1"
    assert table_hit.table_key == f"tbl:{document_id}:1"
    assert table_hit.legacy_block_id == "p0_t0"
    assert table_hit.page == 1
    assert table_hit.heading_path == ["1. Introduction"]
    assert "table_body" in table_hit.flags
    assert "table_protected" in table_hit.flags
    # 表头补齐（Indexer 前置 header_context）
    assert "Method | Accuracy | Time" in table_hit.text
    assert "A | 0.91 | 12s" in table_hit.text

    row_hits = [
        hit for hit in table_result.items if hit.chunk_type == "table_row"
    ]
    assert row_hits
    assert all(hit.parent_chunk_key == table_hit.chunk_key for hit in row_hits)
    assert all("table_row" in hit.flags for hit in row_hits)
    assert all("table_protected" in hit.flags for hit in row_hits)
    assert all("Method | Accuracy | Time" in hit.text for hit in row_hits)

    caption_result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="Table 1 Experimental results", mode="fts"
        )
    )
    caption_hits = [
        hit for hit in caption_result.items if hit.chunk_type == "caption"
    ]
    assert caption_hits
    caption_hit = caption_hits[0]
    assert caption_hit.legacy_block_id == "p0_b2"
    assert caption_hit.table_number == "1"
    assert "table_caption" in caption_hit.flags

    # ---- 表号筛选/优先：只保留同表号块（非表块保留） ----
    scoped = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="Table 1 Method Accuracy",
            mode="fts",
        )
    )
    assert scoped.items
    assert scoped.items[0].table_number == "1"
    assert all(item.table_number in (None, "1") for item in scoped.items)

    # ---- get_chunks(include_parent) 展开整表父块 ----
    row_key = row_hits[0].chunk_key
    chunks = service.get_chunks(user_id=USER_ID, chunk_keys=[row_key])
    assert len(chunks) == 1
    assert chunks[0].parent_chunk_key == table_hit.chunk_key
    with_parent = service.get_chunks(
        user_id=USER_ID, chunk_keys=[row_key], include_parent=True
    )
    keys = [chunk.chunk_key for chunk in with_parent]
    assert row_key in keys
    assert table_hit.chunk_key in keys
    parent_chunk = next(c for c in with_parent if c.chunk_key == table_hit.chunk_key)
    assert parent_chunk.table_protected is True
    assert parent_chunk.header_context == "Method | Accuracy | Time"

    # ---- include_parent 检索展开父块（带 parent_context 标记） ----
    expanded = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="0.91 12s",
            mode="fts",
            include_parent=True,
        )
    )
    parent_items = [
        hit for hit in expanded.items if "parent_context" in hit.flags
    ]
    assert parent_items
    assert any(
        hit.chunk_type == "table" and hit.chunk_key == table_hit.chunk_key
        for hit in parent_items
    )
    assert all(hit.scores == {} and hit.ranks == {} for hit in parent_items)

    # ---- 其他用户不可见 ----
    other = service.retrieve(
        RetrievalQuery(user_id=2, query="chiral measures", mode="fts")
    )
    assert other.items == []
    assert other.error is None
