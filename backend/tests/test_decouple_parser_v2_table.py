"""C-W1-2：Table v2（GFM / HTML 双表示 + 跨度 + warning，契约 §2）。

全部纯函数测试，不调模型、不写数据库。覆盖：
- 简单表 GFM（`|` 转义、换行 `<br>`、表头分隔行）；
- 含 rowspan/colspan 必须 HTML 且 `gfm_markdown is None`；
- 块级单元格（多段/列表/嵌套表/块级公式）→ HTML；
- 表头跨行 → HTML；表头 0 行 / 多行；
- 跨 header→body 合并 `span_split`；网格重叠 `cell_overlap` 保留先到者；
- 网格与 `cell_spans` 不一致 → `cell_span_mismatch` + `quality.trust="suspect"`；
- HTML 转义（无脚本/样式/事件属性），可被 HTML 解析器还原行列网格；
- 与 markdown v2 保护区的 `table_key` 对齐；v2 显式开关（默认 v1 不变）。
"""

from __future__ import annotations

from html.parser import HTMLParser

from app.decouple.contracts import Document, ParseArtifact, ParseOptions, ParsePage
from app.decouple.parsers import extract_tables
from app.decouple.parsers.markdown_v2 import build_markdown_v2
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.decouple.parsers.table_extractor import (
    bind_table_captions,
    finalize_table_rows,
)
from app.decouple.parsers.table_v2 import (
    assemble_grid,
    build_table_v2,
    build_table_v2_from_cells,
    cell_has_block_content,
    escape_gfm_cell,
    render_gfm_table,
    render_html_table,
    upgrade_table_draft_to_v2,
)

DOC_ID = 7


# ---------------------------------------------------------------------------
# 测试用 HTML 表格还原器（验证 HTML 可还原网格 + 跨度）
# ---------------------------------------------------------------------------


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.sections: dict[str, list[list[dict]]] = {
            "header": [],
            "body": [],
        }
        self._section = "body"
        self._row: list[dict] | None = None
        self._cell: dict | None = None
        self.tags: list[tuple[str, dict]] = []

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        self.tags.append((tag, attr))
        if tag == "thead":
            self._section = "header"
        elif tag == "tbody":
            self._section = "body"
        elif tag == "tr":
            self._row = []
        elif tag in ("th", "td") and self._row is not None:
            self._cell = {
                "tag": tag,
                "scope": attr.get("scope"),
                "rowspan": int(attr.get("rowspan", 1)),
                "colspan": int(attr.get("colspan", 1)),
                "text": "",
            }

    def handle_endtag(self, tag):
        if tag in ("th", "td") and self._cell is not None and self._row is not None:
            self._cell["text"] = self._cell["text"].strip()
            self._row.append(self._cell)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.sections[self._section].append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["text"] += data

    def to_grid(self):
        """把 HTML 表格还原为矩形网格 + 跨度列表。"""
        grids = {}
        spans = []
        for section in ("header", "body"):
            rows = self.sections[section]
            if not rows:
                grids[section] = []
                continue
            n_cols = sum(c["colspan"] for c in rows[0])
            total_rows = len(rows)
            grid = [["" for _ in range(n_cols)] for _ in range(total_rows)]
            occupied: set[tuple[int, int]] = set()
            for r, row in enumerate(rows):
                c = 0
                for cell in row:
                    while c < n_cols and (r, c) in occupied:
                        c += 1
                    if c >= n_cols:
                        break
                    grid[r][c] = cell["text"]
                    rs, cs = cell["rowspan"], cell["colspan"]
                    if rs > 1 or cs > 1:
                        spans.append(
                            {
                                "section": section,
                                "row": r,
                                "col": c,
                                "rowspan": rs,
                                "colspan": cs,
                                "text": cell["text"],
                            }
                        )
                    for rr in range(r, min(total_rows, r + rs)):
                        for cc in range(c, min(n_cols, c + cs)):
                            occupied.add((rr, cc))
                    c += cs
            grids[section] = grid
        return grids["header"], grids["body"], spans


