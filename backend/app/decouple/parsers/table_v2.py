"""Table v2：GFM / HTML 双表示 + 合并单元格跨度（`table.v2`，契约 §2）。

纯函数实现：不读库、不调模型、不依赖翻译。v2 只在显式开关下启用
（`ParseOptions.extra["table_v2"]=True` 或直接调用本模块），默认路径保持 v1
（`table_extractor.py` 原有行为不变）。

规则（契约 §2.2）：
- `render_format="html"` 当且仅当：任一单元格 `rowspan>1`/`colspan>1`，或单元格含
  块级内容（多段/列表/嵌套表/块级公式），或表头跨行；
- 否则 `gfm`：单元格内 `|` 转义 `\\|`、换行 `<br>`、表头后出 `---` 分隔行；
- `has_spans=True` 时 `gfm_markdown=None`（不降级伪造 GFM）；
- `header_rows` / `rows` 仍是**矩形网格**，被合并覆盖的从属格为 `""`；
- 跨 header→body 合并拆成独立单元格并写 warning `span_split`；
  网格重叠写 warning `cell_overlap` 并保留先到者；网格与 `cell_spans` 不一致
  写 warning `cell_span_mismatch` 且 `quality.trust="suspect"`；
- HTML：`<thead>/<tbody>`、`<th scope="col">`（表头）/`<th scope="row">`（显式
  `row_header_cols>0` 时）、所有文本 HTML 转义、不输出样式/脚本/事件属性/外链资源。
"""

from __future__ import annotations

import html
import re
from typing import Any

from ...services.structured_parser import table_quality

_LINE_BREAK_RE = re.compile(r"\r\n|\r")
_LIST_MARK_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)")
_BULLET_MARK_RE = re.compile(r"^\s*[-*+]\s+")
_PIPE_RE = re.compile(r"(?<!\\)\|")
_WARN_CODES = ("span_split", "cell_overlap", "cell_span_mismatch")

_HTML_FORMATS = ("html",)


# ---------------------------------------------------------------------------
# 文本归一化 / 转义
# ---------------------------------------------------------------------------


def _norm_cell_text(value: Any) -> str:
    """网格单元格文本：统一换行、去首尾空白；内部空白/换行不动。"""
    if value is None:
        return ""
    text = _LINE_BREAK_RE.sub("\n", str(value))
    return text.strip()


def _norm_grid(grid: Any, n_cols: int | None = None) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in grid or []:
        if isinstance(row, (list, tuple)):
            rows.append([_norm_cell_text(c) for c in row])
        else:
            rows.append([_norm_cell_text(row)])
    width = n_cols if n_cols is not None else max([len(r) for r in rows] or [0])
    for row in rows:
        if len(row) < width:
            row.extend([""] * (width - len(row)))
        elif len(row) > width:
            del row[width:]
    return rows


def escape_gfm_cell(value: Any) -> str:
    """GFM 单元格：`|` 转 `\\|`（已转义不重复），换行转 `<br>`。"""
    text = _norm_cell_text(value)
    text = text.replace("\n", "<br>")
    return _PIPE_RE.sub(r"\\|", text)


def _escape_html_cell(value: Any) -> str:
    text = _norm_cell_text(value)
    escaped = html.escape(text, quote=True)
    return escaped.replace("\n", "<br>")


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def render_gfm_table(
    header_rows: list[list[str]],
    rows: list[list[str]],
) -> str:
    """GFM 管道表：表头行 + 分隔行（有表头时），再输出数据行；空表返回 ""。"""
    header = _norm_grid(header_rows)
    body = _norm_grid(rows)
    n_cols = max([len(r) for r in header + body] or [0])
    if n_cols == 0:
        return ""
    header = _norm_grid(header, n_cols)
    body = _norm_grid(body, n_cols)

    def line(cells: list[str]) -> str:
        return "| " + " | ".join(escape_gfm_cell(c) for c in cells) + " |"

    out: list[str] = []
    if header:
        for row in header:
            out.append(line(row))
        out.append("| " + " | ".join("---" for _ in range(n_cols)) + " |")
    for row in body:
        out.append(line(row))
    return "\n".join(out)


