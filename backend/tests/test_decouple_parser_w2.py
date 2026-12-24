"""W2-C1：表格结构/表头/Markdown/标题增强测试（`decoupling-v1.1`）。

覆盖：多行表头、合并单元格展开、无表头不伪造、跨页续表（同表号/continued/
页边保守推断/链式/无父表告警）、重复表头行去除、质量检查、标题层级与面包屑
单行化、锚点（页/标题/表题/表格/公式）、`extract_tables` 契约与表头补齐。
全部为 mock payload + 纯函数小样本，不调用任何模型/网络、不写库。
"""

from __future__ import annotations

import json
from pathlib import Path

from app.decouple.contracts import Document
from app.decouple.parsers import (
    DoclingParser,
    MinerUParser,
    PyMuPDFParser,
    assign_heading_paths,
    bind_table_captions,
    expand_merged_cell_spans,
    extract_tables,
    finalize_table_rows,
    heading_level,
    index_tables_by_key,
    is_continued_caption,
    link_continued_tables,
    parse_table_caption,
    parse_table_caption_info,
    render_document_markdown,
    render_page_markdown,
    resolve_header_rows,
)
from app.services import evidence_coverage as ec
from app.services import structured_parser as sp

DOC_ID = 7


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


def _enable_pymupdf(monkeypatch, tmp_path: Path) -> None:
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(exe))


def _enable_structured(monkeypatch, tmp_path: Path, engine: str) -> None:
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    exe = tmp_path / f"fake_{engine}.exe"
    exe.write_text("", encoding="utf-8")
    env = "DOCWISE_STAGE1_DOCLING_PYTHON" if engine == "docling" else (
        "DOCWISE_STAGE1_MINERU_PYTHON"
    )
    monkeypatch.setenv(env, str(exe))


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


def _block(block_id: str, text: str, y0: float, unit_h: float = 11.0) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "layout": _layout(y0, unit_h),
        "bbox": [60.0, y0, 500.0, y0 + unit_h],
    }


def _pymupdf_payload(pages: list[dict]) -> dict:
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": pages,
        "errors": {},
        "elapsed_ms": 12,
        "peak_rss_mb": 40.0,
    }


def _legacy_table(
    table_id: str,
    bbox: list[float],
    header_rows: list[list[str]],
    rows: list[list[str]],
    markdown: str = "",
) -> dict:
    return {
        "table_id": table_id,
        "bbox": bbox,
        "header_rows": header_rows,
        "rows": rows,
        "n_rows": len(rows),
        "n_cols": max([len(r) for r in header_rows + rows] or [0]),
        "markdown": markdown,
    }


def _raw_table(
    table_id: str,
    bbox: list[float],
    raw_rows: list[list[str | None]],
    header_names: list[str | None] | None = None,
    header_external: bool = False,
) -> dict:
    return {
        "table_id": table_id,
        "bbox": bbox,
        "raw_rows": raw_rows,
        "header_names": header_names,
        "header_external": header_external,
    }


def _structured_block(kind, label, text, bbox, table=None):
    return {
        "raw_index": 0,
        "label": label,
        "kind": kind,
        "text": text,
        "bbox": bbox,
        "captions": [],
        "table": table,
        "formula": None,
    }


def _structured_payload(engine: str, blocks: list[dict]) -> dict:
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
                "blocks": blocks,
            }
        ],
        "errors": {},
        "elapsed_ms": 10,
        "peak_rss_mb": 100.0,
    }


# ---------------------------------------------------------------------------
# 网格归一化：多行表头 / 合并单元格 / 无表头不伪造 / 质量
# ---------------------------------------------------------------------------


def test_normalize_grid_merged_header_and_multirow() -> None:
    raw = [
        ["Method Group", None, "Group B", "Notes"],
        ["Method", "Acc", "Score", "Time"],
        ["A", "0.9", "1.2", "3s"],
        ["B", "0.8", "1.5", "4s"],
    ]
    res = sp.normalize_table_grid(
        raw, ["Method Group", None, "Group B", "Notes"], False
    )
    assert res["header_rows"] == [
        ["Method Group", "Method Group", "Group B", "Notes"],
        ["Method", "Acc", "Score", "Time"],
    ]
    assert res["rows"] == [["A", "0.9", "1.2", "3s"], ["B", "0.8", "1.5", "4s"]]
    assert res["merged_cells_filled"] == 1
    assert res["header_source"] == "detected"
    assert res["n_rows"] == 2 and res["n_cols"] == 4
    # 合并展开造成的同名列不算 duplicate_header
    assert res["quality"] == {"trust": "structured_unverified", "issues": []}
    assert res["markdown"].startswith(
        "| Method Group | Method Group | Group B | Notes |\n"
        "| Method | Acc | Score | Time |\n| --- | --- | --- | --- |"
    )


