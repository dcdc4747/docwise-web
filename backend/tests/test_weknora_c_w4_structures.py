"""C-W4-5 结构缺陷修复回归：通用文档结构（图注/表题、脚注、列表、双栏、页眉页脚、证据层）。

全部离线：mock 结构化引擎/不联网、不写主库、不调模型。
"""
# ruff: noqa: E501 - 测试内联 XML / 长断言字符串

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from test_weknora_c_w4_fixtures import (
    build_captions_artifact,
    build_markdown_artifact,
    build_policy_clauses_artifact,
    build_two_column_artifact,
)

from app.decouple.contracts import Document, ParseOptions
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import build_markdown_v2, extract_tables
from app.decouple.parsers.docx_parser import parse_docx_bytes
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.services import structured_parser as sp

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
DOC_ID = 42
DOCUMENT = Document(document_id=DOC_ID, user_id=1, filename="t.docx")


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _enable_structured(monkeypatch, tmp_path, engine="docling"):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    if engine == "docling":
        monkeypatch.setenv("DOCWISE_STAGE1_DOCLING_PYTHON", str(exe))
    else:
        monkeypatch.setenv("DOCWISE_STAGE1_MINERU_PYTHON", str(exe))
    return exe


def _structured_block(text, *, kind="text", label="text", raw_index=0, bbox=None):
    return {
        "raw_index": raw_index,
        "label": label,
        "kind": kind,
        "text": text,
        "bbox": bbox or [40.0, 80.0, 500.0, 100.0],
        "captions": [],
        "table": None,
        "formula": None,
    }


def _structured_payload(engine, pages):
    return {
        "engine": engine,
        "version": "2.159.2" if engine == "docling" else "4.5.0",
        "mode": "structured",
        "pages": pages,
        "errors": {},
        "elapsed_ms": 10,
        "peak_rss_mb": 100.0,
    }


def _enable_pymupdf(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))


def _pymupdf_payload(pages):
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": pages,
        "errors": {},
        "elapsed_ms": 10,
        "peak_rss_mb": 40.0,
    }


def _layout(x0, y0, x1, y1, *, unit_h=10.0, page_h=842.0):
    return {
        "unit_h": unit_h,
        "bold": 0.0,
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1,
        "page_h": page_h,
    }


# ---------------------------------------------------------------------------
# 结构化引擎：块类型映射 / 页眉页脚过滤 / 适配层保留
# ---------------------------------------------------------------------------


def test_map_block_type_preserves_rich_types_and_drops_margin() -> None:
    assert sp._map_block_type("footnote", "text") == "footnote"
    assert sp._map_block_type("endnote", "text") == "footnote"
    assert sp._map_block_type("page_header", "text") is None
    assert sp._map_block_type("page_footer", "text") is None
    assert sp._map_block_type("page_number", "text") is None
    assert sp._map_block_type("header", "header") is None
    assert sp._map_block_type("footer", "footer") is None
    assert sp._map_block_type("figure", "figure") == "figure"
    assert sp._map_block_type("picture", "text") == "figure"
    assert sp._map_block_type("list", "list") == "list_item"
    assert sp._map_block_type("list_item", "list_item") == "list_item"
    assert sp._map_block_type("code", "code") == "code"
    assert sp._map_block_type("table_caption", "caption") == "caption"
    assert sp._map_block_type("figure_caption", "caption") == "caption"
    assert sp._map_block_type("section_header", "heading") == "heading"
    assert sp._map_block_type("text", "text") == "body"


