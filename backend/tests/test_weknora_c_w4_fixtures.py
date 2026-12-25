"""C-W4-5 第一批 fixture（五类 + 双栏 + 中英混合）：真实构建器生成、确定性、可回溯。

类别：
- 图注/表题：`parse_artifact_v2_captions_sample.json`
- 脚注：`parse_artifact_v2_footnotes_sample.json`（真实 DOCX 解析器产出）
- 访谈问答：`parse_artifact_v2_interview_qa_sample.json`
- 政策条款：`parse_artifact_v2_policy_clauses_sample.json`
- DOCX/Markdown：`parse_artifact_v2_docx_sample.json` + `parse_artifact_v2_markdown_sample.json`
- 双栏（兼中英混合）：`parse_artifact_v2_two_column_sample.json`

落盘 JSON 与构建函数逐键一致（防手改漂移）；偏移一律 Python `str` 码点，
恒有 `markdown[char_start:char_end] == node["markdown"]` 与
`markdown[start:end] == region["text"]`。
"""
# ruff: noqa: E501 - 测试内联 XML / 长断言字符串

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from app.decouple.contracts import Document, ParseArtifact, ParseOptions, ParsePage
from app.decouple.parsers import markdown_v2
from app.decouple.parsers.docx_parser import (
    DOCX_PARSER_NAME,
    DOCX_PARSER_VERSION,
    DOCX_SOURCE_CHANNEL,
    parse_docx_bytes,
)
from app.decouple.parsers.markdown_builder import heading_level
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.decouple.parsers.table_v2 import build_table_v2_from_cells

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "docs/weknora/fixtures"
FIXED_TIME = "2026-12-26T00:00:00+00:00"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _block(
    block_id: str,
    block_type: str,
    text: str,
    *,
    markdown: str | None = None,
    level: int | None = None,
    channel: str = "text-layer",
    bbox: list[float] | None = None,
    table_key: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "block_id": block_id,
        "block_type": block_type,
        "text": text,
        "markdown": text if markdown is None else markdown,
        "level": level,
        "bbox": bbox,
        "table_key": table_key,
        "source_channel": channel,
    }
    if extra:
        block.update(extra)
    return block


def _artifact_from_blocks(
    *,
    document_id: int,
    parser: str,
    parser_version: str,
    mode: str,
    blocks: list[dict[str, Any]],
    tables: list[dict[str, Any]] | None = None,
    images: list[dict[str, Any]] | None = None,
    page: int = 1,
) -> ParseArtifact:
    tables = tables or []
    headings = []
    for b in blocks:
        if b["block_type"] in ("title", "heading"):
            level = b.get("level")
            if b["block_type"] == "title":
                level = 1
            elif not isinstance(level, int) or level < 1:
                level = heading_level(b.get("text"), "heading")
            headings.append(
                {
                    "block_id": b["block_id"],
                    "level": level,
                    "text": " ".join(str(b.get("text") or "").split()),
                }
            )
    page_obj = ParsePage(
        page=page,
        markdown=None,
        blocks=blocks,
        tables=[t["table_key"] for t in tables],
        formulas=[],
        headings=headings,
    )
    artifact = ParseArtifact(
        document_id=document_id,
        parse_artifact_id=document_id * 10 + 1,
        parser=parser,
        parser_version=parser_version,
        schema_version="parse_artifact.v2",
        mode=mode,
        status="ok",
        page_count=1,
        source_sha256=None,
        markdown=None,
        pages=[page_obj],
        structure={
            "headings": headings,
            "references": None,
            "tables": tables,
            "images": images or [],
            "nodes": [],
        },
        warnings=[],
        created_at=FIXED_TIME,
    )
    result = markdown_v2.attach_markdown_v2(artifact)
    page_obj.markdown = "\n\n".join(
        f'<a id="{n["anchor"]}"></a>\n{n["markdown"]}' for n in result["nodes"]
    )
    markdown_v2.set_parser_supports(
        artifact,
        ["markdown_v2", "table_v2", "docx"]
        if parser == "docx"
        else ["markdown_v2"],
    )
    return artifact


def _table_draft(
    table: dict[str, Any],
    *,
    table_id: str,
    table_key: str,
    table_number: str,
    caption: str,
    caption_block_id: str | None,
    channel: str = DOCX_SOURCE_CHANNEL,
) -> dict[str, Any]:
    return {
        "table_id": table_id,
        "table_key": table_key,
        "page": 1,
        "table_number": table_number,
        "table_label": f"Table {table_number}",
        "caption": caption,
        "caption_block_id": caption_block_id,
        "bbox": None,
        "header_rows": table["header_rows"],
        "rows": table["rows"],
        "raw_text": None,
        "markdown": table["markdown"],
        "n_rows": len(table["rows"]),
        "n_cols": table["n_cols"],
        "source_channel": channel,
        "evidence_status": "unverified",
        "quality": table["quality"],
        "parent_table_key": None,
        "has_spans": table["has_spans"],
        "render_format": table["render_format"],
        "gfm_markdown": table["gfm_markdown"],
        "html_markdown": table["html_markdown"],
        "cell_spans": table["cell_spans"],
        "header_row_count": table["header_row_count"],
        "caption_text": table["caption_text"],
        "v2_warnings": list(table["warnings"]),
    }