def test_normalize_grid_rejects_numeric_first_row_as_header() -> None:
    raw = [["Alpha", "1", "2"], ["Beta", "3", "4"], ["Gamma", "5", "6"]]
    res = sp.normalize_table_grid(raw, ["Alpha", "1", "2"], False)
    assert res["header_rows"] == []
    assert res["rows"] == raw
    assert res["header_source"] == "rejected_numeric_first_row"
    assert res["quality"]["trust"] == "structured_unverified"
    # 没有 header_names 时也不认数字首行为表头
    res2 = sp.normalize_table_grid(raw, None, False)
    assert res2["header_rows"] == []
    assert res2["rows"] == raw
    assert res2["header_source"] == "none"


def test_normalize_grid_heuristic_header_when_names_missing() -> None:
    raw = [["Method", "Accuracy", "Time"], ["A", "0.91", "12s"], ["B", "0.87", "9s"]]
    res = sp.normalize_table_grid(raw, None, False)
    assert res["header_rows"] == [["Method", "Accuracy", "Time"]]
    assert res["rows"] == [["A", "0.91", "12s"], ["B", "0.87", "9s"]]
    assert res["header_source"] == "heuristic"


def test_normalize_grid_all_text_table_does_not_invent_header() -> None:
    raw = [["Name", "Role"], ["Alice", "Engineer"], ["Bob", "Designer"]]
    res = sp.normalize_table_grid(raw, None, False)
    assert res["header_rows"] == []
    assert res["rows"] == raw
    # 上游明确给了非数字表头候选时按上游（无数字矛盾）
    res2 = sp.normalize_table_grid(raw, ["Name", "Role"], False)
    assert res2["header_rows"] == [["Name", "Role"]]
    assert res2["rows"] == raw[1:]


def test_normalize_grid_external_header() -> None:
    raw = [["A", "0.9"], ["B", "0.8"]]
    res = sp.normalize_table_grid(raw, ["Method", "Acc"], True)
    assert res["header_rows"] == [["Method", "Acc"]]
    assert res["rows"] == raw
    assert res["header_source"] == "external"


def test_normalize_grid_ragged_padding_and_quality_issues() -> None:
    raw = [["H1", "H2", "H3"], ["1", "2"], ["3", "4", "5", "6"]]
    res = sp.normalize_table_grid(raw, ["H1", "H2", "H3"], False)
    assert all(len(row) == 4 for row in res["header_rows"] + res["rows"])
    assert res["header_rows"] == [["H1", "H2", "H3", ""]]
    assert res["rows"] == [["1", "2", "", ""], ["3", "4", "5", "6"]]
    issues = res["quality"]["issues"]
    assert "ragged_rows" in issues
    assert "ragged_header_rows" in issues
    assert "empty_header_cells" in issues
    assert res["quality"]["trust"] == "suspect"


def test_normalize_grid_repeated_header_row_removed() -> None:
    raw = [["X", "Y"], ["1", "2"], ["X", "Y"], ["3", "4"]]
    res = sp.normalize_table_grid(raw, ["X", "Y"], False)
    assert res["header_rows"] == [["X", "Y"]]
    assert res["rows"] == [["1", "2"], ["3", "4"]]
    assert "repeated_header_row" in res["quality"]["issues"]
    assert res["quality"]["trust"] == "suspect"


def test_normalize_grid_no_data_rows_and_empty() -> None:
    res = sp.normalize_table_grid([["H1", "H2"]], ["H1", "H2"], False)
    assert res["header_rows"] == [["H1", "H2"]]
    assert res["rows"] == []
    assert "no_data_rows" in res["quality"]["issues"]
    assert res["quality"]["trust"] == "suspect"
    empty = sp.normalize_table_grid([], None, False)
    assert empty["rows"] == [] and empty["header_rows"] == []
    assert "empty_table" in empty["issues"]
    blank = sp.normalize_table_grid([[None, None]], None, False)
    assert blank["rows"] == [] and "empty_table" in blank["issues"]


def test_normalize_grid_vertical_merge_fill() -> None:
    raw = [["Group", "Val"], ["A", "1"], [None, "2"]]
    res = sp.normalize_table_grid(raw, ["Group", "Val"], False)
    assert res["header_rows"] == [["Group", "Val"]]
    assert res["rows"] == [["A", "1"], ["A", "2"]]
    assert res["merged_cells_filled"] == 1