def render_html_table(
    header_rows: list[list[str]],
    rows: list[list[str]],
    *,
    cell_spans: list[dict[str, Any]] | None = None,
    row_header_cols: int = 0,
) -> str:
    """完整 `<table>`（`<thead>/<tbody>`）；`cell_spans` 为锚点跨度（>1 才记录）。"""
    header = _norm_grid(header_rows)
    body = _norm_grid(rows)
    n_cols = max([len(r) for r in header + body] or [0])
    if n_cols == 0:
        return ""
    header = _norm_grid(header, n_cols)
    body = _norm_grid(body, n_cols)

    span_map: dict[tuple[str, int, int], tuple[int, int]] = {}
    for span in cell_spans or []:
        if not isinstance(span, dict):
            continue
        try:
            section = str(span.get("section") or "body")
            r = int(span.get("row", 0))
            c = int(span.get("col", 0))
            rs = max(1, int(span.get("rowspan", 1)))
            cs = max(1, int(span.get("colspan", 1)))
        except (TypeError, ValueError):
            continue
        if section not in ("header", "body"):
            continue
        grid = header if section == "header" else body
        if not (0 <= r < len(grid) and 0 <= c < n_cols):
            continue
        span_map[(section, r, c)] = (rs, cs)

    def covered(section: str, grid: list[list[str]]) -> set[tuple[int, int]]:
        out: set[tuple[int, int]] = set()
        for (sec, r, c), (rs, cs) in span_map.items():
            if sec != section:
                continue
            for rr in range(r, min(len(grid), r + rs)):
                for cc in range(c, min(n_cols, c + cs)):
                    if (rr, cc) != (r, c):
                        out.add((rr, cc))
        return out

    def emit_rows(
        section: str, grid: list[list[str]], cov: set[tuple[int, int]]
    ) -> list[str]:
        lines: list[str] = []
        for r, row in enumerate(grid):
            cells: list[str] = []
            for c, value in enumerate(row):
                if (r, c) in cov:
                    continue
                rs, cs = span_map.get((section, r, c), (1, 1))
                attrs = ""
                if rs > 1:
                    attrs += f' rowspan="{rs}"'
                if cs > 1:
                    attrs += f' colspan="{cs}"'
                content = _escape_html_cell(value)
                if section == "header":
                    cells.append(f'<th scope="col"{attrs}>{content}</th>')
                elif c < row_header_cols:
                    cells.append(f'<th scope="row"{attrs}>{content}</th>')
                else:
                    cells.append(f"<td{attrs}>{content}</td>")
            lines.append("<tr>\n" + "\n".join(cells) + "\n</tr>")
        return lines

    parts: list[str] = ["<table>"]
    if header:
        parts.append("<thead>")
        parts.extend(emit_rows("header", header, covered("header", header)))
        parts.append("</thead>")
    if body:
        parts.append("<tbody>")
        parts.extend(emit_rows("body", body, covered("body", body)))
        parts.append("</tbody>")
    parts.append("</table>")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 网格装配（原始单元格 → 矩形网格 + 跨度 + warnings）
# ---------------------------------------------------------------------------


def cell_has_block_content(cell: dict[str, Any], raw_text: str) -> bool:
    """单元格是否含块级内容（多段/列表/嵌套表/块级公式）。"""
    if cell.get("block") or cell.get("nested_table") or cell.get("list"):
        return True
    if cell.get("display_math") or int(cell.get("paragraphs", 0) or 0) >= 2:
        return True
    text = _LINE_BREAK_RE.sub("\n", raw_text or "")
    if "\n\n" in text:
        return True
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if any(_BULLET_MARK_RE.match(ln) for ln in lines):
        return True
    if len(lines) >= 2 and any(_LIST_MARK_RE.match(ln) for ln in lines):
        return True
    stripped = text.strip()
    if stripped.startswith("$$") and stripped.endswith("$$") and len(stripped) > 4:
        return True
    return "<table" in text.lower()