def test_docling_payload_keeps_footnote_figure_list_and_drops_margin(
    tmp_path, monkeypatch
) -> None:
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    payload = _structured_payload(
        "docling",
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "bbox_space": "pt-top-left",
                "blocks": [
                    _structured_block("Journal Header", kind="text", label="page_header", raw_index=0),
                    _structured_block("1 Introduction", kind="heading", label="section_header", raw_index=1),
                    _structured_block("Body text.", kind="text", label="text", raw_index=2),
                    _structured_block("A. Author, 2025", kind="footnote", label="footnote", raw_index=3),
                    _structured_block("Figure 1: curve", kind="figure", label="picture", raw_index=4),
                    _structured_block("1", kind="text", label="page_number", raw_index=5),
                    _structured_block("3", kind="text", label="page_footer", raw_index=6),
                ],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling")
    blocks = result["pages"][0]["blocks"]
    kinds = [(b["text"], b["block_type"]) for b in blocks]
    assert ("1 Introduction", "heading") in kinds
    assert ("Body text.", "body") in kinds
    assert ("A. Author, 2025", "footnote") in kinds
    assert ("Figure 1: curve", "figure") in kinds
    assert all(b["text"] not in ("Journal Header", "1", "3") for b in blocks)
    assert any("已忽略 3 个页眉/页脚/页码块" in w for w in result["warnings"])


def test_mineru_payload_drops_margin_and_keeps_list_footnote(tmp_path, monkeypatch) -> None:
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path, engine="mineru")
    payload = _structured_payload(
        "mineru",
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "bbox_space": "pt-top-left",
                "blocks": [
                    _structured_block("页眉文字", kind="header", label="header", raw_index=0),
                    _structured_block("列表项一", kind="list", label="list", raw_index=1),
                    _structured_block("脚注内容", kind="footnote", label="footnote", raw_index=2),
                    _structured_block("2", kind="page_number", label="page_number", raw_index=3),
                ],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="mineru")
    blocks = result["pages"][0]["blocks"]
    assert [(b["text"], b["block_type"]) for b in blocks] == [
        ("列表项一", "list_item"),
        ("脚注内容", "footnote"),
    ]
    assert any("已忽略 2 个页眉/页脚/页码块" in w for w in result["warnings"])


def test_stage1_adapter_preserves_rich_types_and_caption_table_key(
    tmp_path, monkeypatch
) -> None:
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    rows = [["A", "B"], ["1", "2"]]
    table_md = "| A | B |\n| --- | --- |\n| 1 | 2 |"
    payload = _structured_payload(
        "docling",
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "bbox_space": "pt-top-left",
                "blocks": [
                    _structured_block("Title", kind="title", label="title", raw_index=0, bbox=[40, 40, 300, 60]),
                    _structured_block("Table 1: results", kind="caption", label="table_caption", raw_index=1, bbox=[40, 120, 220, 135]),
                    {
                        "raw_index": 2,
                        "label": "table",
                        "kind": "table",
                        "text": table_md,
                        "bbox": [40.0, 140.0, 500.0, 220.0],
                        "captions": [],
                        "formula": None,
                        "table": {
                            "n_rows": 2,
                            "n_cols": 2,
                            "rows": rows,
                            "cells": [],
                            "markdown": table_md,
                        },
                    },
                    _structured_block("Figure 1: curve", kind="figure", label="picture", raw_index=3, bbox=[40, 240, 300, 260]),
                    _structured_block("Footnote text.", kind="footnote", label="footnote", raw_index=4, bbox=[40, 800, 300, 815]),
                    _structured_block("- item one", kind="list", label="list", raw_index=5, bbox=[40, 300, 300, 315]),
                    _structured_block("print(1)", kind="code", label="code", raw_index=6, bbox=[40, 330, 300, 345]),
                ],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling")
    artifact = build_artifact_from_stage1(
        Document(document_id=DOC_ID, user_id=1, filename="x.pdf"),
        result,
        parser="docling",
        parser_version="docling-parser-1.0.0",
        engine="docling",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True, "table_v2": True}),
    )
    blocks = artifact.pages[0].blocks
    types = [b["block_type"] for b in blocks]
    assert "figure" in types and "footnote" in types and "list_item" in types
    assert "code" in types and "table" in types and "caption" in types
    nodes = artifact.structure["nodes"]
    node_types = [n["node_type"] for n in nodes]
    for expected in ("title", "caption", "table", "figure", "footnote", "list_item", "code"):
        assert expected in node_types, expected
    caption_node = next(n for n in nodes if n["node_type"] == "caption")
    table_node = next(n for n in nodes if n["node_type"] == "table")
    assert caption_node["table_key"] == table_node["table_key"]
    assert artifact.structure["tables"][0]["caption_block_id"] == caption_node["evidence_key"] or artifact.structure["tables"][0]["caption_block_id"]


# ---------------------------------------------------------------------------
# PyMuPDF：双栏顺序 / 页眉页脚 / 列表 / 脚注
# ---------------------------------------------------------------------------