def test_table_quality_flags_and_clean_cases() -> None:
    bad = sp.table_quality([["H1", ""]], [["1", "2"]])
    assert "empty_header_cells" in bad["issues"]
    assert bad["trust"] == "suspect"
    no_rows = sp.table_quality([["H1", "H2"]], [])
    assert "no_data_rows" in no_rows["issues"]
    clean = sp.table_quality([["H1", "H2"]], [["1", "2"], ["3", "4"]])
    assert clean == {"trust": "structured_unverified", "issues": []}
    no_header = sp.table_quality([], [["Alpha", "1"], ["Beta", "2"]])
    assert no_header["trust"] == "structured_unverified"


def test_table_markdown_from_rows_with_and_without_header() -> None:
    with_header = sp.table_markdown_from_rows([["A", "B"]], [["1", "2"]])
    assert with_header == "| A | B |\n| --- | --- |\n| 1 | 2 |"
    without = sp.table_markdown_from_rows([], [["A", "B"], ["1", "2"]])
    assert without == "| A | B |\n| 1 | 2 |"
    escaped = sp.table_markdown_from_rows([["A|B", "C"]], [])
    assert escaped.startswith("| A\\|B | C |")


def test_detect_table_header_rows_conservative() -> None:
    header, rows = sp.detect_table_header_rows(
        [["Method", "Acc"], ["A", "0.9"], ["B", "0.8"]]
    )
    assert header == [["Method", "Acc"]]
    assert rows == [["A", "0.9"], ["B", "0.8"]]
    header, rows = sp.detect_table_header_rows([["Alpha", "1"], ["Beta", "2"]])
    assert header == []
    assert rows == [["Alpha", "1"], ["Beta", "2"]]
    header, rows = sp.detect_table_header_rows([["Name", "Role"], ["Alice", "Eng"]])
    assert header == []
    assert len(rows) == 2
    assert sp.detect_table_header_rows([]) == ([], [])


# ---------------------------------------------------------------------------
# 表题 / 续表标记 / 表题绑定
# ---------------------------------------------------------------------------


def test_parse_table_caption_continued_variants() -> None:
    info = parse_table_caption_info("Table 1 (continued): Results")
    assert info and info["table_id"] == "1"
    assert info["label"] == "Table 1"
    assert info["continued"] is True
    info = parse_table_caption_info("Table 2 (cont.)")
    assert info and info["continued"] is True and info["label"] == "Table 2"
    info = parse_table_caption_info("Tab. 3 (Cont'd)")
    assert info and info["continued"] is True and info["label"] == "Tab. 3"
    info = parse_table_caption_info("续表 1 结果")
    assert info and info["table_id"] == "1"
    assert info["label"] == "表 1"
    assert info["continued"] is True
    info = parse_table_caption_info("表 2（续）")
    assert info and info["continued"] is True and info["label"] == "表 2"
    info = parse_table_caption_info("表 3 续前页")
    assert info and info["continued"] is True
    info = parse_table_caption_info("Table 4: Results")
    assert info and info["continued"] is False
    assert parse_table_caption("Table 1 (continued)") == (
        "1",
        "Table 1 (continued)",
        "Table 1",
    )


def test_is_continued_caption_does_not_false_positive() -> None:
    assert is_continued_caption("Table 1 (continued)") is True
    assert is_continued_caption("Table 1 (cont.)") is True
    assert is_continued_caption("Table 1") is False
    assert is_continued_caption("Table 1 control group") is False
    assert is_continued_caption("表 1 持续效应") is False
    assert is_continued_caption("表 1（续）") is True
    assert is_continued_caption("") is False