def assemble_grid(
    cells: list[dict[str, Any]],
    *,
    header_row_count: int,
    n_rows: int,
    n_cols: int,
) -> dict[str, Any]:
    """把原始单元格（全局行列 + 跨度）装配成矩形网格与 `cell_spans`。

    `cells`：`[{row, col, rowspan?, colspan?, text?, block?}, ...]`（行号以整表
    0 起，表头占前 `header_row_count` 行）。规则：
    - 跨 header→body 合并拆成独立单元格（`span_split`）；
    - 重叠冲突保留先到者、后到者退化为锚点单格（`cell_overlap`）；
    - 越界跨度按网格边界截断并写 `cell_span_mismatch`。
    返回 `{header_rows, rows, cell_spans, warnings, codes, has_block_cells}`。
    """
    warnings: list[str] = []
    codes: set[str] = set()
    h = max(0, int(header_row_count))
    total = h + max(0, int(n_rows))
    ncols = max(0, int(n_cols))
    grid = [["" for _ in range(ncols)] for _ in range(total)]
    occupancy: list[list[tuple[int, int] | None]] = [
        [None for _ in range(ncols)] for _ in range(total)
    ]
    pieces: list[dict[str, Any]] = []
    has_block = False

    for idx, cell in enumerate(cells or []):
        if not isinstance(cell, dict):
            continue
        try:
            r0 = int(cell.get("row", 0))
            c0 = int(cell.get("col", 0))
            rs = max(1, int(cell.get("rowspan", 1) or 1))
            cs = max(1, int(cell.get("colspan", 1) or 1))
        except (TypeError, ValueError):
            warnings.append(f"cell_span_mismatch: 第 {idx} 个单元格坐标非法，已跳过")
            codes.add("cell_span_mismatch")
            continue
        raw_text = _LINE_BREAK_RE.sub("\n", str(cell.get("text") or ""))
        if r0 < 0 or c0 < 0 or r0 >= total or c0 >= ncols:
            warnings.append(
                f"cell_span_mismatch: 单元格 ({r0},{c0}) "
                f"超出网格 {total}x{ncols}，已跳过"
            )
            codes.add("cell_span_mismatch")
            continue
        r1 = min(r0 + rs, total)
        c1 = min(c0 + cs, ncols)
        if r1 - r0 != rs or c1 - c0 != cs:
            warnings.append(
                f"cell_span_mismatch: 单元格 ({r0},{c0}) 跨度超出网格边界，已截断"
            )
            codes.add("cell_span_mismatch")
        text = _norm_cell_text(raw_text)
        block = cell_has_block_content(cell, raw_text)
        if h and r0 < h < r1:
            # 跨 header→body：拆成表头格 + 表体格，不静默吞并
            warnings.append(
                f"span_split: 单元格 ({r0},{c0}) 跨表头/表体合并，已拆为独立单元格"
            )
            codes.add("span_split")
            pieces.append(
                {
                    "order": idx,
                    "r0": r0,
                    "r1": h,
                    "c0": c0,
                    "c1": c1,
                    "text": text,
                    "block": block,
                }
            )
            pieces.append(
                {
                    "order": idx,
                    "r0": h,
                    "r1": r1,
                    "c0": c0,
                    "c1": c1,
                    "text": text,
                    "block": block,
                }
            )
        else:
            pieces.append(
                {
                    "order": idx,
                    "r0": r0,
                    "r1": r1,
                    "c0": c0,
                    "c1": c1,
                    "text": text,
                    "block": block,
                }
            )

    pieces.sort(key=lambda p: (p["r0"], p["c0"], p["order"], p["r1"], p["c1"]))
    placed: list[dict[str, Any]] = []
    for piece in pieces:
        r0, r1, c0, c1 = (
            piece["r0"],
            piece["r1"],
            piece["c0"],
            piece["c1"],
        )
        if occupancy[r0][c0] is not None:
            warnings.append(
                f"cell_overlap: 单元格 ({r0},{c0}) 与该格已有锚点重叠，保留先到者"
            )
            codes.add("cell_overlap")
            continue
        overlap = any(
            occupancy[r][c] is not None
            for r in range(r0, r1)
            for c in range(c0, c1)
            if (r, c) != (r0, c0)
        )
        if overlap:
            warnings.append(
                f"cell_overlap: 单元格 ({r0},{c0}) 覆盖区与已有单元格重叠，"
                "保留先到者并退化为单格"
            )
            codes.add("cell_overlap")
            r1, c1 = r0 + 1, c0 + 1
        grid[r0][c0] = piece["text"]
        for r in range(r0, r1):
            for c in range(c0, c1):
                occupancy[r][c] = (r0, c0)
                if (r, c) != (r0, c0):
                    grid[r][c] = ""
        if piece["block"]:
            has_block = True
        if r1 - r0 > 1 or c1 - c0 > 1:
            placed.append(
                {
                    "r0": r0,
                    "c0": c0,
                    "r1": r1,
                    "c1": c1,
                    "text": piece["text"],
                }
            )

    cell_spans: list[dict[str, Any]] = []
    for item in sorted(placed, key=lambda s: (s["r0"], s["c0"])):
        r0 = item["r0"]
        section = "header" if r0 < h else "body"
        rel_row = r0 if section == "header" else r0 - h
        cell_spans.append(
            {
                "section": section,
                "row": rel_row,
                "col": item["c0"],
                "rowspan": item["r1"] - r0,
                "colspan": item["c1"] - item["c0"],
                "text": item["text"],
            }
        )
    header_rows = [list(row) for row in grid[:h]]
    rows = [list(row) for row in grid[h:]]
    return {
        "header_rows": header_rows,
        "rows": rows,
        "cell_spans": cell_spans,
        "warnings": warnings,
        "codes": codes,
        "has_block_cells": has_block,
    }


