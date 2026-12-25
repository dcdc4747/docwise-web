"""新检索后端（解耦契约 §9）：`retrieval_chunks` + `retrieval_chunks_fts`。

波次2（W2-B1）范围：**FTS5 + Dense + RRF + Rerank 混合检索**，实现
`RetrievalService` 协议：

- `retrieve`：按 `user_id` / 文档状态收口；`mode ∈ {auto, hybrid, fts}`：
  - `fts`：仅 FTS5（不调外部模型），`used="chunk_fts"`、`degraded=false`；
  - `auto`/`hybrid`：开关 `settings.docwise_stage1_hybrid_retrieval` 关闭时
    如实走 `chunk_fts`（`degraded=false`，不调外部模型）；开启时
    FTS5 + Dense（`embeddings.embed_texts`，bge-m3）+ RRF（k=60）+
    Rerank（`embeddings.rerank`，bge-reranker-v2-m3），
    `used ∈ {chunk_hybrid_rerank, chunk_hybrid_rrf, chunk_fts}`；
  - 降级矩阵与阶段1 一致：embedding 失败 → `chunk_fts`（`degraded=true`,
    `fallback_reason=<embedding 错误码>`）；rerank 失败 → `chunk_hybrid_rrf`
    （`degraded=true`, `fallback_reason=<rerank 错误码>`）；无命中诚实空结果；
    内部异常不抛栈、不 500；
  - 表号筛选与优先（沿用阶段1口径）：同表号块优先并过滤其他表号，非表块保留；
- `get_chunks`：按 `chunk_key` 取块（`include_parent` 可展开父块）；
- `rebuild_index`：从当前/指定 ParseArtifact 重跑 EvidenceBuilder + Indexer，
  保留 `locked`/用户编辑块；
- `edit_chunk` / `rollback_chunk`：委托 `chunk_edit`。

`DualRetrievalService` 保留 legacy 结果语义，并在 stages 追加 `dual_compare`
（legacy/chunks 的 used/degraded/hit 数/重叠 key 数等可比较信息）。

默认关闭：只有 `DOCWISE_DECOUPLE_ENABLED=true` 且 backend=`chunks`/`dual` 时
facade 才会走到这里；旧 `/ask` 链路在本波次不接线。
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..services import embeddings
from ..services.evidence_coverage import normalize_table_id, parse_table_caption
from ..services.search import task_query_tokens, task_short_cjk_terms
from . import chunk_edit, chunk_store, embedding_cache, generation
from .chunk_edit import ChunkNotFoundError
from .contracts import (
    ChunkGeneration,
    ChunkListPage,
    FeatureDisabledError,
    IndexOptions,
    IndexReport,
    RetrievalChunk,
    RetrievalChunkRevision,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
)
from .evidence_builder import (
    EvidenceBuilder,
    normalize_table_number,
    table_number_from_key,
)
from .indexer import Indexer

logger = logging.getLogger(__name__)

MAX_TOP_K = 20
DEFAULT_TOP_K = 8
DEFAULT_RRF_K = 60
RERANK_DOC_MAX_CHARS = 1200
# 译文召回匹配计数权重（与 FTS bm25 幅度相加排序；译文命中不伪造 bm25）
_TRANSLATED_MATCH_WEIGHT = 0.5
# FTS / 译文召回扫描候选上限（用于合并排序后再截断到 limit）
_FTS_SCAN_MULTIPLIER = 4
_MIN_SCAN_LIMIT = 32
_TRANSLATION_KEY_BATCH = 400
# W4.5 实验开关（默认 True = 生产口径；实验脚本可 monkeypatch 拆因素）
_EXCLUDE_WINDOW_PARENTS = True
_DEDUP_CHILD_WINDOWS = True
# W4.7 候选多样性 / 邻居补块（默认开启；实验脚本可 monkeypatch 拆因素）
_DEDUP_TEXT_CANDIDATES = True
_DEDUP_TEXT_MIN_CHARS = 30
_NEIGHBOR_EXPAND = True
_NEIGHBOR_WINDOW = 3
_NEIGHBOR_MAX = 8
_NEIGHBOR_SEEDS = 4
_NEIGHBOR_ANCHOR_MAX_CHARS = 160
# W4.7 最终选择：短锚点后续块 / 表格续块（在 rerank 之后补入 final top-k）
_FINAL_NEIGHBOR_ENABLED = True
_FINAL_ANCHOR_MIN_CHARS = 40
_FINAL_ANCHOR_MAX_CHARS = 160
_FINAL_ANCHOR_MAX_RANK = 4
_FINAL_NEIGHBOR_MAX_ADD = 3
_FINAL_TABLE_MIN_DIGITS = 6
# W4.7 结构化元数据补充召回（URL/邮箱、期刊页眉页脚、机构；仅进候选走 rerank）
_META_SUPPLEMENT_ENABLED = True
_META_SUPPLEMENT_MAX = 2
_URL_QUERY_RE = re.compile(
    r"(?:代码|源码|仓库|链接|网址|邮箱|github|gitlab|repo|code|url|e-mail|email)",
    re.IGNORECASE,
)
_URL_TEXT_RE = re.compile(
    r"https?://|www\.|github\.com|gitlab\.com|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}"
)
_PUB_QUERY_RE = re.compile(
    r"(?:页码|起始页|期号|期刊|卷期|出版|页脚|页眉|issn|isbn|doi|page|issue|journal)",
    re.IGNORECASE,
)
_PUB_TEXT_RE = re.compile(
    r"(?:\b\d{1,3}[A-Z]{4,}\b|"
    r"[A-Z]{3,}(?:/[A-Z]{3,})?\d{4}\s*\|\s*[A-Z]{3,}\d{2,}|"
    r"\bISSN\b)"
)
_AFF_QUERY_RE = re.compile(
    r"(?:机构|单位|作者|所属|affiliation|university|laboratory|institute)",
    re.IGNORECASE,
)
_AFF_TEXT_RE = re.compile(
    r"(?:University|Laboratory|Institute|College|Academy|"
    r"大学|学院|研究所|实验室|State Key Lab)",
    re.IGNORECASE,
)

_TABLE_QUERY_RE = re.compile(
    r"(?:\btable\b|\btab\.?\b|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_PAGE_REF_RE = re.compile(
    r"(?:第\s*(\d+)(?:\s*[-–~]\s*(\d+))?\s*页|"
    r"\bpage\s*(\d+)\b|\bp\.?\s*(\d+)(?!\s*_b))",
    re.IGNORECASE,
)


def _query_tokens(question: str) -> list[str]:
    """问题 → trigram 兼容检索词（与 services.search.task_query_tokens 同口径）。"""
    return task_query_tokens(question or "")


def _short_cjk_terms(question: str) -> list[str]:
    """短 CJK 2 字滑窗（与 services.search.task_short_cjk_terms 同口径）。"""
    return task_short_cjk_terms(question or "")


def _dedup_terms(terms: Sequence[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for term in terms:
        text = str(term or "")
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _chunk_evidence_keys(chunk: Any) -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()
    for value in getattr(chunk, "evidence_keys", None) or []:
        key = str(value or "").strip()
        if key and key not in seen:
            seen.add(key)
            keys.append(key)
    primary = str(getattr(chunk, "evidence_key", None) or "").strip()
    if primary and primary not in seen:
        keys.append(primary)
    return keys


def _chunk_translation_text(chunk: Any, by_key: dict[str, str]) -> str:
    parts: list[str] = []
    seen: set[str] = set()
    for key in _chunk_evidence_keys(chunk):
        text = (by_key.get(key) or "").strip()
        if text and text not in seen:
            seen.add(text)
            parts.append(text)
    return "\n".join(parts)


def _caption_table_number(text: str | None) -> str | None:
    parsed = parse_table_caption(text)
    if parsed:
        return parsed[0]
    raw = str(text or "").strip()
    if raw.startswith("续表"):
        parsed = parse_table_caption(raw[1:])
        if parsed:
            return parsed[0]
    return None


def _effective_table_number(chunk: Any) -> str | None:
    """块的有效表号（沿用阶段1口径）：字段 → 表键 → 表题文本。"""
    number = normalize_table_number(getattr(chunk, "table_number", None))
    if number:
        return number
    table_key = getattr(chunk, "table_key", None)
    if table_key:
        derived = table_number_from_key(str(table_key))
        if derived:
            return derived
    if (getattr(chunk, "chunk_type", "") or "") == "caption":
        return _caption_table_number(getattr(chunk, "text", None))
    return None


def _requested_table_ids(question: str) -> set[str]:
    out: set[str] = set()
    for match in _TABLE_QUERY_RE.finditer(question or ""):
        number = normalize_table_id(match.group(1))
        if number:
            out.add(number)
    return out


# W4.6-B2：图表引用补充召回（通用规则：Fig./Figure/Table/Tab./图/表 + 编号）
_REF_TABLE_RE = re.compile(
    r"(?:(?<![A-Za-z])(?:table|tab)\.?|表)\s*([A-Za-z]?\.?\s?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_REF_FIGURE_RE = re.compile(
    r"(?:(?<![A-Za-z])fig(?:ure)?\.?|图)\s*([A-Za-z]?\.?\s?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_REF_TABLE_PREFIX_RE = re.compile(
    r"^\s*[\[\(]?(?:(?:table|tab)\.?|表)\s*([A-Za-z]?\.?\s?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_REF_FIGURE_PREFIX_RE = re.compile(
    r"^\s*[\[\(]?(?:(?<![A-Za-z])fig(?:ure)?\.?|图)\s*([A-Za-z]?\.?\s?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_REF_SUPPLEMENT_LIMIT = 8


def _normalize_ref_number(value: Any) -> str:
    raw = re.sub(r"\s+", "", str(value or ""))
    return raw.strip(".,;:，。；：)]）").lower()


def _extract_reference_refs(question: str) -> tuple[set[str], set[str]]:
    table_refs = {
        _normalize_ref_number(m.group(1))
        for m in _REF_TABLE_RE.finditer(question or "")
        if _normalize_ref_number(m.group(1))
    }
    figure_refs = {
        _normalize_ref_number(m.group(1))
        for m in _REF_FIGURE_RE.finditer(question or "")
        if _normalize_ref_number(m.group(1))
    }
    return table_refs, figure_refs


def _reference_match_strength(
    chunk: Any, table_refs: set[str], figure_refs: set[str]
) -> int | None:
    """块是否匹配查询中的图表引用；返回强度（0=表体/表行，1=题注/图注），不匹配 None。

    仅匹配题注前缀/表体/图注，正文中顺带提及编号不误召。
    """
    if not table_refs and not figure_refs:
        return None
    chunk_type = str(getattr(chunk, "chunk_type", "") or "")
    if table_refs and chunk_type in ("table", "table_row"):
        number = _normalize_ref_number(_effective_table_number(chunk) or "")
        if number and number in table_refs:
            return 0
    if chunk_type == "caption":
        number = _normalize_ref_number(_effective_table_number(chunk) or "")
        if number and number in table_refs:
            return 1
    head = str(getattr(chunk, "text", "") or "").lstrip("#*> \t\r\n")
    if not head:
        return None
    if table_refs:
        match = _REF_TABLE_PREFIX_RE.match(head)
        if match and _normalize_ref_number(match.group(1)) in table_refs:
            return 1
    if figure_refs:
        match = _REF_FIGURE_PREFIX_RE.match(head)
        if match and _normalize_ref_number(match.group(1)) in figure_refs:
            return 1
    return None


def _dedup_flags(flags: list[str]) -> list[str]:
    out: list[str] = []
    for flag in flags:
        if flag not in out:
            out.append(flag)
    return out


def _dedup_ids(ids: Sequence[int]) -> list[int]:
    seen: set[int] = set()
    out: list[int] = []
    for chunk_id in ids:
        if chunk_id not in seen:
            seen.add(chunk_id)
            out.append(chunk_id)
    return out


def _dedup_child_windows(
    ids: Sequence[int],
    chunk_map: dict[int, Any],
    limit: int | None = None,
) -> list[int]:
    """同一父段落的多个子窗只保留排序最靠前的一个（父块仅作上下文）。"""
    if not _DEDUP_CHILD_WINDOWS:
        return list(ids if limit is None else ids[:limit])
    out: list[int] = []
    seen_parents: set[str] = set()
    for cid in ids:
        row = chunk_map.get(cid)
        if row is not None and row.chunk_level == "child" and row.parent_chunk_key:
            parent_key = str(row.parent_chunk_key)
            if parent_key in seen_parents:
                continue
            seen_parents.add(parent_key)
        out.append(cid)
        if limit is not None and len(out) >= limit:
            break
    return out


def _dedup_text_key(chunk: Any) -> str:
    """候选多样性：跨页重复的长文本归一键（短标题/短句不去重，避免误杀）。"""
    if not _DEDUP_TEXT_CANDIDATES:
        return ""
    raw = str(getattr(chunk, "text", "") or "")
    if len(raw.strip()) < _DEDUP_TEXT_MIN_CHARS:
        return ""
    doc_id = getattr(chunk, "document_id", 0)
    normalized = re.sub(r"\s+", " ", raw.lower()).strip()
    return f"{doc_id}:{normalized}"


def _diverse_ids(
    ids: Sequence[int],
    chunk_map: dict[int, Any],
    limit: int | None = None,
    *,
    seen_texts: set[str] | None = None,
    seen_parents: set[str] | None = None,
    skip_ids: set[int] | None = None,
) -> list[int]:
    """候选多样性：同父块子窗只留 1 个 + 跨页重复长文本只留 1 个。"""
    out: list[int] = []
    seen_texts = seen_texts if seen_texts is not None else set()
    seen_parents = seen_parents if seen_parents is not None else set()
    skip_ids = skip_ids or set()
    for cid in ids:
        if cid in skip_ids:
            continue
        row = chunk_map.get(cid)
        if row is None:
            continue
        text_key = _dedup_text_key(row)
        if text_key:
            if text_key in seen_texts:
                continue
            seen_texts.add(text_key)
        if (
            _DEDUP_CHILD_WINDOWS
            and row.chunk_level == "child"
            and row.parent_chunk_key
        ):
            parent_key = str(row.parent_chunk_key)
            if parent_key in seen_parents:
                continue
            seen_parents.add(parent_key)
        out.append(cid)
        if limit is not None and len(out) >= limit:
            break
    return out


def _neighbor_candidate_ids(
    seeds: Sequence[int],
    chunk_map: dict[int, Any],
    scoped_chunks: Sequence[Any],
    exclude_ids: set[int],
    limit: int,
) -> list[int]:
    """邻居补块：按文档 ordinal 相邻（±window）补入种子块的邻块。

    只作为候选进入 union（不直达 top8），仍走 RRF + rerank；
    跳过切窗父块、重复文本与同父子窗，预算受 union 上限约束。
    """
    if (
        not _NEIGHBOR_EXPAND
        or limit <= 0
        or not seeds
        or not scoped_chunks
    ):
        return []
    parent_keys = {
        str(c.parent_chunk_key)
        for c in scoped_chunks
        if getattr(c, "chunk_level", None) == "child"
        and getattr(c, "parent_chunk_key", None)
    }
    by_doc: dict[int, list[Any]] = {}
    for c in sorted(
        scoped_chunks,
        key=lambda x: (
            int(x.document_id),
            int(getattr(x, "ordinal", 0) or 0),
            int(x.chunk_id),
        ),
    ):
        by_doc.setdefault(int(c.document_id), []).append(c)
    positions: dict[int, int] = {}
    for rows in by_doc.values():
        for idx, c in enumerate(rows):
            positions[int(c.chunk_id)] = idx
    seen_ids = set(exclude_ids)
    seen_texts: set[str] = set()
    seen_parents: set[str] = set()
    for cid in exclude_ids:
        row = chunk_map.get(cid)
        if row is None:
            continue
        text_key = _dedup_text_key(row)
        if text_key:
            seen_texts.add(text_key)
        if (
            getattr(row, "chunk_level", None) == "child"
            and getattr(row, "parent_chunk_key", None)
        ):
            seen_parents.add(str(row.parent_chunk_key))
    out: list[int] = []
    for seed in list(seeds)[: max(1, _NEIGHBOR_SEEDS)]:
        row = chunk_map.get(seed)
        if row is None:
            continue
        rows = by_doc.get(int(row.document_id)) or []
        idx = positions.get(int(seed))
        if idx is None:
            continue
        for dist in range(1, max(1, _NEIGHBOR_WINDOW) + 1):
            for delta in (dist, -dist):
                j = idx + delta
                if j < 0 or j >= len(rows):
                    continue
                cand = rows[j]
                cid = int(cand.chunk_id)
                if cid in seen_ids:
                    continue
                if str(getattr(cand, "chunk_key", "")) in parent_keys:
                    continue
                text_key = _dedup_text_key(cand)
                if text_key and text_key in seen_texts:
                    continue
                if (
                    _DEDUP_CHILD_WINDOWS
                    and getattr(cand, "chunk_level", None) == "child"
                    and getattr(cand, "parent_chunk_key", None)
                ):
                    parent_key = str(cand.parent_chunk_key)
                    if parent_key in seen_parents:
                        continue
                    seen_parents.add(parent_key)
                if text_key:
                    seen_texts.add(text_key)
                seen_ids.add(cid)
                out.append(cid)
                if len(out) >= limit:
                    return out
    return out


def _requested_page_refs(question: str) -> set[int]:
    """问句显式页码提示（第 8 页 / page 8 / p11；排除 p6_b2 块编号）。"""
    pages: set[int] = set()
    for match in _PAGE_REF_RE.finditer(question or ""):
        groups = match.groups()
        if groups[0]:
            start = int(groups[0])
            end = int(groups[1]) if groups[1] else start
            if end < start:
                start, end = end, start
            if end - start <= 20:
                pages.update(range(start, end + 1))
        else:
            value = groups[2] or groups[3]
            if value:
                pages.add(int(value))
    return pages


def _metadata_supplement_ids(
    query_text: str,
    scoped_chunks: Sequence[Any],
    existing_ids: set[int],
    limit: int,
) -> list[int]:
    """结构化元数据补充召回：URL/邮箱、期刊页眉页脚、机构。

    仅当问句有对应元数据意图时触发；只把命中块加入候选（走 rerank），
    不直达 top8，不改变无意图问句的候选池。
    """
    if not _META_SUPPLEMENT_ENABLED or limit <= 0:
        return []
    patterns: list[re.Pattern[str]] = []
    if _URL_QUERY_RE.search(query_text or ""):
        patterns.append(_URL_TEXT_RE)
    if _PUB_QUERY_RE.search(query_text or ""):
        patterns.append(_PUB_TEXT_RE)
    if _AFF_QUERY_RE.search(query_text or ""):
        patterns.append(_AFF_TEXT_RE)
    if not patterns:
        return []
    ordered = sorted(
        scoped_chunks,
        key=lambda x: (
            int(x.document_id),
            int(getattr(x, "ordinal", 0) or 0),
            int(x.chunk_id),
        ),
    )
    by_id = {int(c.chunk_id): c for c in scoped_chunks}
    parent_keys = {
        str(c.parent_chunk_key)
        for c in scoped_chunks
        if getattr(c, "chunk_level", None) == "child"
        and getattr(c, "parent_chunk_key", None)
    }
    out: list[int] = []
    seen_texts: set[str] = set()
    seen_parents: set[str] = set()
    for cid in existing_ids:
        row = by_id.get(int(cid))
        if row is None:
            continue
        key = _dedup_text_key(row)
        if key:
            seen_texts.add(key)
        if (
            getattr(row, "chunk_level", None) == "child"
            and getattr(row, "parent_chunk_key", None)
        ):
            seen_parents.add(str(row.parent_chunk_key))
    scored: list[tuple[int, int, int]] = []
    for order, chunk in enumerate(ordered):
        cid = int(chunk.chunk_id)
        if cid in existing_ids:
            continue
        if str(getattr(chunk, "chunk_key", "")) in parent_keys:
            continue
        text = str(getattr(chunk, "text", "") or "")
        strength = sum(len(pattern.findall(text)) for pattern in patterns)
        if strength <= 0:
            continue
        scored.append((-strength, order, cid))
    scored.sort()
    for _, _, cid in scored:
        chunk = by_id.get(cid)
        if chunk is None:
            continue
        key = _dedup_text_key(chunk)
        if key and key in seen_texts:
            continue
        if (
            _DEDUP_CHILD_WINDOWS
            and getattr(chunk, "chunk_level", None) == "child"
            and getattr(chunk, "parent_chunk_key", None)
        ):
            parent_key = str(chunk.parent_chunk_key)
            if parent_key in seen_parents:
                continue
            seen_parents.add(parent_key)
        if key:
            seen_texts.add(key)
        out.append(cid)
        if len(out) >= limit:
            break
    return out


def _is_short_anchor(chunk: Any) -> bool:
    text = str(getattr(chunk, "text", "") or "").strip()
    return (
        _FINAL_ANCHOR_MIN_CHARS
        <= len(text)
        <= _FINAL_ANCHOR_MAX_CHARS
    )


def _is_table_like_chunk(chunk: Any) -> bool:
    if str(getattr(chunk, "chunk_type", "") or "") in ("table", "caption"):
        return False
    text = str(getattr(chunk, "text", "") or "")
    if len(text) < 40:
        return False
    nums = re.findall(r"\d+(?:\.\d+)?", text)
    return len(nums) >= _FINAL_TABLE_MIN_DIGITS


def _final_neighbor_fill(
    final_ids: Sequence[int],
    chunk_map: dict[int, Any],
    scoped_chunks: Sequence[Any],
    top_k: int,
    *,
    table_intent: bool = False,
) -> list[int]:
    """rerank 之后的最终 top-k 补块：短锚点后续内容块 + 表格数值续块。

    - 短锚点（<=160 字，如标题/姓名/问句）：向后取内容更长的邻块（跳过
      更短的过渡句/问句），最多 2 块；
    - 表格样式数值块：向后取 1 个同页续块（表格行跨块）。
    仅替换最终列表尾部低秩块，不增加 top-k 数量；不改 rerank 候选池。
    """
    if (
        not _FINAL_NEIGHBOR_ENABLED
        or not final_ids
        or not scoped_chunks
    ):
        return list(final_ids)
    parent_keys = {
        str(c.parent_chunk_key)
        for c in scoped_chunks
        if getattr(c, "chunk_level", None) == "child"
        and getattr(c, "parent_chunk_key", None)
    }
    by_doc: dict[int, list[Any]] = {}
    for c in sorted(
        scoped_chunks,
        key=lambda x: (
            int(x.document_id),
            int(getattr(x, "ordinal", 0) or 0),
            int(x.chunk_id),
        ),
    ):
        by_doc.setdefault(int(c.document_id), []).append(c)
    positions: dict[int, int] = {}
    for rows in by_doc.values():
        for idx, c in enumerate(rows):
            positions[int(c.chunk_id)] = idx
    seen_ids = {int(x) for x in final_ids}
    seen_texts = {
        _dedup_text_key(chunk_map[cid])
        for cid in final_ids
        if cid in chunk_map and _dedup_text_key(chunk_map[cid])
    }
    seen_parents = {
        str(chunk_map[cid].parent_chunk_key)
        for cid in final_ids
        if cid in chunk_map
        and getattr(chunk_map[cid], "chunk_level", None) == "child"
        and getattr(chunk_map[cid], "parent_chunk_key", None)
    }
    additions_after: dict[int, list[int]] = {}
    added_total = 0
    table_added = False
    final_set = {int(x) for x in final_ids}
    for rank_index, cid in enumerate(final_ids):
        if added_total >= _FINAL_NEIGHBOR_MAX_ADD:
            break
        if rank_index >= _FINAL_ANCHOR_MAX_RANK:
            break
        chunk = chunk_map.get(cid)
        if chunk is None:
            continue
        rows = by_doc.get(int(chunk.document_id)) or []
        idx = positions.get(int(cid))
        if idx is None:
            continue
        anchor = _is_short_anchor(chunk)
        table_like = _is_table_like_chunk(chunk) and table_intent
        if not anchor and not table_like:
            continue
        if table_like and not anchor:
            if table_added:
                continue
            adjacent_in_final = False
            for step in (-1, 1):
                jj = idx + step
                if 0 <= jj < len(rows) and int(rows[jj].chunk_id) in final_set:
                    adjacent_in_final = True
                    break
            if adjacent_in_final:
                continue
        max_follow = 2 if anchor else 1
        picked: list[int] = []
        for step in range(1, max_follow + 1):
            j = idx + step
            if j >= len(rows):
                break
            cand = rows[j]
            nid = int(cand.chunk_id)
            if nid in seen_ids:
                continue
            if str(getattr(cand, "chunk_key", "")) in parent_keys:
                continue
            cand_text = str(getattr(cand, "text", "") or "").strip()
            if anchor and not table_like and len(cand_text) <= len(
                str(getattr(chunk, "text", "") or "").strip()
            ):
                continue
            if table_like and not anchor:
                if int(getattr(cand, "page", -1) or -1) != int(
                    getattr(chunk, "page", -2) or -2
                ):
                    continue
                if not re.match(r"^\s*[\d(]", cand_text):
                    continue
            key = _dedup_text_key(cand)
            if key and key in seen_texts:
                continue
            if (
                _DEDUP_CHILD_WINDOWS
                and getattr(cand, "chunk_level", None) == "child"
                and getattr(cand, "parent_chunk_key", None)
            ):
                parent_key = str(cand.parent_chunk_key)
                if parent_key in seen_parents:
                    continue
                seen_parents.add(parent_key)
            if key:
                seen_texts.add(key)
            seen_ids.add(nid)
            picked.append(nid)
            added_total += 1
            if table_like and not anchor:
                table_added = True
            if added_total >= _FINAL_NEIGHBOR_MAX_ADD:
                break
        if picked:
            additions_after[cid] = picked
    if not additions_after:
        return list(final_ids)
    expanded: list[int] = []
    for cid in final_ids:
        expanded.append(cid)
        for nid in additions_after.get(cid, []):
            expanded.append(nid)
    if len(expanded) > top_k:
        protected = set(additions_after)
        for picked in additions_after.values():
            protected.update(picked)
        keep = list(expanded)
        drop_idx = len(keep) - 1
        while len(keep) > top_k and drop_idx >= 0:
            if keep[drop_idx] not in protected:
                keep.pop(drop_idx)
            drop_idx -= 1
        expanded = keep[:top_k]
    return expanded


def _top_n() -> int:
    try:
        value = int(settings.docwise_stage1_hybrid_top_n or DEFAULT_TOP_K)
    except (TypeError, ValueError):
        value = DEFAULT_TOP_K
    return max(1, min(value, MAX_TOP_K))


def _rrf_k() -> int:
    try:
        value = int(settings.docwise_stage1_hybrid_rrf_k or DEFAULT_RRF_K)
    except (TypeError, ValueError):
        value = DEFAULT_RRF_K
    return max(1, value)


def _hybrid_enabled() -> bool:
    return bool(getattr(settings, "docwise_stage1_hybrid_retrieval", False))


def rrf_fuse(
    rank_lists: Sequence[Sequence[int]], k: int = DEFAULT_RRF_K
) -> dict[int, float]:
    """RRF 融合：`score(d) = Σ 1 / (k + rank_i(d))`（rank 从 1 起，k 默认 60）。"""
    scores: dict[int, float] = {}
    for ranked in rank_lists:
        for pos, chunk_id in enumerate(ranked, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + pos)
    return scores


def _stage(name: str, *, ok: bool, n_in: int, n_out: int, started: float) -> dict:
    return {
        "name": name,
        "ok": ok,
        "n_in": int(n_in),
        "n_out": int(n_out),
        "ms": round((time.perf_counter() - started) * 1000.0, 2),
    }


def _embed_text(chunk: Any, translation: str | None = None) -> str:
    """Dense 嵌入文本：面包屑（如有）+ chunk.text + "\\n" + 译文（只读视图）。

    对齐阶段1 legacy `combined_text = text + "\\n" + translated`；不改
    `RetrievalChunk.text` 契约语义与 hit.text。
    """
    body = (chunk.text or "").strip()
    translated = (translation or "").strip()
    combined = body + ("\n" + translated if translated else "")
    header = (getattr(chunk, "header_context", None) or "").strip()
    if header and header not in combined:
        combined = f"表头: {header}\n{combined}"
    if not combined.strip():
        return ""
    path = " > ".join(
        str(item).strip()
        for item in (getattr(chunk, "heading_path", None) or [])
        if str(item).strip()
    )
    return f"{path}\n{combined}" if path else combined


def _rerank_text(chunk: Any, translation: str | None = None) -> str:
    """重排文本：表体前置 `[Table E.5 表体]` / 表头 + chunk.text + 译文，≤1200。"""
    body = (chunk.text or "").strip()
    translated = (translation or "").strip()
    combined = body + ("\n" + translated if translated else "")
    chunk_type = getattr(chunk, "chunk_type", "") or ""
    table_number = _effective_table_number(chunk)
    if chunk_type in ("table", "table_row") and table_number:
        parts = [f"[Table {table_number} 表体]"]
        header = (getattr(chunk, "header_context", None) or "").strip()
        if header and header not in body:
            parts.append(f"表头: {header}")
        if combined:
            parts.append(combined)
        return "\n".join(parts)[:RERANK_DOC_MAX_CHARS]
    return combined[:RERANK_DOC_MAX_CHARS]


def _safe_error(exc: BaseException) -> str:
    message = str(exc)
    return f"{type(exc).__name__}: {message}"[:200] if message else type(exc).__name__


def _truncate_parent_text(
    text: str | None, max_chars: Any
) -> tuple[str | None, bool]:
    """父块文本截断：超限按句末截断，无句末则硬截；空文本返回 (None, False)。"""
    raw = str(text or "")
    if not raw.strip():
        return None, False
    try:
        limit = int(max_chars or 4000)
    except (TypeError, ValueError):
        limit = 4000
    limit = max(1, limit)
    if len(raw) <= limit:
        return raw, False
    prefix = raw[:limit]
    floor = max(0, limit // 2)
    for pos in range(len(prefix) - 1, floor - 1, -1):
        if prefix[pos] in "。！？.!?;；\n":
            return prefix[: pos + 1], True
    return prefix, True


def _apply_result_meta(
    result: RetrievalResult, items: Sequence[Any]
) -> RetrievalResult:
    pairs = {
        (getattr(hit, "generation", None), getattr(hit, "chunker_version", None))
        for hit in items
    }
    if items and len(pairs) == 1:
        generation, version = next(iter(pairs))
        if generation is not None and version is not None:
            result.generation = generation
            result.chunker_version = version
        else:
            result.generation = None
            result.chunker_version = None
    else:
        result.generation = None
        result.chunker_version = None
    return result


def _as_int_or_default(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(number, high))


class ChunksRetrievalService:
    """`RetrievalService` 协议的 chunks 后端（FTS5 + Dense + RRF + Rerank）。"""

    def __init__(self, session_factory: Any = None) -> None:
        if session_factory is None:
            from ..db import SessionLocal

            session_factory = SessionLocal
        self._session_factory = session_factory

    # ---- 内部工具 ----

    def _scope_sql(
        self, query: RetrievalQuery, *, corpus_only: bool = False
    ) -> tuple[list[str], dict[str, Any]]:
        conditions = [
            "rc.status = 'active'",
            "d.user_id = :user_id",
            "d.status = 'active'",
            "d.archived_at IS NULL",
            "d.deleted_at IS NULL",
            # v1 旧块仍要求 parse_artifact 为当前；v2 块按代定位，不要求 is_current
            "(rc.chunk_key LIKE 'chk2:%' OR pa.is_current = 1)",
        ]
        params: dict[str, Any] = {"user_id": int(query.user_id)}
        generation_filter = getattr(query, "generation", None)
        allow_fallback = bool(getattr(query, "allow_legacy_fallback", True))
        if generation_filter:
            conditions.append("rc.generation = :gen_filter")
            params["gen_filter"] = str(generation_filter)
        elif allow_fallback:
            conditions.append(
                "(rc.generation = COALESCE(d.active_generation, 'g1') OR "
                "(d.active_generation IS NOT NULL AND rc.generation = 'g1' "
                "AND NOT EXISTS (SELECT 1 FROM retrieval_chunks rx "
                "WHERE rx.document_id = d.document_id "
                "AND rx.generation = d.active_generation "
                "AND rx.status = 'active')))"
            )
        else:
            conditions.append(
                "d.active_generation IS NOT NULL "
                "AND rc.generation = d.active_generation"
            )
        if corpus_only:
            return conditions, params
        if query.document_ids:
            names = []
            for index, doc_id in enumerate(query.document_ids):
                name = f"doc{index}"
                names.append(f":{name}")
                params[name] = int(doc_id)
            conditions.append(f"rc.document_id IN ({', '.join(names)})")
        filters = query.filters or {}
        channels = filters.get("source_channel") or []
        if channels:
            names = []
            for index, value in enumerate(channels):
                name = f"ch{index}"
                names.append(f":{name}")
                params[name] = str(value)
            conditions.append(f"rc.source_channel IN ({', '.join(names)})")
        statuses = filters.get("evidence_status") or []
        if statuses:
            names = []
            for index, value in enumerate(statuses):
                name = f"st{index}"
                names.append(f":{name}")
                params[name] = str(value)
            conditions.append(f"rc.evidence_status IN ({', '.join(names)})")
        if query.chunk_levels:
            names = []
            for index, value in enumerate(query.chunk_levels):
                name = f"lv{index}"
                names.append(f":{name}")
                params[name] = str(value)
            conditions.append(f"rc.chunk_level IN ({', '.join(names)})")
        else:
            # 切窗父段落只作上下文，不参与召回/重排：避免与子窗同页重复挤占 top-k
            if _EXCLUDE_WINDOW_PARENTS:
                conditions.append(
                    "NOT (rc.chunk_level = 'paragraph' AND EXISTS ("
                    "SELECT 1 FROM retrieval_chunks c "
                    "WHERE c.parent_chunk_key = rc.chunk_key "
                    "AND c.chunk_level = 'child'))"
                )
        return conditions, params

    def _load_scoped_chunks(
        self, db: Session, query: RetrievalQuery
    ) -> list[models.RetrievalChunk]:
        """作用域内全部 active 块（代隔离 + 文档 active/用户/filters）。"""
        conditions, params = self._scope_sql(query)
        sql = (
            "SELECT rc.chunk_id FROM retrieval_chunks rc "
            "JOIN documents d ON d.document_id = rc.document_id "
            "JOIN parse_artifacts pa "
            "ON pa.parse_artifact_id = rc.parse_artifact_id "
            f"WHERE {' AND '.join(conditions)} "
            "ORDER BY rc.document_id ASC, rc.chunk_key ASC"
        )
        ids = [int(row[0]) for row in db.execute(text(sql), params).fetchall()]
        if not ids:
            return []
        rows = db.scalars(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.chunk_id.in_(ids)
            )
        ).all()
        by_id = {row.chunk_id: row for row in rows}
        return [by_id[cid] for cid in ids if cid in by_id]

    def _load_chunk_map(
        self, db: Session, chunk_ids: Sequence[int]
    ) -> dict[int, models.RetrievalChunk]:
        ids = [int(chunk_id) for chunk_id in chunk_ids]
        if not ids:
            return {}
        return {
            row.chunk_id: row
            for row in db.scalars(
                select(models.RetrievalChunk).where(
                    models.RetrievalChunk.chunk_id.in_(ids)
                )
            ).all()
        }

    def _reference_supplement_ids(
        self,
        db: Session,
        query: RetrievalQuery,
        allowed_doc_ids: set[int],
        *,
        existing_ids: Sequence[int] = (),
        limit: int = _REF_SUPPLEMENT_LIMIT,
    ) -> list[int]:
        """图表引用补充候选：同文档题注/表体/图注块（不直达最终 top-k）。"""
        table_refs, figure_refs = _extract_reference_refs(query.query)
        if not table_refs and not figure_refs:
            return []
        docs = sorted(
            {int(doc_id) for doc_id in allowed_doc_ids if doc_id is not None}
        )
        if not docs:
            return []
        conditions, params = self._scope_sql(query)
        names: list[str] = []
        for index, doc_id in enumerate(docs):
            name = f"supdoc{index}"
            names.append(f":{name}")
            params[name] = int(doc_id)
        sql = (
            "SELECT rc.chunk_id, rc.chunk_type, rc.table_key, rc.table_number, "
            "rc.text, rc.ordinal FROM retrieval_chunks rc "
            "JOIN documents d ON d.document_id = rc.document_id "
            "JOIN parse_artifacts pa "
            "ON pa.parse_artifact_id = rc.parse_artifact_id "
            f"WHERE {' AND '.join(conditions)} "
            f"AND rc.document_id IN ({', '.join(names)})"
        )
        rows = db.execute(text(sql), params).fetchall()
        existing = {int(cid) for cid in existing_ids}
        matched: list[tuple[int, int, int]] = []
        for row in rows:
            chunk_id = int(row[0])
            if chunk_id in existing:
                continue
            stub = SimpleNamespace(
                chunk_type=row[1],
                table_key=row[2],
                table_number=row[3],
                text=row[4] or "",
            )
            strength = _reference_match_strength(
                stub, table_refs, figure_refs
            )
            if strength is None:
                continue
            matched.append((strength, int(row[5] or 0), chunk_id))
        matched.sort(key=lambda item: (item[0], item[1], item[2]))
        return [
            chunk_id
            for _strength, _ordinal, chunk_id in matched[
                : max(1, int(limit))
            ]
        ]

    def _matching_table_ids(
        self,
        db: Session,
        query: RetrievalQuery,
        requested_numbers: list[str],
    ) -> list[int]:
        if not requested_numbers:
            return []
        conditions, params = self._scope_sql(query)
        names = []
        for index, number in enumerate(requested_numbers):
            name = f"tn{index}"
            names.append(f":{name}")
            params[name] = number
        requested_set = set(requested_numbers)
        table_sql = (
            "SELECT rc.chunk_id, rc.table_number, rc.chunk_type, "
            "rc.ordinal, rc.chunk_key, rc.text "
            "FROM retrieval_chunks rc "
            "JOIN documents d ON d.document_id = rc.document_id "
            "JOIN parse_artifacts pa "
            "ON pa.parse_artifact_id = rc.parse_artifact_id "
            f"WHERE {' AND '.join(conditions)} "
            f"AND (rc.table_number IN ({', '.join(names)}) "
            "OR (rc.table_number IS NULL AND rc.chunk_type = 'caption')) "
            "ORDER BY CASE rc.chunk_type "
            "WHEN 'table' THEN 0 WHEN 'table_row' THEN 1 "
            "WHEN 'caption' THEN 2 ELSE 3 END, "
            "rc.ordinal ASC, rc.chunk_key ASC"
        )
        type_rank = {"table": 0, "table_row": 1, "caption": 2}
        matched: list[tuple[int, int, str, int]] = []
        for row in db.execute(text(table_sql), params).fetchall():
            chunk_id = int(row[0])
            number = row[1]
            chunk_type = str(row[2] or "")
            ordinal = int(row[3] or 0)
            chunk_key = str(row[4] or "")
            if number is not None:
                normalized = normalize_table_number(number)
                if not normalized or normalized not in requested_set:
                    continue
            else:
                caption_number = _caption_table_number(row[5])
                if not caption_number or caption_number not in requested_set:
                    continue
            matched.append(
                (type_rank.get(chunk_type, 3), ordinal, chunk_key, chunk_id)
            )
        matched.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[3] for item in matched]

    def _load_chunk_translations(
        self, db: Session, chunks: Sequence[Any]
    ) -> dict[int, str]:
        """加载块对应的只读译文视图（TranslationBinding.status='ok'，最新优先）。"""
        keys: list[str] = []
        seen: set[str] = set()
        for chunk in chunks:
            for key in _chunk_evidence_keys(chunk):
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
        if not keys:
            return {}
        by_key: dict[str, str] = {}
        for start in range(0, len(keys), _TRANSLATION_KEY_BATCH):
            batch = keys[start : start + _TRANSLATION_KEY_BATCH]
            rows = db.scalars(
                select(models.TranslationBinding)
                .where(
                    models.TranslationBinding.evidence_key.in_(batch),
                    models.TranslationBinding.status == "ok",
                )
                .order_by(
                    models.TranslationBinding.translation_artifact_id.desc(),
                    models.TranslationBinding.binding_id.desc(),
                )
            ).all()
            for row in rows:
                text = (row.translated_text or "").strip()
                if text and row.evidence_key not in by_key:
                    by_key[row.evidence_key] = text
        out: dict[int, str] = {}
        for chunk in chunks:
            chunk_id = getattr(chunk, "chunk_id", None)
            if chunk_id is None:
                continue
            text = _chunk_translation_text(chunk, by_key)
            if text:
                out[int(chunk_id)] = text
        return out

    def _translated_recall(
        self,
        db: Session,
        query: RetrievalQuery,
        terms: Sequence[str],
        limit: int,
        *,
        order: str = "match",
    ) -> list[tuple[int, int, str, int, float]]:
        """译文只读视图召回：LIKE 匹配 query tokens/短词。

        返回 `(chunk_id, document_id, chunk_key, ordinal, 匹配数)`；仅作用域内
        active/current 块；译文命中分=匹配词数（不伪造 bm25）。
        `order="ordinal"` 按文档顺序（document_id, ordinal, chunk_key）排序，
        用于无强命中时的短词兜底（对齐阶段1 LIKE 兜底顺序）。
        """
        if not terms:
            return []
        conditions, params = self._scope_sql(query)
        clauses: list[str] = []
        for index, term in enumerate(terms):
            name = f"tr{index}"
            clauses.append(f"tb.translated_text LIKE :{name}")
            params[name] = f"%{term}%"
        sql = (
            "SELECT rc.chunk_id, rc.document_id, rc.chunk_key, "
            "rc.ordinal, tb.evidence_key, tb.translated_text, "
            "tb.translation_artifact_id, tb.binding_id "
            "FROM retrieval_chunks rc "
            "JOIN documents d ON d.document_id = rc.document_id "
            "JOIN parse_artifacts pa "
            "ON pa.parse_artifact_id = rc.parse_artifact_id "
            "JOIN translation_bindings tb ON tb.status = 'ok' AND ("
            "tb.evidence_key = rc.evidence_key OR tb.evidence_key IN ("
            "SELECT value FROM json_each(rc.evidence_keys))) "
            f"WHERE ({' OR '.join(clauses)}) "
            f"AND {' AND '.join(conditions)} "
            "ORDER BY tb.translation_artifact_id DESC, tb.binding_id DESC"
        )
        fetched = db.execute(text(sql), params).fetchall()
        latest: set[tuple[int, str]] = set()
        matched_by_chunk: dict[int, set[str]] = {}
        meta: dict[int, tuple[int, str, int]] = {}
        for row in fetched:
            chunk_id = int(row[0])
            document_id = int(row[1])
            chunk_key = str(row[2])
            ordinal = int(row[3] or 0)
            evidence_key = str(row[4] or "")
            translated = str(row[5] or "")
            pair = (chunk_id, evidence_key)
            if pair in latest:
                continue
            latest.add(pair)
            matched = {term for term in terms if term in translated}
            if not matched:
                continue
            matched_by_chunk.setdefault(chunk_id, set()).update(matched)
            meta[chunk_id] = (document_id, chunk_key, ordinal)
        scored = [
            (
                float(len(matched)),
                chunk_id,
                meta[chunk_id][0],
                meta[chunk_id][1],
                meta[chunk_id][2],
            )
            for chunk_id, matched in matched_by_chunk.items()
        ]
        if order == "ordinal":
            scored.sort(key=lambda item: (item[2], item[4], item[3]))
        else:
            scored.sort(key=lambda item: (-item[0], item[2], item[3]))
        return [
            (chunk_id, document_id, chunk_key, ordinal, score)
            for score, chunk_id, document_id, chunk_key, ordinal in scored[
                : max(1, int(limit))
            ]
        ]

    def _text_like_recall(
        self,
        db: Session,
        query: RetrievalQuery,
        terms: Sequence[str],
        limit: int,
        *,
        order: str = "match",
    ) -> list[tuple[int, int, str, int, float]]:
        """短 CJK LIKE 兜底（仅 rc.text；返回 chunk_id/doc/key/ordinal/匹配数）。"""
        if not terms:
            return []
        conditions, params = self._scope_sql(query)
        clauses: list[str] = []
        count_parts: list[str] = []
        for index, term in enumerate(terms):
            name = f"like{index}"
            clauses.append(f"rc.text LIKE :{name}")
            count_parts.append(
                f"CASE WHEN rc.text LIKE :{name} THEN 1 ELSE 0 END"
            )
            params[name] = f"%{term}%"
        params["limit"] = max(1, int(limit))
        if order == "ordinal":
            order_sql = "rc.document_id ASC, rc.ordinal ASC, rc.chunk_key ASC"
        else:
            order_sql = "hits DESC, rc.document_id ASC, rc.chunk_key ASC"
        like_sql = (
            "SELECT rc.chunk_id, rc.document_id, rc.chunk_key, rc.ordinal, "
            f"({' + '.join(count_parts)}) AS hits "
            "FROM retrieval_chunks rc "
            "JOIN documents d ON d.document_id = rc.document_id "
            "JOIN parse_artifacts pa "
            "ON pa.parse_artifact_id = rc.parse_artifact_id "
            f"WHERE ({' OR '.join(clauses)}) "
            f"AND {' AND '.join(conditions)} "
            f"ORDER BY {order_sql} "
            "LIMIT :limit"
        )
        fetched = db.execute(text(like_sql), params).fetchall()
        return [
            (int(row[0]), int(row[1]), str(row[2]), int(row[3] or 0), float(row[4]))
            for row in fetched
        ]

    def _fts_search(
        self, db: Session, query: RetrievalQuery, limit: int
    ) -> tuple[list[tuple[int, float]], bool]:
        """FTS5 召回（text/markdown bm25 + 译文只读视图召回 + 短 CJK LIKE 兜底）。

        - `retrieval_chunks_fts` 仍只索引 chunk.text/markdown（不改 schema/触发器）；
        - 译文召回走 `TranslationBinding.translated_text`（只读视图，按作用域收口）；
        - 合并排序：FTS bm25 真实分与译文匹配计数（权重 0.5）相加后按分数降序，
          平局 `(document_id, chunk_key)` 升序；FTS 命中保留 bm25 原分，译文命中
          给匹配词数（不伪造 bm25）；最终最多返回 `limit` 行。
        """
        if not chunk_store._fts_exists(db):
            return [], False
        conditions, params = self._scope_sql(query)
        tokens = _query_tokens(query.query)
        short_terms = _short_cjk_terms(query.query)
        scan_limit = max(
            max(1, int(limit)) * _FTS_SCAN_MULTIPLIER, _MIN_SCAN_LIMIT
        )
        ok = True
        fts_hits: list[tuple[int, int, str, float]] = []
        if tokens:
            fts_params = dict(params)
            fts_params["match"] = " OR ".join(f'"{token}"' for token in tokens)
            fts_params["limit"] = scan_limit
            # 查询期临时 FTS 表：只装入当前用户 active 代块，bm25 语料统计不再受
            # 历史代/归档行影响（结果可复现、不删历史事实）；结果仍按查询作用域过滤。
            corpus_conditions, corpus_params = self._scope_sql(
                query, corpus_only=True
            )
            scope_table = "temp.retrieval_chunks_fts_scope"
            fts_sql = (
                "SELECT rc.chunk_id, rc.document_id, rc.chunk_key, "
                "bm25(retrieval_chunks_fts_scope) AS score "
                "FROM temp.retrieval_chunks_fts_scope "
                "JOIN retrieval_chunks rc "
                "ON rc.chunk_id = retrieval_chunks_fts_scope.rowid "
                "JOIN documents d ON d.document_id = rc.document_id "
                "JOIN parse_artifacts pa "
                "ON pa.parse_artifact_id = rc.parse_artifact_id "
                "WHERE retrieval_chunks_fts_scope MATCH :match "
                f"AND {' AND '.join(conditions)} "
                "ORDER BY bm25(retrieval_chunks_fts_scope) ASC, "
                "rc.document_id ASC, rc.chunk_key ASC "
                "LIMIT :limit"
            )
            try:
                db.execute(text(f"DROP TABLE IF EXISTS {scope_table}"))
                db.execute(
                    text(
                        f"CREATE VIRTUAL TABLE {scope_table} USING fts5("
                        "chunk_key UNINDEXED, text, markdown, "
                        "tokenize='trigram')"
                    )
                )
                db.execute(
                    text(
                        f"INSERT INTO {scope_table}(rowid, chunk_key, text, "
                        "markdown) "
                        "SELECT rc.chunk_id, rc.chunk_key, "
                        "COALESCE(rc.text, ''), COALESCE(rc.markdown, '') "
                        "FROM retrieval_chunks rc "
                        "JOIN documents d ON d.document_id = rc.document_id "
                        "JOIN parse_artifacts pa "
                        "ON pa.parse_artifact_id = rc.parse_artifact_id "
                        f"WHERE {' AND '.join(corpus_conditions)}"
                    ),
                    corpus_params,
                )
                fetched = db.execute(text(fts_sql), fts_params).fetchall()
            except Exception:  # noqa: BLE001 - 检索异常收敛为空结果
                logger.warning("retrieval_chunks_fts 查询异常", exc_info=False)
                fetched = []
                ok = False
            fts_hits = [
                (int(row[0]), int(row[1]), str(row[2]), float(row[3]))
                for row in fetched
            ]

        trans_hits: list[tuple[int, int, str, int, float]] = []
        token_hits: list[tuple[int, int, str, int, float]] = []
        strong = bool(fts_hits)
        if tokens:
            trans_terms = _dedup_terms(list(tokens) + list(short_terms))
            if trans_terms:
                try:
                    trans_hits = self._translated_recall(
                        db, query, trans_terms, scan_limit, order="match"
                    )
                except Exception:  # noqa: BLE001 - 译文视图不可用不阻断 FTS
                    logger.warning(
                        "译文只读视图召回异常（已忽略）", exc_info=False
                    )
                    trans_hits = []
            if not strong:
                try:
                    token_hits = self._translated_recall(
                        db, query, tokens, scan_limit, order="match"
                    )
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "译文只读视图 tokens 召回异常（已忽略）", exc_info=False
                    )
                    token_hits = []
                strong = bool(token_hits)

        if strong:
            fts_map: dict[int, tuple[int, str, float]] = {}
            for chunk_id, document_id, chunk_key, score in fts_hits:
                if chunk_id not in fts_map:
                    fts_map[chunk_id] = (document_id, chunk_key, float(score))
            trans_map: dict[int, tuple[int, str, float]] = {}
            for (
                chunk_id,
                document_id,
                chunk_key,
                _ordinal,
                score,
            ) in trans_hits:
                if chunk_id not in trans_map:
                    trans_map[chunk_id] = (
                        document_id,
                        chunk_key,
                        float(score),
                    )
            all_ids = set(fts_map) | set(trans_map)
            ranked: list[tuple[float, int, str, int, float]] = []
            for chunk_id in all_ids:
                meta = fts_map.get(chunk_id) or trans_map[chunk_id]
                document_id, chunk_key = meta[0], meta[1]
                match_total = trans_map.get(chunk_id, (0, "", 0.0))[2]
                bm25 = fts_map[chunk_id][2] if chunk_id in fts_map else None
                base = -float(bm25) if bm25 is not None else 0.0
                combined = base + _TRANSLATED_MATCH_WEIGHT * match_total
                reported = (
                    float(bm25) if bm25 is not None else float(match_total)
                )
                ranked.append(
                    (combined, document_id, chunk_key, chunk_id, reported)
                )
            ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
            id_order = [item[3] for item in ranked]
            meta_by_id = {item[3]: item for item in ranked}
            chunk_map = self._load_chunk_map(db, id_order)
            picked = _dedup_child_windows(
                id_order, chunk_map, limit=max(1, int(limit))
            )
            rows = [
                (cid, float(meta_by_id[cid][4])) for cid in picked
            ]
            return rows, ok

        # 无强命中：短 CJK LIKE 兜底（译文 OR 原文），按文档顺序
        # （document_id, ordinal, chunk_key）排序，对齐阶段1 LIKE 兜底口径。
        if not short_terms:
            return [], ok
        fallback_trans: list[tuple[int, int, str, int, float]] = []
        fallback_text: list[tuple[int, int, str, int, float]] = []
        try:
            fallback_trans = self._translated_recall(
                db, query, short_terms, scan_limit, order="ordinal"
            )
        except Exception:  # noqa: BLE001
            logger.warning("译文只读视图兜底召回异常（已忽略）", exc_info=False)
        try:
            fallback_text = self._text_like_recall(
                db, query, short_terms, scan_limit, order="ordinal"
            )
        except Exception:  # noqa: BLE001
            logger.warning("retrieval_chunks LIKE 兜底异常", exc_info=False)
        fallback: dict[int, tuple[int, str, int, float]] = {}
        for chunk_id, document_id, chunk_key, ordinal, score in (
            fallback_trans + fallback_text
        ):
            prev = fallback.get(chunk_id)
            if prev is None:
                fallback[chunk_id] = (
                    document_id,
                    chunk_key,
                    ordinal,
                    float(score),
                )
            else:
                fallback[chunk_id] = (
                    prev[0],
                    prev[1],
                    prev[2],
                    prev[3] + float(score),
                )
        if not fallback:
            return [], ok
        ordered = sorted(
            fallback.items(),
            key=lambda item: (item[1][0], item[1][2], item[1][1]),
        )
        chunk_map = self._load_chunk_map(db, [cid for cid, _ in ordered])
        picked = _dedup_child_windows(
            [cid for cid, _ in ordered],
            chunk_map,
            limit=max(1, int(limit)),
        )
        rows = [
            (chunk_id, float(fallback[chunk_id][3])) for chunk_id in picked
        ]
        return rows, ok

    def _build_hit(
        self,
        chunk: models.RetrievalChunk,
        *,
        legacy_task_id: int | None,
        legacy_block_id: str | None,
        include_markdown: bool,
        scores: dict[str, float] | None = None,
        ranks: dict[str, int] | None = None,
        extra_flags: list[str] | None = None,
        is_user_edited: bool = False,
        parent_context: dict[str, Any] | None = None,
    ) -> RetrievalHit:
        flags: list[str] = []
        effective_table_number = _effective_table_number(chunk)
        if chunk.chunk_type == "table":
            flags.append("table_body")
        if chunk.chunk_type == "table_row":
            flags.append("table_row")
        if chunk.chunk_type == "caption" and effective_table_number:
            flags.append("table_caption")
        if chunk.table_protected:
            flags.append("table_protected")
        if chunk.revision > 1:
            flags.append("edited")
        carried_from = getattr(chunk, "carried_from_generation", None)
        source_orphaned = bool(getattr(chunk, "source_orphaned", False))
        if source_orphaned:
            flags.append("orphaned_edit")
        elif carried_from:
            if bool(getattr(chunk, "locked", False)) and not is_user_edited:
                flags.append("carried_locked")
            else:
                flags.append("carried_edit")
        if bool(getattr(chunk, "upstream_changed", False)):
            flags.append("upstream_changed")
        parent_text = None
        parent_heading_path: list[str] = []
        parent_page = None
        parent_truncated = False
        if parent_context and parent_context.get("text"):
            parent_text = parent_context.get("text")
            parent_heading_path = list(
                parent_context.get("heading_path") or []
            )
            parent_page = parent_context.get("page")
            parent_truncated = bool(parent_context.get("truncated"))
            flags.append("parent_expanded")
        flags.extend(extra_flags or [])
        node_ids = list(getattr(chunk, "node_ids", None) or [])
        generation_value = getattr(chunk, "generation", None) or None
        version_value = getattr(chunk, "chunker_version", None) or None
        hit = RetrievalHit(
            chunk_key=chunk.chunk_key,
            document_id=chunk.document_id,
            text=chunk.text or "",
            chunk_id=chunk.chunk_id,
            legacy_task_id=legacy_task_id,
            evidence_key=chunk.evidence_key,
            legacy_block_id=legacy_block_id,
            table_key=chunk.table_key,
            table_number=effective_table_number,
            page=chunk.page,
            markdown=chunk.markdown if include_markdown else None,
            heading_path=list(chunk.heading_path or []),
            chunk_type=chunk.chunk_type,
            chunk_level=chunk.chunk_level,
            parent_chunk_key=chunk.parent_chunk_key,
            source_locator=dict(chunk.source_locator or {}),
            source_channel=chunk.source_channel,
            evidence_status=chunk.evidence_status,
            revision=chunk.revision,
            scores=dict(scores or {}),
            ranks=dict(ranks or {}),
            flags=_dedup_flags(flags),
            generation=generation_value,
            chunker_version=version_value,
            logical_key=getattr(chunk, "logical_key", None),
            node_id=node_ids[0] if node_ids else None,
            protected_kinds=list(getattr(chunk, "protected_kinds", None) or []),
            parent_text=parent_text,
            parent_heading_path=parent_heading_path,
            parent_page=parent_page,
            parent_truncated=parent_truncated,
            header_context=(getattr(chunk, "header_context", None) or None),
            caption=(
                (chunk.text or None)
                if str(getattr(chunk, "chunk_type", "") or "") == "caption"
                else None
            ),
            caption_of_node_id=(
                (chunk.source_locator or {}).get("caption_of_node_id")
                if isinstance(chunk.source_locator, dict)
                else None
            ),
            evidence_keys=list(getattr(chunk, "evidence_keys", None) or []),
            node_ids=node_ids,
        )
        return hit

    def _fetch_parents(
        self,
        db: Session,
        *,
        user_id: int,
        chunk_keys: set[str],
        allowed_generations: set[str] | None = None,
    ) -> dict[str, models.RetrievalChunk]:
        if not chunk_keys:
            return {}
        v1_visible = or_(
            ~models.RetrievalChunk.chunk_key.like("chk2:%"),
            models.ParseArtifact.is_current.is_(True),
        )
        conditions: list[Any] = [
            models.RetrievalChunk.chunk_key.in_(chunk_keys),
            models.Document.user_id == user_id,
            models.Document.status == "active",
            models.Document.archived_at.is_(None),
            models.Document.deleted_at.is_(None),
            v1_visible,
        ]
        if allowed_generations is not None:
            conditions.append(
                or_(
                    ~models.RetrievalChunk.chunk_key.like("chk2:%"),
                    models.RetrievalChunk.generation.in_(
                        sorted(str(g) for g in allowed_generations)
                    ),
                )
            )
        rows = db.scalars(
            select(models.RetrievalChunk)
            .join(
                models.Document,
                models.Document.document_id == models.RetrievalChunk.document_id,
            )
            .join(
                models.ParseArtifact,
                models.ParseArtifact.parse_artifact_id
                == models.RetrievalChunk.parse_artifact_id,
            )
            .where(*conditions)
            .order_by(models.RetrievalChunk.chunk_id.desc())
        ).all()
        out: dict[str, models.RetrievalChunk] = {}
        for row in rows:
            out.setdefault(row.chunk_key, row)
        return out

    def _materialize_items(
        self,
        db: Session,
        query: RetrievalQuery,
        ordered_ids: Sequence[int],
        chunk_map: dict[int, models.RetrievalChunk],
        scores_map: dict[int, dict[str, float]],
        ranks_map: dict[int, dict[str, int]],
    ) -> tuple[list[RetrievalHit], int, bool]:
        rows = {
            chunk_id: chunk_map[chunk_id]
            for chunk_id in ordered_ids
            if chunk_id in chunk_map
        }
        doc_ids = {row.document_id for row in rows.values()}
        docs = {
            doc.document_id: doc
            for doc in db.scalars(
                select(models.Document).where(
                    models.Document.document_id.in_(doc_ids)
                )
            ).all()
        } if doc_ids else {}
        evidence_keys = {
            row.evidence_key for row in rows.values() if row.evidence_key
        }
        legacy_map: dict[tuple[int, str], str | None] = {}
        legacy_any: dict[str, str | None] = {}
        if evidence_keys and doc_ids:
            evidence_rows = db.scalars(
                select(models.EvidenceItem)
                .where(
                    models.EvidenceItem.document_id.in_(doc_ids),
                    models.EvidenceItem.evidence_key.in_(evidence_keys),
                )
                .order_by(models.EvidenceItem.version.asc())
            ).all()
            for ev in evidence_rows:
                legacy_map[(ev.parse_artifact_id, ev.evidence_key)] = (
                    ev.legacy_block_id
                )
                legacy_any[ev.evidence_key] = ev.legacy_block_id

        v2_parent_mode = bool(
            query.include_parent
            and any(
                str(row.chunk_key or "").startswith("chk2:")
                for row in rows.values()
            )
        )
        parents: dict[str, models.RetrievalChunk] = {}
        if v2_parent_mode and rows:
            parent_keys = {
                row.parent_chunk_key
                for row in rows.values()
                if row.parent_chunk_key
            }
            allowed_gens = {
                str(row.generation or "g1")
                for row in rows.values()
                if str(row.chunk_key or "").startswith("chk2:")
            }
            parents = self._fetch_parents(
                db,
                user_id=query.user_id,
                chunk_keys=parent_keys,
                allowed_generations=allowed_gens or None,
            )
        edited_cache: dict[int, bool] = {}
        items: list[RetrievalHit] = []
        for chunk_id in ordered_ids:
            row = rows.get(chunk_id)
            if row is None:
                continue
            doc = docs.get(row.document_id)
            legacy_block = None
            if row.evidence_key:
                legacy_block = legacy_map.get(
                    (row.parse_artifact_id, row.evidence_key),
                    legacy_any.get(row.evidence_key),
                )
            is_edited = False
            if row.carried_from_generation and row.locked:
                if row.chunk_id not in edited_cache:
                    edited_cache[row.chunk_id] = (
                        chunk_store._is_user_edited(db, row)
                    )
                is_edited = edited_cache[row.chunk_id]
            parent_ctx = None
            if v2_parent_mode and row.parent_chunk_key:
                parent = parents.get(row.parent_chunk_key)
                if parent is not None:
                    parent_text, truncated = _truncate_parent_text(
                        parent.text or "", query.max_parent_chars
                    )
                    if parent_text:
                        parent_ctx = {
                            "text": parent_text,
                            "heading_path": list(parent.heading_path or []),
                            "page": parent.page,
                            "truncated": truncated,
                        }
            items.append(
                self._build_hit(
                    row,
                    legacy_task_id=doc.legacy_task_id if doc else None,
                    legacy_block_id=legacy_block,
                    include_markdown=bool(query.include_markdown),
                    scores=scores_map.get(chunk_id),
                    ranks=ranks_map.get(chunk_id),
                    is_user_edited=is_edited,
                    parent_context=parent_ctx,
                )
            )
        context_expanded = 0
        if v2_parent_mode:
            context_expanded = sum(
                1 for item in items if "parent_expanded" in item.flags
            )
            return items, context_expanded, True
        if query.include_parent and items:
            parent_keys = {
                item.parent_chunk_key
                for item in items
                if item.parent_chunk_key
            }
            parents = self._fetch_parents(
                db, user_id=query.user_id, chunk_keys=parent_keys
            )
            expanded: list[RetrievalHit] = []
            seen: set[str] = set()
            for item in items:
                if item.chunk_key not in seen:
                    expanded.append(item)
                    seen.add(item.chunk_key)
                parent_key = item.parent_chunk_key
                if (
                    parent_key
                    and parent_key not in seen
                    and parent_key in parents
                ):
                    parent = parents[parent_key]
                    parent_doc = docs.get(parent.document_id)
                    parent_block = None
                    if parent.evidence_key:
                        parent_block = legacy_map.get(
                            (parent.parse_artifact_id, parent.evidence_key),
                            legacy_any.get(parent.evidence_key),
                        )
                    expanded.append(
                        self._build_hit(
                            parent,
                            legacy_task_id=(
                                parent_doc.legacy_task_id
                                if parent_doc
                                else None
                            ),
                            legacy_block_id=parent_block,
                            include_markdown=bool(query.include_markdown),
                            scores=None,
                            ranks=None,
                            extra_flags=["parent_context"],
                        )
                    )
                    seen.add(parent_key)
            items = expanded
        return items, 0, False

    # ---- RetrievalService 协议 ----

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        requested = (query.mode or "auto").strip().lower()
        if requested not in ("auto", "hybrid", "fts"):
            requested = "auto"
        trace_id = uuid.uuid4().hex
        query_text = (query.query or "").strip()
        if not query_text:
            started = time.perf_counter()
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=False,
                fallback_reason=None,
                stages=[
                    _stage("fts", ok=True, n_in=0, n_out=0, started=started)
                ],
                items=[],
                error=None,
                trace_id=trace_id,
            )
        try:
            with self._session_factory() as db:
                return self._retrieve_in_session(db, query, requested, trace_id)
        except Exception as exc:  # noqa: BLE001 - 检索失败不 500
            logger.warning("chunks 检索异常（诚实返回空结果）", exc_info=False)
            return RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=True,
                fallback_reason="retrieval_error",
                stages=[],
                items=[],
                error=_safe_error(exc),
                trace_id=trace_id,
            )

    def _v2_scope_exists(self, db: Session, query: RetrievalQuery) -> bool:
        if getattr(query, "generation", None):
            return True
        conditions = [
            "d.user_id = :user_id",
            "d.status = 'active'",
            "d.archived_at IS NULL",
            "d.deleted_at IS NULL",
            "d.active_generation IS NOT NULL",
        ]
        params: dict[str, Any] = {"user_id": int(query.user_id)}
        if query.document_ids:
            names = []
            for index, doc_id in enumerate(query.document_ids):
                name = f"doc{index}"
                names.append(f":{name}")
                params[name] = int(doc_id)
            conditions.append(f"d.document_id IN ({', '.join(names)})")
        try:
            row = db.execute(
                text(
                    "SELECT 1 FROM documents d WHERE "
                    + " AND ".join(conditions)
                    + " LIMIT 1"
                ),
                params,
            ).first()
            return row is not None
        except Exception:  # noqa: BLE001 - 探测失败按旧行为
            return False

    def _retrieve_in_session(
        self,
        db: Session,
        query: RetrievalQuery,
        requested: str,
        trace_id: str,
    ) -> RetrievalResult:
        query_text = (query.query or "").strip()
        top_k = max(1, min(int(query.top_k or DEFAULT_TOP_K), MAX_TOP_K))
        hybrid_active = requested != "fts" and _hybrid_enabled()
        top_n = _top_n()
        fts_limit = top_k if not hybrid_active else top_n * 2

        stages: list[dict] = []
        v2_context = self._v2_scope_exists(db, query)
        if v2_context:
            stages.append(
                _stage(
                    "scope",
                    ok=True,
                    n_in=len(query.document_ids) or 1,
                    n_out=0,
                    started=time.perf_counter(),
                )
            )

        requested_numbers = [
            normalize_table_id(number)
            for number in (query.table_numbers or [])
            if normalize_table_id(number)
        ]
        if not requested_numbers:
            requested_numbers = sorted(_requested_table_ids(query_text))
        requested_set = set(requested_numbers)
        matching_table_ids = self._matching_table_ids(
            db, query, requested_numbers
        )
        table_scope_active = bool(matching_table_ids)

        scoped_chunks: list[models.RetrievalChunk] | None = None
        chunk_map: dict[int, models.RetrievalChunk] = {}
        chunk_translations: dict[int, str] = {}
        if hybrid_active:
            scoped_chunks = self._load_scoped_chunks(db, query)
            chunk_map = {row.chunk_id: row for row in scoped_chunks}
            if scoped_chunks:
                try:
                    chunk_translations = self._load_chunk_translations(
                        db, scoped_chunks
                    )
                except Exception:  # noqa: BLE001 - 译文视图异常不阻断检索
                    logger.warning(
                        "加载译文只读视图异常（按无译文继续）", exc_info=False
                    )
                    chunk_translations = {}
            if table_scope_active:
                matching_table_ids = [
                    cid for cid in matching_table_ids if cid in chunk_map
                ]
                table_scope_active = bool(matching_table_ids)

        def allowed(chunk: models.RetrievalChunk) -> bool:
            if not table_scope_active:
                return True
            number = _effective_table_number(chunk)
            return number is None or number in requested_set

        # ---- 1. FTS5 阶段 ----
        t0 = time.perf_counter()
        fts_rows, fts_ok = self._fts_search(db, query, fts_limit)
        if scoped_chunks is None:
            ids_needed = [cid for cid, _ in fts_rows]
            if table_scope_active:
                ids_needed.extend(matching_table_ids)
            chunk_map = self._load_chunk_map(db, ids_needed)
        fts_scores: dict[int, float] = {}
        fts_ranks: dict[int, int] = {}
        for rank, (chunk_id, score) in enumerate(fts_rows, start=1):
            if chunk_id in chunk_map and chunk_id not in fts_scores:
                fts_scores[chunk_id] = float(score)
                fts_ranks[chunk_id] = rank
        fts_order = [
            chunk_id for chunk_id, _ in fts_rows if chunk_id in chunk_map
        ]
        fts_order = _dedup_ids(fts_order)
        if table_scope_active:
            fts_order = [
                cid for cid in fts_order if allowed(chunk_map[cid])
            ]
            fts_order = _dedup_ids(matching_table_ids + fts_order)
        if hybrid_active:
            fts_order = _diverse_ids(
                fts_order, chunk_map, limit=top_n
            )
        allowed_sup_docs: set[int] = set()
        if query.document_ids:
            allowed_sup_docs = {
                int(doc_id)
                for doc_id in query.document_ids
                if doc_id is not None
            }
        elif fts_order:
            allowed_sup_docs = {
                chunk_map[cid].document_id
                for cid in fts_order
                if cid in chunk_map
            }
        if allowed_sup_docs:
            supplement_ids = self._reference_supplement_ids(
                db, query, allowed_sup_docs, existing_ids=fts_order
            )
            if supplement_ids:
                if scoped_chunks is None:
                    extra_map = self._load_chunk_map(db, supplement_ids)
                    chunk_map.update(extra_map)
                    supplement_ids = [
                        cid for cid in supplement_ids if cid in chunk_map
                    ]
                if table_scope_active:
                    supplement_ids = [
                        cid for cid in supplement_ids if allowed(chunk_map[cid])
                    ]
                fts_order = _dedup_ids(fts_order + supplement_ids)
                if hybrid_active:
                    fts_order = _diverse_ids(fts_order, chunk_map)
        if v2_context:
            stages[0]["n_out"] = (
                len(scoped_chunks) if scoped_chunks is not None else len(fts_order)
            )
        stages.append(
            _stage(
                "fts",
                ok=fts_ok,
                n_in=0,
                n_out=len(fts_order),
                started=t0,
            )
        )

        scores_map: dict[int, dict[str, float]] = {}
        ranks_map: dict[int, dict[str, int]] = {}
        for chunk_id in fts_order:
            if chunk_id in fts_scores:
                scores_map.setdefault(chunk_id, {})["fts"] = fts_scores[
                    chunk_id
                ]
                ranks_map.setdefault(chunk_id, {})["fts"] = fts_ranks[
                    chunk_id
                ]

        if not hybrid_active:
            ordered_ids = _dedup_child_windows(
                fts_order, chunk_map, limit=top_k
            )
            items, ctx_count, parent_v2 = self._materialize_items(
                db,
                query,
                ordered_ids,
                chunk_map,
                scores_map,
                ranks_map,
            )
            if parent_v2:
                stages.append(
                    _stage(
                        "parent_expand",
                        ok=True,
                        n_in=len(items),
                        n_out=ctx_count,
                        started=time.perf_counter(),
                    )
                )
            result = RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=False,
                fallback_reason=None,
                stages=stages,
                items=items,
                error=None,
                trace_id=trace_id,
                embedding_cache={},
                context_expanded=ctx_count,
            )
            return _apply_result_meta(result, items)

        # ---- 2. Dense 阶段（bge-m3 余弦；持久化缓存优先；失败 → FTS-only 降级） ----
        t0 = time.perf_counter()
        dense_order: list[int] = []
        dense_ok = True
        dense_reason: str | None = None
        candidates: list[tuple[models.RetrievalChunk, str]] = []
        model = str(settings.docwise_stage1_hybrid_embedding_model)
        model_version = embedding_cache.model_version_for(model)
        embed_stats: dict[str, Any] = embedding_cache.cache_stats(
            persisted=False,
            query_embed_calls=0,
            candidate_total=0,
            cache_hits=0,
            cache_misses=0,
            embedded_texts=0,
        )
        try:
            for chunk in (scoped_chunks or []):
                embed_text = _embed_text(
                    chunk, chunk_translations.get(int(chunk.chunk_id))
                )
                if embed_text:
                    candidates.append((chunk, embed_text))
            if candidates:
                try:
                    persisted = embedding_cache.table_available(db)
                except Exception:  # noqa: BLE001
                    persisted = False
                total = len(candidates)
                unique_texts: dict[str, str] = {}
                cand_shas: list[str] = []
                for _chunk, embed_text in candidates:
                    canonical = embedding_cache.canonical_text(embed_text)
                    sha = embedding_cache.text_sha256(canonical)
                    cand_shas.append(sha)
                    unique_texts.setdefault(sha, canonical)
                q_canon = embedding_cache.canonical_text(query_text)
                q_sha = embedding_cache.text_sha256(q_canon)
                resolved: dict[str, list[float]] = {}
                wanted_shas = set(unique_texts)
                if q_canon:
                    wanted_shas.add(q_sha)
                if persisted:
                    try:
                        db_hits = embedding_cache.load_vectors(
                            db,
                            model=model,
                            model_version=model_version,
                            text_hashes=list(wanted_shas),
                        )
                    except Exception:  # noqa: BLE001
                        logger.warning(
                            "embedding_cache 读取失败（按 miss 继续）",
                            exc_info=False,
                        )
                        db_hits = {}
                    for sha, vec in db_hits.items():
                        resolved[sha] = vec
                        embedding_cache.mem_put(
                            model, model_version, sha, vec
                        )
                else:
                    # 表缺失/不可用：退化进程内 LRU
                    for sha in wanted_shas:
                        vec = embedding_cache.mem_get(
                            model, model_version, sha
                        )
                        if vec is not None:
                            resolved[sha] = vec
                cache_hits = sum(
                    1 for sha in cand_shas if sha in resolved
                )
                cache_misses = total - cache_hits
                missing_unique = [
                    sha for sha in unique_texts if sha not in resolved
                ]
                to_embed: list[str] = []
                to_embed_shas: list[str] = []
                if q_canon and q_sha not in resolved:
                    to_embed.append(q_canon)
                    to_embed_shas.append(q_sha)
                for sha in missing_unique:
                    if sha in to_embed_shas:
                        continue
                    to_embed.append(unique_texts[sha])
                    to_embed_shas.append(sha)
                embed_stats = embedding_cache.cache_stats(
                    persisted=persisted,
                    query_embed_calls=1,
                    candidate_total=total,
                    cache_hits=cache_hits,
                    cache_misses=cache_misses,
                    embedded_texts=len(missing_unique),
                )
                if to_embed:
                    vectors = embeddings.embed_texts(to_embed)
                    if len(vectors) != len(to_embed):
                        raise embeddings.ProviderCallError(
                            "embedding_unavailable", "嵌入返回数量不符"
                        )
                    newly: dict[str, list[float]] = {}
                    for sha, raw_vec in zip(to_embed_shas, vectors):
                        vec = [float(x) for x in raw_vec]
                        if not vec:
                            raise embeddings.ProviderCallError(
                                "embedding_unavailable", "嵌入返回空向量"
                            )
                        resolved[sha] = vec
                        newly[sha] = vec
                        embedding_cache.mem_put(
                            model, model_version, sha, vec
                        )
                    if persisted:
                        try:
                            hit_keys = [
                                embedding_cache.cache_key_for(
                                    model, model_version, sha
                                )
                                for sha in cand_shas
                                if sha in resolved and sha not in newly
                            ]
                            with self._session_factory() as wdb:
                                embedding_cache.store_vectors(
                                    wdb,
                                    model=model,
                                    model_version=model_version,
                                    entries=newly,
                                    hit_keys=hit_keys,
                                )
                                wdb.commit()
                        except Exception:  # noqa: BLE001
                            logger.warning(
                                "embedding_cache 写回失败（已忽略）",
                                exc_info=False,
                            )
                q_vec = embeddings.l2_normalize(resolved[q_sha])
                scored: list[tuple[models.RetrievalChunk, float]] = []
                for (chunk, _), sha in zip(candidates, cand_shas):
                    raw_vec = resolved.get(sha)
                    if raw_vec is None:
                        raise embeddings.ProviderCallError(
                            "embedding_unavailable", "嵌入向量缺失"
                        )
                    vec = embeddings.l2_normalize(raw_vec)
                    if len(vec) != len(q_vec):
                        raise embeddings.ProviderCallError(
                            "embedding_unavailable", "嵌入向量维度不一致"
                        )
                    score = sum(x * y for x, y in zip(q_vec, vec))
                    scored.append((chunk, float(score)))
                scored.sort(
                    key=lambda item: (
                        -item[1],
                        item[0].document_id,
                        item[0].chunk_key,
                    )
                )
                if table_scope_active:
                    scored = [item for item in scored if allowed(item[0])]
                scored_ids = [chunk.chunk_id for chunk, _ in scored]
                picked_ids = _diverse_ids(
                    scored_ids, chunk_map, limit=top_n
                )
                picked_set = set(picked_ids)
                top = [
                    (chunk, score)
                    for chunk, score in scored
                    if chunk.chunk_id in picked_set
                ]
                dense_order = [chunk.chunk_id for chunk, _ in top]
                for rank, (chunk, score) in enumerate(top, start=1):
                    scores_map.setdefault(chunk.chunk_id, {})["dense"] = float(
                        score
                    )
                    ranks_map.setdefault(chunk.chunk_id, {})["dense"] = rank
            else:
                try:
                    persisted = embedding_cache.table_available(db)
                except Exception:  # noqa: BLE001
                    persisted = False
                embed_stats = embedding_cache.cache_stats(
                    persisted=persisted,
                    query_embed_calls=0,
                    candidate_total=0,
                    cache_hits=0,
                    cache_misses=0,
                    embedded_texts=0,
                )
        except embeddings.ProviderCallError as exc:
            dense_ok = False
            dense_reason = exc.code
        except Exception:  # noqa: BLE001 - 内部异常收敛为不可用
            logger.warning("Dense 阶段异常（降级 FTS-only）", exc_info=False)
            dense_ok = False
            dense_reason = "embedding_unavailable"
        dense_stage = _stage(
            "dense",
            ok=dense_ok,
            n_in=len(candidates),
            n_out=len(dense_order),
            started=t0,
        )
        dense_stage["cache_hits"] = int(embed_stats.get("cache_hits", 0))
        dense_stage["cache_misses"] = int(embed_stats.get("cache_misses", 0))
        dense_stage["query_embed_calls"] = int(
            embed_stats.get("query_embed_calls", 0)
        )
        stages.append(dense_stage)

        if not dense_ok:
            reason = dense_reason or "embedding_unavailable"
            items, ctx_count, parent_v2 = self._materialize_items(
                db,
                query,
                _dedup_child_windows(fts_order, chunk_map, limit=top_k),
                chunk_map,
                scores_map,
                ranks_map,
            )
            if parent_v2:
                stages.append(
                    _stage(
                        "parent_expand",
                        ok=True,
                        n_in=len(items),
                        n_out=ctx_count,
                        started=time.perf_counter(),
                    )
                )
            result = RetrievalResult(
                requested=requested,
                used="chunk_fts",
                degraded=True,
                fallback_reason=reason,
                stages=stages,
                items=items,
                error=reason,
                trace_id=trace_id,
                embedding_cache=embed_stats,
                context_expanded=ctx_count,
            )
            return _apply_result_meta(result, items)

        # ---- 3. RRF 阶段（k=60；融合 FTS top_n 与 Dense top_n） ----
        t0 = time.perf_counter()
        fusion = rrf_fuse([fts_order, dense_order], k=_rrf_k())
        union_ids = _dedup_ids(fts_order + dense_order)
        if table_scope_active:
            union_ids = _dedup_ids(
                matching_table_ids
                + [cid for cid in union_ids if allowed(chunk_map[cid])]
            )
        union_ids = _diverse_ids(union_ids, chunk_map)
        meta_ids: list[int] = []
        if (
            _META_SUPPLEMENT_ENABLED
            and scoped_chunks
            and not table_scope_active
        ):
            meta_budget = min(
                _META_SUPPLEMENT_MAX,
                max(0, 2 * top_n - len(union_ids)),
            )
            meta_ids = _metadata_supplement_ids(
                query_text,
                scoped_chunks,
                set(union_ids),
                meta_budget,
            )
            if meta_ids:
                union_ids = union_ids + meta_ids
        base_union_n = len(union_ids)
        rrf_order = sorted(
            union_ids,
            key=lambda cid: (
                -fusion.get(cid, 0.0),
                chunk_map[cid].document_id,
                chunk_map[cid].chunk_key,
            ),
        )
        if table_scope_active:
            rrf_order = _dedup_ids(
                matching_table_ids
                + [cid for cid in rrf_order if cid not in matching_table_ids]
            )
        if (
            _NEIGHBOR_EXPAND
            and scoped_chunks
            and union_ids
            and not table_scope_active
        ):
            seed_pool = rrf_order[: max(1, _NEIGHBOR_SEEDS)]
            seed_order = {
                cid: idx for idx, cid in enumerate(rrf_order)
            }
            ordered_seeds = sorted(
                seed_pool,
                key=lambda cid: (
                    0
                    if len(
                        str(
                            getattr(
                                chunk_map.get(cid), "text", ""
                            )
                            or ""
                        ).strip()
                    )
                    <= _NEIGHBOR_ANCHOR_MAX_CHARS
                    else 1,
                    seed_order.get(cid, 0),
                ),
            )
            budget = max(0, 2 * top_n - len(union_ids))
            neighbor_ids = _neighbor_candidate_ids(
                ordered_seeds,
                chunk_map,
                scoped_chunks,
                set(union_ids),
                min(_NEIGHBOR_MAX, budget),
            )
            if neighbor_ids:
                union_ids = union_ids + neighbor_ids
                rrf_order = rrf_order + neighbor_ids
        for rank, chunk_id in enumerate(rrf_order, start=1):
            scores_map.setdefault(chunk_id, {})["rrf"] = float(
                fusion.get(chunk_id, 0.0)
            )
            ranks_map.setdefault(chunk_id, {})["rrf"] = rank
        stages.append(
            _stage(
                "rrf",
                ok=True,
                n_in=base_union_n,
                n_out=min(top_k, len(rrf_order)),
                started=t0,
            )
        )

        # ---- 4. Rerank 阶段（union 去重 ≤2*top_n；失败 → RRF 顺序） ----
        t0 = time.perf_counter()
        rerank_ok = True
        rerank_reason: str | None = None
        final_ids: list[int] = []
        if union_ids:
            docs = [
                _rerank_text(
                    chunk_map[chunk_id],
                    chunk_translations.get(int(chunk_id)),
                )
                for chunk_id in union_ids
            ]
            try:
                scores = embeddings.rerank(query_text, docs)
                if len(scores) != len(docs):
                    raise embeddings.ProviderCallError(
                        "rerank_unavailable", "重排返回数量不符"
                    )
            except embeddings.ProviderCallError as exc:
                rerank_ok = False
                rerank_reason = exc.code
            except Exception:  # noqa: BLE001 - 内部异常收敛为不可用
                logger.warning(
                    "Rerank 阶段异常（回退 RRF 顺序）", exc_info=False
                )
                rerank_ok = False
                rerank_reason = "rerank_unavailable"
            else:
                score_map = {
                    chunk_id: float(score)
                    for chunk_id, score in zip(union_ids, scores)
                }
                rerank_order = sorted(
                    union_ids,
                    key=lambda cid: (
                        -score_map[cid],
                        chunk_map[cid].document_id,
                        chunk_map[cid].chunk_key,
                    ),
                )
                for rank, chunk_id in enumerate(rerank_order, start=1):
                    scores_map.setdefault(chunk_id, {})["rerank"] = (
                        score_map[chunk_id]
                    )
                    ranks_map.setdefault(chunk_id, {})["rerank"] = rank
                if table_scope_active:
                    base_final = _dedup_ids(
                        matching_table_ids
                        + [
                            cid
                            for cid in rerank_order
                            if cid not in matching_table_ids
                        ]
                    )
                else:
                    base_final = list(rerank_order)
                final_ids = _diverse_ids(
                    base_final, chunk_map, limit=top_k
                )
                if (
                    final_ids
                    and scoped_chunks
                    and not table_scope_active
                ):
                    table_intent = bool(
                        _requested_table_ids(query_text)
                    ) or bool(
                        re.search(r"\btable\b|表", query_text, re.I)
                    )
                    final_ids = _final_neighbor_fill(
                        final_ids,
                        chunk_map,
                        scoped_chunks,
                        top_k,
                        table_intent=table_intent,
                    )
                    for meta_id in meta_ids:
                        if meta_id in final_ids:
                            continue
                        meta_rank = int(
                            ranks_map.get(meta_id, {}).get("rerank", 0)
                            or 0
                        )
                        if (
                            meta_rank > 0
                            and meta_rank <= top_k + 4
                            and len(final_ids) >= top_k
                        ):
                            final_ids = (
                                list(final_ids[: top_k - 1]) + [meta_id]
                            )
                            break
                    page_refs = _requested_page_refs(query_text)
                    if page_refs and final_ids:
                        final_ids = sorted(
                            final_ids,
                            key=lambda cid: (
                                0
                                if chunk_map[cid].page in page_refs
                                else 1
                            ),
                        )

        if union_ids and not rerank_ok:
            reason = rerank_reason or "rerank_unavailable"
            stages.append(
                _stage(
                    "rerank",
                    ok=False,
                    n_in=len(union_ids),
                    n_out=0,
                    started=t0,
                )
            )
            items, ctx_count, parent_v2 = self._materialize_items(
                db,
                query,
                _diverse_ids(rrf_order, chunk_map, limit=top_k),
                chunk_map,
                scores_map,
                ranks_map,
            )
            if parent_v2:
                stages.append(
                    _stage(
                        "parent_expand",
                        ok=True,
                        n_in=len(items),
                        n_out=ctx_count,
                        started=time.perf_counter(),
                    )
                )
            result = RetrievalResult(
                requested=requested,
                used="chunk_hybrid_rrf",
                degraded=True,
                fallback_reason=reason,
                stages=stages,
                items=items,
                error=reason,
                trace_id=trace_id,
                embedding_cache=embed_stats,
                context_expanded=ctx_count,
            )
            return _apply_result_meta(result, items)

        stages.append(
            _stage(
                "rerank",
                ok=True,
                n_in=len(union_ids),
                n_out=len(final_ids),
                started=t0,
            )
        )
        items, ctx_count, parent_v2 = self._materialize_items(
            db,
            query,
            final_ids,
            chunk_map,
            scores_map,
            ranks_map,
        )
        if parent_v2:
            stages.append(
                _stage(
                    "parent_expand",
                    ok=True,
                    n_in=len(items),
                    n_out=ctx_count,
                    started=time.perf_counter(),
                )
            )
        result = RetrievalResult(
            requested=requested,
            used="chunk_hybrid_rerank",
            degraded=False,
            fallback_reason=None,
            stages=stages,
            items=items,
            error=None,
            trace_id=trace_id,
            embedding_cache=embed_stats,
            context_expanded=ctx_count,
        )
        return _apply_result_meta(result, items)

    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]:
        if not chunk_keys:
            return []
        with self._session_factory() as db:
            visible = or_(
                and_(
                    models.RetrievalChunk.chunk_key.like("chk2:%"),
                    models.Document.active_generation.isnot(None),
                    models.RetrievalChunk.generation
                    == models.Document.active_generation,
                ),
                and_(
                    ~models.RetrievalChunk.chunk_key.like("chk2:%"),
                    models.RetrievalChunk.generation == "g1",
                    models.ParseArtifact.is_current.is_(True),
                ),
            )
            rows = db.scalars(
                select(models.RetrievalChunk)
                .join(
                    models.Document,
                    models.Document.document_id
                    == models.RetrievalChunk.document_id,
                )
                .join(
                    models.ParseArtifact,
                    models.ParseArtifact.parse_artifact_id
                    == models.RetrievalChunk.parse_artifact_id,
                )
                .where(
                    models.RetrievalChunk.chunk_key.in_(chunk_keys),
                    models.Document.user_id == user_id,
                    models.Document.status == "active",
                    models.Document.archived_at.is_(None),
                    models.Document.deleted_at.is_(None),
                    visible,
                )
                .order_by(models.RetrievalChunk.chunk_id.desc())
            ).all()
            by_key: dict[str, models.RetrievalChunk] = {}
            for row in rows:
                by_key.setdefault(row.chunk_key, row)
            out: list[RetrievalChunk] = []
            seen: set[str] = set()
            resolved_rows: list[models.RetrievalChunk] = []
            for key in chunk_keys:
                row = by_key.get(key)
                if row is None or key in seen:
                    continue
                out.append(chunk_store.chunk_to_contract(row))
                resolved_rows.append(row)
                seen.add(key)
            if include_parent and resolved_rows:
                allowed_generations = {
                    str(row.generation or "g1") for row in resolved_rows
                }
                parent_keys = {
                    chunk.parent_chunk_key
                    for chunk in out
                    if chunk.parent_chunk_key and chunk.parent_chunk_key not in seen
                }
                if parent_keys:
                    parents = self._fetch_parents(
                        db,
                        user_id=user_id,
                        chunk_keys=parent_keys,
                        allowed_generations=allowed_generations,
                    )
                    for key, parent in parents.items():
                        if key in seen:
                            continue
                        out.append(chunk_store.chunk_to_contract(parent))
                        seen.add(key)
            return out

    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport:
        if bool(getattr(settings, "docwise_weknora_v2_enabled", False)):
            with self._session_factory() as db:
                return generation.build_generation(
                    db,
                    user_id=user_id,
                    document_id=document_id,
                    parse_artifact_id=parse_artifact_id,
                )
        with self._session_factory() as db:
            doc = db.scalar(
                select(models.Document).where(
                    models.Document.document_id == document_id,
                    models.Document.user_id == user_id,
                    models.Document.status == "active",
                    models.Document.archived_at.is_(None),
                    models.Document.deleted_at.is_(None),
                )
            )
            if doc is None:
                raise ChunkNotFoundError(f"文档不存在：{document_id}")
            if parse_artifact_id is not None:
                artifact = db.scalar(
                    select(models.ParseArtifact).where(
                        models.ParseArtifact.parse_artifact_id
                        == parse_artifact_id,
                        models.ParseArtifact.document_id == document_id,
                    )
                )
            else:
                artifact = db.scalar(
                    select(models.ParseArtifact)
                    .where(
                        models.ParseArtifact.document_id == document_id,
                        models.ParseArtifact.is_current.is_(True),
                    )
                    .order_by(models.ParseArtifact.version.desc())
                )
            if artifact is None:
                return IndexReport(errors=["parse_artifact_missing"])
            table_rows = db.scalars(
                select(models.ParsedTable).where(
                    models.ParsedTable.parse_artifact_id
                    == artifact.parse_artifact_id
                )
            ).all()
            tables = [
                chunk_store.table_to_contract(row) for row in table_rows
            ]
            artifact_contract = chunk_store.artifact_to_contract(artifact)
            doc_contract = chunk_store.document_to_contract(doc)
            build = EvidenceBuilder().build(artifact_contract, tables)
            chunk_store.persist_evidence(
                db,
                document_id=document_id,
                parse_artifact_id=artifact.parse_artifact_id,
                result=build,
            )
            report = Indexer(db=db).index(
                doc_contract,
                artifact_contract,
                build.evidence,
                build.tables,
                IndexOptions(preserve_edits=preserve_edits),
            )
            db.commit()
            return report

    def edit_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        text: str,
        note: str | None = None,
        expected_revision: int | None = None,
        reindex: bool = True,
        generation: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            try:
                chunk = chunk_edit.edit_chunk(
                    db,
                    user_id=user_id,
                    chunk_key=chunk_key,
                    text=text,
                    note=note,
                    expected_revision=expected_revision,
                    reindex=reindex,
                    generation=generation,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            return chunk

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
        expected_revision: int | None = None,
        reindex: bool = True,
        generation: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            try:
                chunk = chunk_edit.rollback_chunk(
                    db,
                    user_id=user_id,
                    chunk_key=chunk_key,
                    revision=revision,
                    expected_revision=expected_revision,
                    reindex=reindex,
                    generation=generation,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            return chunk

    # ---- ChunkAdminService（契约 §15.6 冻结签名） ----

    def list_chunks(
        self,
        *,
        user_id: int,
        document_id: int,
        generation: str | None = None,
        chunk_type: str | None = None,
        status: str | None = None,
        page: int | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> ChunkListPage:
        with self._session_factory() as db:
            return chunk_edit.list_chunks(
                db,
                user_id=user_id,
                document_id=document_id,
                generation=generation,
                chunk_type=chunk_type,
                status=status,
                page=page,
                limit=limit,
                cursor=cursor,
            )

    def get_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        generation: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            return chunk_edit.get_chunk(
                db,
                user_id=user_id,
                chunk_key=chunk_key,
                generation=generation,
            )

    def list_chunk_revisions(
        self,
        *,
        user_id: int,
        chunk_key: str,
        limit: int = 200,
    ) -> list[RetrievalChunkRevision]:
        with self._session_factory() as db:
            return chunk_edit.list_chunk_revisions(
                db, user_id=user_id, chunk_key=chunk_key, limit=limit
            )

    def set_chunk_locked(
        self,
        *,
        user_id: int,
        chunk_key: str,
        locked: bool,
        generation: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            try:
                chunk = chunk_edit.set_chunk_locked(
                    db,
                    user_id=user_id,
                    chunk_key=chunk_key,
                    locked=locked,
                    generation=generation,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            return chunk

    def archive_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        generation: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            try:
                chunk = chunk_edit.archive_chunk(
                    db,
                    user_id=user_id,
                    chunk_key=chunk_key,
                    generation=generation,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            return chunk

    def restore_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        generation: str | None = None,
    ) -> RetrievalChunk:
        with self._session_factory() as db:
            try:
                chunk = chunk_edit.restore_chunk(
                    db,
                    user_id=user_id,
                    chunk_key=chunk_key,
                    generation=generation,
                )
                db.commit()
            except Exception:
                db.rollback()
                raise
            return chunk

    def list_generations(
        self, *, user_id: int, document_id: int
    ) -> list[ChunkGeneration]:
        with self._session_factory() as db:
            return generation.list_generations(
                db, user_id=user_id, document_id=document_id
            )

    def build_generation(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        chunker_version: str | None = None,
    ) -> IndexReport:
        if not bool(getattr(settings, "docwise_weknora_v2_enabled", False)):
            raise FeatureDisabledError(
                "WeKnora v2 未启用（docwise_weknora_v2_enabled=false）"
            )
        with self._session_factory() as db:
            return generation.build_generation(
                db,
                user_id=user_id,
                document_id=document_id,
                parse_artifact_id=parse_artifact_id,
                chunker_version=chunker_version,
            )

    def rollback_generation(
        self, *, user_id: int, document_id: int, generation: str
    ) -> ChunkGeneration:
        from . import generation as generation_module

        with self._session_factory() as db:
            return generation_module.rollback_generation(
                db,
                document_id=document_id,
                target_generation=generation,
                user_id=user_id,
            )


class DualRetrievalService:
    """双读影子：优先返回 legacy 适配器结果，并在 stages 追加 chunks 对比。

    - 返回 legacy 结果，不改其 used/degraded/items 语义；
    - stages 追加 `dual_compare`（legacy/chunks 的 used、degraded、hit 数、
      重叠 key 数等可比较信息）；
    - legacy 适配器不可用/异常时回落 chunks 后端并如实标降级。
    """

    def __init__(self, legacy: Any = None, chunks: Any = None) -> None:
        self._legacy = legacy
        self._chunks = chunks or ChunksRetrievalService()

    def _legacy_service(self) -> Any:
        if self._legacy is not None:
            return self._legacy
        try:
            from .adapters.legacy_adapter import LegacyRetrievalService
        except Exception:  # noqa: BLE001 - D 未合并时回落 chunks
            return None
        try:
            self._legacy = LegacyRetrievalService()
        except Exception:  # noqa: BLE001
            return None
        return self._legacy

    @staticmethod
    def _compare_stage(
        *,
        ok: bool,
        legacy_result: RetrievalResult | None,
        chunks_result: RetrievalResult | None,
        ms: float,
    ) -> dict[str, Any]:
        legacy_items = (
            list(legacy_result.items or []) if legacy_result is not None else []
        )
        chunks_items = (
            list(chunks_result.items or []) if chunks_result is not None else []
        )
        legacy_keys = {hit.chunk_key for hit in legacy_items if hit.chunk_key}
        chunk_keys = {hit.chunk_key for hit in chunks_items if hit.chunk_key}
        overlap = legacy_keys & chunk_keys
        legacy_blocks = {
            hit.legacy_block_id for hit in legacy_items if hit.legacy_block_id
        }
        chunk_blocks = {
            hit.legacy_block_id for hit in chunks_items if hit.legacy_block_id
        }
        overlap_blocks = legacy_blocks & chunk_blocks
        return {
            "name": "dual_compare",
            "ok": ok,
            "n_in": len(legacy_items),
            "n_out": len(chunks_items),
            "ms": round(float(ms), 2),
            "legacy_used": (
                legacy_result.used if legacy_result is not None else None
            ),
            "legacy_degraded": (
                bool(legacy_result.degraded)
                if legacy_result is not None
                else None
            ),
            "legacy_fallback_reason": (
                legacy_result.fallback_reason
                if legacy_result is not None
                else None
            ),
            "legacy_hits": len(legacy_items),
            "chunks_used": (
                chunks_result.used if chunks_result is not None else None
            ),
            "chunks_degraded": (
                bool(chunks_result.degraded)
                if chunks_result is not None
                else None
            ),
            "chunks_fallback_reason": (
                chunks_result.fallback_reason
                if chunks_result is not None
                else None
            ),
            "chunks_error": (
                chunks_result.error
                if chunks_result is not None
                else "chunks_unavailable"
            ),
            "chunks_hits": len(chunks_items),
            "overlap_key_count": len(overlap),
            "overlap_legacy_block_count": len(overlap_blocks),
            "overlap_keys": sorted(overlap)[:20],
        }

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        legacy = self._legacy_service()
        if legacy is None:
            result = self._chunks.retrieve(query)
            result.degraded = True
            result.fallback_reason = (
                result.fallback_reason or "legacy_adapter_unavailable"
            )
            result.stages = list(result.stages or []) + [
                self._compare_stage(
                    ok=False,
                    legacy_result=None,
                    chunks_result=result,
                    ms=0.0,
                )
            ]
            return result
        legacy_result: RetrievalResult | None
        try:
            legacy_result = legacy.retrieve(query)
        except Exception:  # noqa: BLE001
            legacy_result = None
        t0 = time.perf_counter()
        chunks_result: RetrievalResult | None = None
        try:
            chunks_result = self._chunks.retrieve(query)
        except Exception:  # noqa: BLE001
            chunks_result = None
        compare_ms = (time.perf_counter() - t0) * 1000.0
        if legacy_result is not None:
            legacy_result.stages = list(legacy_result.stages or []) + [
                self._compare_stage(
                    ok=chunks_result is not None,
                    legacy_result=legacy_result,
                    chunks_result=chunks_result,
                    ms=compare_ms,
                )
            ]
            return legacy_result
        if chunks_result is not None:
            chunks_result.degraded = True
            chunks_result.fallback_reason = (
                chunks_result.fallback_reason or "legacy_adapter_failed"
            )
            chunks_result.stages = list(chunks_result.stages or []) + [
                self._compare_stage(
                    ok=False,
                    legacy_result=None,
                    chunks_result=chunks_result,
                    ms=compare_ms,
                )
            ]
            return chunks_result
        return RetrievalResult(
            requested=query.mode,
            used="chunk_fts",
            degraded=True,
            fallback_reason="retrieval_error",
            items=[],
            error="dual_backends_failed",
            trace_id=uuid.uuid4().hex,
        )

    def get_chunks(
        self,
        *,
        user_id: int,
        chunk_keys: list[str],
        include_parent: bool = False,
    ) -> list[RetrievalChunk]:
        return self._chunks.get_chunks(
            user_id=user_id,
            chunk_keys=chunk_keys,
            include_parent=include_parent,
        )

    def rebuild_index(
        self,
        *,
        user_id: int,
        document_id: int,
        parse_artifact_id: int | None = None,
        preserve_edits: bool = True,
    ) -> IndexReport:
        return self._chunks.rebuild_index(
            user_id=user_id,
            document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            preserve_edits=preserve_edits,
        )

    def edit_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        text: str,
        note: str | None = None,
        expected_revision: int | None = None,
        reindex: bool = True,
        generation: str | None = None,
    ) -> RetrievalChunk:
        return self._chunks.edit_chunk(
            user_id=user_id,
            chunk_key=chunk_key,
            text=text,
            note=note,
            expected_revision=expected_revision,
            reindex=reindex,
            generation=generation,
        )

    def rollback_chunk(
        self,
        *,
        user_id: int,
        chunk_key: str,
        revision: int,
        expected_revision: int | None = None,
        reindex: bool = True,
        generation: str | None = None,
    ) -> RetrievalChunk:
        return self._chunks.rollback_chunk(
            user_id=user_id,
            chunk_key=chunk_key,
            revision=revision,
            expected_revision=expected_revision,
            reindex=reindex,
            generation=generation,
        )

    def list_chunks(self, **kwargs: Any) -> ChunkListPage:
        return self._chunks.list_chunks(**kwargs)

    def get_chunk(self, **kwargs: Any) -> RetrievalChunk:
        return self._chunks.get_chunk(**kwargs)

    def list_chunk_revisions(self, **kwargs: Any) -> list[RetrievalChunkRevision]:
        return self._chunks.list_chunk_revisions(**kwargs)

    def set_chunk_locked(self, **kwargs: Any) -> RetrievalChunk:
        return self._chunks.set_chunk_locked(**kwargs)

    def archive_chunk(self, **kwargs: Any) -> RetrievalChunk:
        return self._chunks.archive_chunk(**kwargs)

    def restore_chunk(self, **kwargs: Any) -> RetrievalChunk:
        return self._chunks.restore_chunk(**kwargs)

    def list_generations(self, **kwargs: Any) -> list[ChunkGeneration]:
        return self._chunks.list_generations(**kwargs)

    def build_generation(self, **kwargs: Any) -> IndexReport:
        return self._chunks.build_generation(**kwargs)

    def rollback_generation(self, **kwargs: Any) -> ChunkGeneration:
        return self._chunks.rollback_generation(**kwargs)


__all__ = [
    "ChunksRetrievalService",
    "DualRetrievalService",
    "RERANK_DOC_MAX_CHARS",
    "rrf_fuse",
]