def test_parse_table_caption_parity_with_evidence_coverage_w2() -> None:
    samples = [
        "Table E.5 Results",
        "Table 1 (continued): Results",
        "Table 2 (cont.)",
        "Tab. 3: x",
        "TABLE 1",
        "表 1 实验结果",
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


def test_bind_captions_global_nearest_does_not_steal() -> None:
    blocks = [
        {
            "block_id": "p0_b0",
            "text": "Table 2: Lower table",
            "block_type": "caption",
            "bbox": [60, 300, 200, 315],
        }
    ]
    tables = [
        {"bbox": [60, 60, 400, 110]},
        {"bbox": [60, 320, 400, 395]},
    ]
    bindings = bind_table_captions(blocks, tables)
    assert bindings[0] is None
    assert bindings[1]["table_number"] == "2"
    assert bindings[1]["caption_block_id"] == "p0_b0"

    # 表题夹在两表之间、离上表更近（下方表题风格）→ 绑给上表
    blocks2 = [
        {
            "block_id": "p0_b1",
            "text": "Table 1: Below caption",
            "block_type": "caption",
            "bbox": [60, 155, 200, 170],
        }
    ]
    tables2 = [{"bbox": [60, 100, 400, 150]}, {"bbox": [60, 300, 400, 350]}]
    bindings2 = bind_table_captions(blocks2, tables2)
    assert bindings2[0]["table_number"] == "1"
    assert bindings2[1] is None


# ---------------------------------------------------------------------------
# 跨页续表
# ---------------------------------------------------------------------------


def _draft(key, page, number=None, caption=None, bbox=None, n_cols=3,
           header_rows=None, rows=None, parent=None):
    return {
        "table_key": key,
        "page": page,
        "table_number": number,
        "caption": caption,
        "bbox": bbox,
        "n_cols": n_cols,
        "header_rows": header_rows or [],
        "rows": rows or [],
        "parent_table_key": parent,
    }


def test_link_continued_tables_same_number_and_chain() -> None:
    tables = [
        _draft(
            "tbl:7:1", 1, "1", "Table 1: Results", [60, 100, 400, 200],
            header_rows=[["H1", "H2", "H3"]], rows=[["1", "2", "3"]],
        ),
        _draft(
            "tbl:7:1", 2, "1", "Table 1 (continued)", [60, 80, 400, 160],
            rows=[["4", "5", "6"]],
        ),
        _draft(
            "tbl:7:1", 3, "1", "Table 1 (cont.)", [60, 80, 400, 160],
            rows=[["7", "8", "9"]],
        ),
    ]
    warnings = link_continued_tables(tables, {}, document_id=7)
    assert tables[0]["table_key"] == "tbl:7:1"
    assert tables[0]["parent_table_key"] is None
    assert tables[1]["table_key"] == "tbl:7:1:p2"
    assert tables[1]["parent_table_key"] == "tbl:7:1"
    assert tables[2]["table_key"] == "tbl:7:1:p3"
    assert tables[2]["parent_table_key"] == "tbl:7:1"
    assert sum("跨页续表" in w for w in warnings) == 2


def test_link_continued_tables_marker_without_parent_warns() -> None:
    tables = [
        _draft("tbl:7:2", 1, "2", "Table 2 (continued)", [60, 100, 400, 200]),
    ]
    warnings = link_continued_tables(tables, {}, document_id=7)
    assert tables[0]["parent_table_key"] is None
    assert tables[0]["table_key"] == "tbl:7:2"
    assert any("不编造 parent_table_key" in w for w in warnings)


def test_link_continued_tables_duplicate_number_same_page_warns() -> None:
    tables = [
        _draft("tbl:7:1", 1, "1", "Table 1: A", [60, 100, 400, 200]),
        _draft("tbl:7:1", 1, "1", "Table 1: B", [60, 300, 400, 400]),
    ]
    warnings = link_continued_tables(tables, {}, document_id=7)
    assert tables[1]["parent_table_key"] is None
    assert any("重复表号" in w for w in warnings)


def test_link_continued_tables_heuristic_page_edge() -> None:
    heights = {1: 842.0, 2: 842.0}
    root = _draft(
        "tbl:7:1", 1, "1", "Table 1: Results", [60, 720, 400, 810],
        header_rows=[["A", "B", "C"]], rows=[["1", "2", "3"]],
    )
    cont = _draft(
        "tbl:7:p2:1", 2, None, None, [60, 40, 400, 120],
        rows=[["4", "5", "6"]],
    )
    warnings = link_continued_tables([root, cont], heights, document_id=7)
    assert cont["parent_table_key"] == "tbl:7:1"
    assert any("无表题" in w and "续表" in w for w in warnings)

    # 负例：上一表不在页尾 / 本表不在页顶 / 列数不同 / 表头冲突
    not_bottom = _draft(
        "tbl:7:1", 1, "1", "Table 1", [60, 200, 400, 300],
        header_rows=[["A", "B", "C"]], rows=[["1", "2", "3"]],
    )
    cont2 = _draft(
        "tbl:7:p2:1", 2, None, None, [60, 40, 400, 120], rows=[["4", "5", "6"]]
    )
    link_continued_tables([not_bottom, cont2], heights, document_id=7)
    assert cont2["parent_table_key"] is None

    cont3 = _draft(
        "tbl:7:p2:1", 2, None, None, [60, 300, 400, 380], rows=[["4", "5", "6"]]
    )
    link_continued_tables([root, cont3], heights, document_id=7)
    assert cont3["parent_table_key"] is None

    cont4 = _draft(
        "tbl:7:p2:1", 2, None, None, [60, 40, 400, 120], n_cols=4,
        rows=[["4", "5", "6", "7"]],
    )
    link_continued_tables([root, cont4], heights, document_id=7)
    assert cont4["parent_table_key"] is None

    cont5 = _draft(
        "tbl:7:p2:1", 2, None, None, [60, 40, 400, 120],
        header_rows=[["X", "Y", "Z"]], rows=[["4", "5", "6"]],
    )
    link_continued_tables([root, cont5], heights, document_id=7)
    assert cont5["parent_table_key"] is None

    # 缺页高：保守不连
    cont6 = _draft(
        "tbl:7:p2:1", 2, None, None, [60, 40, 400, 120], rows=[["4", "5", "6"]]
    )
    link_continued_tables([root, cont6], {}, document_id=7)
    assert cont6["parent_table_key"] is None


def test_link_continued_tables_heuristic_points_to_root() -> None:
    heights = {1: 842.0, 2: 842.0, 3: 842.0}
    root = _draft(
        "tbl:7:1", 1, "1", "Table 1", [60, 720, 400, 810],
        header_rows=[["A", "B", "C"]], rows=[["1", "2", "3"]],
    )
    cont = _draft(
        "tbl:7:1:p2", 2, "1", "Table 1 (continued)", [60, 700, 400, 800],
        rows=[["4", "5", "6"]], parent="tbl:7:1",
    )
    cont2 = _draft(
        "tbl:7:p3:1", 3, None, None, [60, 40, 400, 120], rows=[["7", "8", "9"]]
    )
    link_continued_tables([root, cont, cont2], heights, document_id=7)
    assert cont2["parent_table_key"] == "tbl:7:1"


# ---------------------------------------------------------------------------
# 合并单元格（Docling 跨度）与结构化表头
# ---------------------------------------------------------------------------


def test_expand_merged_cell_spans() -> None:
    rows = [["H1", "H2"], ["A", "1"], ["", "2"]]
    cells = [
        {"text": "A", "r0": 1, "c0": 0, "r1": 3, "c1": 1},
    ]
    grid, filled = expand_merged_cell_spans(rows, cells)
    assert grid == [["H1", "H2"], ["A", "1"], ["A", "2"]]
    assert filled == 1
    # 不覆盖已有文本
    rows2 = [["H1", "H2"], ["A", "1"], ["B", "2"]]
    grid2, filled2 = expand_merged_cell_spans(rows2, cells)
    assert grid2 == rows2 and filled2 == 0
    assert expand_merged_cell_spans(rows, None) == (rows, 0)


def test_finalize_rows_structured_merged_multirow_header() -> None:
    rows = [
        ["Metrics", "", "Notes"],
        ["Method", "Acc", "Val"],
        ["A", "0.9", "1.2"],
        ["B", "0.8", "1.5"],
    ]
    cells = [
        {"text": "Metrics", "r0": 0, "c0": 0, "r1": 1, "c1": 2,
         "column_header": True},
        {"text": "Notes", "r0": 0, "c0": 2, "r1": 1, "c1": 3,
         "column_header": True},
        {"text": "Method", "r0": 1, "c0": 0, "r1": 2, "c1": 1,
         "column_header": True},
        {"text": "Acc", "r0": 1, "c0": 1, "r1": 2, "c1": 2,
         "column_header": True},
        {"text": "Val", "r0": 1, "c0": 2, "r1": 2, "c1": 3,
         "column_header": True},
    ]
    raw = {"rows": rows, "cells": cells}
    header_rows, data_rows, quality = finalize_table_rows(raw)
    assert header_rows == [
        ["Metrics", "Metrics", "Notes"],
        ["Method", "Acc", "Val"],
    ]
    assert data_rows == [["A", "0.9", "1.2"], ["B", "0.8", "1.5"]]
    assert "duplicate_header" not in quality["issues"]
    assert quality["trust"] == "structured_unverified"


def test_finalize_rows_no_flags_falls_back_to_conservative_heuristic() -> None:
    header, rows, quality = finalize_table_rows(
        {"rows": [["Method", "Acc"], ["A", "0.9"], ["B", "0.8"]], "cells": []}
    )
    assert header == [["Method", "Acc"]]
    assert rows == [["A", "0.9"], ["B", "0.8"]]
    assert quality["trust"] == "structured_unverified"
    header, rows, _ = finalize_table_rows(
        {"rows": [["Alpha", "1"], ["Beta", "2"], ["Gamma", "3"]], "cells": []}
    )
    assert header == []
    assert rows == [["Alpha", "1"], ["Beta", "2"], ["Gamma", "3"]]


# ---------------------------------------------------------------------------
# 端到端（mock payload）：PyMuPDF / Docling / MinerU
# ---------------------------------------------------------------------------


def test_parser_multipage_continuation_blocks_and_tables(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload(
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    _block("p0_b0", "1. Introduction", 52.8),
                    _block("p0_b1", "Body text.", 88.2),
                    _block("p0_b2", "Table 1: Results", 128.2),
                ],
                "tables": [
                    _legacy_table(
                        "p0_t0",
                        [60.0, 150.0, 460.0, 250.0],
                        [["Method", "Acc", "Time"]],
                        [["A", "0.9", "3s"]],
                    )
                ],
            },
            {
                "page": 2,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    _block("p1_b0", "Table 1 (continued): Results", 60.0),
                ],
                "tables": [
                    _legacy_table(
                        "p1_t0",
                        [60.0, 80.0, 460.0, 160.0],
                        [],
                        [["B", "0.8", "4s"]],
                    )
                ],
            },
        ]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.status == "ok"
    assert artifact.pages[0].tables == ["tbl:7:1"]
    assert artifact.pages[1].tables == ["tbl:7:1:p2"]
    first, second = artifact.structure["tables"]
    assert first["table_key"] == "tbl:7:1" and first["parent_table_key"] is None
    assert second["table_key"] == "tbl:7:1:p2"
    assert second["parent_table_key"] == "tbl:7:1"
    assert second["table_number"] == "1"
    assert second["caption"] == "Table 1 (continued): Results"
    assert second["caption_block_id"] == "p1_b0"
    assert second["header_rows"] == []
    block2 = next(
        b for b in artifact.pages[1].blocks if b["block_type"] == "table"
    )
    assert block2["table_key"] == "tbl:7:1:p2"
    assert block2["parent_table_key"] == "tbl:7:1"
    assert any("跨页续表" in w for w in artifact.warnings)

    tables = extract_tables(artifact, parse_artifact_id=9)
    assert [t.table_key for t in tables] == ["tbl:7:1", "tbl:7:1:p2"]
    assert tables[1].parent_table_key == tables[0].table_key
    assert tables[1].table_number == "1"
    assert tables[1].page == 2
    by_key = index_tables_by_key(tables)
    assert resolve_header_rows(tables[1], by_key) == [["Method", "Acc", "Time"]]
    md = artifact.markdown or ""
    assert '<a id="p0_t0"></a>' in md and '<a id="p1_t0"></a>' in md
    assert md.count('<a id="page-1"></a>') == 1
    assert md.count('<a id="page-2"></a>') == 1