# ---------------------------------------------------------------------------
# Table v2 构建
# ---------------------------------------------------------------------------


def _validate_spans(
    spans: list[dict[str, Any]] | None,
    header_rows: list[list[str]],
    rows: list[list[str]],
    n_cols: int,
    warnings: list[str],
    codes: set[str],
) -> list[dict[str, Any]]:
    """校验并按网格修正 `cell_spans`（网格为权威；不一致写 warning）。"""
    clean: list[dict[str, Any]] = []
    occupied: set[tuple[str, int, int]] = set()
    grids = {"header": header_rows, "body": rows}
    ordered = sorted(
        [s for s in (spans or []) if isinstance(s, dict)],
        key=lambda s: (
            str(s.get("section") or "body") != "header",
            _safe_int(s.get("row"), 0),
            _safe_int(s.get("col"), 0),
        ),
    )
    for span in ordered:
        section = str(span.get("section") or "body")
        if section not in grids:
            warnings.append(f"cell_span_mismatch: 未知 section {section!r}，已忽略")
            codes.add("cell_span_mismatch")
            continue
        grid = grids[section]
        row = _safe_int(span.get("row"), -1)
        col = _safe_int(span.get("col"), -1)
        rowspan = max(1, _safe_int(span.get("rowspan"), 1))
        colspan = max(1, _safe_int(span.get("colspan"), 1))
        if row < 0 or col < 0 or row >= len(grid) or col >= n_cols:
            warnings.append(
                f"cell_span_mismatch: 跨度锚点 ({section},{row},{col}) 越界，已忽略"
            )
            codes.add("cell_span_mismatch")
            continue
        if row + rowspan > len(grid):
            warnings.append(
                f"cell_span_mismatch: 跨度 ({section},{row},{col}) 行越界，已截断"
            )
            codes.add("cell_span_mismatch")
            rowspan = len(grid) - row
        if col + colspan > n_cols:
            warnings.append(
                f"cell_span_mismatch: 跨度 ({section},{row},{col}) 列越界，已截断"
            )
            codes.add("cell_span_mismatch")
            colspan = n_cols - col
        if rowspan <= 1 and colspan <= 1:
            continue
        if (section, row, col) in occupied:
            warnings.append(
                f"cell_overlap: 跨度锚点 ({section},{row},{col}) "
                "与已有跨度重叠，保留先到者"
            )
            codes.add("cell_overlap")
            continue
        grid_text = grid[row][col]
        provided = span.get("text")
        text = grid_text
        if provided is not None and _norm_cell_text(provided) != grid_text:
            if not grid_text:
                grid[row][col] = _norm_cell_text(provided)
                text = grid[row][col]
            else:
                warnings.append(
                    f"cell_span_mismatch: 跨度文本与网格 "
                    f"({section},{row},{col}) 不一致，以网格为准"
                )
                codes.add("cell_span_mismatch")
        # 从属格必须为 ""；非空 → 冲突，保留锚点、清从属格
        for rr in range(row, row + rowspan):
            for cc in range(col, col + colspan):
                if (rr, cc) == (row, col):
                    continue
                if grid[rr][cc] != "":
                    warnings.append(
                        f"cell_overlap: 从属格 ({section},{rr},{cc}) 非空，"
                        f"与跨度锚点 ({section},{row},{col}) 重叠，保留先到者"
                    )
                    codes.add("cell_overlap")
                    grid[rr][cc] = ""
        for rr in range(row, row + rowspan):
            for cc in range(col, col + colspan):
                occupied.add((section, rr, cc))
        clean.append(
            {
                "section": section,
                "row": row,
                "col": col,
                "rowspan": rowspan,
                "colspan": colspan,
                "text": text,
            }
        )
    return clean


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def build_table_v2(
    header_rows: list[list[str]],
    rows: list[list[str]],
    *,
    spans: list[dict[str, Any]] | None = None,
    block_cells: bool = False,
    caption: str | None = None,
    quality: dict[str, Any] | None = None,
    warnings: list[str] | None = None,
    row_header_cols: int = 0,
) -> dict[str, Any]:
    """构建 Table v2 全部字段（纯函数；入参网格为权威矩形网格）。"""
    warn_list: list[str] = list(warnings or [])
    codes: set[str] = set()
    for warning in warn_list:
        code = str(warning).split(":", 1)[0].strip()
        if code in _WARN_CODES:
            codes.add(code)
    header = _norm_grid(header_rows)
    body = _norm_grid(rows)
    n_cols = max([len(r) for r in header + body] or [0])
    header = _norm_grid(header, n_cols)
    body = _norm_grid(body, n_cols)

    cell_spans = _validate_spans(
        spans, header, body, n_cols, warn_list, codes
    )
    has_spans = any(
        s["rowspan"] > 1 or s["colspan"] > 1 for s in cell_spans
    )
    render_format = "html" if (has_spans or block_cells) else "gfm"

    if n_cols == 0:
        base_quality = dict(quality) if isinstance(quality, dict) else {}
        return {
            "has_spans": has_spans,
            "render_format": render_format,
            "gfm_markdown": None,
            "html_markdown": None,
            "markdown": "",
            "cell_spans": cell_spans,
            "header_row_count": len(header),
            "caption_text": _norm_cell_text(caption) or None,
            "quality": base_quality,
            "warnings": warn_list,
            "n_rows": len(body),
            "n_cols": n_cols,
        }

    html_markdown = render_html_table(
        header,
        body,
        cell_spans=cell_spans,
        row_header_cols=row_header_cols,
    )
    if render_format in _HTML_FORMATS:
        gfm_markdown = None
        markdown = html_markdown
    else:
        gfm_markdown = render_gfm_table(header, body)
        markdown = gfm_markdown

    base_quality = (
        dict(quality) if isinstance(quality, dict) else table_quality(header, body)
    )
    if "trust" not in base_quality:
        computed = table_quality(header, body)
        base_quality["trust"] = computed.get("trust", "suspect")
        if not base_quality.get("issues"):
            base_quality["issues"] = list(computed.get("issues") or [])
    issues = list(base_quality.get("issues") or [])
    for code in sorted(codes):
        if code not in issues:
            issues.append(code)
    base_quality["issues"] = issues
    if codes:
        base_quality["trust"] = "suspect"

    return {
        "has_spans": has_spans,
        "render_format": render_format,
        "gfm_markdown": gfm_markdown,
        "html_markdown": html_markdown,
        "markdown": markdown,
        "cell_spans": cell_spans,
        "header_row_count": len(header),
        "caption_text": _norm_cell_text(caption) or None,
        "quality": base_quality,
        "warnings": warn_list,
        "n_rows": len(body),
        "n_cols": n_cols,
    }