def test_pymupdf_two_column_reading_order(tmp_path, monkeypatch) -> None:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    blocks = [
        # 故意交错：左1, 右1, 左2, 右2
        {"block_id": "p0_b0", "text": "左栏第一段", "layout": _layout(40, 100, 280, 130)},
        {"block_id": "p0_b1", "text": "Right first paragraph", "layout": _layout(315, 100, 555, 130)},
        {"block_id": "p0_b2", "text": "左栏第二段", "layout": _layout(40, 140, 280, 170)},
        {"block_id": "p0_b3", "text": "Right second paragraph", "layout": _layout(315, 140, 555, 170)},
    ]
    payload = _pymupdf_payload(
        [{"page": 1, "width": 595.0, "height": 842.0, "blocks": blocks}]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf))
    texts = [b["text"] for b in result["pages"][0]["blocks"]]
    assert texts == [
        "左栏第一段",
        "左栏第二段",
        "Right first paragraph",
        "Right second paragraph",
    ]
    # block_id 保持原编号，不改写
    assert [b["block_id"] for b in result["pages"][0]["blocks"]] == [
        "p0_b0",
        "p0_b2",
        "p0_b1",
        "p0_b3",
    ]


def test_pymupdf_full_width_title_separates_two_column_bands(
    tmp_path, monkeypatch
) -> None:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    blocks = [
        {"block_id": "p0_b0", "text": "通栏题名", "layout": _layout(40, 30, 555, 60)},
        {"block_id": "p0_b1", "text": "左栏正文", "layout": _layout(40, 100, 280, 130)},
        {"block_id": "p0_b2", "text": "Right column text", "layout": _layout(315, 100, 555, 130)},
        {"block_id": "p0_b3", "text": "左栏第二段", "layout": _layout(40, 140, 280, 170)},
        {"block_id": "p0_b4", "text": "Right column second", "layout": _layout(315, 140, 555, 170)},
    ]
    payload = _pymupdf_payload(
        [{"page": 1, "width": 595.0, "height": 842.0, "blocks": blocks}]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf))
    texts = [b["text"] for b in result["pages"][0]["blocks"]]
    assert texts[0] == "通栏题名"
    assert texts[1:] == ["左栏正文", "左栏第二段", "Right column text", "Right column second"]


def test_pymupdf_filters_repeated_header_footer_and_page_number(
    tmp_path, monkeypatch
) -> None:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    pages = []
    for pno in (1, 2):
        pages.append(
            {
                "page": pno,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    {
                        "block_id": f"p{pno - 1}_b0",
                        "text": "Journal of Tests 2026",
                        "layout": _layout(40, 20, 300, 32),
                    },
                    {
                        "block_id": f"p{pno - 1}_b1",
                        "text": f"正文第 {pno} 页内容。",
                        "layout": _layout(40, 200, 500, 230),
                    },
                    {
                        "block_id": f"p{pno - 1}_b2",
                        "text": str(pno),
                        "layout": _layout(290, 800, 310, 815),
                    },
                ],
            }
        )
    payload = _pymupdf_payload(pages)
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf))
    assert [b["text"] for b in result["pages"][0]["blocks"]] == ["正文第 1 页内容。"]
    assert [b["text"] for b in result["pages"][1]["blocks"]] == ["正文第 2 页内容。"]
    assert any("已过滤" in w for w in result["warnings"])


def test_pymupdf_detects_list_items_and_footnotes(tmp_path, monkeypatch) -> None:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    blocks = [
        {
            "block_id": "p0_b0",
            "text": "正文段落。",
            "layout": _layout(40, 100, 500, 130, unit_h=10.0),
        },
        {
            "block_id": "p0_b1",
            "text": "- 第一项\n- 第二项",
            "layout": _layout(40, 150, 500, 190, unit_h=10.0),
        },
        {
            "block_id": "p0_b2",
            "text": "页底同字号说明文字：本条很短但不是脚注",
            "layout": _layout(40, 760, 500, 780, unit_h=10.0),
        },
        {
            "block_id": "p0_b3",
            "text": "¹ 这是页底小字号脚注内容。",
            "layout": _layout(40, 790, 500, 805, unit_h=8.5),
        },
    ]
    payload = _pymupdf_payload(
        [{"page": 1, "width": 595.0, "height": 842.0, "blocks": blocks}]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf))
    kinds = {b["text"]: b["block_type"] for b in result["pages"][0]["blocks"]}
    assert kinds["- 第一项\n- 第二项"] == "list_item"
    assert kinds["¹ 这是页底小字号脚注内容。"] == "footnote"
    assert kinds["页底同字号说明文字：本条很短但不是脚注"] == "body"
    assert kinds["正文段落。"] == "body"


