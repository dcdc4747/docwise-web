"""C-W2-1：`parse_artifact.v2` 最小样例 fixture + DOCX source_channel。

- fixture 由真实 `build_markdown_v2` / `build_table_v2` 产出（生成函数固化在本文件），
  落盘 `docs/weknora/fixtures/parse_artifact_v2_sample.json`，供 B 联调；
- 偏移一律 Python `str` 码点（含非 BMP emoji 校验）；
- DOCX 块/表格草稿写 `source_channel="docx"`
  （契约 §15.1.1，`SourceChannel.DOCX` 已批准）。
"""

from __future__ import annotations

import io
import json
import zipfile
from collections import Counter
from pathlib import Path

from app.decouple.contracts import (
    SOURCE_CHANNELS,
    Document,
    ParseArtifact,
    ParsePage,
    SourceChannel,
)
from app.decouple.parsers import extract_tables, markdown_v2
from app.decouple.parsers.docx_parser import (
    DOCX_PARSER_NAME,
    DOCX_PARSER_VERSION,
    DOCX_SOURCE_CHANNEL,
    parse_docx_bytes,
)
from app.decouple.parsers.table_v2 import (
    build_table_v2,
    build_table_v2_from_cells,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_PATH = REPO_ROOT / "docs/weknora/fixtures/parse_artifact_v2_sample.json"
DOC_ID = 1001
TITLE = "DocWise 解析样例 🔬"
HEADING = "1 引言"
PARA_TEXT = "能量满足 E=mc^2，推导见论文 的说明。"
PARA_MD = "能量满足 $E=mc^2$，推导见 [论文](https://example.org/paper) 的说明。"
CODE_TEXT = "def add(a, b):\n    return a + b"
CODE_MD = f"```\n{CODE_TEXT}\n```"


def _v2_draft(
    table: dict,
    *,
    table_id: str,
    table_key: str,
    table_number: str,
    caption: str,
) -> dict:
    return {
        "table_id": table_id,
        "table_key": table_key,
        "page": 1,
        "table_number": table_number,
        "table_label": f"Table {table_number}",
        "caption": caption,
        "caption_block_id": None,
        "bbox": None,
        "header_rows": table["header_rows"],
        "rows": table["rows"],
        "raw_text": None,
        "markdown": table["markdown"],
        "n_rows": len(table["rows"]),
        "n_cols": table["n_cols"],
        "source_channel": DOCX_SOURCE_CHANNEL,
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


def build_fixture_artifact() -> ParseArtifact:
    """生成最小 `parse_artifact.v2` 样例（1 页；确定性，无时间戳抖动）。"""
    simple = build_table_v2_from_cells(
        [
            {"row": 0, "col": 0, "text": "Name"},
            {"row": 0, "col": 1, "text": "Value"},
            {"row": 1, "col": 0, "text": "alpha"},
            {"row": 1, "col": 1, "text": "1"},
            {"row": 2, "col": 0, "text": "beta"},
            {"row": 2, "col": 1, "text": "2"},
        ],
        header_row_count=1,
        caption="Table 1: Simple values",
    )
    merged = build_table_v2_from_cells(
        [
            {"row": 0, "col": 0, "colspan": 2, "text": "Merged header"},
            {"row": 1, "col": 0, "rowspan": 2, "text": "Group A"},
            {"row": 1, "col": 1, "text": "1"},
            {"row": 2, "col": 1, "text": "2"},
        ],
        header_row_count=1,
        caption="Table 2: Merged cells",
    )
    draft1 = _v2_draft(
        simple,
        table_id="docx_p1_t1",
        table_key=f"tbl:{DOC_ID}:1",
        table_number="1",
        caption="Table 1: Simple values",
    )
    draft2 = _v2_draft(
        merged,
        table_id="docx_p1_t2",
        table_key=f"tbl:{DOC_ID}:2",
        table_number="2",
        caption="Table 2: Merged cells",
    )
    blocks = [
        {
            "block_id": "docx_p1_b1",
            "block_type": "title",
            "text": TITLE,
            "markdown": f"# {TITLE}",
            "level": 1,
            "bbox": None,
            "table_key": None,
            "source_channel": DOCX_SOURCE_CHANNEL,
        },
        {
            "block_id": "docx_p1_b2",
            "block_type": "heading",
            "text": HEADING,
            "markdown": f"## {HEADING}",
            "level": 2,
            "bbox": None,
            "table_key": None,
            "source_channel": DOCX_SOURCE_CHANNEL,
        },
        {
            "block_id": "docx_p1_b3",
            "block_type": "paragraph",
            "text": PARA_TEXT,
            "markdown": PARA_MD,
            "level": None,
            "bbox": None,
            "table_key": None,
            "source_channel": DOCX_SOURCE_CHANNEL,
        },
        {
            "block_id": "docx_p1_b4",
            "block_type": "code",
            "text": CODE_TEXT,
            "markdown": CODE_MD,
            "level": None,
            "bbox": None,
            "table_key": None,
            "source_channel": DOCX_SOURCE_CHANNEL,
        },
        {
            "block_id": "docx_p1_b5",
            "block_type": "table",
            "text": draft1["markdown"],
            "markdown": draft1["markdown"],
            "level": None,
            "bbox": None,
            "table_key": draft1["table_key"],
            "table_number": "1",
            "table_label": "Table 1",
            "caption": draft1["caption"],
            "caption_block_id": None,
            "header_rows": draft1["header_rows"],
            "rows": draft1["rows"],
            "n_rows": draft1["n_rows"],
            "n_cols": draft1["n_cols"],
            "quality": draft1["quality"],
            "parent_table_key": None,
            "source_channel": DOCX_SOURCE_CHANNEL,
        },
        {
            "block_id": "docx_p1_b6",
            "block_type": "table",
            "text": draft2["markdown"],
            "markdown": draft2["markdown"],
            "level": None,
            "bbox": None,
            "table_key": draft2["table_key"],
            "table_number": "2",
            "table_label": "Table 2",
            "caption": draft2["caption"],
            "caption_block_id": None,
            "header_rows": draft2["header_rows"],
            "rows": draft2["rows"],
            "n_rows": draft2["n_rows"],
            "n_cols": draft2["n_cols"],
            "quality": draft2["quality"],
            "parent_table_key": None,
            "source_channel": DOCX_SOURCE_CHANNEL,
        },
    ]
    page = ParsePage(
        page=1,
        markdown=None,
        blocks=blocks,
        tables=[draft1["table_key"], draft2["table_key"]],
        formulas=[],
        headings=[
            {"block_id": "docx_p1_b1", "level": 1, "text": TITLE},
            {"block_id": "docx_p1_b2", "level": 2, "text": HEADING},
        ],
    )
    artifact = ParseArtifact(
        document_id=DOC_ID,
        parser=DOCX_PARSER_NAME,
        parser_version=DOCX_PARSER_VERSION,
        schema_version="parse_artifact.v2",
        mode="docx",
        status="ok",
        page_count=1,
        source_sha256=None,
        markdown=None,
        pages=[page],
        structure={
            "headings": list(page.headings),
            "references": None,
            "tables": [draft1, draft2],
            "images": [],
            "nodes": [],
        },
        warnings=[],
        created_at="2026-12-25T00:00:00+00:00",
    )
    result = markdown_v2.attach_markdown_v2(artifact)
    nodes_by_page: dict[int, list[dict]] = {}
    for node in result["nodes"]:
        nodes_by_page.setdefault(int(node["page"]), []).append(node)
    for page_obj in artifact.pages:
        page_obj.markdown = "\n\n".join(
            f'<a id="{n["anchor"]}"></a>\n{n["markdown"]}'
            for n in nodes_by_page.get(int(page_obj.page), [])
        )
    markdown_v2.set_parser_supports(artifact, ["markdown_v2", "table_v2", "docx"])
    return artifact


def build_fixture_dict() -> dict:
    return build_fixture_artifact().to_dict()


def fixture_text() -> str:
    return json.dumps(build_fixture_dict(), ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# fixture 校验
# ---------------------------------------------------------------------------


def _load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def test_fixture_file_matches_real_builders() -> None:
    assert FIXTURE_PATH.exists()
    loaded = _load_fixture()
    # 落盘 JSON 与真实 build_markdown_v2 / build_table_v2 产出逐键一致
    assert loaded == build_fixture_dict()
    assert loaded["schema_version"] == "parse_artifact.v2"
    assert loaded["parser"] == "docx"
    assert loaded["parser_version"] == "docx-parser-1.0.0"
    assert loaded["page_count"] == 1
    assert set(loaded["parser_supports"]) >= {"markdown_v2", "table_v2", "docx"}
    md_doc = loaded["markdown_doc"]
    assert md_doc["schema_version"] == "markdown.v2"
    assert md_doc["markdown"] == loaded["markdown"]
    assert loaded["structure"]["markdown_doc"] == md_doc
    assert len(loaded["structure"]["nodes"]) == md_doc["node_count"]


def test_fixture_content_counts() -> None:
    data = _load_fixture()
    nodes = data["structure"]["nodes"]
    types = [n["node_type"] for n in nodes]
    assert types == ["title", "heading", "paragraph", "code", "table", "table"]
    assert sum(1 for t in types if t in ("title", "heading")) == 2
    assert nodes[0]["level"] == 1 and nodes[1]["level"] == 2
    assert nodes[1]["heading_path"] == [HEADING]
    assert nodes[2]["heading_path"] == [HEADING]
    assert nodes[0]["heading_path"] == []  # title 不进栈
    regions = data["markdown_doc"]["protected_regions"]
    counts = Counter(r["kind"] for r in regions)
    assert counts == Counter({"formula": 1, "link": 1, "code": 1, "table": 2})
    inline = {
        r["kind"]: r["inline"]
        for r in regions
        if r["kind"] in ("formula", "link")
    }
    assert inline == {"formula": True, "link": True}
    assert all(not r["inline"] for r in regions if r["kind"] in ("code", "table"))
    tables = data["structure"]["tables"]
    assert [t["table_key"] for t in tables] == [
        f"tbl:{DOC_ID}:1",
        f"tbl:{DOC_ID}:2",
    ]
    region_table_keys = [
        r["table_key"] for r in regions if r["kind"] == "table"
    ]
    assert region_table_keys == [t["table_key"] for t in tables]
    assert data["pages"][0]["markdown"]
    assert data["pages"][0]["page"] == 1


def test_fixture_offsets_are_python_str_code_points() -> None:
    data = _load_fixture()
    md = data["markdown_doc"]["markdown"]
    assert "🔬" in md  # 非 BMP 字符：UTF-16 需 2 单元，Python str 只算 1 码点
    assert len(md.encode("utf-16-le")) // 2 > len(md)
    for node in data["structure"]["nodes"]:
        start, end = node["char_start"], node["char_end"]
        assert md[start:end] == node["markdown"]
        assert md[:start].rstrip("\n").endswith(
            f'<a id="{node["anchor"]}"></a>'
        )
    for region in data["markdown_doc"]["protected_regions"]:
        assert md[region["start"] : region["end"]] == region["text"]
        assert region["region_id"].startswith(f"pr:{region['node_id']}:")
    for anchor in data["markdown_doc"]["anchors"]:
        assert f'<a id="{anchor["anchor"]}"></a>' in md
        assert md[anchor["char_start"] : anchor["char_end"]]
    # 若误用 UTF-16 下标，emoji 之后的节点切片会错位
    astral_node = [
        n for n in data["structure"]["nodes"] if "$E=mc^2$" in n["markdown"]
    ][0]
    utf16_idx = len(md[: astral_node["char_start"]].encode("utf-16-le")) // 2
    assert utf16_idx > astral_node["char_start"]


def test_fixture_table_v2_gfm_and_html_rules() -> None:
    data = _load_fixture()
    simple, merged = data["structure"]["tables"]
    assert simple["render_format"] == "gfm"
    assert simple["has_spans"] is False
    assert simple["gfm_markdown"] is not None
    assert simple["markdown"] == simple["gfm_markdown"]
    assert "| --- | --- |" in simple["gfm_markdown"]
    assert merged["render_format"] == "html"
    assert merged["has_spans"] is True
    assert merged["gfm_markdown"] is None
    assert merged["markdown"] == merged["html_markdown"]
    assert 'colspan="2"' in merged["html_markdown"]
    assert 'rowspan="2"' in merged["html_markdown"]
    assert merged["header_rows"] == [["Merged header", ""]]
    assert merged["rows"] == [["Group A", "1"], ["", "2"]]
    span_keys = {
        (s["section"], s["row"], s["col"], s["rowspan"], s["colspan"])
        for s in merged["cell_spans"]
    }
    assert span_keys == {
        ("header", 0, 0, 1, 2),
        ("body", 0, 0, 2, 1),
    }
    # 用真实 Table v2 构建器复算与落盘字段一致
    for table in (simple, merged):
        rebuilt = build_table_v2(
            table["header_rows"],
            table["rows"],
            spans=table["cell_spans"] or None,
            caption=table["caption_text"],
            warnings=list(table.get("v2_warnings") or []),
        )
        assert rebuilt["render_format"] == table["render_format"]
        assert rebuilt["has_spans"] == table["has_spans"]
        assert rebuilt["markdown"] == table["markdown"]
        assert rebuilt["gfm_markdown"] == table["gfm_markdown"]
        assert rebuilt["cell_spans"] == table["cell_spans"]


def test_fixture_source_channel_is_docx() -> None:
    data = _load_fixture()
    assert all(
        b.get("source_channel") == "docx" for b in data["pages"][0]["blocks"]
    )
    assert all(t["source_channel"] == "docx" for t in data["structure"]["tables"])


# ---------------------------------------------------------------------------
# DOCX source_channel 修正
# ---------------------------------------------------------------------------


def _minimal_docx() -> bytes:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = (
        "<w:p><w:r><w:t>Hello</w:t></w:r></w:p>"
        "<w:tbl>"
        "<w:tr><w:trPr><w:tblHeader/></w:trPr>"
        "<w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc></w:tr>"
        "<w:tr>"
        "<w:tc><w:p><w:r><w:t>1</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>2</w:t></w:r></w:p></w:tc></w:tr>"
        "</w:tbl>"
    )
    doc = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{w}"><w:body>{body}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc)
    return buf.getvalue()


def test_source_channel_docx_approved_in_contract() -> None:
    assert SourceChannel.DOCX.value == "docx"
    assert "docx" in SOURCE_CHANNELS
    assert DOCX_SOURCE_CHANNEL == "docx"


def test_docx_parser_writes_source_channel_everywhere() -> None:
    artifact = parse_docx_bytes(
        _minimal_docx(),
        document=Document(document_id=DOC_ID, user_id=1, filename="t.docx"),
    )
    assert artifact.status == "ok"
    blocks = artifact.pages[0].blocks
    assert blocks
    assert all(b["source_channel"] == "docx" for b in blocks)
    draft = artifact.structure["tables"][0]
    assert draft["source_channel"] == "docx"
    tables_v1 = extract_tables(artifact)
    tables_v2 = extract_tables(artifact, table_v2=True)
    assert tables_v1[0].source_channel == "docx"
    assert tables_v2[0].source_channel == "docx"
    assert tables_v2[0].table_key == draft["table_key"]