def _parse_html(markup: str) -> _TableParser:
    parser = _TableParser()
    parser.feed(markup)
    parser.close()
    return parser


# ---------------------------------------------------------------------------
# GFM
# ---------------------------------------------------------------------------


def test_simple_table_renders_gfm_with_escaping() -> None:
    header = [["Name", "Note"]]
    rows = [["a|b", "line1\nline2"], ["x", "ok"]]
    result = build_table_v2(header, rows)
    assert result["render_format"] == "gfm"
    assert result["has_spans"] is False
    assert result["gfm_markdown"] is not None
    assert result["markdown"] == result["gfm_markdown"]
    assert result["html_markdown"] is not None
    assert result["header_row_count"] == 1
    gfm = result["gfm_markdown"]
    assert "a\\|b" in gfm
    assert "line1<br>line2" in gfm
    assert "| --- | --- |" in gfm
    assert gfm.splitlines()[0] == "| Name | Note |"
    assert result["cell_spans"] == []


def test_escape_gfm_cell_idempotent_pipe_and_br() -> None:
    assert escape_gfm_cell("a|b") == "a\\|b"
    assert escape_gfm_cell("a\\|b") == "a\\|b"
    assert escape_gfm_cell("x\ny") == "x<br>y"
    assert escape_gfm_cell("  spaced  ") == "spaced"


def test_render_gfm_table_zero_and_multi_header_rows() -> None:
    # 表头 0 行：不造分隔行
    no_header = render_gfm_table([], [["1", "2"], ["3", "4"]])
    assert no_header.splitlines() == ["| 1 | 2 |", "| 3 | 4 |"]
    assert "---" not in no_header
    # 多行表头：分隔行只在全部表头之后
    multi = render_gfm_table([["A", "B"], ["c", "d"]], [["1", "2"]])
    lines = multi.splitlines()
    assert lines[0] == "| A | B |"
    assert lines[1] == "| c | d |"
    assert lines[2] == "| --- | --- |"
    assert lines[3] == "| 1 | 2 |"
    result = build_table_v2([["A", "B"], ["c", "d"]], [["1", "2"]])
    assert result["header_row_count"] == 2
    assert result["render_format"] == "gfm"


def test_ragged_grid_padded_to_rectangle() -> None:
    result = build_table_v2([["A", "B"]], [["1"]])
    assert result["n_cols"] == 2
    assert "| 1 |  |" in result["markdown"]


# ---------------------------------------------------------------------------
# HTML（跨度 / 块级 / 表头跨行）
# ---------------------------------------------------------------------------


def test_colspan_rowspan_forces_html_and_gfm_none() -> None:
    header = [["Merged", ""]]
    rows = [["a", "b"], ["c", "d"]]
    spans = [
        {
            "section": "header",
            "row": 0,
            "col": 0,
            "rowspan": 1,
            "colspan": 2,
            "text": "Merged",
        }
    ]
    result = build_table_v2(header, rows, spans=spans)
    assert result["has_spans"] is True
    assert result["render_format"] == "html"
    assert result["gfm_markdown"] is None
    assert result["markdown"] == result["html_markdown"]
    assert result["cell_spans"] == spans
    html = result["html_markdown"]
    assert '<th scope="col" colspan="2">Merged</th>' in html
    assert "<thead>" in html and "<tbody>" in html
    # HTML 还原网格
    parsed_header, parsed_body, parsed_spans = _parse_html(html).to_grid()
    assert parsed_header == [["Merged", ""]]
    assert parsed_body == rows
    assert parsed_spans == spans