# ---------------------------------------------------------------------------
# 1) 图注 / 表题（中英混合）
# ---------------------------------------------------------------------------


def build_captions_artifact() -> ParseArtifact:
    doc_id = 2001
    table = build_table_v2_from_cells(
        [
            {"row": 0, "col": 0, "text": "方法 Method"},
            {"row": 0, "col": 1, "text": "得分 Score"},
            {"row": 1, "col": 0, "text": "A"},
            {"row": 1, "col": 1, "text": "0.91"},
            {"row": 2, "col": 0, "text": "B"},
            {"row": 2, "col": 1, "text": "0.93"},
        ],
        header_row_count=1,
        caption="表 1 实验结果 Evaluation results",
    )
    table_key = f"tbl:{doc_id}:1"
    caption_text = "表 1 实验结果 Evaluation results"
    draft = _table_draft(
        table,
        table_id="p0_t1",
        table_key=table_key,
        table_number="1",
        caption=caption_text,
        caption_block_id="b7",
    )
    blocks = [
        _block("b1", "title", "多模态图表示例 Figures and Tables", markdown="# 多模态图表示例 Figures and Tables"),
        _block("b2", "heading", "1 图表 Captions", markdown="## 1 图表 Captions", level=2),
        _block("b3", "paragraph", "本节演示图注与表题的结构表达。"),
        _block(
            "b4",
            "figure",
            "[图片]",
            markdown="[图] [image: fig1.png]",
        ),
        _block(
            "b5",
            "caption",
            "Figure 1: 系统架构示意 System architecture",
            extra={"caption_of_block_id": "b4"},
        ),
        _block("b6", "paragraph", "图注之后是正文说明，图注不绑定表格。"),
        _block("b7", "caption", caption_text, table_key=table_key),
        _block(
            "b8",
            "table",
            draft["markdown"],
            markdown=draft["markdown"],
            table_key=table_key,
            extra={
                "table_number": "1",
                "table_label": "Table 1",
                "caption": caption_text,
                "caption_block_id": "b7",
                "header_rows": draft["header_rows"],
                "rows": draft["rows"],
                "n_rows": draft["n_rows"],
                "n_cols": draft["n_cols"],
                "quality": draft["quality"],
                "parent_table_key": None,
            },
        ),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser="docx",
        parser_version=DOCX_PARSER_VERSION,
        mode="docx",
        blocks=blocks,
        tables=[draft],
    )


# ---------------------------------------------------------------------------
# 2) 脚注（真实 DOCX 解析器：footnoteReference + word/footnotes.xml）
# ---------------------------------------------------------------------------


def _docx_zip(parts: dict[str, str]) -> bytes:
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
        f'<w:document xmlns:w="{W_NS}" xmlns:m="{M_NS}">'
        f"<w:body>{body_inner}</w:body></w:document>"
    )


def _p(text: str, *, style: str | None = None, inner: str | None = None) -> str:
    ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    content = inner if inner is not None else f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'
    return f"<w:p>{ppr}{content}</w:p>"


def _footnote_ref(fid: int) -> str:
    return (
        '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
        f'<w:footnoteReference w:id="{fid}"/></w:r>'
    )


def build_footnotes_artifact() -> ParseArtifact:
    doc_id = 2002
    body = _p("脚注示例 Footnotes", style="Title")
    body += _p("", inner=f'<w:r><w:t xml:space="preserve">正文引用第一条脚注</w:t></w:r>{_footnote_ref(1)}<w:r><w:t>，随后继续论述。</w:t></w:r>')
    body += _p("", inner=f'<w:r><w:t xml:space="preserve">第二段引用第二条脚注</w:t></w:r>{_footnote_ref(2)}<w:r><w:t>。</w:t></w:r>')
    body += _p("Body cites footnote[^1] and keeps reading.")
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
        "</w:styles>"
    )
    footnotes = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:footnotes xmlns:w="{W_NS}">'
        '<w:footnote w:id="-1"><w:p><w:r><w:t>separator</w:t></w:r></w:p></w:footnote>'
        '<w:footnote w:id="0"><w:p><w:r><w:t>continuation</w:t></w:r></w:p></w:footnote>'
        '<w:footnote w:id="1"><w:p><w:r><w:t>这是第一条脚注 This is the first footnote.</w:t></w:r></w:p></w:footnote>'
        '<w:footnote w:id="2"><w:p><w:r><w:t>第二条脚注：见参考文献。</w:t></w:r></w:p></w:footnote>'
        "</w:footnotes>"
    )
    data = _docx_zip(
        {
            "word/document.xml": _doc_xml(body),
            "word/styles.xml": styles,
            "word/footnotes.xml": footnotes,
        }
    )
    artifact = parse_docx_bytes(
        data, document=Document(document_id=doc_id, user_id=1, filename="footnotes.docx")
    )
    artifact.parse_artifact_id = doc_id * 10 + 1
    artifact.created_at = FIXED_TIME
    return artifact