def build_table_v2_from_cells(
    cells: list[dict[str, Any]],
    *,
    header_row_count: int = 0,
    n_rows: int | None = None,
    n_cols: int | None = None,
    caption: str | None = None,
    quality: dict[str, Any] | None = None,
    row_header_cols: int = 0,
) -> dict[str, Any]:
    """从原始单元格（含 `rowspan/colspan`）装配网格并构建 Table v2。"""
    max_row = -1
    max_col = -1
    for cell in cells or []:
        if not isinstance(cell, dict):
            continue
        try:
            r0 = int(cell.get("row", 0))
            c0 = int(cell.get("col", 0))
        except (TypeError, ValueError):
            continue
        rs = max(1, _safe_int(cell.get("rowspan"), 1))
        cs = max(1, _safe_int(cell.get("colspan"), 1))
        if 0 <= r0 < 100000 and 0 <= c0 < 10000:
            max_row = max(max_row, r0 + rs - 1)
            max_col = max(max_col, c0 + cs - 1)
    total_rows = max(int(n_rows or 0), max_row + 1)
    width = max(int(n_cols or 0), max_col + 1)
    body_rows = max(0, total_rows - max(0, header_row_count))
    assembled = assemble_grid(
        cells,
        header_row_count=header_row_count,
        n_rows=body_rows,
        n_cols=width,
    )
    v2 = build_table_v2(
        assembled["header_rows"],
        assembled["rows"],
        spans=assembled["cell_spans"],
        block_cells=assembled["has_block_cells"],
        caption=caption,
        quality=quality,
        warnings=assembled["warnings"],
        row_header_cols=row_header_cols,
    )
    v2["header_rows"] = assembled["header_rows"]
    v2["rows"] = assembled["rows"]
    return v2