def test_parser_raw_pymupdf_shape_end_to_end(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload(
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    _block("p0_b0", "Table 1: Results", 110.0),
                ],
                "tables": [
                    _raw_table(
                        "p0_t0",
                        [60.0, 145.0, 460.0, 245.0],
                        [
                            ["Method Group", None, "Group B", "Notes"],
                            ["Method", "Acc", "Score", "Time"],
                            ["A", "0.9", "1.2", "3s"],
                            ["B", "0.8", "1.5", "4s"],
                        ],
                        ["Method Group", None, "Group B", "Notes"],
                        False,
                    )
                ],
            }
        ]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    draft = artifact.structure["tables"][0]
    assert draft["header_rows"] == [
        ["Method Group", "Method Group", "Group B", "Notes"],
        ["Method", "Acc", "Score", "Time"],
    ]
    assert draft["rows"] == [["A", "0.9", "1.2", "3s"], ["B", "0.8", "1.5", "4s"]]
    assert draft["quality"] == {"trust": "structured_unverified", "issues": []}
    assert not any("可疑" in w for w in artifact.warnings)
    assert draft["markdown"].startswith("| Method Group | Method Group |")
    # 文本块保留（表题不落在表内）
    assert any(b["block_type"] == "caption" for b in artifact.pages[0].blocks)