# ---------------------------------------------------------------------------
# 3) 访谈问答（中英混合；短问答轮次）
# ---------------------------------------------------------------------------


def build_interview_qa_artifact() -> ParseArtifact:
    doc_id = 2003
    blocks = [
        _block("p0_b1", "title", "用户访谈记录 Interview Transcript"),
        _block("p0_b2", "heading", "受访者 A / Interviewee A", level=2),
        _block("p0_b3", "paragraph", "问：您平时如何整理文献资料？"),
        _block("p0_b4", "paragraph", "答：我主要用笔记软件做摘录，再按主题归档。"),
        _block("p0_b5", "paragraph", "Q: How do you keep track of citations?"),
        _block("p0_b6", "paragraph", "A: I use a reference manager and tag papers by project."),
        _block("p0_b7", "heading", "受访者 B / Interviewee B", level=2),
        _block("p0_b8", "paragraph", "问：您最看重工具的什么能力？"),
        _block("p0_b9", "paragraph", "答：出处可追溯，能点回原文。"),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        blocks=blocks,
    )


# ---------------------------------------------------------------------------
# 4) 政策条款
# ---------------------------------------------------------------------------


def build_policy_clauses_artifact() -> ParseArtifact:
    doc_id = 2004
    ch = DOCX_SOURCE_CHANNEL
    blocks = [
        _block("b1", "title", "XX 市公共数据管理办法", markdown="# XX 市公共数据管理办法", channel=ch),
        _block("b2", "heading", "第一章 总则", markdown="## 第一章 总则", channel=ch),
        _block("b3", "paragraph", "第一条 为规范公共数据管理，促进数据开发利用，制定本办法。", channel=ch),
        _block("b4", "paragraph", "第二条 本办法适用于本市行政区域内公共数据的采集、存储、共享与开放。", channel=ch),
        _block("b5", "heading", "第一节 数据分类", markdown="### 第一节 数据分类", channel=ch),
        _block("b6", "paragraph", "（一）公共数据；", channel=ch),
        _block("b7", "paragraph", "（二）企业数据；", channel=ch),
        _block("b8", "paragraph", "第三条 数据分类分级管理。", channel=ch),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser=DOCX_PARSER_NAME,
        parser_version=DOCX_PARSER_VERSION,
        mode="docx",
        blocks=blocks,
    )


# ---------------------------------------------------------------------------
# 5) DOCX / Markdown
# ---------------------------------------------------------------------------


def build_docx_artifact() -> ParseArtifact:
    doc_id = 2005
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Caption"><w:name w:val="caption"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="CodeStyle"><w:name w:val="Source Code"/></w:style>'
        "</w:styles>"
    )
    numbering = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:numbering xmlns:w="{W_NS}">'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        "</w:numbering>"
    )
    cell_a = "<w:tc><w:p><w:r><w:t>Method</w:t></w:r></w:p></w:tc>"
    cell_b = "<w:tc><w:p><w:r><w:t>Score</w:t></w:r></w:p></w:tc>"
    cell_c = "<w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc>"
    cell_d = "<w:tc><w:p><w:r><w:t>0.91</w:t></w:r></w:p></w:tc>"
    table = (
        "<w:tbl>"
        f"<w:tr><w:trPr><w:tblHeader/></w:trPr>{cell_a}{cell_b}</w:tr>"
        f"<w:tr>{cell_c}{cell_d}</w:tr>"
        "</w:tbl>"
    )
    page_break = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    list_item = (
        '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
        '<w:r><w:t>第一条：保留列表标记</w:t></w:r></w:p>'
    )
    formula = (
        "<w:p><m:oMathPara><m:oMath><m:r><m:t>x^2+y^2=1</m:t></m:r>"
        "</m:oMath></m:oMathPara></w:p>"
    )
    body = "".join(
        [
            _p("通用文档解析样例 General Document", style="Title"),
            _p("1 引言 Introduction", style="Heading1"),
            _p("本文包含行内公式 $E=mc^2$ 与链接 [DocWise](https://example.org/docwise)。"),
            list_item,
            _p("def greet(name):\n    return name", style="CodeStyle"),
            formula,
            _p("2 结果 Results", style="Heading2"),
            _p("Table 1: 实验结果 Evaluation results", style="Caption"),
            table,
            page_break,
            _p("Figure 1: 流程示意 Flow overview", style="Caption"),
            _p("跨页后的正文段落 after page break."),
        ]
    )
    data = _docx_zip(
        {
            "word/document.xml": _doc_xml(body),
            "word/styles.xml": styles,
            "word/numbering.xml": numbering,
        }
    )
    artifact = parse_docx_bytes(
        data, document=Document(document_id=doc_id, user_id=1, filename="sample.docx")
    )
    artifact.parse_artifact_id = doc_id * 10 + 1
    artifact.created_at = FIXED_TIME
    return artifact


