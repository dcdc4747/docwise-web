"""表格提取：表题识别/绑定、表头/表体拆分、跨页续表、Table 草稿（`decoupling-v1.1`）。

边界（契约 §5 / §10）：
- 本模块只做**纯函数**提取：不写数据库、不写 Evidence/RetrievalChunk/Table 表；
- 表号只来自表题（`Table E.5` / `Tab. 2` / `表 1` / `续表 1`）；同页多表按 y 坐标
  就近绑定，口径沿用 `app/services/evidence_coverage.py::compute_page_table_bindings`
  （优先上方表题，其次下方表题，距离 ≤ 750pt；表题只能被一张表绑定）；
- **缺表头时不编造**：`header_rows=[]`，`rows` 保留全部原始行；
- 多行表头 / 合并单元格：PyMuPDF 的 `None` 合并标记向左/向上补齐；Docling 的
  `r0/c0/r1/c1` 跨度单元格按跨度展开；表头识别保守（数字占比高的首行不当表头）；
- 跨页续表：同表号续页 / 表题含 `continued` / `续` 标记 → `parent_table_key`；
  无表题且紧接上一页表尾、列数一致的表格做保守推断并写 warning；
- `quality.trust` 由解析通道质量检查给出（`structured_unverified` / `suspect`），
  `evidence_status` 一律 `unverified`（结构化结果不自动 verified）。
"""

from __future__ import annotations

import dataclasses
import re
import unicodedata
from typing import Any

from ...services.structured_parser import (
    detect_table_header_rows,
    extend_table_header_rows,
    table_markdown_from_rows,
    table_quality,
)
from ..contracts import (
    SOURCE_CHANNELS,
    EvidenceStatus,
    ParseArtifact,
    SourceChannel,
    Table,
)

# 与 evidence_coverage._TABLE_CAPTION_RE 同口径（本模块不依赖 ORM，故本地定义；
# 单测 `test_decouple_parser.py` 有与 evidence_coverage.parse_table_caption 的对照），
# W2-C1 追加 `续表` 前缀（中文续表写法）。
_TABLE_CAPTION_RE = re.compile(
    r"^\s*(?P<prefix>续表|table|tab\.?|表)\s*(?P<num>[A-Za-z]?\.?\d+(?:\.\d+)?)"
    r"(?![A-Za-z0-9])(?!\.\d)",
    re.IGNORECASE,
)
_CONTINUED_EN_RE = re.compile(r"\b(?:continued|cont['’]?d|cont)\b\.?", re.IGNORECASE)
_CONTINUED_ZH_RE = re.compile(r"(?:续表|续前页|续上表|\(续\)|\(续表\))")
_MAX_CAPTION_CHARS = 320
_MAX_BODY_CAPTION_CHARS = 260
_MAX_CAPTION_DISTANCE = 750.0
_CAPTION_SLACK = 6.0
_CAPTION_SEP_CHARS = ".．:：,，、-—–)）]】(（"
_CJK_SENTENCE_STOP_CHARS = set(
    "的了是在中所和与及或将可会被把为由从到向比如若当则即也都还就又并而但且"
)
_CJK_SENTENCE_STOP_PREFIXES = (
    "展示", "显示", "说明", "描述", "给出", "表示", "表明", "呈现", "反映",
    "揭示", "描绘", "列出", "总结", "介绍", "讨论", "分析", "指出", "引用",
    "包含", "体现", "可见", "对比", "比较", "列出", "汇报", "说明",
)


def _caption_rest_ok(rest: str) -> bool:
    """表号后的剩余文本是否像表题（区分表题与正文句子，如 `Table 1 shows...`）。"""
    rest = (rest or "").strip()
    if not rest:
        return True
    first = rest[0]
    if first in _CAPTION_SEP_CHARS:
        return True
    if not first.isascii():
        if first in _CJK_SENTENCE_STOP_CHARS:
            return False
        if any(rest.startswith(prefix) for prefix in _CJK_SENTENCE_STOP_PREFIXES):
            return False
        return True
    return first.isupper() or first.isdigit()