def test_structured_parser_default_unchanged_with_raw_table_payload(
    tmp_path, monkeypatch
) -> None:
    pdf = _pdf(tmp_path)
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload(
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p0_b0", "hello world", 80.0)],
                "tables": [
                    _raw_table(
                        "p0_t0",
                        [60.0, 145.0, 460.0, 245.0],
                        [["Method", "Acc"], ["A", "0.9"]],
                        ["Method", "Acc"],
                        False,
                    )
                ],
            }
        ]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    default_result = sp.parse_document(str(pdf))
    assert default_result["status"] == "ok"
    assert default_result["pages"][0]["tables"] == []
    with_tables = sp.parse_document(str(pdf), extract_tables=True)
    table = with_tables["pages"][0]["tables"][0]
    assert table["header_rows"] == [["Method", "Acc"]]
    assert table["rows"] == [["A", "0.9"]]
    assert table["header_source"] == "detected"


def test_parser_docling_merged_cells_end_to_end(tmp_path, monkeypatch) -> None:
    _enable_structured(monkeypatch, tmp_path, "docling")
    table = {
        "rows": [
            ["Metrics", "", "Notes"],
            ["Method", "Acc", "Val"],
            ["A", "0.9", "1.2"],
            ["B", "0.8", "1.5"],
        ],
        "cells": [
            {"text": "Metrics", "r0": 0, "c0": 0, "r1": 1, "c1": 2,
             "column_header": True},
            {"text": "Notes", "r0": 0, "c0": 2, "r1": 1, "c1": 3,
             "column_header": True},
            {"text": "Method", "r0": 1, "c0": 0, "r1": 2, "c1": 1,
             "column_header": True},
            {"text": "Acc", "r0": 1, "c0": 1, "r1": 2, "c1": 2,
             "column_header": True},
            {"text": "Val", "r0": 1, "c0": 2, "r1": 2, "c1": 3,
             "column_header": True},
        ],
        "markdown": "",
    }
    blocks = [
        _structured_block(
            "text", "table_caption", "Table 1: Results", [40, 80, 200, 95]
        ),
        _structured_block(
            "table", "table", "x", [40, 100, 500, 220], table=table
        ),
    ]
    payload = _structured_payload("docling", blocks)
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = DoclingParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "docling"
    draft = artifact.structure["tables"][0]
    assert draft["table_number"] == "1"
    assert draft["header_rows"] == [
        ["Metrics", "Metrics", "Notes"],
        ["Method", "Acc", "Val"],
    ]
    assert draft["rows"] == [["A", "0.9", "1.2"], ["B", "0.8", "1.5"]]
    assert draft["n_rows"] == 2 and draft["n_cols"] == 3
    assert draft["quality"]["trust"] == "structured_unverified"
    assert "| Metrics | Metrics | Notes |" in draft["markdown"]