def build_markdown_artifact() -> ParseArtifact:
    doc_id = 2006
    blocks = [
        _block("md_p1_b1", "title", "Markdown 通用文档样例", markdown="# Markdown 通用文档样例"),
        _block("md_p1_b2", "heading", "1 概述 Overview", markdown="## 1 概述 Overview"),
        _block(
            "md_p1_b3",
            "paragraph",
            "支持行内公式 E=mc^2 与链接 以及 inline code。",
            markdown="支持行内公式 $E=mc^2$ 与 [链接](https://example.org/md) 以及 `inline code`。",
        ),
        _block(
            "md_p1_b4",
            "list_item",
            "第一条：保留列表标记",
            markdown="- 第一条：保留列表标记",
        ),
        _block(
            "md_p1_b5",
            "code",
            "print('hello')\nprint('world')",
            markdown="```\nprint('hello')\nprint('world')\n```",
        ),
        _block("md_p1_b6", "paragraph", "结语：中英混合 Conclusion."),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser="markdown",
        parser_version="markdown-1.0.0",
        mode="text-layer",
        blocks=blocks,
    )


# ---------------------------------------------------------------------------
# 6) 双栏（兼中英混合）
# ---------------------------------------------------------------------------


def build_two_column_artifact() -> ParseArtifact:
    doc_id = 2007
    blocks = [
        _block(
            "p0_b1",
            "title",
            "双栏排版示例 Two-Column Layout",
            markdown="# 双栏排版示例 Two-Column Layout",
            bbox=[40.0, 40.0, 555.0, 70.0],
        ),
        _block(
            "p0_b2",
            "heading",
            "1 引言 Introduction",
            markdown="## 1 引言 Introduction",
            bbox=[40.0, 90.0, 285.0, 110.0],
            extra={"column": 0},
        ),
        _block(
            "p0_b3",
            "paragraph",
            "左栏正文：本文提出一种保留证据边界的切块方法。",
            bbox=[40.0, 115.0, 285.0, 200.0],
            extra={"column": 0},
        ),
        _block(
            "p0_b4",
            "heading",
            "2 方法 Methods",
            markdown="## 2 方法 Methods",
            bbox=[310.0, 90.0, 555.0, 110.0],
            extra={"column": 1},
        ),
        _block(
            "p0_b5",
            "paragraph",
            "Right column: we keep protected regions intact.",
            bbox=[310.0, 115.0, 555.0, 200.0],
            extra={"column": 1},
        ),
        _block(
            "p0_b6",
            "caption",
            "图 1 双栏示例 Two-column example",
            bbox=[310.0, 210.0, 555.0, 230.0],
            extra={"column": 1},
        ),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        blocks=blocks,
    )




# ---------------------------------------------------------------------------
# 7) W4.6：PDF 通用 / 图像图注 / 表格关系 / Markdown 通用 / 公式—解释
# ---------------------------------------------------------------------------


def build_pdf_general_artifact() -> ParseArtifact:
    """PDF 文字层通用样例（真实 stage1_adapter 产出）：标题层级/正文/表题+表/公式+解释。"""
    doc_id = 3001
    doc = Document(document_id=doc_id, user_id=1, filename="general.pdf")
    result = {
        "status": "ok",
        "engine": "pymupdf",
        "engine_version": "1.25.2",
        "mode": "text-layer",
        "source": {"sha256": "a" * 64, "mode": "text-layer"},
        "pages": [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    {
                        "block_id": "p0_b0",
                        "text": "通用 PDF 文档样例 General PDF Sample",
                        "bbox": [40.0, 30.0, 555.0, 60.0],
                        "block_type": "title",
                    },
                    {
                        "block_id": "p0_b1",
                        "text": "1 引言 Introduction",
                        "bbox": [40.0, 80.0, 300.0, 100.0],
                        "block_type": "heading",
                    },
                    {
                        "block_id": "p0_b2",
                        "text": "正文段落：介绍表 1 与公式 1。",
                        "bbox": [40.0, 110.0, 500.0, 140.0],
                        "block_type": "body",
                    },
                    {
                        "block_id": "p0_b3",
                        "text": "Table 1: 实验结果 Evaluation results",
                        "bbox": [40.0, 160.0, 260.0, 175.0],
                        "block_type": "caption",
                    },
                    {
                        "block_id": "p0_b5",
                        "text": "公式说明：能量与质量的关系。",
                        "bbox": [40.0, 330.0, 500.0, 350.0],
                        "block_type": "body",
                    },
                    {
                        "block_id": "p0_b6",
                        "text": "Figure 1: 曲线示意 Curve overview",
                        "bbox": [40.0, 380.0, 260.0, 395.0],
                        "block_type": "caption",
                    },
                ],
                "tables": [
                    {
                        "table_id": "p0_t0",
                        "block_id": "p0_t0",
                        "page": 1,
                        "bbox": [40.0, 180.0, 500.0, 280.0],
                        "header_rows": [["Method", "Score"]],
                        "rows": [["A", "0.91"], ["B", "0.93"]],
                        "quality": {"trust": "structured_unverified", "issues": []},
                    }
                ],
                "formulas": [
                    {
                        "block_id": "p0_f0",
                        "latex": "E=mc^2",
                        "bbox": [40.0, 295.0, 300.0, 320.0],
                        "quality": {"trust": "structured_unverified", "issues": []},
                    }
                ],
            }
        ],
        "headings": [],
        "references": None,
        "warnings": [],
        "elapsed_ms": 10,
    }
    artifact = build_artifact_from_stage1(
        doc,
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(
            markdown=True,
            extra={"markdown_v2": True, "table_v2": True},
        ),
    )
    artifact.schema_version = "parse_artifact.v2"
    artifact.parse_artifact_id = doc_id * 10 + 1
    artifact.created_at = FIXED_TIME
    return artifact


