"""C-W4.5-1：已批 JSON 级可选字段 block_id / caption_of_node_id / column。

只改 JSON 节点输出（默认 null、不改 DB schema / ORM / contracts.py）：
- block_id：来源页块 id（稳定回溯 pages[].blocks / legacy_block_id）；
- caption_of_node_id：题注归属（显式 caption_of_block_id 优先，其次表题按 table_key）；
- column：双栏 provenance（仅双栏重排写入：左 0 / 右 1；通栏与单栏 null）。
"""

# ruff: noqa: E501 - 测试内联 XML / 长断言字符串

from __future__ import annotations

import io
import json
import zipfile

from test_weknora_c_w4_fixtures import FIXTURE_BUILDERS, _load

from app.decouple.contracts import Document, ParseOptions
from app.decouple.parsers import build_markdown_v2
from app.decouple.parsers.docx_parser import parse_docx_bytes
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.services import structured_parser as sp

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DOC_ID = 42
DOCUMENT = Document(document_id=DOC_ID, user_id=1, filename="t.docx")


# ---------------------------------------------------------------------------
# markdown_v2：字段默认值与题注归属
# ---------------------------------------------------------------------------


def test_markdown_v2_emits_block_id_and_null_defaults() -> None:
    built = build_markdown_v2(
        [
            {
                "page": 1,
                "blocks": [
                    {"block_id": "b1", "block_type": "title", "text": "T"},
                    {"block_type": "body", "text": "无 block_id 的块"},
                ],
            }
        ],
        document_id=9,
    )
    first, second = built["nodes"]
    assert first["block_id"] == "b1"
    assert first["caption_of_node_id"] is None
    assert first["column"] is None
    assert second["block_id"] is None
    assert second["caption_of_node_id"] is None
    assert second["column"] is None
    # JSON 可序列化（只多键，不改已有键）
    json.dumps(built["nodes"], ensure_ascii=False)


def test_markdown_v2_caption_of_node_id_table_and_explicit_figure() -> None:
    built = build_markdown_v2(
        [
            {
                "page": 1,
                "blocks": [
                    {"block_id": "fig", "block_type": "figure", "text": "[图片]"},
                    {
                        "block_id": "fcap",
                        "block_type": "caption",
                        "text": "Figure 1: 图注",
                        "caption_of_block_id": "fig",
                    },
                    {
                        "block_id": "tcap",
                        "block_type": "caption",
                        "text": "表 1 表题",
                        "table_key": "tbl:9:1",
                    },
                    {
                        "block_id": "tbl",
                        "block_type": "table",
                        "text": "| A |\n| --- |\n| 1 |",
                        "table_key": "tbl:9:1",
                    },
                ],
            }
        ],
        document_id=9,
    )
    nodes = {n["block_id"]: n for n in built["nodes"]}
    assert nodes["fcap"]["caption_of_node_id"] == nodes["fig"]["node_id"]
    assert nodes["tcap"]["caption_of_node_id"] == nodes["tbl"]["node_id"]
    assert nodes["fig"]["caption_of_node_id"] is None
    assert nodes["tbl"]["caption_of_node_id"] is None


def test_markdown_v2_caption_without_target_keeps_null() -> None:
    built = build_markdown_v2(
        [
            {
                "page": 1,
                "blocks": [
                    {
                        "block_id": "c1",
                        "block_type": "caption",
                        "text": "Figure 9: 孤立图注",
                    },
                    {
                        "block_id": "c2",
                        "block_type": "caption",
                        "text": "Table 9: 无表",
                        "table_key": "tbl:9:9",
                        "caption_of_block_id": "missing",
                    },
                ],
            }
        ],
        document_id=9,
    )
    assert all(n["caption_of_node_id"] is None for n in built["nodes"])


def test_markdown_v2_column_only_accepts_int() -> None:
    built = build_markdown_v2(
        [
            {
                "page": 1,
                "blocks": [
                    {"block_id": "a", "block_type": "body", "text": "左", "column": 0},
                    {"block_id": "b", "block_type": "body", "text": "右", "column": 1},
                    {"block_id": "c", "block_type": "body", "text": "通栏", "column": None},
                    {"block_id": "d", "block_type": "body", "text": "布尔", "column": True},
                ],
            }
        ],
        document_id=9,
    )
    cols = [n["column"] for n in built["nodes"]]
    assert cols == [0, 1, None, None]