def looks_like_table_caption(text: str | None, *, from_body: bool = False) -> bool:
    """保守判断文本是否表题（供 body 块升格/绑定用，避免把正文误当表题）。"""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    limit = _MAX_BODY_CAPTION_CHARS if from_body else _MAX_CAPTION_CHARS
    if not raw or len(raw) > limit:
        return False
    match = _TABLE_CAPTION_RE.match(raw)
    if not match:
        return False
    if not normalize_table_id(match.group("num")):
        return False
    if from_body and "\n" in raw:
        return False
    return _caption_rest_ok(raw[match.end():])
_CONTINUATION_TOP_RATIO = 0.25
_CONTINUATION_BOTTOM_RATIO = 0.70


def normalize_table_id(value: str | None) -> str:
    """表号归一化：`Table E.5` / `表 e.5` → `E.5`；`Table 2` → `2`。"""
    return re.sub(r"\s+", "", str(value or "")).upper()


def is_continued_caption(text: str | None) -> bool:
    """表题是否带续表标记（`Table 1 (continued)` / `Table 1 (cont.)` / `续表 1`）。"""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if not raw:
        return False
    if raw.startswith("续表"):
        return True
    return bool(_CONTINUED_ZH_RE.search(raw) or _CONTINUED_EN_RE.search(raw))


def parse_table_caption_info(text: str | None) -> dict[str, Any] | None:
    """识别表题行，返回 `{table_id, caption, label, continued}`；不是表题返回 None。"""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if not raw or len(raw) > _MAX_CAPTION_CHARS:
        return None
    match = _TABLE_CAPTION_RE.match(raw)
    if not match:
        return None
    table_id = normalize_table_id(match.group("num"))
    if not table_id:
        return None
    if not _caption_rest_ok(raw[match.end():]):
        return None
    prefix = match.group("prefix").lower()
    if prefix.startswith("续") or prefix.startswith("表"):
        label_prefix = "表"
    elif prefix.startswith("tab") and prefix != "table":
        label_prefix = "Tab."
    else:
        label_prefix = "Table"
    return {
        "table_id": table_id,
        "caption": raw,
        "label": f"{label_prefix} {table_id}",
        "continued": is_continued_caption(raw),
    }


def parse_table_caption(text: str | None) -> tuple[str, str, str] | None:
    """识别表题行，返回 `(table_id, 原文表题, table_label)`；不是表题返回 None。"""
    info = parse_table_caption_info(text)
    if info is None:
        return None
    return info["table_id"], info["caption"], info["label"]