def build_image_figures_artifact() -> ParseArtifact:
    """图像/图注样例（真实 DOCX 解析器）：图块+图注相邻绑定；孤立图注不猜绑定。"""
    doc_id = 3002
    drawing = (
        "<w:p><w:r><w:drawing><a:blip r:embed=\"rId1\"/></w:drawing></w:r></w:p>"
    )
    drawing2 = (
        "<w:p><w:r><w:drawing><a:blip r:embed=\"rId2\"/></w:drawing></w:r></w:p>"
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:styleId="Title">'
        '<w:name w:val="Title"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Caption">'
        '<w:name w:val="caption"/></w:style>'
        "</w:styles>"
    )
    body = "".join(
        [
            _p("图像与图注样例 Figures and Captions", style="Title"),
            drawing,
            _p("Figure 1: 头像照片 Portrait photo", style="Caption"),
            _p("图 1 的说明正文。"),
            drawing2,
            _p("Figure 2: 流程图 Flow chart", style="Caption"),
            _p("图 2 的说明正文。"),
            _p("Figure 3: 孤立图注（无对应图块）", style="Caption"),
            _p("结尾正文段落。"),
        ]
    )
    data = _docx_zip(
        {
            "word/document.xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{W_NS}" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
                'relationships">'
                f"<w:body>{body}</w:body></w:document>"
            ),
            "word/styles.xml": styles,
        }
    )
    artifact = parse_docx_bytes(
        data,
        document=Document(document_id=doc_id, user_id=1, filename="figures.docx"),
    )
    artifact.parse_artifact_id = doc_id * 10 + 1
    artifact.created_at = FIXED_TIME
    return artifact


def build_table_relations_artifact() -> ParseArtifact:
    """表格关系样例：表题↔表节点；无表题表不猜绑定。"""
    doc_id = 3003
    ch = DOCX_SOURCE_CHANNEL
    cells1 = [
        {"row": 0, "col": 0, "text": "Method"},
        {"row": 0, "col": 1, "text": "Score"},
        {"row": 1, "col": 0, "text": "A"},
        {"row": 1, "col": 1, "text": "0.91"},
    ]
    cells2 = [
        {"row": 0, "col": 0, "text": "Method"},
        {"row": 0, "col": 1, "text": "Score"},
        {"row": 1, "col": 0, "text": "B"},
        {"row": 1, "col": 1, "text": "0.93"},
    ]
    cells3 = [
        {"row": 0, "col": 0, "text": "Note"},
        {"row": 0, "col": 1, "text": "Value"},
        {"row": 1, "col": 0, "text": "n"},
        {"row": 1, "col": 1, "text": "10"},
    ]
    t1 = build_table_v2_from_cells(cells1, header_row_count=1, caption="Table 1: 主结果")
    t2 = build_table_v2_from_cells(cells2, header_row_count=1, caption="Table 2: 对比结果")
    t3 = build_table_v2_from_cells(cells3, header_row_count=1, caption=None)
    d1 = _table_draft(
        t1,
        table_id="p0_t1",
        table_key=f"tbl:{doc_id}:1",
        table_number="1",
        caption="Table 1: 主结果",
        caption_block_id="b3",
        channel=ch,
    )
    d2 = _table_draft(
        t2,
        table_id="p0_t2",
        table_key=f"tbl:{doc_id}:2",
        table_number="2",
        caption="Table 2: 对比结果",
        caption_block_id="b6",
        channel=ch,
    )
    d3 = _table_draft(
        t3,
        table_id="p0_t3",
        table_key=f"tbl:{doc_id}:p1:3",
        table_number="",
        caption="",
        caption_block_id=None,
        channel=ch,
    )
    d3["table_number"] = None
    d3["table_label"] = None
    d3["caption"] = None
    d3["caption_text"] = None
    blocks = [
        _block("b1", "title", "表格关系样例 Table Relations", markdown="# 表格关系样例 Table Relations", channel=ch),
        _block("b2", "heading", "1 结果 Results", markdown="## 1 结果 Results", level=2, channel=ch),
        _block("b3", "caption", "Table 1: 主结果", table_key=d1["table_key"], channel=ch),
        _block(
            "b4",
            "table",
            d1["markdown"],
            markdown=d1["markdown"],
            table_key=d1["table_key"],
            channel=ch,
            extra={"table_number": "1", "table_label": "Table 1", "caption": d1["caption"], "caption_block_id": "b3"},
        ),
        _block("b5", "paragraph", "两表之间的正文。", channel=ch),
        _block("b6", "caption", "Table 2: 对比结果", table_key=d2["table_key"], channel=ch),
        _block(
            "b7",
            "table",
            d2["markdown"],
            markdown=d2["markdown"],
            table_key=d2["table_key"],
            channel=ch,
            extra={"table_number": "2", "table_label": "Table 2", "caption": d2["caption"], "caption_block_id": "b6"},
        ),
        _block("b8", "paragraph", "无表题表格前的正文。", channel=ch),
        _block(
            "b9",
            "table",
            d3["markdown"],
            markdown=d3["markdown"],
            table_key=d3["table_key"],
            channel=ch,
            extra={"table_number": None, "table_label": None, "caption": None, "caption_block_id": None},
        ),
        _block("b10", "paragraph", "结尾正文。", channel=ch),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser=DOCX_PARSER_NAME,
        parser_version=DOCX_PARSER_VERSION,
        mode="docx",
        blocks=blocks,
        tables=[d1, d2, d3],
    )