# ---------------------------------------------------------------------------
# PyMuPDF 双栏：column provenance 贯穿 blocks → 节点
# ---------------------------------------------------------------------------


def _layout(x0, y0, x1, y1):
    return {
        "unit_h": 10.0,
        "bold": 0.0,
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1,
        "page_h": 842.0,
    }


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


def test_pymupdf_two_column_marks_column_and_nodes(tmp_path, monkeypatch) -> None:
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    blocks = [
        {"block_id": "p0_b0", "text": "通栏题名", "layout": _layout(40, 30, 555, 60)},
        {"block_id": "p0_b1", "text": "左栏第一段", "layout": _layout(40, 100, 280, 130)},
        {"block_id": "p0_b2", "text": "Right first", "layout": _layout(315, 100, 555, 130)},
        {"block_id": "p0_b3", "text": "左栏第二段", "layout": _layout(40, 140, 280, 170)},
        {"block_id": "p0_b4", "text": "Right second", "layout": _layout(315, 140, 555, 170)},
    ]
    payload = _pymupdf_payload(
        [{"page": 1, "width": 595.0, "height": 842.0, "blocks": blocks}]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf))
    page_blocks = result["pages"][0]["blocks"]
    assert [b["text"] for b in page_blocks] == [
        "通栏题名",
        "左栏第一段",
        "左栏第二段",
        "Right first",
        "Right second",
    ]
    assert page_blocks[0].get("column") is None
    assert [b.get("column") for b in page_blocks[1:]] == [0, 0, 1, 1]

    artifact = build_artifact_from_stage1(
        Document(document_id=DOC_ID, user_id=1, filename="x.pdf"),
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True}),
    )
    nodes = artifact.structure["nodes"]
    assert [n["column"] for n in nodes] == [None, 0, 0, 1, 1]
    assert [n["block_id"] for n in nodes] == [
        "p0_b0",
        "p0_b1",
        "p0_b3",
        "p0_b2",
        "p0_b4",
    ]
    assert all(n["caption_of_node_id"] is None for n in nodes)


def test_pymupdf_single_column_does_not_write_column(tmp_path, monkeypatch) -> None:
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    blocks = [
        {"block_id": "p0_b0", "text": "第一段", "layout": _layout(40, 100, 500, 130)},
        {"block_id": "p0_b1", "text": "第二段", "layout": _layout(40, 140, 500, 170)},
    ]
    payload = _pymupdf_payload(
        [{"page": 1, "width": 595.0, "height": 842.0, "blocks": blocks}]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf))
    assert all("column" not in b for b in result["pages"][0]["blocks"])
    artifact = build_artifact_from_stage1(
        Document(document_id=DOC_ID, user_id=1, filename="x.pdf"),
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True}),
    )
    assert all(n["column"] is None for n in artifact.structure["nodes"])


# ---------------------------------------------------------------------------
# DOCX：block_id 回溯 + 图注/表题 caption_of_node_id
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
        f'<w:document xmlns:w="{W_NS}" xmlns:a="{A_NS}" xmlns:r="{R_NS}">'
        f"<w:body>{body_inner}</w:body></w:document>"
    )


def _styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:styleId="Title">'
        '<w:name w:val="Title"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Caption">'
        '<w:name w:val="caption"/></w:style>'
        "</w:styles>"
    )