def test_body_rowspan_roundtrip_and_dependent_cell_empty() -> None:
    cells = [
        {"row": 0, "col": 0, "text": "Group"},
        {"row": 0, "col": 1, "text": "Val"},
        {"row": 1, "col": 0, "rowspan": 2, "text": "G1"},
        {"row": 1, "col": 1, "text": "1"},
        {"row": 2, "col": 1, "text": "2"},
    ]
    result = build_table_v2_from_cells(cells, header_row_count=1)
    assert result["render_format"] == "html"
    assert result["gfm_markdown"] is None
    assert result["has_spans"] is True
    assert result["header_rows"] == [["Group", "Val"]]
    assert result["rows"] == [["G1", "1"], ["", "2"]]
    assert result["cell_spans"] == [
        {
            "section": "body",
            "row": 0,
            "col": 0,
            "rowspan": 2,
            "colspan": 1,
            "text": "G1",
        }
    ]
    header, body, spans = _parse_html(result["html_markdown"]).to_grid()
    assert header == [["Group", "Val"]]
    assert body == [["G1", "1"], ["", "2"]]
    assert spans == result["cell_spans"]


def test_header_rowspan_forces_html() -> None:
    header = [["H", ""], ["sub1", "sub2"]]
    rows = [["1", "2"]]
    spans = [
        {
            "section": "header",
            "row": 0,
            "col": 0,
            "rowspan": 2,
            "colspan": 1,
            "text": "H",
        }
    ]
    result = build_table_v2(header, rows, spans=spans)
    assert result["has_spans"] is True
    assert result["render_format"] == "html"
    assert result["gfm_markdown"] is None
    assert 'rowspan="2"' in result["html_markdown"]


def test_block_level_cell_forces_html_even_without_spans() -> None:
    cells = [
        {"row": 0, "col": 0, "text": "A"},
        {"row": 0, "col": 1, "text": "B"},
        {"row": 1, "col": 0, "text": "para1\n\npara2"},
        {"row": 1, "col": 1, "text": "ok"},
    ]
    assert cell_has_block_content({"list": True}, "x")
    assert cell_has_block_content({}, "- item")
    assert cell_has_block_content({}, "$$\nx=1\n$$")
    assert cell_has_block_content({}, "a\n\nb")
    assert not cell_has_block_content({}, "plain text")
    result = build_table_v2_from_cells(cells, header_row_count=1)
    assert result["has_spans"] is False
    assert result["render_format"] == "html"
    assert result["gfm_markdown"] is None
    assert "para1<br><br>para2" in result["html_markdown"]


def test_nested_table_cell_not_flattened_into_gfm() -> None:
    cells = [
        {"row": 0, "col": 0, "text": "Outer"},
        {"row": 1, "col": 0, "nested_table": True, "text": "| a | b |\n| 1 | 2 |"},
    ]
    result = build_table_v2_from_cells(cells, header_row_count=1)
    assert result["render_format"] == "html"
    assert result["gfm_markdown"] is None


# ---------------------------------------------------------------------------
# warnings / quality
# ---------------------------------------------------------------------------


def test_cross_header_body_merge_split_warning() -> None:
    cells = [
        {"row": 0, "col": 0, "rowspan": 2, "text": "Spanning"},
        {"row": 0, "col": 1, "text": "B"},
        {"row": 1, "col": 1, "text": "y"},
    ]
    result = build_table_v2_from_cells(cells, header_row_count=1)
    assert any(w.startswith("span_split") for w in result["warnings"])
    assert "span_split" in result["quality"]["issues"]
    assert result["quality"]["trust"] == "suspect"
    # 拆成独立单元格：表头与表体各自保留锚点文本，不静默吞并
    assert result["header_rows"] == [["Spanning", "B"]]
    assert result["rows"] == [["Spanning", "y"]]
    assert result["cell_spans"] == []


def test_overlapping_cells_keep_first_and_warn() -> None:
    cells = [
        {"row": 0, "col": 0, "colspan": 2, "text": "First"},
        {"row": 0, "col": 1, "text": "Second"},
        {"row": 1, "col": 0, "text": "a"},
        {"row": 1, "col": 1, "text": "b"},
    ]
    assembled = assemble_grid(
        cells, header_row_count=1, n_rows=1, n_cols=2
    )
    assert any(w.startswith("cell_overlap") for w in assembled["warnings"])
    assert assembled["header_rows"] == [["First", ""]]
    assert "cell_overlap" in assembled["codes"]