def build_markdown_general_artifact() -> ParseArtifact:
    """Markdown 通用样例：标题层级/正文/图+图注/列表/代码/公式/解释。"""
    doc_id = 3004
    ch = "text-layer"
    blocks = [
        _block("md_b1", "title", "Markdown 通用文档样例 General", markdown="# Markdown 通用文档样例 General", channel=ch),
        _block("md_b2", "heading", "1 概述 Overview", markdown="## 1 概述 Overview", channel=ch),
        _block(
            "md_b3",
            "paragraph",
            "支持行内公式 E=mc^2 与链接。",
            markdown="支持行内公式 $E=mc^2$ 与 [链接](https://example.org/general)。",
            channel=ch,
        ),
        _block("md_b4", "heading", "2 图示 Figures", markdown="## 2 图示 Figures", channel=ch),
        _block(
            "md_b5",
            "figure",
            "[图片]",
            markdown="![图](fig.png)",
            channel=ch,
        ),
        _block(
            "md_b6",
            "caption",
            "图 1 流程图 Flow chart",
            extra={"caption_of_block_id": "md_b5"},
            channel=ch,
        ),
        _block("md_b7", "list_item", "第一条：保留列表标记", markdown="- 第一条：保留列表标记", channel=ch),
        _block(
            "md_b8",
            "code",
            "print('general')",
            markdown="```\nprint('general')\n```",
            channel=ch,
        ),
        _block(
            "md_b9",
            "formula",
            "a^2+b^2=c^2",
            markdown="$$a^2+b^2=c^2$$",
            channel=ch,
            extra={"latex": "a^2+b^2=c^2"},
        ),
        _block("md_b10", "paragraph", "解释：勾股定理说明直角三角形三边关系。", channel=ch),
        _block("md_b11", "heading", "3 结语 Conclusion", markdown="## 3 结语 Conclusion", channel=ch),
        _block("md_b12", "paragraph", "结语正文 Conclusion paragraph.", channel=ch),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser="markdown",
        parser_version="markdown-1.0.0",
        mode="text-layer",
        blocks=blocks,
    )


def build_formula_explanation_artifact() -> ParseArtifact:
    """公式—解释样例：公式节点与解释段落；无显式关系字段（unknown，不猜绑定）。"""
    doc_id = 3005
    ch = "text-layer"
    blocks = [
        _block("f_b1", "title", "公式与解释 Formula and Explanation", markdown="# 公式与解释 Formula and Explanation", channel=ch),
        _block("f_b2", "heading", "1 推导 Derivation", markdown="## 1 推导 Derivation", channel=ch),
        _block(
            "f_b3",
            "formula",
            "E=mc^2",
            markdown="$$E=mc^2$$",
            channel=ch,
            extra={"latex": "E=mc^2"},
        ),
        _block("f_b4", "paragraph", "解释：能量等于质量乘以光速的平方。", channel=ch),
        _block(
            "f_b5",
            "formula",
            "a^2+b^2=c^2",
            markdown="$$a^2+b^2=c^2$$",
            channel=ch,
            extra={"latex": "a^2+b^2=c^2"},
        ),
        _block("f_b6", "paragraph", "解释：勾股定理。", channel=ch),
        _block("f_b7", "heading", "2 结论 Conclusion", markdown="## 2 结论 Conclusion", channel=ch),
        _block("f_b8", "paragraph", "结论段落 Conclusion.", channel=ch),
    ]
    return _artifact_from_blocks(
        document_id=doc_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        blocks=blocks,
    )