def test_parser_mineru_no_cells_header_and_no_fabrication(
    tmp_path, monkeypatch
) -> None:
    _enable_structured(monkeypatch, tmp_path, "mineru")
    table = {
        "rows": [["Alpha", "1", "2"], ["Beta", "3", "4"], ["Gamma", "5", "6"]],
        "cells": [],
        "markdown": "",
    }
    blocks = [
        _structured_block("table", "table", "x", [40, 100, 500, 220], table=table)
    ]
    payload = _structured_payload("mineru", blocks)
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = MinerUParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.parser == "mineru"
    draft = artifact.structure["tables"][0]
    assert draft["table_number"] is None
    assert draft["caption"] is None
    assert draft["table_label"] is None
    assert draft["table_key"] == "tbl:7:p1:1"
    # 数字首行不认表头、不编造表头
    assert draft["header_rows"] == []
    assert draft["rows"] == [
        ["Alpha", "1", "2"],
        ["Beta", "3", "4"],
        ["Gamma", "5", "6"],
    ]
    assert draft["source_channel"] == "mineru"


def test_parser_malformed_tables_skipped_without_crash(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload(
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p0_b0", "Body only.", 80.0)],
                "tables": [
                    "not-a-dict",
                    {"table_id": "p0_t0", "raw_rows": []},
                    {"table_id": "p0_t1", "raw_rows": [[None, None]]},
                    _raw_table(
                        "p0_t2",
                        [60.0, 150.0, 400.0, 200.0],
                        [["H1", "H2"], ["1", "2"]],
                        ["H1", "H2"],
                        False,
                    ),
                ],
            }
        ]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    assert artifact.status == "ok"
    assert [t["table_key"] for t in artifact.structure["tables"]] == ["tbl:7:p1:1"]
    assert artifact.structure["tables"][0]["header_rows"] == [["H1", "H2"]]
    assert artifact.pages[0].tables == ["tbl:7:p1:1"]


# ---------------------------------------------------------------------------
# 标题 / 面包屑 / 锚点
# ---------------------------------------------------------------------------


def test_heading_level_w2_additions() -> None:
    assert heading_level("I. INTRODUCTION", "heading") == 2
    assert heading_level("II. Methods", "heading") == 2
    assert heading_level("III. RESULTS", "heading") == 2
    assert heading_level("第一章 绪论", "heading") == 2
    assert heading_level("第 2 节 方法", "heading") == 3
    assert heading_level("第一部分 概述", "heading") == 2
    assert heading_level("1) Methods", "heading") == 2
    assert heading_level("（一）实验", "heading") == 3
    assert heading_level("1.2.3 Detail", "heading") == 4
    assert heading_level("Abstract", "heading") == 2
    assert heading_level("Title", "title") == 1


def test_heading_path_multiline_heading_normalized() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {
                    "block_id": "p0_b0",
                    "text": "1. Introduction\nand Scope",
                    "block_type": "heading",
                },
                {
                    "block_id": "p0_b1",
                    "text": "Body text.",
                    "block_type": "body",
                },
            ],
        }
    ]
    headings = assign_heading_paths(pages)
    blocks = pages[0]["blocks"]
    assert blocks[0]["heading_path"] == ["1. Introduction and Scope"]
    assert blocks[1]["heading_path"] == ["1. Introduction and Scope"]
    assert headings[0]["text"] == "1. Introduction and Scope"
    assert headings[0]["level"] == 2
    # 块原文不改
    assert "\n" in blocks[0]["text"]
    md = render_page_markdown(pages[0])
    assert "## 1. Introduction and Scope" in md
    assert "## 1. Introduction\n" not in md