def _cell_str(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def expand_merged_cell_spans(
    rows: list[list[str]] | None, cells: list[dict[str, Any]] | None
) -> tuple[list[list[str]], int]:
    """Docling 单元格跨度（`r0/c0/r1/c1`）展开到被覆盖的格位；不覆盖已有文本。"""
    clean = [[_cell_str(c) for c in row] for row in (rows or [])]
    if not clean or not cells:
        return clean, 0
    n_rows = len(clean)
    n_cols = max(len(r) for r in clean)
    grid = [r + [""] * (n_cols - len(r)) for r in clean]
    filled = 0
    for cell in cells:
        if not isinstance(cell, dict):
            continue
        text = _cell_str(cell.get("text"))
        if not text:
            continue
        try:
            r0 = int(cell.get("r0", 0))
            c0 = int(cell.get("c0", 0))
            r1 = int(cell.get("r1", r0 + 1))
            c1 = int(cell.get("c1", c0 + 1))
        except (TypeError, ValueError):
            continue
        if r1 <= r0:
            r1 = r0 + 1
        if c1 <= c0:
            c1 = c0 + 1
        if r1 - r0 <= 1 and c1 - c0 <= 1:
            continue
        for r in range(max(0, r0), min(n_rows, r1)):
            for c in range(max(0, c0), min(n_cols, c1)):
                if r == r0 and c == c0:
                    continue
                if not grid[r][c]:
                    grid[r][c] = text
                    filled += 1
    return grid, filled


def split_header_rows(
    rows: list[list[str]] | None, cells: list[dict[str, Any]] | None
) -> tuple[list[list[str]], list[list[str]]]:
    """结构化引擎（Docling）用 `column_header` 标记拆表头/数据行；无标记不猜。"""
    clean = [[_cell_str(c) for c in row] for row in (rows or [])]
    if not clean:
        return [], []
    header_idx: set[int] = set()
    for cell in cells or []:
        if not isinstance(cell, dict) or not cell.get("column_header"):
            continue
        try:
            idx = int(cell.get("r0", 0))
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(clean):
            header_idx.add(idx)
    if not header_idx:
        return [], clean
    header_rows = [clean[i] for i in sorted(header_idx)]
    data_rows = [row for i, row in enumerate(clean) if i not in header_idx]
    return header_rows, data_rows


def _bbox_x0(bbox: Any) -> float | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        return float(bbox[0])
    except (TypeError, ValueError):
        return None


def _bbox_ys(bbox: Any) -> tuple[float, float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        return float(bbox[1]), float(bbox[3])
    except (TypeError, ValueError):
        return None


def bind_table_captions(
    blocks: list[dict[str, Any]], tables: list[dict[str, Any]]
) -> list[dict[str, Any] | None]:
    """同页表题 → 表格绑定；返回与 `tables` 等长的绑定列表（绑不上为 None）。

    - 表题候选不依赖 `block_type == "caption"`：`caption`/`body`/`paragraph` 等只要文本
      通过保守表题判定即可（正文句子如 `Table 1 shows...` 会被拒绝）；
    - 同页多表按 y 顺序逐一对应：先处理「表题在表上方」（表按 y 升序，取最近未用表题），
      再处理「表题在表下方」（仅给尚未绑定的表）；表题只能被一张表绑定。
    """
    captions: list[dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = str(block.get("block_type") or "").lower()
        if btype in ("table", "figure", "formula", "code"):
            continue
        text = block.get("text")
        if btype == "caption":
            parsed = parse_table_caption_info(text)
            if not parsed:
                continue
        else:
            if not looks_like_table_caption(text, from_body=True):
                continue
            parsed = parse_table_caption_info(text)
            if not parsed:
                continue
        ys = _bbox_ys(block.get("bbox"))
        if ys is None:
            continue
        page = block.get("page")
        captions.append(
            {
                "block_id": block.get("block_id"),
                "table_id": parsed["table_id"],
                "text": parsed["caption"],
                "label": parsed["label"],
                "y0": ys[0],
                "y1": ys[1],
                "x0": _bbox_x0(block.get("bbox")),
                "page": page,
            }
        )
    if not captions:
        return [None] * len(tables)
    used_captions: set[int] = set()
    used_tables: set[int] = set()
    bindings: list[dict[str, Any] | None] = [None] * len(tables)

    def _same_page(cap: dict[str, Any], table_page: Any) -> bool:
        if cap.get("page") is None or table_page is None:
            return True
        try:
            return int(cap["page"]) == int(table_page)
        except (TypeError, ValueError):
            return True

    # 全局就近配对（带「上方表题优先」偏置）：同一表题只绑一张表，同一张表只绑一个表题；
    # 表题在表上方（cap 在 table 之上）距离不放大，在表下方距离 ×1.15，避免
    # 夹在两表之间的表题被上方表抢走（同页多表按 y 顺序自然对应）。
    pairs: list[tuple[float, int, float, int, int]] = []
    for cidx, cap in enumerate(captions):
        for tidx, table in enumerate(tables):
            ys = _bbox_ys(table.get("bbox"))
            if ys is None or not _same_page(cap, table.get("page")):
                continue
            ty0, ty1 = ys
            if cap["y1"] <= ty0 + _CAPTION_SLACK:
                dist = ty0 - cap["y1"]
                if dist <= _MAX_CAPTION_DISTANCE:
                    pairs.append((dist, 0, dist, cidx, tidx))
            elif cap["y0"] >= ty1 - _CAPTION_SLACK:
                dist = cap["y0"] - ty1
                if dist <= _MAX_CAPTION_DISTANCE:
                    pairs.append((dist * 1.15, 1, dist, cidx, tidx))
    pairs.sort()
    for _eff, _tier, _dist, cidx, tidx in pairs:
        if cidx in used_captions or tidx in used_tables:
            continue
        used_captions.add(cidx)
        used_tables.add(tidx)
        cap = captions[cidx]
        bindings[tidx] = {
            "table_number": cap["table_id"],
            "table_label": cap["label"],
            "caption": cap["text"],
            "caption_block_id": cap["block_id"],
        }
    return bindings


def table_key_for(
    document_id: int, page: int, seq: int, table_number: str | None
) -> str:
    """稳定逻辑键：`tbl:{document_id}:{table_number|p{page}:{seq}}`（seq 从 1 起）。"""
    tail = table_number if table_number else f"p{page}:{seq}"
    return f"tbl:{document_id}:{tail}"


def _is_page_edge_continuation(
    prev_table: dict[str, Any],
    table: dict[str, Any],
    page_heights: dict[int, float],
    prev_page: int,
    page: int,
) -> bool:
    """无表题表格的保守跨页续表判据（不满足就返回 False，不硬连）。"""
    if page != prev_page + 1:
        return False
    if table.get("caption") or table.get("table_number"):
        return False
    prev_h = page_heights.get(prev_page)
    cur_h = page_heights.get(page)
    if not prev_h or not cur_h:
        return False
    prev_ys = _bbox_ys(prev_table.get("bbox"))
    cur_ys = _bbox_ys(table.get("bbox"))
    if prev_ys is None or cur_ys is None:
        return False
    if prev_ys[1] < prev_h * _CONTINUATION_BOTTOM_RATIO:
        return False
    if cur_ys[0] > cur_h * _CONTINUATION_TOP_RATIO:
        return False
    prev_cols = int(prev_table.get("n_cols") or 0)
    cur_cols = int(table.get("n_cols") or 0)
    if prev_cols < 2 or cur_cols != prev_cols:
        return False
    if not (table.get("rows") or []):
        return False
    if not (prev_table.get("rows") or prev_table.get("header_rows")):
        return False
    cur_header = table.get("header_rows") or []
    prev_header = prev_table.get("header_rows") or []
    if cur_header and prev_header and cur_header != prev_header:
        return False
    return True


def link_continued_tables(
    tables: list[dict[str, Any]],
    page_heights: dict[int, float] | None = None,
    *,
    document_id: int | None = None,
) -> list[str]:
    """跨页续表识别（就地改 `table_key` / `parent_table_key`），返回中文 warnings。

    规则（按文档顺序遍历，tables 为同一文档全部表格草稿）：
    1. 同表号出现在后续页 → 续表，`parent_table_key` 指向该表号的首张表（根表）；
       续表 key 改为 `tbl:{document_id}:{table_number}:p{page}`（避免与根表键冲突）；
    2. 表题带 `continued` / `cont.` / `续` 但前面没有同表号表 → 不编造父表，写 warning；
    3. 无表题、无表号，紧接上一页表尾（bbox y1 ≥ 70% 页高）、本表在页顶（y0 ≤ 25%
       页高）、列数相同且表头不冲突 → 保守判为续表并写 warning；
    4. 同页重复表号 → 不按续表处理，写 warning。
    """
    warnings: list[str] = []
    heights = page_heights or {}
    used_keys = {str(t.get("table_key") or "") for t in tables if t.get("table_key")}
    by_number: dict[str, dict[str, Any]] = {}
    prev_table: dict[str, Any] | None = None

    for table in tables:
        number = table.get("table_number")
        page = int(table.get("page") or 1)
        continued = is_continued_caption(table.get("caption"))
        parent: dict[str, Any] | None = None
        if number:
            root = by_number.get(number)
            if root is not None and int(root.get("page") or 1) < page:
                parent = root
            elif root is not None:
                warnings.append(f"第 {page} 页出现重复表号 {number}（不按续表处理）")
            else:
                by_number[number] = table
                if continued:
                    warnings.append(
                        f"表 {table.get('table_key')} 表题含续表标记，"
                        f"但前面没有同表号 {number} 的表（不编造 parent_table_key）"
                    )
        elif continued:
            warnings.append(
                f"第 {page} 页表格有续表标记但缺表号/表题（不编造 parent_table_key）"
            )

        if parent is not None:
            root_key = str(parent.get("parent_table_key") or parent.get("table_key"))
            if document_id is not None:
                candidate = f"tbl:{document_id}:{number}:p{page}"
            else:
                candidate = f"{root_key}:p{page}"
            key = candidate
            suffix = 2
            while key in used_keys:
                key = f"{candidate}:{suffix}"
                suffix += 1
            old_key = table.get("table_key")
            if old_key and old_key != key and old_key != root_key:
                used_keys.discard(str(old_key))
            table["table_key"] = key
            used_keys.add(key)
            table["parent_table_key"] = root_key
            warnings.append(
                f"第 {page} 页表格 {key} 判为表 {root_key} 的跨页续表"
                f"（同表号 {number}）"
            )
        elif number is None and prev_table is not None:
            prev_page = int(prev_table.get("page") or 1)
            if _is_page_edge_continuation(prev_table, table, heights, prev_page, page):
                prev_root = str(
                    prev_table.get("parent_table_key") or prev_table.get("table_key")
                )
                table["parent_table_key"] = prev_root
                warnings.append(
                    f"第 {page} 页表格 {table.get('table_key')} 判为"
                    f"第 {prev_page} 页表格 {prev_root} 的续表"
                    "（无表题、紧接上一页表尾且列数一致）"
                )
        prev_table = table
    return warnings


def index_tables_by_key(tables: list[Table]) -> dict[str, Table]:
    """按 `table_key` 建索引（供 `resolve_header_rows` 使用）。"""
    return {t.table_key: t for t in tables if t.table_key}


def resolve_header_rows(
    table: Table | dict[str, Any],
    tables_by_key: dict[str, Table | dict[str, Any]],
    *,
    max_depth: int = 5,
) -> list[list[str]]:
    """表头补齐：自身无表头时沿 `parent_table_key` 取父表表头；取不到返回 `[]`。"""
    current: Any = table
    seen: set[str] = set()
    for _ in range(max_depth):
        if isinstance(current, dict):
            headers = current.get("header_rows")
            key = current.get("table_key")
            parent_key = current.get("parent_table_key")
        else:
            headers = current.header_rows
            key = current.table_key
            parent_key = current.parent_table_key
        if headers:
            return [[_cell_str(c) for c in row] for row in headers]
        key = str(key or "")
        if not key or key in seen or not parent_key:
            break
        seen.add(key)
        parent = tables_by_key.get(str(parent_key))
        if parent is None:
            break
        current = parent
    return []


def finalize_table_rows(
    raw: dict[str, Any],
) -> tuple[list[list[str]], list[list[str]], dict[str, Any]]:
    """把各引擎的表格原始结构统一成 (header_rows, rows, quality)。"""
    raw_rows = raw.get("rows") or []
    if "header_rows" in raw:
        # PyMuPDF 路径：阶段1 已做网格归一化（合并/多行表头/质量）
        header_rows = [
            [_cell_str(c) for c in row] for row in (raw.get("header_rows") or [])
        ]
        rows = [[_cell_str(c) for c in row] for row in raw_rows]
        quality = raw.get("quality")
        if not isinstance(quality, dict) or "trust" not in quality:
            quality = table_quality(header_rows, rows)
        return header_rows, rows, quality
    # 结构化引擎（Docling/MinerU）：先展开合并跨度，再按 column_header 拆表头
    cells = raw.get("cells") or []
    expanded, merged_filled = expand_merged_cell_spans(raw_rows, cells)
    header_rows, rows = split_header_rows(expanded, cells)
    has_flag = any(
        isinstance(cell, dict) and cell.get("column_header") for cell in cells
    )
    if header_rows:
        header_rows, rows = extend_table_header_rows(header_rows, rows)
    elif not has_flag:
        header_rows, rows = detect_table_header_rows(expanded)
    quality = table_quality(
        header_rows, rows, merged_cells_filled=merged_filled
    )
    return header_rows, rows, quality


def extract_tables(
    artifact: ParseArtifact,
    *,
    parse_artifact_id: int | None = None,
    table_v2: bool = False,
) -> list[Table]:
    """把 ParseArtifact 里的表格草稿转成契约 `Table` 对象（不写库）。

    `structure["tables"]` 是解析器产出的表格元数据；`parse_artifact_id` 缺省取
    artifact 自带值（调用方持久化后应传入真实主键）。`table_v2=True` 时按
    Table v2 契约（契约 §2）计算 GFM/HTML 双表示与跨度字段（`Table` 共享字段
    未落地时忽略追加字段，不报错）。
    """
    table_fields = (
        {f.name for f in dataclasses.fields(Table)}
        if dataclasses.is_dataclass(Table)
        else set()
    )
    pid = (
        parse_artifact_id
        if parse_artifact_id is not None
        else artifact.parse_artifact_id
    )
    structure = artifact.structure or {}
    drafts = structure.get("tables") or []
    out: list[Table] = []
    for draft in drafts:
        if not isinstance(draft, dict):
            continue
        header_rows = [
            [_cell_str(c) for c in row] for row in (draft.get("header_rows") or [])
        ]
        rows = [[_cell_str(c) for c in row] for row in (draft.get("rows") or [])]
        channel = draft.get("source_channel") or SourceChannel.TEXT_LAYER.value
        if channel not in SOURCE_CHANNELS:
            channel = SourceChannel.TEXT_LAYER.value
        n_cols = max([len(r) for r in header_rows + rows] or [0])
        quality = draft.get("quality")
        if not isinstance(quality, dict) or "trust" not in quality:
            quality = table_quality(header_rows, rows)
        markdown = draft.get("markdown")
        if markdown is None:
            markdown = table_markdown_from_rows(header_rows, rows)
        extra_kwargs: dict[str, Any] = {}
        if table_v2:
            from .table_v2 import build_table_v2

            v2 = build_table_v2(
                header_rows,
                rows,
                spans=draft.get("cell_spans") or None,
                block_cells=bool(draft.get("block_cells")),
                caption=draft.get("caption_text") or draft.get("caption"),
                quality=quality,
            )
            markdown = v2["markdown"]
            quality = v2["quality"]
            extra_kwargs = {
                "has_spans": v2["has_spans"],
                "render_format": v2["render_format"],
                "gfm_markdown": v2["gfm_markdown"],
                "html_markdown": v2["html_markdown"],
                "cell_spans": v2["cell_spans"],
                "header_row_count": v2["header_row_count"],
                "caption_text": v2["caption_text"],
            }
            extra_kwargs = {
                k: v for k, v in extra_kwargs.items() if k in table_fields
            }
        out.append(
            Table(
                document_id=artifact.document_id,
                parse_artifact_id=int(pid or 0),
                table_key=str(draft.get("table_key") or ""),
                page=int(draft.get("page") or 1),
                table_number=draft.get("table_number"),
                table_label=draft.get("table_label"),
                caption=draft.get("caption"),
                caption_block_id=draft.get("caption_block_id"),
                bbox=draft.get("bbox"),
                header_rows=header_rows,
                rows=rows,
                raw_text=draft.get("raw_text"),
                markdown=markdown,
                n_rows=len(rows),
                n_cols=n_cols,
                source_channel=channel,
                evidence_status=EvidenceStatus.UNVERIFIED.value,
                quality=quality,
                parent_table_key=draft.get("parent_table_key"),
                **extra_kwargs,
            )
        )
    return out


__all__ = [
    "bind_table_captions",
    "expand_merged_cell_spans",
    "extract_tables",
    "finalize_table_rows",
    "index_tables_by_key",
    "is_continued_caption",
    "link_continued_tables",
    "normalize_table_id",
    "parse_table_caption",
    "parse_table_caption_info",
    "resolve_header_rows",
    "split_header_rows",
    "table_key_for",
]