def test_inconsistent_spans_suspect() -> None:
    # 网格与跨度不一致：锚点文本不同 + 从属格非空
    header = [["Wide", "Other"]]
    rows = [["x", "y"]]
    spans = [
        {
            "section": "header",
            "row": 0,
            "col": 0,
            "rowspan": 1,
            "colspan": 2,
            "text": "Different",
        }
    ]
    result = build_table_v2(header, rows, spans=spans)
    assert any(w.startswith("cell_span_mismatch") for w in result["warnings"])
    assert any(w.startswith("cell_overlap") for w in result["warnings"])
    assert result["quality"]["trust"] == "suspect"
    # 以网格为准
    assert result["cell_spans"][0]["text"] == "Wide"


def test_out_of_bounds_span_suspect() -> None:
    result = build_table_v2(
        [["A"]],
        [["1"]],
        spans=[
            {
                "section": "body",
                "row": 0,
                "col": 0,
                "rowspan": 5,
                "colspan": 5,
                "text": "1",
            }
        ],
    )
    assert any("cell_span_mismatch" in w for w in result["warnings"])
    assert result["quality"]["trust"] == "suspect"
    # 截断后退化为单格，不再记录跨度
    assert result["cell_spans"] == []
    assert result["render_format"] == "gfm"


# ---------------------------------------------------------------------------
# HTML 安全 / 语义
# ---------------------------------------------------------------------------


def test_html_escapes_text_and_has_no_style_script() -> None:
    cells = [
        {"row": 0, "col": 0, "colspan": 2, "text": "<script>alert(1)</script>"},
        {"row": 1, "col": 0, "text": "<img src=x onerror=1>"},
        {"row": 1, "col": 1, "text": 'a & "b"'},
    ]
    result = build_table_v2_from_cells(cells, header_row_count=1)
    html = result["html_markdown"]
    assert "<script" not in html
    assert "<img" not in html
    assert "style=" not in html
    for _tag, attr in _parse_html(html).tags:
        assert not any(k.startswith("on") for k in attr)
        assert "style" not in attr
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "a &amp; &quot;b&quot;" in html
    assert "&lt;img src=x onerror=1&gt;" in html
    tags = {tag for tag, _ in _parse_html(html).tags}
    assert tags <= {"table", "thead", "tbody", "tr", "th", "td"}


def test_html_row_header_scope_optional() -> None:
    html = render_html_table(
        [["Key", "Value"]],
        [["k", "1"]],
        cell_spans=[
            {
                "section": "header",
                "row": 0,
                "col": 0,
                "rowspan": 2,
                "colspan": 1,
                "text": "Key",
            }
        ],
        row_header_cols=1,
    )
    assert '<th scope="row"' in html


# ---------------------------------------------------------------------------
# 与 markdown v2 / table_extractor 对齐
# ---------------------------------------------------------------------------