FIXTURE_BUILDERS = {
    "parse_artifact_v2_captions_sample.json": build_captions_artifact,
    "parse_artifact_v2_footnotes_sample.json": build_footnotes_artifact,
    "parse_artifact_v2_interview_qa_sample.json": build_interview_qa_artifact,
    "parse_artifact_v2_policy_clauses_sample.json": build_policy_clauses_artifact,
    "parse_artifact_v2_docx_sample.json": build_docx_artifact,
    "parse_artifact_v2_markdown_sample.json": build_markdown_artifact,
    "parse_artifact_v2_two_column_sample.json": build_two_column_artifact,
    "parse_artifact_v2_pdf_general_sample.json": build_pdf_general_artifact,
    "parse_artifact_v2_image_figures_sample.json": build_image_figures_artifact,
    "parse_artifact_v2_table_relations_sample.json": build_table_relations_artifact,
    "parse_artifact_v2_markdown_general_sample.json": build_markdown_general_artifact,
    "parse_artifact_v2_formula_explanation_sample.json": build_formula_explanation_artifact,
}


def fixture_dict(name: str) -> dict[str, Any]:
    return FIXTURE_BUILDERS[name]().to_dict()


def fixture_text(name: str) -> str:
    return json.dumps(fixture_dict(name), ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# fixture 校验
# ---------------------------------------------------------------------------


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def test_all_first_batch_fixtures_match_builders() -> None:
    for name in FIXTURE_BUILDERS:
        path = FIXTURE_DIR / name
        assert path.exists(), f"缺少 fixture：{name}"
        assert _load(name) == fixture_dict(name), f"{name} 与构建器产出不一致"


def test_all_fixture_offsets_and_protected_regions_are_consistent() -> None:
    for name in FIXTURE_BUILDERS:
        data = _load(name)
        md = data["markdown_doc"]["markdown"]
        for node in data["structure"]["nodes"]:
            assert md[node["char_start"] : node["char_end"]] == node["markdown"], name
            assert md[: node["char_start"]].rstrip("\n").endswith(
                f'<a id="{node["anchor"]}"></a>'
            ), name
        for region in data["markdown_doc"]["protected_regions"]:
            assert md[region["start"] : region["end"]] == region["text"], name
        assert data["markdown_doc"]["markdown"] == data["markdown"], name


def test_captions_fixture_figure_and_table_captions() -> None:
    data = _load("parse_artifact_v2_captions_sample.json")
    nodes = data["structure"]["nodes"]
    types = [n["node_type"] for n in nodes]
    assert types == [
        "title",
        "heading",
        "paragraph",
        "figure",
        "caption",
        "paragraph",
        "caption",
        "table",
    ]
    figure_node = nodes[3]
    figure_cap = nodes[4]
    table_cap = nodes[6]
    table_node = nodes[7]
    assert figure_cap["text"].startswith("Figure 1:")
    assert figure_cap["table_key"] is None  # 图注不绑定表格
    assert figure_cap["caption_of_node_id"] == figure_node["node_id"]
    assert figure_node["caption_of_node_id"] is None
    assert table_cap["table_key"] == table_node["table_key"] == "tbl:2001:1"
    assert table_cap["caption_of_node_id"] == table_node["node_id"]
    table = data["structure"]["tables"][0]
    assert table["caption_block_id"] == "b7"
    assert table["caption_text"] == "表 1 实验结果 Evaluation results"
    assert table["render_format"] == "gfm"


def test_footnotes_fixture_real_docx_parser_emits_footnote_nodes() -> None:
    data = _load("parse_artifact_v2_footnotes_sample.json")
    nodes = data["structure"]["nodes"]
    types = [n["node_type"] for n in nodes]
    assert types[0] == "title"
    assert "footnote" in types
    footnotes = [n for n in nodes if n["node_type"] == "footnote"]
    assert [n["text"] for n in footnotes] == [
        "[1] 这是第一条脚注 This is the first footnote.",
        "[2] 第二条脚注：见参考文献。",
    ]
    assert footnotes[0]["markdown"].startswith("[^1]: ")
    paragraphs = [n for n in nodes if n["node_type"] == "paragraph"]
    assert any("[^1]" in n["markdown"] and "[1]" in n["text"] for n in paragraphs)
    assert any("[^2]" in n["markdown"] for n in paragraphs)
    assert all(n["table_key"] is None for n in footnotes)
    assert data["parser"] == "docx"
    assert "docx" in data["parser_supports"]


def test_interview_qa_fixture_keeps_turn_boundaries_and_bilingual() -> None:
    data = _load("parse_artifact_v2_interview_qa_sample.json")
    nodes = data["structure"]["nodes"]
    texts = [n["text"] for n in nodes]
    assert texts[0] == "用户访谈记录 Interview Transcript"
    assert "问：您平时如何整理文献资料？" in texts
    assert "Q: How do you keep track of citations?" in texts
    assert sum(1 for n in nodes if n["node_type"] == "heading") == 2
    qa_nodes = [n for n in nodes if n["node_type"] == "paragraph"]
    assert len(qa_nodes) == 6
    assert all(len(n["text"]) < 120 for n in qa_nodes)
    assert nodes[1]["heading_path"] == ["受访者 A / Interviewee A"]
    assert nodes[5]["heading_path"] == ["受访者 A / Interviewee A"]
    assert nodes[6]["heading_path"] == ["受访者 B / Interviewee B"]


def test_policy_clauses_fixture_heading_levels_and_clauses() -> None:
    data = _load("parse_artifact_v2_policy_clauses_sample.json")
    nodes = data["structure"]["nodes"]
    assert nodes[0]["node_type"] == "title"
    assert nodes[1]["node_type"] == "heading"
    assert nodes[1]["level"] == 2  # 第一章 → 2 级
    assert nodes[4]["node_type"] == "heading"
    assert nodes[4]["level"] == 3  # 第一节 → 3 级
    assert nodes[2]["node_type"] == "paragraph"
    assert nodes[2]["text"].startswith("第一条")
    assert nodes[2]["heading_path"] == ["第一章 总则"]
    assert nodes[5]["heading_path"] == ["第一章 总则", "第一节 数据分类"]
    assert nodes[7]["text"] == "第三条 数据分类分级管理。"
    assert data["parser"] == "docx"


def test_docx_fixture_structure_and_list_marker() -> None:
    data = _load("parse_artifact_v2_docx_sample.json")
    assert data["parser"] == "docx"
    assert data["page_count"] == 2
    nodes = data["structure"]["nodes"]
    types = [n["node_type"] for n in nodes]
    for expected in ("title", "heading", "list_item", "code", "formula", "caption", "table"):
        assert expected in types, expected
    list_node = next(n for n in nodes if n["node_type"] == "list_item")
    assert list_node["text"].startswith("- ")
    assert "第一条" in list_node["text"]
    caption_nodes = [n for n in nodes if n["node_type"] == "caption"]
    assert any(n["text"].startswith("Table 1:") for n in caption_nodes)
    assert any(n["text"].startswith("Figure 1:") for n in caption_nodes)
    table_node = next(n for n in nodes if n["node_type"] == "table")
    table_cap = next(n for n in caption_nodes if n["text"].startswith("Table 1:"))
    assert table_cap["table_key"] == table_node["table_key"] == "tbl:2005:1"
    figure_cap = next(n for n in caption_nodes if n["text"].startswith("Figure 1:"))
    assert figure_cap["table_key"] is None
    assert all(b["source_channel"] == "docx" for b in data["pages"][0]["blocks"])
    assert data["pages"][1]["blocks"]  # 分页符切出第 2 页


def test_markdown_fixture_protected_regions_and_list_marker() -> None:
    data = _load("parse_artifact_v2_markdown_sample.json")
    assert data["parser"] == "markdown"
    assert data["mode"] == "text-layer"
    nodes = data["structure"]["nodes"]
    assert [n["node_type"] for n in nodes] == [
        "title",
        "heading",
        "paragraph",
        "list_item",
        "code",
        "paragraph",
    ]
    assert nodes[1]["level"] == 2  # "1 概述" → 2 级
    list_node = nodes[3]
    assert list_node["text"].startswith("- ")
    kinds = {r["kind"] for r in data["markdown_doc"]["protected_regions"]}
    assert kinds == {"formula", "link", "code"}
    block_code = [
        r
        for r in data["markdown_doc"]["protected_regions"]
        if r["kind"] == "code" and not r["inline"]
    ]
    assert len(block_code) == 1
    assert "print('hello')" in block_code[0]["text"]


def test_two_column_fixture_reading_order_and_bilingual() -> None:
    data = _load("parse_artifact_v2_two_column_sample.json")
    nodes = data["structure"]["nodes"]
    texts = [n["text"] for n in nodes]
    left_idx = next(i for i, t in enumerate(texts) if t.startswith("左栏正文"))
    right_idx = next(i for i, t in enumerate(texts) if t.startswith("Right column"))
    assert left_idx < right_idx
    assert nodes[1]["heading_path"] == ["1 引言 Introduction"]
    assert nodes[3]["heading_path"] == ["2 方法 Methods"]
    caption = next(n for n in nodes if n["node_type"] == "caption")
    assert caption["text"] == "图 1 双栏示例 Two-column example"
    assert caption["bbox"] == [310.0, 210.0, 555.0, 230.0]