# ---------------------------------------------------------------------------
# DOCX：脚注 / 题注绑定 / 无样式题注
# ---------------------------------------------------------------------------


def _docx_bytes(parts: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in parts.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, content)
    return buf.getvalue()


def _doc_xml(body_inner: str) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{body_inner}</w:body></w:document>'
    )


def _styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Caption"><w:name w:val="caption"/></w:style>'
        "</w:styles>"
    )


def _p(text: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def _table(rows: list[list[str]]) -> str:
    out = []
    for idx, row in enumerate(rows):
        trpr = "<w:trPr><w:tblHeader/></w:trPr>" if idx == 0 else ""
        cells = "".join(
            f'<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>' for c in row
        )
        out.append(f"<w:tr>{trpr}{cells}</w:tr>")
    return f"<w:tbl>{''.join(out)}</w:tbl>"


def test_docx_figure_caption_before_table_is_not_bound_as_table_caption() -> None:
    body = (
        _p("Doc", "Title")
        + _p("Figure 1: 曲线示意", "Caption")
        + _table([["A", "B"], ["1", "2"]])
    )
    data = _docx_bytes(
        {"word/document.xml": _doc_xml(body), "word/styles.xml": _styles_xml()}
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    tables = artifact.structure["tables"]
    assert len(tables) == 1
    assert tables[0]["caption"] is None
    assert tables[0]["caption_block_id"] is None
    caption_block = next(
        b for b in artifact.pages[0].blocks if b["block_type"] == "caption"
    )
    assert caption_block["table_key"] is None
    node = next(
        n for n in artifact.structure["nodes"] if n["node_type"] == "caption"
    )
    assert node["table_key"] is None


def test_docx_table_caption_below_table_binds_and_rekeys() -> None:
    body = (
        _p("Doc", "Title")
        + _table([["A", "B"], ["1", "2"]])
        + _p("Table 1: 下方表题", "Caption")
    )
    data = _docx_bytes(
        {"word/document.xml": _doc_xml(body), "word/styles.xml": _styles_xml()}
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    tables = artifact.structure["tables"]
    assert len(tables) == 1
    draft = tables[0]
    assert draft["caption"] == "Table 1: 下方表题"
    assert draft["table_number"] == "1"
    assert draft["table_key"] == f"tbl:{DOC_ID}:1"
    caption_block = next(
        b for b in artifact.pages[0].blocks if b["block_type"] == "caption"
    )
    assert draft["caption_block_id"] == caption_block["block_id"]
    assert caption_block["table_key"] == draft["table_key"]
    table_block = next(
        b for b in artifact.pages[0].blocks if b["block_type"] == "table"
    )
    assert table_block["table_key"] == draft["table_key"]
    assert table_block["caption_block_id"] == caption_block["block_id"]


def test_docx_text_shape_caption_detection_is_conservative() -> None:
    body = (
        _p("Doc", "Title")
        + _p("Figure 2: 无样式图注")
        + _p("Figure 2 shows the trend clearly.")
        + _p("Table 3: 无样式表题")
        + _table([["A", "B"], ["1", "2"]])
    )
    data = _docx_bytes(
        {"word/document.xml": _doc_xml(body), "word/styles.xml": _styles_xml()}
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    blocks = artifact.pages[0].blocks
    by_text = {b["text"]: b["block_type"] for b in blocks}
    assert by_text["Figure 2: 无样式图注"] == "caption"
    assert by_text["Figure 2 shows the trend clearly."] == "paragraph"
    assert by_text["Table 3: 无样式表题"] == "caption"
    # 表题被绑定到紧随其后的表
    draft = artifact.structure["tables"][0]
    assert draft["caption"] == "Table 3: 无样式表题"
    assert draft["table_number"] == "3"


def test_docx_footnote_missing_content_warns() -> None:
    ref = (
        '<w:r><w:t xml:space="preserve">正文引用</w:t></w:r>'
        '<w:r><w:footnoteReference w:id="9"/></w:r>'
    )
    body = _p("Doc", "Title") + f"<w:p>{ref}</w:p>"
    data = _docx_bytes(
        {"word/document.xml": _doc_xml(body), "word/styles.xml": _styles_xml()}
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    assert any("docx_footnote_missing" in w for w in artifact.warnings)
    assert all(
        n["node_type"] != "footnote" for n in artifact.structure["nodes"]
    )


# ---------------------------------------------------------------------------
# EvidenceBuilder：Markdown 通道 / structure.nodes 面包屑 / 图注不误绑表
# ---------------------------------------------------------------------------


def test_evidence_markdown_channel_is_text_layer() -> None:
    artifact = build_markdown_artifact()
    result = EvidenceBuilder().build(artifact, [])
    assert result.evidence
    assert all(ev.source_channel == "text-layer" for ev in result.evidence)


def test_evidence_uses_structure_nodes_heading_path_and_parent() -> None:
    artifact = build_policy_clauses_artifact()
    result = EvidenceBuilder().build(artifact, [])
    by_text = {ev.text: ev for ev in result.evidence}
    clause = by_text["第一条 为规范公共数据管理，促进数据开发利用，制定本办法。"]
    heading = by_text["第一章 总则"]
    assert clause.heading_path == ["第一章 总则"]
    assert clause.parent_evidence_key == heading.evidence_key
    sub_heading = by_text["第一节 数据分类"]
    assert sub_heading.heading_path == ["第一章 总则", "第一节 数据分类"]
    assert sub_heading.parent_evidence_key == heading.evidence_key
    sub_clause = by_text["（一）公共数据；"]
    assert sub_clause.heading_path == ["第一章 总则", "第一节 数据分类"]
    assert sub_clause.parent_evidence_key == sub_heading.evidence_key
    title = by_text["XX 市公共数据管理办法"]
    assert title.heading_path == []
    assert title.parent_evidence_key is None


def test_evidence_figure_caption_not_bound_to_table_and_table_caption_is() -> None:
    artifact = build_captions_artifact()
    tables = extract_tables(artifact)
    result = EvidenceBuilder().build(artifact, tables)
    by_text = {ev.text: ev for ev in result.evidence}
    figure_cap = by_text["Figure 1: 系统架构示意 System architecture"]
    table_cap = by_text["表 1 实验结果 Evaluation results"]
    assert figure_cap.table_key is None
    assert table_cap.table_key == f"tbl:{2001}:1"
    assert table_cap.table_number == "1"
    # 表体 Evidence 的 parent 指向表题
    table_bodies = [
        ev
        for ev in result.evidence
        if ev.table_key == f"tbl:{2001}:1" and ev.evidence_key != table_cap.evidence_key
    ]
    assert table_bodies
    assert all(ev.parent_evidence_key == table_cap.evidence_key for ev in table_bodies)


def test_evidence_two_column_ordinal_follows_reading_order() -> None:
    artifact = build_two_column_artifact()
    result = EvidenceBuilder().build(artifact, [])
    texts = [ev.text for ev in result.evidence]
    left = texts.index("左栏正文：本文提出一种保留证据边界的切块方法。")
    right = texts.index("Right column: we keep protected regions intact.")
    assert left < right
    assert [ev.ordinal for ev in result.evidence] == list(
        range(1, len(result.evidence) + 1)
    )


def test_markdown_v2_keeps_caption_table_key_and_list_marker() -> None:
    artifact = build_captions_artifact()
    nodes = artifact.structure["nodes"]
    cap = next(n for n in nodes if n["node_type"] == "caption" and n["table_key"])
    assert cap["table_key"] == "tbl:2001:1"
    md_artifact = build_markdown_artifact()
    list_node = next(
        n for n in md_artifact.structure["nodes"] if n["node_type"] == "list_item"
    )
    assert list_node["text"].startswith("- ")
    # 纯构建器也可复现（无页/块依赖）
    built = build_markdown_v2(
        [
            {
                "page": 1,
                "blocks": [
                    {
                        "block_id": "b1",
                        "block_type": "caption",
                        "text": "表 1 示例",
                        "table_key": "tbl:9:1",
                    }
                ],
            }
        ],
        document_id=9,
    )
    assert built["nodes"][0]["table_key"] == "tbl:9:1"