def test_table_region_table_key_aligned_with_table_v2() -> None:
    table = build_table_v2_from_cells(
        [
            {"row": 0, "col": 0, "colspan": 2, "text": "H"},
            {"row": 1, "col": 0, "text": "1"},
            {"row": 1, "col": 1, "text": "2"},
        ],
        header_row_count=1,
    )
    pages = [
        {
            "page": 2,
            "blocks": [
                {
                    "block_type": "table",
                    "text": "",
                    "markdown": table["markdown"],
                    "table_key": "tbl:7:2",
                }
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    region = result["markdown_doc"]["protected_regions"][0]
    assert region["kind"] == "table"
    assert region["table_key"] == "tbl:7:2"
    assert region["text"] == table["html_markdown"]
    node = result["nodes"][0]
    assert node["node_type"] == "table"
    assert node["table_key"] == "tbl:7:2"
    assert node["protected_kinds"] == ["table"]


def test_upgrade_draft_to_v2_fields() -> None:
    draft = {
        "header_rows": [["A", "B"]],
        "rows": [["1", "2"]],
        "caption": "Table 1. demo",
        "quality": {"trust": "structured_unverified", "issues": []},
    }
    out = upgrade_table_draft_to_v2(draft)
    assert out is draft
    assert out["render_format"] == "gfm"
    assert out["has_spans"] is False
    assert out["gfm_markdown"] == out["markdown"]
    assert out["header_row_count"] == 1
    assert out["caption_text"] == "Table 1. demo"
    assert out["cell_spans"] == []


def test_extract_tables_table_v2_flag_and_default_unchanged() -> None:
    artifact = ParseArtifact(
        document_id=DOC_ID,
        parser="pymupdf",
        structure={
            "tables": [
                {
                    "table_key": "tbl:7:1",
                    "page": 1,
                    "header_rows": [["A", "B"]],
                    "rows": [["1", "2"]],
                    "caption": "Table 1",
                }
            ]
        },
    )
    v1 = extract_tables(artifact)
    v2 = extract_tables(artifact, table_v2=True)
    assert len(v1) == 1 and len(v2) == 1
    assert v1[0].markdown == v2[0].markdown  # 简单表 GFM 与 v1 渲染一致
    if hasattr(v2[0], "render_format"):
        assert v2[0].render_format == "gfm"
        assert v2[0].gfm_markdown == v2[0].markdown
        assert v2[0].html_markdown is not None
        assert v2[0].header_row_count == 1
        assert v2[0].caption_text == "Table 1"


def test_stage1_table_v2_default_off_and_opt_in() -> None:
    payload = {
        "status": "ok",
        "source": {"mode": "text-layer", "sha256": "abc"},
        "pages": [
            {
                "page": 1,
                "width": 100,
                "height": 200,
                "blocks": [
                    {
                        "block_id": "c1",
                        "block_type": "caption",
                        "text": "Table 1: Results",
                        "bbox": [0, 0, 100, 10],
                    }
                ],
                "tables": [
                    {
                        "block_id": "tb1",
                        "rows": [["A", "B"], ["1", "2"]],
                        "bbox": [0, 20, 100, 50],
                    }
                ],
            }
        ],
    }
    doc = Document(document_id=DOC_ID, user_id=1, filename="a.pdf")
    v1 = build_artifact_from_stage1(
        doc, payload, parser="pymupdf", parser_version="1", engine="pymupdf"
    )
    draft_v1 = v1.structure["tables"][0]
    assert "render_format" not in draft_v1
    v2 = build_artifact_from_stage1(
        doc,
        payload,
        parser="pymupdf",
        parser_version="1",
        engine="pymupdf",
        options=ParseOptions(extra={"table_v2": True}),
    )
    draft_v2 = v2.structure["tables"][0]
    assert draft_v2["render_format"] == "gfm"
    assert draft_v2["gfm_markdown"] is not None
    assert draft_v2["header_row_count"] >= 1
    assert draft_v2["caption_text"] == "Table 1: Results"
    assert v2.pages[0].blocks[-1]["markdown"] == draft_v2["markdown"]


def test_finalize_and_bind_helpers_still_work() -> None:
    header, rows, _quality = finalize_table_rows(
        {"rows": [["A", "B"], ["1", "2"]]}
    )
    assert header == [["A", "B"]]
    assert rows == [["1", "2"]]
    captions = [
        {"block_type": "caption", "text": "Table 1: x", "bbox": [0, 0, 10, 10]}
    ]
    tables = [{"bbox": [0, 20, 10, 40]}]
    bindings = bind_table_captions(captions, tables)
    assert bindings and bindings[0]["table_number"] == "1"
    assert ParsePage(page=1).page == 1
