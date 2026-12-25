"""W1-C1：Parser → ParseArtifact 最小实现测试（契约 `decoupling-v1.1`）。

全部使用 mock 阶段1 子进程 payload 与小样本纯函数，**不调用任何模型/网络**，
不写数据库；真实 PyMuPDF 小样本验证见交付单 `docs/decoupling/C_W1C1_delivery.md`。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.decouple.contracts import (
    Document,
    ParseArtifact,
    ParseOptions,
    Table,
)
from app.decouple.parsers import (
    DoclingParser,
    MinerUParser,
    OcrParser,
    PyMuPDFParser,
    VisionParser,
    assign_heading_paths,
    available_parsers,
    bind_table_captions,
    extract_tables,
    get_parser,
    heading_level,
    parse_document,
    parse_table_caption,
    render_document_markdown,
    render_page_markdown,
    split_header_rows,
    table_key_for,
)
from app.decouple.parsers.base import Parser, ParserError
from app.models import EvidenceItem, ParsedTable, RetrievalChunk
from app.models import ParseArtifact as ParseArtifactRow
from app.services import evidence_coverage as ec
from app.services import structured_parser as sp

DOC_ID = 7


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _doc(document_id: int = DOC_ID) -> Document:
    return Document(
        document_id=document_id,
        user_id=1,
        filename="sample.pdf",
        source_path="sample.pdf",
    )


def _fake_python(tmp_path: Path) -> Path:
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    return exe


def _enable_pymupdf(monkeypatch, tmp_path: Path) -> Path:
    exe = _fake_python(tmp_path)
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


def _block(block_id: str, text: str, y0: float, unit_h: float = 11.0,
           x1: float = 500.0) -> dict:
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
    lines.extend("| " + " | ".join(r) + " |" for r in rows)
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
            ["Method", "Accuracy", "Time"], [["A", "0.91", "12s"], ["B", "0.87", "9s"]]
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


def _parse_happy(tmp_path: Path, monkeypatch) -> tuple[ParseArtifact, dict]:
    _enable_pymupdf(monkeypatch, tmp_path)
    seen: dict = {}
    payload = _pymupdf_payload_with_tables()

    def fake_run(engine, pdf_path, pages, python, extract_tables=False):
        seen["engine"] = engine
        seen["pages"] = pages
        seen["extract_tables"] = extract_tables
        return payload

    monkeypatch.setattr(sp, "_run_engine", fake_run)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    return artifact, seen


def _structured_block(kind, label, text, bbox, table=None, formula=None):
    return {
        "raw_index": 0,
        "label": label,
        "kind": kind,
        "text": text,
        "bbox": bbox,
        "captions": [],
        "table": table,
        "formula": formula,
    }


def _structured_payload(engine: str = "docling") -> dict:
    table = {
        "rows": [["H1", "H2"], ["1", "2"]],
        "cells": [
            {"text": "H1", "r0": 0, "c0": 0, "column_header": True},
            {"text": "H2", "r0": 0, "c0": 1, "column_header": True},
        ],
        "markdown": _table_md(["H1", "H2"], [["1", "2"]]),
    }
    return {
        "engine": engine,
        "version": "2.159.2" if engine == "docling" else "4.5.0",
        "mode": "structured",
        "pages": [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "bbox_space": "pt-top-left",
                "blocks": [
                    _structured_block(
                        "text", "section_header", "1. Introduction", [40, 60, 300, 80]
                    ),
                    _structured_block("text", "text", "Body text.", [40, 90, 500, 110]),
                    _structured_block(
                        "text", "table_caption", "Table 2: Results", [40, 130, 200, 145]
                    ),
                    _structured_block(
                        "table", "table", table["markdown"], [40, 150, 500, 220],
                        table=table,
                    ),
                    _structured_block(
                        "formula", "formula", "E = mc^2", [40, 240, 300, 260],
                        formula={"latex": "E = mc^2"},
                    ),
                ],
            }
        ],
        "errors": {},
        "elapsed_ms": 10,
        "peak_rss_mb": 100.0,
    }


def _decouple_counts() -> dict[str, int]:
    models = {
        "parse_artifacts": ParseArtifactRow,
        "tables": ParsedTable,
        "evidence_items": EvidenceItem,
        "retrieval_chunks": RetrievalChunk,
    }
    with SessionLocal() as session:
        return {
            name: int(session.scalar(select(func.count()).select_from(model)) or 0)
            for name, model in models.items()
        }


# ---------------------------------------------------------------------------
# 协议与工厂
# ---------------------------------------------------------------------------


def test_available_parsers_and_protocol() -> None:
    # W1-C3 注册 DOCX（契约 §1.4）
    assert available_parsers() == [
        "pymupdf",
        "docx",
        "ocr",
        "docling",
        "mineru",
        "vision",
    ]
    for name in available_parsers():
        parser = get_parser(name)
        assert isinstance(parser, Parser)
        assert parser.name == name
        assert parser.version


def test_get_parser_unknown_raises_parser_error() -> None:
    with pytest.raises(ParserError) as excinfo:
        get_parser("nope")
    assert excinfo.value.code == "unsupported_parser"
    assert "不支持的解析器" in excinfo.value.message


def test_parse_document_helper_dispatches_by_engine(tmp_path, monkeypatch) -> None:
    artifact, _ = _parse_happy(tmp_path, monkeypatch)
    assert artifact.parser == "pymupdf"
    # 同一入口切 vision → 占位 unavailable（不发起调用）
    result = parse_document(
        _doc(), str(tmp_path / "whatever.pdf"), ParseOptions(engine="vision")
    )
    assert result.parser == "vision"
    assert result.status == "unavailable"
    with pytest.raises(ParserError):
        parse_document(_doc(), "x.pdf", ParseOptions(engine="unknown"))


# ---------------------------------------------------------------------------
# PyMuPDF 主通道
# ---------------------------------------------------------------------------


def test_pymupdf_parse_artifact_shape(tmp_path, monkeypatch) -> None:
    artifact, seen = _parse_happy(tmp_path, monkeypatch)
    assert seen["engine"] == "pymupdf"
    assert seen["extract_tables"] is True
    assert isinstance(artifact, ParseArtifact)
    assert artifact.schema_version == "parse_artifact.v1"
    assert artifact.parser == "pymupdf"
    assert artifact.parser_version == "pymupdf-parser-1.0.0"
    assert artifact.mode == "text-layer"
    assert artifact.status == "ok"
    assert artifact.page_count == 2
    assert artifact.source_sha256 and len(artifact.source_sha256) == 64
    assert artifact.created_at and artifact.created_at.endswith("+00:00")
    assert artifact.warnings == []
    assert [p.page for p in artifact.pages] == [1, 2]
    # 表内文字块不再作为正文重复输出；表格块按 y 插回阅读顺序
    page1 = artifact.pages[0]
    assert [b["block_id"] for b in page1.blocks] == [
        "p0_b0",
        "p0_b1",
        "p0_b2",
        "p0_t0",
        "p0_b6",
        "p0_b7",
    ]
    assert [b["block_type"] for b in page1.blocks] == [
        "heading",
        "body",
        "caption",
        "table",
        "heading",
        "body",
    ]
    assert page1.blocks[0]["text"] == "1. Introduction"
    # 标题面包屑
    assert page1.blocks[0]["heading_path"] == ["1. Introduction"]
    assert page1.blocks[1]["heading_path"] == ["1. Introduction"]
    assert page1.blocks[3]["heading_path"] == ["1. Introduction"]
    assert page1.blocks[4]["heading_path"] == ["1. Introduction", "1.1 Background"]
    assert page1.blocks[5]["heading_path"] == ["1. Introduction", "1.1 Background"]
    assert artifact.pages[1].blocks[1]["heading_path"] == ["2. Methods"]
    # 结构
    structure = artifact.structure
    assert structure and structure["references"] is None
    assert [(h["text"], h["level"]) for h in structure["headings"]] == [
        ("1. Introduction", 2),
        ("1.1 Background", 3),
        ("2. Methods", 2),
    ]
    assert structure["headings"][1]["heading_path"] == [
        "1. Introduction",
        "1.1 Background",
    ]
    # 结构化 Markdown
    md = artifact.markdown or ""
    assert '<a id="page-1"></a>' in md
    assert '<a id="page-2"></a>' in md
    assert "## 1. Introduction" in md
    assert "### 1.1 Background" in md
    assert "## 2. Methods" in md
    assert "| Method | Accuracy | Time |" in md
    assert "Table 1: Experimental results" in md
    assert page1.markdown and "## 1. Introduction" in page1.markdown
    assert artifact.pages[1].markdown and "## 2. Methods" in artifact.pages[1].markdown


def test_pymupdf_table_extraction_and_caption_binding(tmp_path, monkeypatch) -> None:
    artifact, _ = _parse_happy(tmp_path, monkeypatch)
    page1 = artifact.pages[0]
    assert page1.tables == ["tbl:7:1"]
    draft = artifact.structure["tables"][0]
    assert draft["table_key"] == "tbl:7:1"
    assert draft["table_number"] == "1"
    assert draft["table_label"] == "Table 1"
    assert draft["caption"] == "Table 1: Experimental results"
    assert draft["caption_block_id"] == "p0_b2"
    assert draft["header_rows"] == [["Method", "Accuracy", "Time"]]
    assert draft["rows"] == [["A", "0.91", "12s"], ["B", "0.87", "9s"]]
    assert draft["n_rows"] == 2 and draft["n_cols"] == 3
    assert draft["source_channel"] == "text-layer"
    assert draft["evidence_status"] == "unverified"
    assert draft["quality"]["trust"] in ("structured_unverified", "suspect")
    assert draft["page"] == 1
    table_block = next(b for b in page1.blocks if b["block_type"] == "table")
    assert table_block["block_id"] == "p0_t0"
    assert table_block["table_key"] == "tbl:7:1"
    assert table_block["table_number"] == "1"
    assert table_block["caption_block_id"] == "p0_b2"
    assert "| A | 0.91 | 12s |" in table_block["text"]
    assert table_block["markdown_anchor"] == "p0_t0"
    assert '<a id="p0_t0"></a>' in (artifact.markdown or "")


def test_markdown_disabled_keeps_structure(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    monkeypatch.setattr(
        sp, "_run_engine", lambda *a: _pymupdf_payload_with_tables()
    )
    artifact = PyMuPDFParser().parse(
        _doc(), str(_pdf(tmp_path)), ParseOptions(markdown=False)
    )
    assert artifact.markdown is None
    assert all(p.markdown is None for p in artifact.pages)
    assert artifact.pages[0].blocks[0]["heading_path"] == ["1. Introduction"]
    assert artifact.structure["headings"]


def test_parse_does_not_write_decouple_tables(tmp_path, monkeypatch) -> None:
    before = _decouple_counts()
    _parse_happy(tmp_path, monkeypatch)
    after = _decouple_counts()
    assert after == before
    assert all(count == 0 for count in after.values())


def test_artifact_to_dict_json_roundtrip(tmp_path, monkeypatch) -> None:
    artifact, _ = _parse_happy(tmp_path, monkeypatch)
    data = artifact.to_dict()
    for key in (
        "document_id",
        "parser",
        "parser_version",
        "schema_version",
        "mode",
        "status",
        "page_count",
        "markdown",
        "pages",
        "structure",
        "warnings",
    ):
        assert key in data
    assert data["schema_version"] == "parse_artifact.v1"
    roundtrip = json.loads(json.dumps(data, ensure_ascii=False))
    assert roundtrip["pages"][0]["tables"] == ["tbl:7:1"]
    assert roundtrip["structure"]["tables"][0]["table_number"] == "1"


# ---------------------------------------------------------------------------
# 失败/降级路径
# ---------------------------------------------------------------------------


def test_missing_source_returns_error(tmp_path) -> None:
    artifact = PyMuPDFParser().parse(_doc(), str(tmp_path / "missing.pdf"))
    assert artifact.status == "error"
    assert artifact.page_count == 0
    assert artifact.pages == []
    assert artifact.markdown is None
    assert artifact.structure is None
    assert artifact.warnings and "源文件不存在" in artifact.warnings[0]


def test_stage1_unavailable_maps_to_unavailable(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)

    def fail_run(*_args, **_kwargs):
        raise sp._ParseFailure(
            "unavailable", "未找到 PyMuPDF 环境（engine/.venv 未安装）"
        )

    monkeypatch.setattr(sp, "_run_engine", fail_run)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.status == "unavailable"
    assert artifact.page_count == 0
    assert artifact.pages == []
    assert artifact.markdown is None
    assert any("未找到 PyMuPDF 环境" in w for w in artifact.warnings)


def test_stage1_unsupported_maps_to_unavailable(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    artifact = PyMuPDFParser().parse(
        _doc(), str(_pdf(tmp_path)), ParseOptions(pages=["x"])  # type: ignore[list-item]
    )
    assert artifact.status == "unavailable"
    assert artifact.pages == []
    assert any("pages" in w for w in artifact.warnings)


def test_parser_exception_returns_error(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(sp, "parse_document", boom)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.status == "error"
    assert artifact.pages == []
    assert any("解析器异常" in w and "boom" in w for w in artifact.warnings)


# ---------------------------------------------------------------------------
# OCR / Docling / MinerU / Vision 适配器
# ---------------------------------------------------------------------------


def _ocr_payload() -> dict:
    payload = _pymupdf_payload_with_tables()
    payload["mode"] = "ocr"
    payload["pages"] = [
        {
            "page": 1,
            "width": 595.0,
            "height": 842.0,
            "blocks": [_block("p0_b0", "扫描件识别文本", 100.0)],
            "tables": [],
        }
    ]
    return payload


def test_pymupdf_ocr_fallback_marks_ocr_and_warns(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    monkeypatch.setattr(sp, "_run_engine", lambda *a: _ocr_payload())
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.mode == "ocr"
    assert artifact.status == "ok"
    assert artifact.pages[0].blocks[0]["source_channel"] == "ocr"
    assert artifact.pages[0].blocks[0]["bbox"] is None
    assert any("OCR" in w and "错字" in w for w in artifact.warnings)


def test_ocr_parser_unavailable_on_text_layer(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    monkeypatch.setattr(
        sp, "_run_engine", lambda *a: _pymupdf_payload_with_tables()
    )
    artifact = OcrParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "ocr"
    assert artifact.status == "unavailable"
    assert artifact.pages == []
    assert any("无需 OCR" in w for w in artifact.warnings)


def test_ocr_parser_ok_on_scanned_pdf(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    monkeypatch.setattr(sp, "_run_engine", lambda *a: _ocr_payload())
    artifact = OcrParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "ocr"
    assert artifact.parser_version == "ocr-parser-1.0.0"
    assert artifact.mode == "ocr"
    assert artifact.status == "ok"
    assert artifact.page_count == 1
    assert artifact.pages[0].blocks[0]["source_channel"] == "ocr"
    assert any("OCR" in w for w in artifact.warnings)


def test_ocr_parser_stage1_failure_keeps_ocr_mode(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)

    def fail_run(*_args, **_kwargs):
        raise sp._ParseFailure(
            "unavailable", "未找到 PyMuPDF 环境（engine/.venv 未安装）"
        )

    monkeypatch.setattr(sp, "_run_engine", fail_run)
    artifact = OcrParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "ocr"
    assert artifact.status == "unavailable"
    assert artifact.mode == "ocr"
    assert artifact.pages == []


def test_vision_parser_placeholder_unavailable(tmp_path) -> None:
    artifact = VisionParser().parse(_doc(), str(tmp_path / "x.pdf"))
    assert artifact.parser == "vision"
    assert artifact.status == "unavailable"
    assert artifact.page_count == 0
    assert artifact.pages == []
    assert artifact.structure is None
    assert any("视觉解析适配器未接入" in w for w in artifact.warnings)


def test_docling_unavailable_when_switch_off(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("DOCWISE_STAGE1_STRUCTURED_PARSER", raising=False)
    artifact = DoclingParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "docling"
    assert artifact.mode == "structured"
    assert artifact.status == "unavailable"
    assert artifact.pages == []
    assert any("开关未开启" in w for w in artifact.warnings)


def test_docling_ok_structured_payload(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    exe = _fake_python(tmp_path)
    monkeypatch.setenv("DOCWISE_STAGE1_DOCLING_PYTHON", str(exe))
    payload = _structured_payload("docling")
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = DoclingParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "docling"
    assert artifact.parser_version == "docling-parser-1.0.0"
    assert artifact.mode == "structured"
    assert artifact.status == "ok"
    page1 = artifact.pages[0]
    assert [b["block_type"] for b in page1.blocks] == [
        "heading",
        "body",
        "caption",
        "table",
        "formula",
    ]
    assert page1.tables == ["tbl:7:2"]
    draft = artifact.structure["tables"][0]
    assert draft["table_number"] == "2"
    assert draft["table_label"] == "Table 2"
    assert draft["caption"] == "Table 2: Results"
    assert draft["caption_block_id"] == "p0_b2"
    assert draft["header_rows"] == [["H1", "H2"]]
    assert draft["rows"] == [["1", "2"]]
    assert draft["source_channel"] == "docling"
    assert draft["evidence_status"] == "unverified"
    assert page1.formulas and page1.formulas[0]["latex"] == "E = mc^2"
    formula_block = page1.blocks[-1]
    assert formula_block["block_type"] == "formula"
    assert formula_block["latex"] == "E = mc^2"
    assert formula_block["heading_path"] == ["1. Introduction"]
    md = artifact.markdown or ""
    assert "## 1. Introduction" in md
    assert "$$E = mc^2$$" in md
    assert "| H1 | H2 |" in md


def test_mineru_unavailable_without_interpreter(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    monkeypatch.delenv("DOCWISE_STAGE1_MINERU_PYTHON", raising=False)
    monkeypatch.delenv("DOCWISE_STAGE1_STRUCTURED_PARSER_MINERU_PYTHON", raising=False)
    artifact = MinerUParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "mineru"
    assert artifact.status == "unavailable"
    assert artifact.pages == []
    assert any("MinerU" in w for w in artifact.warnings)


# ---------------------------------------------------------------------------
# 标题层级与面包屑（纯函数）
# ---------------------------------------------------------------------------


def test_markdown_builder_heading_levels() -> None:
    assert heading_level("A Study of Chiral Measures", "title") == 1
    assert heading_level("1. Introduction", "heading") == 2
    assert heading_level("2.1 Methods", "heading") == 3
    assert heading_level("2.1.3 Detail", "heading") == 4
    assert heading_level("一、方法", "heading") == 2
    assert heading_level("（一）实验", "heading") == 3
    assert heading_level("A. Appendix", "heading") == 2
    assert heading_level("Abstract", "heading") == 2
    assert heading_level("1.2.3.4.5.6.7 Deep", "heading") == 6


def test_markdown_builder_heading_paths_and_title() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {
                    "block_id": "p0_b0",
                    "text": "A Study of X",
                    "block_type": "title",
                },
                {
                    "block_id": "p0_b1",
                    "text": "1. Introduction",
                    "block_type": "heading",
                },
                {"block_id": "p0_b2", "text": "Body one.", "block_type": "body"},
                {
                    "block_id": "p0_b3",
                    "text": "1.1 Background",
                    "block_type": "heading",
                },
                {"block_id": "p0_b4", "text": "Body two.", "block_type": "body"},
                {
                    "block_id": "p0_b5",
                    "text": "1.2 Related Work",
                    "block_type": "heading",
                },
                {
                    "block_id": "p0_b6",
                    "text": "2. Methods",
                    "block_type": "heading",
                },
            ],
        }
    ]
    headings = assign_heading_paths(pages)
    blocks = pages[0]["blocks"]
    assert blocks[0]["level"] == 1
    assert blocks[0]["heading_path"] == []
    assert blocks[1]["heading_path"] == ["1. Introduction"]
    assert blocks[2]["heading_path"] == ["1. Introduction"]
    assert blocks[3]["heading_path"] == ["1. Introduction", "1.1 Background"]
    assert blocks[4]["heading_path"] == ["1. Introduction", "1.1 Background"]
    assert blocks[5]["heading_path"] == ["1. Introduction", "1.2 Related Work"]
    assert blocks[6]["heading_path"] == ["2. Methods"]
    assert [h["text"] for h in headings] == [
        "A Study of X",
        "1. Introduction",
        "1.1 Background",
        "1.2 Related Work",
        "2. Methods",
    ]
    assert headings[0]["heading_path"] == []
    assert headings[0]["anchor"] == "p0_b0"
    assert blocks[2]["markdown_anchor"] == "page-1"


def test_markdown_builder_cross_page_breadcrumb() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {
                    "block_id": "p0_b0",
                    "text": "1. Introduction",
                    "block_type": "heading",
                },
            ],
        },
        {
            "page": 2,
            "blocks": [
                {
                    "block_id": "p1_b0",
                    "text": "Continuation body.",
                    "block_type": "body",
                },
            ],
        },
    ]
    assign_heading_paths(pages)
    assert pages[1]["blocks"][0]["heading_path"] == ["1. Introduction"]


def test_markdown_builder_render_page_and_document() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {
                    "block_id": "p0_b0",
                    "text": "1. Introduction",
                    "block_type": "heading",
                    "level": 2,
                    "markdown_anchor": "p0_b0",
                },
                {
                    "block_id": "p0_b1",
                    "text": "Body text.",
                    "block_type": "body",
                    "markdown_anchor": "page-1",
                },
                {
                    "block_id": "p0_t0",
                    "text": "| A | B |",
                    "block_type": "table",
                    "markdown": "| A | B |\n| --- | --- |\n| 1 | 2 |",
                    "markdown_anchor": "p0_t0",
                },
                {
                    "block_id": "p0_f0",
                    "text": "E = mc^2",
                    "block_type": "formula",
                    "latex": "E = mc^2",
                    "markdown_anchor": "page-1",
                },
            ],
        }
    ]
    md = render_page_markdown(pages[0])
    assert '<a id="p0_b0"></a>\n## 1. Introduction' in md
    assert "Body text." in md
    assert "| 1 | 2 |" in md
    assert "$$E = mc^2$$" in md
    full = render_document_markdown(pages)
    assert full.startswith('<a id="page-1"></a>')


# ---------------------------------------------------------------------------
# 表题解析与绑定
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Table E.5 Results", ("E.5", "Table E.5 Results", "Table E.5")),
        ("Tab. 2: x", ("2", "Tab. 2: x", "Tab. 2")),
        ("TABLE 1", ("1", "TABLE 1", "Table 1")),
        ("表 1 实验结果", ("1", "表 1 实验结果", "表 1")),
        ("表e.5", ("E.5", "表e.5", "表 E.5")),
    ],
)
def test_parse_table_caption_variants(text, expected) -> None:
    assert parse_table_caption(text) == expected


def test_parse_table_caption_rejects_non_captions() -> None:
    assert parse_table_caption("Figure 1: curve") is None
    assert parse_table_caption("Table shows the results") is None
    assert parse_table_caption("This is a body paragraph.") is None
    assert parse_table_caption("Table 1 " + "x" * 400) is None
    assert parse_table_caption("") is None


def test_parse_table_caption_parity_with_evidence_coverage() -> None:
    samples = [
        "Table E.5 Results",
        "Table 1: Experimental results",
        "Tab. 2: x",
        "TABLE 3",
        "表 1 实验结果",
        "表2",
        "Figure 1: curve",
        "Table shows the results",
    ]
    for text in samples:
        ours = parse_table_caption(text)
        theirs = ec.parse_table_caption(text)
        if theirs is None:
            assert ours is None, text
        else:
            assert ours is not None, text
            assert ours[0] == theirs[0]
            assert ours[1] == theirs[1]


def test_bind_table_captions_above_below_and_dedupe() -> None:
    blocks = [
        {
            "block_id": "p0_b0",
            "text": "Table 1: First",
            "block_type": "caption",
            "bbox": [60, 100, 200, 115],
        },
        {
            "block_id": "p0_b1",
            "text": "Table 2: Second",
            "block_type": "caption",
            "bbox": [60, 300, 200, 315],
        },
        {
            "block_id": "p0_b2",
            "text": "Table 3: Below",
            "block_type": "caption",
            "bbox": [60, 520, 200, 535],
        },
        {
            "block_id": "p0_b3",
            "text": "Figure 1: Not a table",
            "block_type": "caption",
            "bbox": [60, 600, 200, 615],
        },
    ]
    tables = [
        {"bbox": [60, 130, 400, 220]},
        {"bbox": [60, 330, 400, 420]},
        {"bbox": [60, 450, 400, 500]},
        {"bbox": [60, 650, 400, 700]},
    ]
    bindings = bind_table_captions(blocks, tables)
    assert bindings[0]["table_number"] == "1"
    assert bindings[0]["caption_block_id"] == "p0_b0"
    assert bindings[1]["table_number"] == "2"
    assert bindings[2]["table_number"] == "3"
    assert bindings[2]["caption_block_id"] == "p0_b2"
    assert bindings[3] is None

    # 两张表只有一个表题：只能绑给一张（不重复绑定）
    shared = [
        {"bbox": [60, 200, 400, 300]},
        {"bbox": [60, 340, 400, 440]},
    ]
    one_caption = [
        {
            "block_id": "p0_b0",
            "text": "Table 1: Only",
            "block_type": "caption",
            "bbox": [60, 100, 200, 115],
        }
    ]
    bound = bind_table_captions(one_caption, shared)
    assert bound[0]["table_number"] == "1"
    assert bound[1] is None

    # 无 bbox 的表格不瞎绑
    assert bind_table_captions(blocks, [{"bbox": None}]) == [None]


def test_table_key_for_fallback() -> None:
    assert table_key_for(7, 3, 2, "E.5") == "tbl:7:E.5"
    assert table_key_for(7, 3, 2, None) == "tbl:7:p3:2"


def test_split_header_rows_from_cells() -> None:
    rows = [["H1", "H2"], ["1", "2"], ["3", "4"]]
    cells = [
        {"text": "H1", "r0": 0, "column_header": True},
        {"text": "H2", "r0": 0, "column_header": True},
    ]
    header, data = split_header_rows(rows, cells)
    assert header == [["H1", "H2"]]
    assert data == [["1", "2"], ["3", "4"]]
    assert split_header_rows(rows, []) == ([], rows)
    assert split_header_rows([], cells) == ([], [])


def test_extract_tables_returns_contract_tables(tmp_path, monkeypatch) -> None:
    artifact, _ = _parse_happy(tmp_path, monkeypatch)
    tables = extract_tables(artifact, parse_artifact_id=99)
    assert len(tables) == 1
    table = tables[0]
    assert isinstance(table, Table)
    assert table.document_id == DOC_ID
    assert table.parse_artifact_id == 99
    assert table.table_key == "tbl:7:1"
    assert table.page == 1
    assert table.table_number == "1"
    assert table.table_label == "Table 1"
    assert table.caption == "Table 1: Experimental results"
    assert table.caption_block_id == "p0_b2"
    assert table.header_rows == [["Method", "Accuracy", "Time"]]
    assert table.rows == [["A", "0.91", "12s"], ["B", "0.87", "9s"]]
    assert table.n_rows == 2 and table.n_cols == 3
    assert table.markdown and "| Method | Accuracy | Time |" in table.markdown
    assert table.source_channel == "text-layer"
    assert table.evidence_status == "unverified"
    assert table.quality["trust"] in ("structured_unverified", "suspect")
    assert table.parent_table_key is None
    # 未持久化时 parse_artifact_id 用 0 占位（调用方持久化后应传真实主键）
    fallback = extract_tables(artifact)
    assert fallback[0].parse_artifact_id == 0


# ---------------------------------------------------------------------------
# structured_parser：extract_tables 开关（默认关闭，保持阶段1行为）
# ---------------------------------------------------------------------------


def test_structured_parser_extract_tables_opt_in(tmp_path, monkeypatch) -> None:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload_with_tables()
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)

    default_result = sp.parse_document(str(pdf))
    assert default_result["status"] == "ok"
    assert default_result["pages"][0]["tables"] == []
    texts = [b["text"] for b in default_result["pages"][0]["blocks"]]
    assert "Method Accuracy Time" in texts

    with_tables = sp.parse_document(str(pdf), extract_tables=True)
    page1 = with_tables["pages"][0]
    assert len(page1["tables"]) == 1
    table = page1["tables"][0]
    assert table["table_id"] == "p0_t0"
    assert table["header_rows"] == [["Method", "Accuracy", "Time"]]
    assert table["rows"] == [["A", "0.91", "12s"], ["B", "0.87", "9s"]]
    assert table["quality"]["trust"] in ("structured_unverified", "suspect")
    texts = [b["text"] for b in page1["blocks"]]
    assert "Method Accuracy Time" not in texts
    assert "A 0.91 12s" not in texts
    assert "Table 1: Experimental results" in texts
    assert "1. Introduction" in texts


def test_run_engine_passes_tables_flag_only_when_enabled(tmp_path, monkeypatch) -> None:
    pdf = _pdf(tmp_path)
    seen: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        seen.append(list(cmd))
        out_path = Path(cmd[cmd.index("--output") + 1])
        out_path.write_text(
            json.dumps(
                {
                    "engine": "pymupdf",
                    "version": "1.25.2",
                    "mode": "text-layer",
                    "pages": [],
                    "errors": {},
                    "elapsed_ms": 1,
                    "peak_rss_mb": 1.0,
                }
            ),
            encoding="utf-8",
        )

        class Proc:
            returncode = 0
            stdout = b""

        return Proc()

    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    sp._run_engine("pymupdf", pdf, None, "python")
    sp._run_engine("pymupdf", pdf, None, "python", True)
    assert "--tables" not in seen[0]
    assert "--tables" in seen[1] and "1" in seen[1]