def upgrade_table_draft_to_v2(
    draft: dict[str, Any], *, row_header_cols: int = 0
) -> dict[str, Any]:
    """把 v1 表格草稿（dict）就地升级为 Table v2 字段；返回同一 dict。"""
    header_rows = draft.get("header_rows") or []
    rows = draft.get("rows") or []
    result = build_table_v2(
        header_rows,
        rows,
        spans=draft.get("cell_spans") or None,
        block_cells=bool(draft.get("block_cells")),
        caption=draft.get("caption_text") or draft.get("caption"),
        quality=draft.get("quality"),
        warnings=[],
        row_header_cols=row_header_cols,
    )
    draft["has_spans"] = result["has_spans"]
    draft["render_format"] = result["render_format"]
    draft["gfm_markdown"] = result["gfm_markdown"]
    draft["html_markdown"] = result["html_markdown"]
    draft["markdown"] = result["markdown"]
    draft["cell_spans"] = result["cell_spans"]
    draft["header_row_count"] = result["header_row_count"]
    draft["caption_text"] = result["caption_text"]
    draft["quality"] = result["quality"]
    draft["v2_warnings"] = result["warnings"]
    return draft


__all__ = [
    "assemble_grid",
    "build_table_v2",
    "build_table_v2_from_cells",
    "cell_has_block_content",
    "escape_gfm_cell",
    "render_gfm_table",
    "render_html_table",
    "upgrade_table_draft_to_v2",
]
