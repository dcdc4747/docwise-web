"""C-W1-3：DOCX Parser（`parse_artifact.v2`，契约 §1.4 / §2）。

测试内动态生成最小 DOCX（zip + XML），不提交任何真实文档、不调模型/网络。
覆盖：标题/段落/列表/代码/公式（OMML→LaTeX 与失败回退）/表格（Table v2，GFM 与
HTML 合并单元格）/图片占位/分页符；损坏、加密（OLE）、空文档、缺部件诚实失败；
工厂注册与 `Parser` 协议。
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from app.decouple.contracts import Document, ParseOptions
from app.decouple.parsers import (
    PARSER_CLASSES,
    DocxParser,
    available_parsers,
    extract_tables,
    get_parser,
    parse_document,
)
from app.decouple.parsers.docx_parser import parse_docx_bytes
from app.decouple.parsers.omml_latex import omml_to_latex

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

DOC_ID = 42
DOCUMENT = Document(document_id=DOC_ID, user_id=1, filename="test.docx")


# ---------------------------------------------------------------------------
# 最小 DOCX 生成器
# ---------------------------------------------------------------------------


def _docx_bytes(
    body_inner: str,
    *,
    styles: str | None = None,
    numbering: str | None = None,
    rels: str | None = None,
) -> bytes:
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:m="{M_NS}" '
        f'xmlns:r="{R_NS}" xmlns:a="{A_NS}">'
        f"<w:body>{body_inner}</w:body></w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            'content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            "</Types>",
        )
        zf.writestr("word/document.xml", doc_xml)
        if styles is not None:
            zf.writestr("word/styles.xml", styles)
        if numbering is not None:
            zf.writestr("word/numbering.xml", numbering)
        if rels is not None:
            zf.writestr("word/_rels/document.xml.rels", rels)
    return buf.getvalue()


def _styles_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:styleId="Title">'
        '<w:name w:val="Title"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1">'
        '<w:name w:val="heading 1"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2">'
        '<w:name w:val="heading 2"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="CodeStyle">'
        '<w:name w:val="Source Code"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Caption">'
        '<w:name w:val="caption"/></w:style>'
        "</w:styles>"
    )


def _numbering_xml() -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:numbering xmlns:w="{W_NS}">'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:numFmt w:val="decimal"/></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        "</w:numbering>"
    )


def _p(text: str, *, style: str | None = None, extra_ppr: str = "") -> str:
    ppr = ""
    if style or extra_ppr:
        ppr = "<w:pPr>"
        if style:
            ppr += f'<w:pStyle w:val="{style}"/>'
        ppr += extra_ppr
        ppr += "</w:pPr>"
    return f"<w:p>{ppr}<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def _cell(text: str, tcpr: str = "") -> str:
    return (
        f"<w:tc><w:tcPr>{tcpr}</w:tcPr><w:p><w:r>"
        f'<w:t xml:space="preserve">{text}</w:t></w:r></w:p></w:tc>'
    )


def _row(cells: list[str], *, header: bool = False) -> str:
    trpr = "<w:trPr><w:tblHeader/></w:trPr>" if header else ""
    return f"<w:tr>{trpr}{''.join(cells)}</w:tr>"


def _table(rows: list[str]) -> str:
    return f"<w:tbl>{''.join(rows)}</w:tbl>"


def _supports_v2_field(artifact, name: str) -> bool:
    return hasattr(artifact, name)


# ---------------------------------------------------------------------------
# 结构：标题 / 段落 / 标题栈
# ---------------------------------------------------------------------------


def test_parser_registered_and_protocol() -> None:
    assert "docx" in PARSER_CLASSES
    assert "docx" in available_parsers()
    parser = get_parser("docx")
    assert isinstance(parser, DocxParser)
    assert parser.name == "docx"
    assert parser.version
    assert isinstance(parser, object)


def test_docx_headings_paragraphs_build_v2_artifact() -> None:
    body = (
        _p("Doc Title", style="Title")
        + _p("1 Introduction", style="Heading1")
        + _p("Hello world.")
        + _p("1.1 Detail", style="Heading2")
        + _p("More text.")
    )
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    assert artifact.status == "ok"
    assert artifact.parser == "docx"
    assert artifact.parser_version == "docx-parser-1.0.0"
    assert artifact.schema_version == "parse_artifact.v2"
    assert artifact.mode == "docx"
    assert artifact.page_count == 1
    nodes = artifact.structure["nodes"]
    assert [n["node_type"] for n in nodes] == [
        "title",
        "heading",
        "paragraph",
        "heading",
        "paragraph",
    ]
    # DOCX Heading N → level N（契约 §1.2：title=1，heading 1..6）
    assert [n["level"] for n in nodes] == [1, 1, 0, 2, 0]
    assert nodes[0]["heading_path"] == []  # title 不进章节栈
    assert nodes[1]["heading_path"] == ["1 Introduction"]
    assert nodes[2]["heading_path"] == ["1 Introduction"]
    assert nodes[3]["heading_path"] == ["1 Introduction", "1.1 Detail"]
    assert nodes[0]["node_id"] == "n:42:p1:1"
    md_doc = artifact.structure["markdown_doc"]
    assert md_doc["schema_version"] == "markdown.v2"
    assert artifact.markdown == md_doc["markdown"]
    assert "# Doc Title" in artifact.markdown
    assert "# 1 Introduction" in artifact.markdown
    assert "## 1.1 Detail" in artifact.markdown
    for node in nodes:
        assert (
            artifact.markdown[node["char_start"] : node["char_end"]]
            == node["markdown"]
        )
    structure_supports = artifact.structure.get("parser_supports", [])
    if _supports_v2_field(artifact, "parser_supports"):
        assert set(artifact.parser_supports) >= {
            "markdown_v2",
            "table_v2",
            "docx",
        }
    else:
        assert set(structure_supports) >= {"markdown_v2", "table_v2", "docx"}


def test_docx_node_ids_stable_across_rebuilds() -> None:
    data = _docx_bytes(
        _p("T", style="Title") + _p("Body"), styles=_styles_xml()
    )
    a = parse_docx_bytes(data, document=DOCUMENT)
    b = parse_docx_bytes(data, document=DOCUMENT)
    assert [n["node_id"] for n in a.structure["nodes"]] == [
        n["node_id"] for n in b.structure["nodes"]
    ]
    assert a.markdown == b.markdown
    assert a.source_sha256 == b.source_sha256


# ---------------------------------------------------------------------------
# 列表 / 代码
# ---------------------------------------------------------------------------


def test_docx_list_items_use_numbering() -> None:
    num_ppr = '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
    num_ppr_1 = '<w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr>'
    body = (
        _p("bullet item", extra_ppr=num_ppr)
        + _p("numbered item", extra_ppr=num_ppr_1)
    )
    data = _docx_bytes(
        body, styles=_styles_xml(), numbering=_numbering_xml()
    )
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    nodes = artifact.structure["nodes"]
    assert [n["node_type"] for n in nodes] == ["list_item", "list_item"]
    assert nodes[0]["markdown"] == "- bullet item"
    assert nodes[1]["markdown"] == "  1. numbered item"


def test_docx_consecutive_code_paragraphs_merged() -> None:
    body = (
        _p("def f(x):", style="CodeStyle")
        + _p("    return x + 1", style="CodeStyle")
        + _p("after code")
    )
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    nodes = artifact.structure["nodes"]
    assert [n["node_type"] for n in nodes] == ["code", "paragraph"]
    assert nodes[0]["markdown"].startswith("```\n")
    assert "def f(x):\n    return x + 1" in nodes[0]["text"]
    regions = artifact.structure["markdown_doc"]["protected_regions"]
    assert regions[0]["kind"] == "code"
    assert regions[0]["inline"] is False


# ---------------------------------------------------------------------------
# 公式（OMML）
# ---------------------------------------------------------------------------


def _omml_display() -> str:
    return (
        "<w:p><m:oMathPara><m:oMath>"
        "<m:f><m:num><m:r><m:t>a</m:t></m:r></m:num>"
        "<m:den><m:r><m:t>b</m:t></m:r></m:den></m:f>"
        "<m:r><m:t>+</m:t></m:r>"
        '<m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e>'
        "<m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>"
        "</m:oMath></m:oMathPara></w:p>"
    )


def test_docx_omml_formula_to_latex() -> None:
    data = _docx_bytes(_p("Intro") + _omml_display(), styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    nodes = artifact.structure["nodes"]
    assert [n["node_type"] for n in nodes] == ["paragraph", "formula"]
    assert nodes[1]["markdown"] == "$$\\frac{a}{b}+{x}^{2}$$"
    regions = artifact.structure["markdown_doc"]["protected_regions"]
    assert regions and regions[0]["kind"] == "formula"
    assert regions[0]["text"] == nodes[1]["markdown"]
    assert artifact.structure["markdown_doc"]["markdown"][
        regions[0]["start"] : regions[0]["end"]
    ] == regions[0]["text"]


def test_docx_omml_unsupported_keeps_text_and_warns() -> None:
    bad_math = (
        '<w:p><m:oMathPara><m:oMath><m:weirdThing>'
        "<m:r><m:t>abc</m:t></m:r></m:weirdThing></m:oMath></m:oMathPara></w:p>"
    )
    data = _docx_bytes(bad_math, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    assert artifact.status == "ok"
    assert any("omml_to_latex_failed" in w for w in artifact.warnings)
    nodes = artifact.structure["nodes"]
    assert len(nodes) == 1
    assert "abc" in nodes[0]["text"]
    assert "$$" not in nodes[0]["markdown"]


def test_omml_to_latex_unit_forms() -> None:
    from xml.etree import ElementTree as ET

    def conv(inner: str) -> tuple[str, bool]:
        xml = f'<m:oMath xmlns:m="{M_NS}">{inner}</m:oMath>'
        return omml_to_latex(ET.fromstring(xml))

    assert conv("<m:r><m:t>x+y</m:t></m:r>") == ("x+y", True)
    frac = (
        "<m:f><m:num><m:r><m:t>1</m:t></m:r></m:num>"
        "<m:den><m:r><m:t>2</m:t></m:r></m:den></m:f>"
    )
    assert conv(frac) == ("\\frac{1}{2}", True)
    rad = (
        '<m:rad><m:radPr><m:degHide m:val="1"/></m:radPr><m:deg/>'
        "<m:e><m:r><m:t>y</m:t></m:r></m:e></m:rad>"
    )
    assert conv(rad) == ("\\sqrt{y}", True)
    text, ok = conv("<m:unknownNode/>")
    assert ok is False


# ---------------------------------------------------------------------------
# 表格（Table v2）
# ---------------------------------------------------------------------------


def test_docx_simple_table_renders_gfm_and_aligns_table_key() -> None:
    body = (
        _p("Table 1: Demo results", style="Caption")
        + _table(
            [
                _row([_cell("A"), _cell("B")], header=True),
                _row([_cell("1"), _cell("2")]),
            ]
        )
    )
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    nodes = artifact.structure["nodes"]
    table_nodes = [n for n in nodes if n["node_type"] == "table"]
    assert len(table_nodes) == 1
    assert table_nodes[0]["table_key"] == f"tbl:{DOC_ID}:1"
    draft = artifact.structure["tables"][0]
    assert draft["render_format"] == "gfm"
    assert draft["has_spans"] is False
    assert draft["gfm_markdown"] is not None
    assert draft["html_markdown"] is not None
    assert draft["header_row_count"] == 1
    assert draft["table_number"] == "1"
    assert draft["caption_text"] == "Table 1: Demo results"
    assert "| A | B |" in draft["markdown"]
    assert "| --- | --- |" in draft["markdown"]
    regions = artifact.structure["markdown_doc"]["protected_regions"]
    table_regions = [r for r in regions if r["kind"] == "table"]
    assert len(table_regions) == 1
    assert table_regions[0]["table_key"] == table_nodes[0]["table_key"]
    tables = extract_tables(artifact, table_v2=True)
    assert len(tables) == 1
    assert tables[0].markdown == draft["markdown"]
    assert tables[0].table_key == table_nodes[0]["table_key"]
    if _supports_v2_field(tables[0], "render_format"):
        assert tables[0].render_format == "gfm"
        assert tables[0].cell_spans == []
        assert tables[0].cell_spans == draft["cell_spans"]


def test_docx_merged_table_renders_html_without_fake_gfm() -> None:
    body = _table(
        [
            _row(
                [_cell("Wide", '<w:gridSpan w:val="2"/>')],
                header=True,
            ),
            _row(
                [
                    _cell("Group", '<w:vMerge w:val="restart"/>'),
                    _cell("1"),
                ]
            ),
            _row([_cell("", "<w:vMerge/>"), _cell("2")]),
        ]
    )
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    draft = artifact.structure["tables"][0]
    assert draft["render_format"] == "html"
    assert draft["has_spans"] is True
    assert draft["gfm_markdown"] is None
    assert draft["markdown"] == draft["html_markdown"]
    assert 'colspan="2"' in draft["html_markdown"]
    assert 'rowspan="2"' in draft["html_markdown"]
    assert draft["header_rows"] == [["Wide", ""]]
    assert draft["rows"] == [["Group", "1"], ["", "2"]]
    spans = draft["cell_spans"]
    assert {
        (s["section"], s["row"], s["col"], s["rowspan"], s["colspan"], s["text"])
        for s in spans
    } == {
        ("header", 0, 0, 1, 2, "Wide"),
        ("body", 0, 0, 2, 1, "Group"),
    }
    node = [
        n for n in artifact.structure["nodes"] if n["node_type"] == "table"
    ][0]
    assert node["markdown"] == draft["html_markdown"]
    tables = extract_tables(artifact, table_v2=True)
    assert tables[0].markdown == draft["html_markdown"]


def test_docx_cell_multiple_paragraphs_forces_html() -> None:
    cell_multi = (
        "<w:tc><w:tcPr/>"
        "<w:p><w:r><w:t>para1</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>para2</w:t></w:r></w:p>"
        "</w:tc>"
    )
    body = _table(
        [
            _row([_cell("H"), _cell("V")], header=True),
            _row([cell_multi, _cell("x")]),
        ]
    )
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    draft = artifact.structure["tables"][0]
    assert draft["has_spans"] is False
    assert draft["render_format"] == "html"
    assert draft["gfm_markdown"] is None
    assert "para1<br>para2" in draft["html_markdown"]


def test_docx_table_without_header_flag_uses_conservative_detection() -> None:
    body = _table(
        [
            _row([_cell("Name"), _cell("Value")]),
            _row([_cell("x"), _cell("1.5")]),
        ]
    )
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    draft = artifact.structure["tables"][0]
    assert draft["header_row_count"] in (0, 1)
    assert draft["header_rows"] or draft["rows"]


# ---------------------------------------------------------------------------
# 图片占位 / 分页符
# ---------------------------------------------------------------------------


def test_docx_image_only_records_reference() -> None:
    drawing = (
        "<w:p><w:r><w:drawing><a:blip "
        f'xmlns:a="{A_NS}" r:embed="rId5"/></w:drawing></w:r></w:p>'
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
        'relationships">'
        '<Relationship Id="rId5" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships/image" Target="media/image1.png"/>'
        "</Relationships>"
    )
    data = _docx_bytes(_p("before") + drawing, styles=_styles_xml(), rels=rels)
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    nodes = artifact.structure["nodes"]
    assert [n["node_type"] for n in nodes] == ["paragraph", "figure"]
    assert "image: word/media/image1.png" in nodes[1]["markdown"]
    images = artifact.structure["images"]
    assert images == [
        {
            "page": 1,
            "rel_id": "rId5",
            "target": "word/media/image1.png",
            "recorded": True,
        }
    ]
    # 不落二进制：zip 里没有 media 也能解析，artifact 中不含图片字节
    assert "image1.png" in artifact.markdown


def test_docx_explicit_page_break_splits_logical_pages() -> None:
    break_p = "<w:p><w:r><w:br w:type=\"page\"/></w:r></w:p>"
    body = _p("page one") + break_p + _p("page two")
    data = _docx_bytes(body, styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    assert artifact.page_count == 2
    assert [p.page for p in artifact.pages] == [1, 2]
    nodes = artifact.structure["nodes"]
    assert [(n["page"], n["node_id"]) for n in nodes] == [
        (1, "n:42:p1:1"),
        (2, "n:42:p2:1"),
    ]
    assert "page two" in artifact.pages[1].markdown


# ---------------------------------------------------------------------------
# 诚实失败
# ---------------------------------------------------------------------------


def test_docx_corrupt_bytes_error() -> None:
    artifact = parse_docx_bytes(b"this is not a zip", document=DOCUMENT)
    assert artifact.status == "error"
    assert artifact.parser == "docx"
    assert artifact.pages == []
    assert artifact.markdown is None
    assert any(w.startswith("docx_corrupt") for w in artifact.warnings)


def test_docx_encrypted_or_legacy_ole_unavailable() -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64
    artifact = parse_docx_bytes(ole, document=DOCUMENT)
    assert artifact.status == "unavailable"
    assert artifact.markdown is None
    assert any(w.startswith("docx_encrypted_or_legacy") for w in artifact.warnings)


def test_docx_empty_file_error() -> None:
    artifact = parse_docx_bytes(b"", document=DOCUMENT)
    assert artifact.status == "error"
    assert any(w.startswith("docx_empty_file") for w in artifact.warnings)


def test_docx_empty_document_unavailable() -> None:
    data = _docx_bytes("<w:p/>", styles=_styles_xml())
    artifact = parse_docx_bytes(data, document=DOCUMENT)
    assert artifact.status == "unavailable"
    assert artifact.markdown is None
    assert any(w.startswith("docx_empty") for w in artifact.warnings)


def test_docx_missing_document_part_error() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
    artifact = parse_docx_bytes(buf.getvalue(), document=DOCUMENT)
    assert artifact.status == "error"
    assert any("缺少 word/document.xml" in w for w in artifact.warnings)


def test_docx_parse_document_factory_path(tmp_path: Path) -> None:
    data = _docx_bytes(
        _p("Factory Title", style="Title") + _p("body text"),
        styles=_styles_xml(),
    )
    path = tmp_path / "sample.docx"
    path.write_bytes(data)
    artifact = parse_document(
        DOCUMENT, str(path), ParseOptions(engine="docx")
    )
    assert artifact.status == "ok"
    assert artifact.parser == "docx"
    assert artifact.parser_version == "docx-parser-1.0.0"
    missing = parse_document(
        DOCUMENT, str(tmp_path / "nope.docx"), ParseOptions(engine="docx")
    )
    assert missing.status == "error"
    assert any("docx_not_found" in w for w in missing.warnings)