def test_anchors_for_caption_formula_table_and_page_once() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {"block_id": "p0_b0", "text": "1. Introduction",
                 "block_type": "heading"},
                {"block_id": "p0_b1", "text": "Body.", "block_type": "body"},
                {"block_id": "p0_b2", "text": "Table 1: Results",
                 "block_type": "caption"},
                {"block_id": "p0_t0", "text": "| A | B |", "block_type": "table",
                 "markdown": "| A | B |\n| --- | --- |\n| 1 | 2 |"},
                {"block_id": "p0_f0", "text": "E=mc^2", "block_type": "formula",
                 "latex": "E=mc^2"},
            ],
        }
    ]
    assign_heading_paths(pages)
    blocks = {b["block_id"]: b for b in pages[0]["blocks"]}
    assert blocks["p0_b0"]["markdown_anchor"] == "p0_b0"
    assert blocks["p0_b2"]["markdown_anchor"] == "p0_b2"
    assert blocks["p0_t0"]["markdown_anchor"] == "p0_t0"
    assert blocks["p0_f0"]["markdown_anchor"] == "p0_f0"
    assert blocks["p0_b1"]["markdown_anchor"] == "page-1"
    page_md = render_page_markdown(pages[0])
    assert '<a id="p0_b2"></a>\nTable 1: Results' in page_md
    assert '<a id="p0_t0"></a>' in page_md
    assert '<a id="p0_f0"></a>\n$$E=mc^2$$' in page_md
    assert '<a id="page-1"></a>' not in page_md
    doc_md = render_document_markdown(pages)
    assert doc_md.count('<a id="page-1"></a>') == 1
    assert doc_md.startswith('<a id="page-1"></a>')


# ---------------------------------------------------------------------------
# extract_tables / 表头补齐 / 降级
# ---------------------------------------------------------------------------


def test_extract_tables_table_v1_and_resolve_header_cycle_safe(tmp_path, monkeypatch):
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload(
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p0_b0", "Table 1: A", 100.0)],
                "tables": [
                    _legacy_table(
                        "p0_t0",
                        [60.0, 120.0, 400.0, 200.0],
                        [["H1", "H2"]],
                        [["1", "2"]],
                    )
                ],
            },
            {
                "page": 2,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p1_b0", "Table 1 (continued)", 60.0)],
                "tables": [
                    _legacy_table(
                        "p1_t0",
                        [60.0, 80.0, 400.0, 160.0],
                        [],
                        [["3", "4"]],
                    )
                ],
            },
        ]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    tables = extract_tables(artifact, parse_artifact_id=11)
    assert len(tables) == 2
    parent, child = tables
    assert parent.schema_version == "table.v1"
    assert parent.parent_table_key is None
    assert parent.evidence_status == "unverified"
    assert parent.source_channel == "text-layer"
    assert child.parent_table_key == parent.table_key
    assert child.n_rows == 1 and child.n_cols == 2
    assert child.table_number == "1"
    by_key = index_tables_by_key(tables)
    assert resolve_header_rows(child, by_key) == [["H1", "H2"]]
    # 环引用安全返回 []
    a = {"table_key": "tbl:7:1", "parent_table_key": "tbl:7:2", "header_rows": []}
    b = {"table_key": "tbl:7:2", "parent_table_key": "tbl:7:1", "header_rows": []}
    assert resolve_header_rows(a, {"tbl:7:1": a, "tbl:7:2": b}) == []
    assert resolve_header_rows({"table_key": "x", "header_rows": []}, {}) == []


def test_artifact_json_roundtrip_with_continuation(tmp_path, monkeypatch) -> None:
    _enable_pymupdf(monkeypatch, tmp_path)
    payload = _pymupdf_payload(
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p0_b0", "Table 1: A", 100.0)],
                "tables": [
                    _legacy_table(
                        "p0_t0", [60.0, 120.0, 400.0, 200.0],
                        [["H1", "H2"]], [["1", "2"]],
                    )
                ],
            },
            {
                "page": 2,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p1_b0", "Table 1 (continued)", 60.0)],
                "tables": [
                    _legacy_table(
                        "p1_t0", [60.0, 80.0, 400.0, 160.0], [], [["3", "4"]]
                    )
                ],
            },
        ]
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    artifact = PyMuPDFParser().parse(_doc(), str(_pdf(tmp_path)))
    data = json.loads(json.dumps(artifact.to_dict(), ensure_ascii=False))
    assert data["structure"]["tables"][1]["parent_table_key"] == "tbl:7:1"
    assert data["pages"][1]["tables"] == ["tbl:7:1:p2"]