def _p(text: str, style: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    return f"<w:p>{ppr}<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def test_docx_nodes_have_block_id_and_caption_links() -> None:
    drawing = (
        "<w:p><w:r><w:drawing><a:blip r:embed=\"rId1\"/></w:drawing></w:r></w:p>"
    )
    table = (
        "<w:tbl>"
        "<w:tr><w:trPr><w:tblHeader/></w:trPr>"
        "<w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr><w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>2</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
    )
    body = (
        _p("Doc", "Title")
        + drawing
        + _p("Figure 1: 图注", "Caption")
        + _p("Table 1: 表题", "Caption")
        + table
    )
    data = _docx_bytes(
        {"word/document.xml": _doc_xml(body), "word/styles.xml": _styles_xml()}
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    blocks = artifact.pages[0].blocks
    nodes = artifact.structure["nodes"]
    assert [n["block_id"] for n in nodes] == [b["block_id"] for b in blocks]
    by_type = {}
    for n in nodes:
        by_type.setdefault(n["node_type"], []).append(n)
    figure_node = by_type["figure"][0]
    table_node = by_type["table"][0]
    captions = by_type["caption"]
    fig_cap = next(n for n in captions if n["text"].startswith("Figure 1:"))
    table_cap = next(n for n in captions if n["text"].startswith("Table 1:"))
    assert fig_cap["caption_of_node_id"] == figure_node["node_id"]
    assert table_cap["caption_of_node_id"] == table_node["node_id"]
    assert figure_node["caption_of_node_id"] is None
    assert all(n["column"] is None for n in nodes)


def test_docx_caption_before_figure_links_to_following_figure() -> None:
    drawing = (
        "<w:p><w:r><w:drawing><a:blip r:embed=\"rId1\"/></w:drawing></w:r></w:p>"
    )
    body = _p("Doc", "Title") + _p("Figure 2: 图上方题注", "Caption") + drawing
    data = _docx_bytes(
        {"word/document.xml": _doc_xml(body), "word/styles.xml": _styles_xml()}
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    nodes = artifact.structure["nodes"]
    figure_node = next(n for n in nodes if n["node_type"] == "figure")
    caption = next(n for n in nodes if n["node_type"] == "caption")
    assert caption["caption_of_node_id"] == figure_node["node_id"]


# ---------------------------------------------------------------------------
# fixture：7 个 W4.5 fixture + W2 样例均带新字段
# ---------------------------------------------------------------------------


def test_all_fixtures_have_new_optional_fields() -> None:
    names = list(FIXTURE_BUILDERS) + ["parse_artifact_v2_sample.json"]
    for name in names:
        data = _load(name)
        nodes = data["structure"]["nodes"]
        assert nodes, name
        for node in nodes:
            assert "block_id" in node, name
            assert "caption_of_node_id" in node, name
            assert "column" in node, name
            assert node["block_id"], f"{name}: 节点缺少 block_id 回溯"
            assert node["caption_of_node_id"] is None or isinstance(
                node["caption_of_node_id"], str
            )
            assert node["column"] in (None, 0, 1)


def test_fixture_caption_links_and_two_column_columns() -> None:
    captions = _load("parse_artifact_v2_captions_sample.json")
    by_block = {n["block_id"]: n for n in captions["structure"]["nodes"]}
    assert by_block["b5"]["caption_of_node_id"] == by_block["b4"]["node_id"]
    assert by_block["b7"]["caption_of_node_id"] == by_block["b8"]["node_id"]

    docx = _load("parse_artifact_v2_docx_sample.json")
    docx_nodes = docx["structure"]["nodes"]
    table_node = next(n for n in docx_nodes if n["node_type"] == "table")
    table_cap = next(
        n
        for n in docx_nodes
        if n["node_type"] == "caption" and n["text"].startswith("Table 1:")
    )
    assert table_cap["caption_of_node_id"] == table_node["node_id"]
    figure_cap = next(
        n
        for n in docx_nodes
        if n["node_type"] == "caption" and n["text"].startswith("Figure 1:")
    )
    assert figure_cap["caption_of_node_id"] is None  # 无图块可归属，不编造

    two_col = _load("parse_artifact_v2_two_column_sample.json")
    cols = [n["column"] for n in two_col["structure"]["nodes"]]
    assert cols == [None, 0, 0, 1, 1, 1]

    w2 = _load("parse_artifact_v2_sample.json")
    assert all(n["block_id"] for n in w2["structure"]["nodes"])
    assert all(n["column"] is None for n in w2["structure"]["nodes"])
    assert all(n["caption_of_node_id"] is None for n in w2["structure"]["nodes"])
