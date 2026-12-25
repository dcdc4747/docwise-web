"""答案后表号/引用校验（解耦契约 §9 / 阶段1 `_verify_table_citations` 同口径）。

纯函数模块：输入问题、回答、引用来源编号与命中/证据（或 `block_info`），输出
`verification` 三态（`table_match` / `table_unverified` / `table_mismatch`）与
处理后的 `(answer, source_ids)`。**不直接改 `routers/ask.py`**（由 D 单写接线）。

口径（与阶段1 `routers/ask.py::_verify_table_citations` 一致，不放宽）：
- 问题点名表号（`Table E.5` / `Tab. 2` / `表 1`）时才校验；表号归一化
  `normalize_table_id`（大写、去空白）；
- 引用了其他表的块（表体或表题）→ `table_mismatch`：答案替换为「引用校验未通过…」、
  `source_ids=[]`，**不静默给出串表答案**；
- 未引用目标表体（只引用表题/未引用）→ `table_unverified`：答案末尾追加
  「表格归属未核验」提示，`source_ids` 保留；
- 引用了目标表体 → `table_match`；
- 续表（`tbl:{doc}:{number}:p{page}`）按根表表号识别；无表题自动键
  `tbl:{doc}:p{page}:{seq}` 与视觉自动键 `tbl:{doc}:p{page}:v{seq}` **不是表号**，
  不得把 `p{page}:{seq}` / `p{page}:v{seq}` 当表号（不会误判串表）；
- 表题块（`chunk_type="caption"` / 表题文本）有效表号从表题文本解析；表体块
  `chunk_type in {"table", "table_row"}` 或带 `table_body` flag 视为表体。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..services.evidence_coverage import parse_table_caption
from .evidence_builder import (
    looks_like_table_caption,
    normalize_table_number,
    table_number_from_key,
)

TABLE_MATCH = "table_match"
TABLE_UNVERIFIED = "table_unverified"
TABLE_MISMATCH = "table_mismatch"

_TABLE_QUERY_RE = re.compile(
    r"(?:\btable\b|\btab\.?\b|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


@dataclass
class CitationCheckResult:
    """表号引用校验结果（可直接映射到 `/ask` 的 `verification` 字段）。"""

    status: str | None
    verification: dict[str, Any] | None
    answer: str
    source_ids: list[str]

    @property
    def ok(self) -> bool:
        """是否未触发 `table_mismatch`（match/unverified/无需校验均 True）。"""
        return self.status != TABLE_MISMATCH

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "verification": self.verification,
            "answer": self.answer,
            "source_ids": list(self.source_ids),
        }


def requested_table_ids(question: str | None) -> set[str]:
    """从问题抽取表号（`Table E.5` / `Tab. 2` / `表 1`）→ 归一化集合。"""
    out: set[str] = set()
    for match in _TABLE_QUERY_RE.finditer(question or ""):
        number = normalize_table_number(match.group(1))
        if number:
            out.add(number)
    return out


def _parse_caption_number(text: str | None) -> str | None:
    """从表题文本解析有效表号（不把正文 `Table 2 shows` 当表题）。"""
    if not text or not looks_like_table_caption(text):
        return None
    raw = str(text).strip()
    if raw.startswith("续表"):
        raw = raw[1:].strip()
    parsed = parse_table_caption(raw)
    if not parsed:
        return None
    return normalize_table_number(parsed[0])


def source_id_of(item: Any) -> str:
    """出处编号：优先旧 `block_id`（兼容别名），否则 `chunk_key`/`evidence_key`。"""
    legacy = _get(item, "legacy_block_id")
    if legacy:
        return str(legacy)
    chunk_key = _get(item, "chunk_key")
    if chunk_key:
        return str(chunk_key)
    block_id = _get(item, "block_id")
    if block_id:
        return str(block_id)
    evidence_key = _get(item, "evidence_key")
    return str(evidence_key or "")


def _item_kind(item: Any) -> tuple[bool, bool]:
    """返回 `(is_body, is_caption)`（对命中/块/证据都适用）。"""
    flags = {str(flag) for flag in (_get(item, "flags") or [])}
    chunk_type = str(_get(item, "chunk_type") or "").strip().lower()
    if chunk_type == "caption" or "table_caption" in flags:
        return False, True
    if chunk_type in ("table", "table_row") or "table_body" in flags or (
        "table_row" in flags
    ):
        return True, False
    # Evidence：没有 chunk_type/flags；表题文本 → 表题，否则有 table_key/number → 表体
    text = _get(item, "text")
    if looks_like_table_caption(text):
        return False, True
    if _get(item, "table_key") or _get(item, "table_number"):
        return True, False
    return False, False


def effective_table_number(
    item: Any,
    *,
    text: str | None = None,
    is_body: bool | None = None,
    is_caption: bool | None = None,
) -> str | None:
    """有效表号：字段 → `table_key` →（仅表题块）表题文本；自动键一律 None。"""
    number = normalize_table_number(_get(item, "table_number"))
    if number:
        return number
    table_key = _get(item, "table_key")
    if table_key:
        derived = table_number_from_key(str(table_key))
        if derived:
            return normalize_table_number(derived)
    if is_body is None or is_caption is None:
        kind_body, kind_caption = _item_kind(item)
        if is_body is None:
            is_body = kind_body
        if is_caption is None:
            is_caption = kind_caption
    if not is_body:
        raw_text = text if text is not None else _get(item, "text")
        if is_caption or (not is_body and looks_like_table_caption(raw_text)):
            return _parse_caption_number(raw_text)
    return None


def block_info_from_items(
    items: Iterable[Any] | None,
) -> dict[str, tuple[str | None, bool]]:
    """命中/块/证据列表 → `{source_id: (table_number|None, is_table_body)}`。

    仅收录有表号或表体的条目；自动键（含视觉 `p{page}:v{seq}`）不产生表号，
    表体仍标 `is_body=True` 但 `table_number=None`（不参与串表判定）。
    """
    info: dict[str, tuple[str | None, bool]] = {}
    for item in items or []:
        source_id = source_id_of(item)
        if not source_id:
            continue
        is_body, is_caption = _item_kind(item)
        number = effective_table_number(
            item, is_body=is_body, is_caption=is_caption
        )
        if number or is_body or is_caption:
            info[source_id] = (number, bool(is_body))
    return info


def block_info_from_hits(
    hits: Iterable[Any] | None,
) -> dict[str, tuple[str | None, bool]]:
    """`RetrievalHit`/`RetrievalResult.items` → 阶段1 `block_info` 形状。"""
    return block_info_from_items(hits)


def block_info_from_evidence(
    evidence: Iterable[Any] | None,
) -> dict[str, tuple[str | None, bool]]:
    """`Evidence` 列表 → 阶段1 `block_info` 形状（表题文本识别，自动键不产生表号）。"""
    return block_info_from_items(evidence)


def _sanitize_block_info(
    block_info: dict[str, tuple[str | None, bool]] | None,
) -> dict[str, tuple[str | None, bool]]:
    out: dict[str, tuple[str | None, bool]] = {}
    for block_id, raw in (block_info or {}).items():
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            continue
        table_id, is_body = raw[0], bool(raw[1])
        number = normalize_table_number(table_id)
        out[str(block_id)] = (number, is_body)
    return out


def verify_table_citations(
    question: str,
    answer: str,
    source_ids: list[str],
    block_info: dict[str, tuple[str | None, bool]],
) -> tuple[dict[str, Any] | None, str, list[str]]:
    """与阶段1 `_verify_table_citations` 同签名/同口径的纯函数。"""
    requested = requested_table_ids(question)
    if not requested:
        return None, answer, source_ids
    info_map = _sanitize_block_info(block_info)
    cited_tables: set[str] = set()
    cited_body_tables: set[str] = set()
    for block_id in source_ids or []:
        info = info_map.get(str(block_id))
        if not info:
            continue
        table_id, is_body = info
        if table_id:
            cited_tables.add(table_id)
            if is_body:
                cited_body_tables.add(table_id)
    mismatch = sorted(t for t in cited_tables if t not in requested)
    matched = sorted(t for t in cited_body_tables if t in requested)
    if mismatch:
        requested_label = "/".join(f"Table {t}" for t in sorted(requested))
        wrong_label = "/".join(f"Table {t}" for t in mismatch)
        return (
            {
                "status": TABLE_MISMATCH,
                "requested_tables": sorted(requested),
                "cited_tables": sorted(cited_tables),
                "matched_body_tables": matched,
            },
            f"【引用校验未通过】问题指定 {requested_label}，但回答引用了其他表格"
            f"（{wrong_label}），为避免串表不给出确定答案。请核对原文表格后再试。",
            [],
        )
    if not matched:
        requested_label = "/".join(f"Table {t}" for t in sorted(requested))
        return (
            {
                "status": TABLE_UNVERIFIED,
                "requested_tables": sorted(requested),
                "cited_tables": sorted(cited_tables),
                "matched_body_tables": [],
            },
            answer
            + f"\n（注：引用中未包含 {requested_label} 的表体块，表格归属未核验。）",
            source_ids,
        )
    return (
        {
            "status": TABLE_MATCH,
            "requested_tables": sorted(requested),
            "cited_tables": sorted(cited_tables),
            "matched_body_tables": matched,
        },
        answer,
        source_ids,
    )


def check_table_citations(
    question: str,
    answer: str,
    source_ids: list[str],
    *,
    block_info: dict[str, tuple[str | None, bool]] | None = None,
    items: Iterable[Any] | None = None,
) -> CitationCheckResult:
    """结构化包装：合并调用方 `block_info` 与命中/证据映射后执行三态校验。"""
    merged = dict(block_info or {})
    if items is not None:
        merged.update(block_info_from_items(items))
    verification, new_answer, new_sources = verify_table_citations(
        question, answer, list(source_ids or []), merged
    )
    status = verification["status"] if verification else None
    return CitationCheckResult(
        status=status,
        verification=verification,
        answer=new_answer,
        source_ids=list(new_sources),
    )


def check_table_citations_from_hits(
    question: str,
    answer: str,
    hits: Iterable[Any],
    *,
    source_ids: list[str] | None = None,
    block_info: dict[str, tuple[str | None, bool]] | None = None,
) -> CitationCheckResult:
    """从检索命中直接校验（`source_ids` 缺省取全部命中的来源编号）。"""
    hit_list = list(hits or [])
    if source_ids is None:
        source_ids = [source_id_of(hit) for hit in hit_list if source_id_of(hit)]
    return check_table_citations(
        question,
        answer,
        source_ids,
        block_info=block_info,
        items=hit_list,
    )


__all__ = [
    "CitationCheckResult",
    "TABLE_MATCH",
    "TABLE_MISMATCH",
    "TABLE_UNVERIFIED",
    "block_info_from_evidence",
    "block_info_from_hits",
    "block_info_from_items",
    "check_table_citations",
    "check_table_citations_from_hits",
    "effective_table_number",
    "requested_table_ids",
    "source_id_of",
    "verify_table_citations",
]
