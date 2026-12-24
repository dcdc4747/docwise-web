"""表格提取：表题识别/绑定、表头/表体拆分、Table 草稿（`decoupling-v1.1` / W1-C1）。

边界（契约 §5 / §10）：
- 本模块只做**纯函数**提取：不写数据库、不写 Evidence/RetrievalChunk/Table 表；
- 表号只来自表题（`Table E.5` / `Tab. 2` / `表 1`）；同页多表按 y 坐标就近绑定，
  口径沿用 `app/services/evidence_coverage.py::compute_page_table_bindings`
  （优先上方表题，其次下方表题，距离 ≤ 750pt；表题只能被一张表绑定）；
- **缺表头时不编造**：`header_rows=[]`，`rows` 保留全部原始行；
- `quality.trust` 由解析通道质量检查给出（`structured_unverified` / `suspect`），
  `evidence_status` 一律 `unverified`（结构化结果不自动 verified）。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ..contracts import (
    SOURCE_CHANNELS,
    EvidenceStatus,
    ParseArtifact,
    SourceChannel,
    Table,
)

# 与 evidence_coverage._TABLE_CAPTION_RE 同口径（本模块不依赖 ORM，故本地定义；
# 单测 `test_decouple_parser.py` 有与 evidence_coverage.parse_table_caption 的对照）
_TABLE_CAPTION_RE = re.compile(
    r"^\s*(?P<prefix>table|tab\.?|表)\s*(?P<num>[A-Za-z]?\.?\d+(?:\.\d+)?)(?![A-Za-z0-9.])",
    re.IGNORECASE,
)
_MAX_CAPTION_CHARS = 320
_MAX_CAPTION_DISTANCE = 750.0
_CAPTION_SLACK = 6.0


def normalize_table_id(value: str | None) -> str:
    """表号归一化：`Table E.5` / `表 e.5` → `E.5`；`Table 2` → `2`。"""
    return re.sub(r"\s+", "", str(value or "")).upper()


def parse_table_caption(text: str | None) -> tuple[str, str, str] | None:
    """识别表题行，返回 `(table_id, 原文表题, table_label)`；不是表题返回 None。"""
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if not raw or len(raw) > _MAX_CAPTION_CHARS:
        return None
    match = _TABLE_CAPTION_RE.match(raw)
    if not match:
        return None
    table_id = normalize_table_id(match.group("num"))
    if not table_id:
        return None
    prefix = match.group("prefix").lower()
    if prefix.startswith("表"):
        label_prefix = "表"
    elif prefix.startswith("tab") and prefix != "table":
        label_prefix = "Tab."
    else:
        label_prefix = "Table"
    return table_id, raw, f"{label_prefix} {table_id}"


def split_header_rows(
    rows: list[list[str]] | None, cells: list[dict[str, Any]] | None
) -> tuple[list[list[str]], list[list[str]]]:
    """结构化引擎（Docling）用 `column_header` 标记拆表头/数据行；无标记不猜。"""
    clean = [[str(c or "") for c in row] for row in (rows or [])]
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
    """同页表题 → 表格绑定；返回与 `tables` 等长的绑定列表（绑不上为 None）。"""
    captions: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("block_type") != "caption":
            continue
        parsed = parse_table_caption(block.get("text"))
        if not parsed:
            continue
        ys = _bbox_ys(block.get("bbox"))
        if ys is None:
            continue
        captions.append(
            {
                "block_id": block.get("block_id"),
                "table_id": parsed[0],
                "text": parsed[1],
                "label": parsed[2],
                "y0": ys[0],
                "y1": ys[1],
            }
        )
    if not captions:
        return [None] * len(tables)
    captions.sort(key=lambda item: (item["y0"], item["y1"]))

    used: set[str] = set()
    bindings: list[dict[str, Any] | None] = [None] * len(tables)
    order = sorted(
        range(len(tables)),
        key=lambda idx: (_bbox_ys(tables[idx].get("bbox")) or (1e9, 1e9))[0],
    )
    for idx in order:
        ys = _bbox_ys(tables[idx].get("bbox"))
        if ys is None:
            continue
        ty0, ty1 = ys
        above = [
            cap
            for cap in captions
            if cap["block_id"] not in used
            and cap["y1"] <= ty0 + _CAPTION_SLACK
            and ty0 - cap["y1"] <= _MAX_CAPTION_DISTANCE
        ]
        chosen = max(above, key=lambda cap: cap["y1"]) if above else None
        if chosen is None:
            below = [
                cap
                for cap in captions
                if cap["block_id"] not in used
                and cap["y0"] >= ty1 - _CAPTION_SLACK
                and cap["y0"] - ty1 <= _MAX_CAPTION_DISTANCE
            ]
            chosen = min(below, key=lambda cap: cap["y0"]) if below else None
        if chosen is None:
            continue
        used.add(chosen["block_id"])
        bindings[idx] = {
            "table_number": chosen["table_id"],
            "table_label": chosen["label"],
            "caption": chosen["text"],
            "caption_block_id": chosen["block_id"],
        }
    return bindings


def table_key_for(
    document_id: int, page: int, seq: int, table_number: str | None
) -> str:
    """稳定逻辑键：`tbl:{document_id}:{table_number|p{page}:{seq}}`（seq 从 1 起）。"""
    tail = table_number if table_number else f"p{page}:{seq}"
    return f"tbl:{document_id}:{tail}"


def extract_tables(
    artifact: ParseArtifact, *, parse_artifact_id: int | None = None
) -> list[Table]:
    """把 ParseArtifact 里的表格草稿转成契约 `Table` 对象（不写库）。

    `structure["tables"]` 是解析器产出的表格元数据；`parse_artifact_id` 缺省取
    artifact 自带值（调用方持久化后应传入真实主键）。
    """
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
        rows = [list(map(str, row)) for row in (draft.get("rows") or [])]
        header_rows = [list(map(str, row)) for row in (draft.get("header_rows") or [])]
        channel = draft.get("source_channel") or SourceChannel.TEXT_LAYER.value
        if channel not in SOURCE_CHANNELS:
            channel = SourceChannel.TEXT_LAYER.value
        n_cols = max([len(r) for r in header_rows + rows] or [0])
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
                markdown=draft.get("markdown"),
                n_rows=len(rows),
                n_cols=n_cols,
                source_channel=channel,
                evidence_status=EvidenceStatus.UNVERIFIED.value,
                quality=draft.get("quality"),
                parent_table_key=draft.get("parent_table_key"),
            )
        )
    return out


__all__ = [
    "bind_table_captions",
    "extract_tables",
    "normalize_table_id",
    "parse_table_caption",
    "split_header_rows",
    "table_key_for",
]
