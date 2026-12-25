"""Chunker v2（`weknora-chunker-2.0.0`，契约 §4 / §15.3）。

纯函数核心：`ParseArtifact` v2（`structure.nodes` / `markdown_doc.protected_regions` /
`Table` v2）+ `Evidence[]` + `IndexOptions` → `RetrievalChunk[]`；不写库、不调模型。
生成 `generation` 隔离的 `chk2:` 块键与跨代稳定的 `logical_key`，带保护区不切断、
父子块（章节 / 段落切窗 / 表格 / 表行组）、短段合并与面包屑。

v1 入口（`indexer.py`）保持原行为不变；本模块只服务 v2 新代构建。
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..timeutil import iso_utc, utc_now
from .contracts import (
    CHUNKER_VERSION_V2,
    SCHEMA_VERSIONS,
    SOURCE_CHANNELS,
    ChunkLevel,
    ChunkType,
    Evidence,
    IndexOptions,
    RetrievalChunk,
    SourceChannel,
    SourceLocator,
)
from .parsers.table_extractor import resolve_header_rows

CHUNKER_VERSION = CHUNKER_VERSION_V2
CHUNK_SIZE_MAX = 900
CHUNK_SIZE_MIN = 120
OVERLAP_CHARS = 80
TABLE_ROW_GROUP_MAX_ROWS = 8
TABLE_ROW_GROUP_MAX_CHARS = 600
BREADCRUMB_SEPARATOR = " > "
CHUNK_SCHEMA_VERSION = SCHEMA_VERSIONS["retrieval_chunk_v2"]

_SENTENCE_END = "。！？.!?；;"
_LINE_END = "\n"
_INLINE_OK = "\n "

_SECTION_NODE_TYPES = ("title", "heading")
_FORMULA_NODE_TYPES = ("formula",)
_CODE_NODE_TYPES = ("code",)
_TABLE_NODE_TYPES = ("table",)
_CAPTION_NODE_TYPES = ("caption",)
_PLAIN_NODE_TYPES = (
    "paragraph",
    "list",
    "list_item",
    "footnote",
    "reference",
    "figure",
    "other",
)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def _norm_key_text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


# ---------------------------------------------------------------------------
# 键 / 逻辑键
# ---------------------------------------------------------------------------


def fallback_logical_key(
    document_id: int, chunk_type: str, ordinal: int
) -> str:
    return f"lk:{document_id}:ordinal:{chunk_type}:{ordinal}"


def is_fallback_logical_key(logical_key: str | None) -> bool:
    if not logical_key:
        return False
    parts = str(logical_key).split(":")
    return len(parts) == 5 and parts[0] == "lk" and parts[2] == "ordinal"


def chunk_key_v2(
    *,
    document_id: int,
    generation: str,
    chunk_type: str,
    page: int | None,
    ordinal: int,
    identity: str | None,
) -> str:
    """v2 chunk_key：`chk2:{doc}:{gen}:{type}:{page|na}:{ordinal}:{hash8}`。

    `identity` 传 `logical_key`；短哈希取
    `sha256("{doc}|{logical_key}")[:8]`（契约 §3.4）。
    """
    page_part = str(page) if page is not None else "na"
    digest = _short_hash(f"{document_id}|{identity or ''}")
    return (
        f"chk2:{document_id}:{generation}:{chunk_type}:{page_part}:"
        f"{ordinal}:{digest}"
    )


def logical_key_for(
    *,
    document_id: int,
    chunk_type: str,
    node_id: str | None = None,
    evidence_key: str | None = None,
    legacy_block_id: str | None = None,
    code: bool = False,
) -> str | None:
    """§15.3：优先级 `node_id > evidence_key > legacy_block_id`。"""
    identity = node_id or evidence_key or legacy_block_id
    if not identity:
        return None
    kind = "code" if code else chunk_type
    return f"lk:{document_id}:{kind}:{identity}"


def table_logical_key(document_id: int, table_key: str | None) -> str | None:
    if not table_key:
        return None
    return f"lk:{document_id}:table:{table_key}"


def table_row_logical_key(
    document_id: int, table_key: str | None, start: int, end: int
) -> str | None:
    if not table_key:
        return None
    return f"lk:{document_id}:table_row:{table_key}:{start}-{end}"


def child_window_logical_key(
    document_id: int, parent_logical_key: str, window_index: int
) -> str:
    prefix = f"lk:{document_id}:"
    rest = (
        parent_logical_key[len(prefix) :]
        if parent_logical_key.startswith(prefix)
        else parent_logical_key
    )
    return f"lk:{document_id}:child:{rest}:w{int(window_index)}"


# ---------------------------------------------------------------------------
# 保护区 / 切窗
# ---------------------------------------------------------------------------


@dataclass
class Window:
    start: int
    end: int
    text: str
    protected_kinds: list[str] = field(default_factory=list)
    index: int = 0


def _overlapping_regions(
    regions: Sequence[tuple[int, int, str]], start: int, end: int
) -> list[tuple[int, int, str]]:
    return [
        r for r in regions if r[1] > start and r[0] < end
    ]


def _cut_inside_region(
    cut: int, regions: Sequence[tuple[int, int, str]]
) -> tuple[int, int, str] | None:
    for region in regions:
        if region[0] < cut < region[1]:
            return region
    return None


def split_paragraph_windows(
    text: str,
    *,
    protected_regions: Sequence[tuple[int, int, str]] = (),
    max_chars: int = CHUNK_SIZE_MAX,
    overlap_chars: int = OVERLAP_CHARS,
) -> list[Window]:
    """按句末/保护区边界切窗（不切进保护区；保护区不重叠切）。"""
    body = text or ""
    n = len(body)
    if n == 0:
        return []
    max_chars = max(1, int(max_chars or CHUNK_SIZE_MAX))
    overlap_chars = max(0, int(overlap_chars or 0))
    regions = sorted(
        (max(0, int(s)), min(n, int(e)), str(k))
        for s, e, k in protected_regions
        if int(e) > int(s)
    )
    if n <= max_chars:
        kinds: list[str] = []
        for _s, _e, kind in _overlapping_regions(regions, 0, n):
            if kind not in kinds:
                kinds.append(kind)
        return [Window(0, n, body, kinds, 0)]

    windows: list[Window] = []
    start = 0
    while start < n:
        if n - start <= max_chars:
            end = n
        else:
            end = start + max_chars
            # 1) 不切进保护区：切点落在保护区内时移到保护区起点；
            #    若保护区从 start 就横跨上限，则整段保护区一起成窗（允许超上限）
            guard = 0
            while guard < 100:
                guard += 1
                hit = _cut_inside_region(end, regions)
                if hit is None:
                    break
                if hit[0] > start:
                    end = hit[0]
                else:
                    end = max(end, hit[1])
                    break
            # 2) 句末/行边界优先（落在窗口后半段，避免碎窗）
            floor = start + max(1, max_chars // 4)
            best = -1
            for pos in range(min(end, n) - 1, max(start, floor) - 1, -1):
                ch = body[pos]
                if ch in _SENTENCE_END or ch == _LINE_END:
                    cut = pos + 1
                    if _cut_inside_region(cut, regions) is not None:
                        continue
                    best = cut
                    break
            if best > start:
                end = best
        if end <= start:
            end = min(n, start + max_chars)
            hit = _cut_inside_region(end, regions)
            if hit is not None and hit[0] <= start:
                end = max(end, hit[1])
        end = min(end, n)
        kinds = []
        for _s, _e, kind in _overlapping_regions(regions, start, end):
            if kind not in kinds:
                kinds.append(kind)
        windows.append(
            Window(start, end, body[start:end], kinds, len(windows))
        )
        if end >= n:
            break
        next_start = end
        if overlap_chars > 0:
            cand = end - overlap_chars
            if cand > start and cand < end:
                prev_ok = (
                    cand == 0
                    or body[cand - 1] in _SENTENCE_END
                    or body[cand - 1] in _INLINE_OK
                )
                touches_protected = bool(
                    _overlapping_regions(regions, cand, end)
                )
                if prev_ok and not touches_protected:
                    next_start = cand
        if next_start <= start:
            next_start = end
        start = next_start
    return windows


# ---------------------------------------------------------------------------
# 表格辅助
# ---------------------------------------------------------------------------


def header_context_for(
    table: Any, tables_by_key: dict[str, Any] | None = None
) -> str | None:
    if table is None:
        return None
    rows = list(_get(table, "header_rows", None) or [])
    if not rows and _get(table, "parent_table_key", None):
        try:
            rows = list(
                resolve_header_rows(table, tables_by_key or {}) or []
            )
        except Exception:  # noqa: BLE001 - 表头继承失败按无表头处理
            rows = []
    lines: list[str] = []
    for row in rows:
        if isinstance(row, (list, tuple)):
            cells = [str(cell).strip() for cell in row if str(cell).strip()]
        else:
            cells = [str(row).strip()] if str(row).strip() else []
        if cells:
            lines.append(" | ".join(cells))
    text = "\n".join(lines).strip()
    return text or None


def table_body_markdown(table: Any) -> tuple[str, list[str]]:
    warnings: list[str] = []
    has_spans = bool(_get(table, "has_spans", False))
    render_format = str(_get(table, "render_format", "") or "").strip().lower()
    html_md = _get(table, "html_markdown", None)
    gfm_md = _get(table, "gfm_markdown", None)
    md = _get(table, "markdown", None)
    if has_spans:
        if gfm_md is not None:
            warnings.append("table_gfm_with_spans")
        # has_spans 时禁止用 GFM/markdown 冒充：只接受 html_markdown
        body = html_md or ""
    elif render_format == "html":
        body = html_md or md or ""
    else:
        body = md or gfm_md or html_md or ""
    if not str(body or "").strip():
        raw = _get(table, "raw_text", None)
        if raw and str(raw).strip():
            body = str(raw)
            warnings.append("table_markdown_missing_fallback_raw")
        else:
            rows = _get(table, "rows", None) or []
            if rows:
                body = "\n".join(
                    " | ".join(str(cell) for cell in row) for row in rows
                )
                warnings.append("table_markdown_missing_fallback_rows")
    return str(body or "").strip(), warnings


def group_table_rows(
    rows: Sequence[Sequence[Any]],
    *,
    max_rows: int = TABLE_ROW_GROUP_MAX_ROWS,
    max_chars: int = TABLE_ROW_GROUP_MAX_CHARS,
) -> list[tuple[int, int]]:
    """表行组：0 基闭开区间，先到（行数/字符数）先切，至少 1 行。"""
    max_rows = max(1, int(max_rows or TABLE_ROW_GROUP_MAX_ROWS))
    max_chars = max(1, int(max_chars or TABLE_ROW_GROUP_MAX_CHARS))
    groups: list[tuple[int, int]] = []
    start: int | None = None
    chars = 0
    for idx, row in enumerate(rows or []):
        rendered = " | ".join(str(cell) for cell in row)
        row_len = len(rendered) + (1 if chars else 0)
        if start is None:
            start = idx
            chars = len(rendered)
            continue
        if (idx - start) >= max_rows or (chars + row_len) > max_chars:
            groups.append((start, idx))
            start = idx
            chars = len(rendered)
            continue
        chars += row_len
    if start is not None:
        groups.append((start, len(rows)))
    return groups


def _table_number_of(table: Any) -> str | None:
    try:
        from .evidence_builder import normalize_table_number, table_number_from_key
    except Exception:  # pragma: no cover - 防御
        return None
    number = normalize_table_number(_get(table, "table_number", None))
    if number:
        return number
    key = _get(table, "table_key", None)
    return table_number_from_key(str(key)) if key else None


# ---------------------------------------------------------------------------
# 构建上下文
# ---------------------------------------------------------------------------


@dataclass
class ChunkerBuildResult:
    chunks: list[RetrievalChunk] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)


@dataclass
class _Draft:
    chunk_type: str
    chunk_level: str
    text: str
    page: int | None = None
    markdown: str | None = None
    heading_path: list[str] = field(default_factory=list)
    header_context: str | None = None
    table_key: str | None = None
    table_number: str | None = None
    table_protected: bool = False
    evidence_key: str | None = None
    evidence_keys: list[str] = field(default_factory=list)
    node_ids: list[str] = field(default_factory=list)
    protected_kinds: list[str] = field(default_factory=list)
    table_row_start: int | None = None
    table_row_end: int | None = None
    editable: bool = True
    source_locator: dict[str, Any] = field(default_factory=dict)
    source_channel: str = SourceChannel.TEXT_LAYER.value
    evidence_status: str = "unverified"
    logical_key: str | None = None
    explicit_logical_key: bool = False
    parent_ref: _Draft | None = None
    window_parent_ref: _Draft | None = None
    window_index: int = 0
    ordinal: int = 0
    chunk_key: str = ""
    child_refs: list[_Draft] = field(default_factory=list)


def _as_evidence_list(evidence: Sequence[Any] | None) -> list[Evidence]:
    out: list[Evidence] = []
    for item in evidence or []:
        if isinstance(item, Evidence):
            out.append(item)
        else:
            out.append(item)
    return out


def _as_table_list(tables: Sequence[Any] | None) -> list[Any]:
    return [item for item in (tables or []) if item is not None]


def _default_channel(artifact: Any) -> str:
    parser = str(_get(artifact, "parser", "") or "").strip().lower()
    mode = str(_get(artifact, "mode", "") or "").strip().lower()
    if mode == "ocr":
        return SourceChannel.OCR.value
    mapping = {
        "pymupdf": SourceChannel.TEXT_LAYER.value,
        "ocr": SourceChannel.OCR.value,
        "docx": SourceChannel.DOCX.value,
        "docling": SourceChannel.DOCLING.value,
        "mineru": SourceChannel.MINERU.value,
        "vision": SourceChannel.VISION.value,
        "legacy-task-blocks": SourceChannel.LEGACY_TASK_BLOCKS.value,
    }
    channel = mapping.get(parser)
    if channel:
        return channel
    if mode in ("text-layer", "structured"):
        return SourceChannel.TEXT_LAYER.value
    return SourceChannel.LEGACY_TASK_BLOCKS.value


def _locator_dict(
    *,
    document_id: int,
    parse_artifact_id: int,
    page: int | None,
    bbox: Any,
    block_id: str | None,
    table_key: str | None,
    table_number: str | None,
    char_start: int | None,
    char_end: int | None,
    markdown_anchor: str | None,
) -> dict[str, Any]:
    clean_bbox = None
    if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
        try:
            clean_bbox = [float(x) for x in bbox]
        except (TypeError, ValueError):
            clean_bbox = None
    return {
        "document_id": document_id,
        "parse_artifact_id": parse_artifact_id,
        "page": page,
        "bbox": clean_bbox,
        "block_id": block_id,
        "table_key": table_key,
        "table_number": table_number,
        "char_start": char_start,
        "char_end": char_end,
        "markdown_anchor": markdown_anchor,
    }


class _EvidenceMatcher:
    """节点 → Evidence 只读映射（优先显式 evidence_key，其次同页文本/bbox）。"""

    def __init__(self, evidence: Sequence[Any]) -> None:
        self.by_key: dict[str, Any] = {}
        self.by_page: dict[int, list[Any]] = defaultdict(list)
        for ev in evidence or []:
            key = str(_get(ev, "evidence_key", "") or "")
            if key:
                self.by_key.setdefault(key, ev)
            page = _get(ev, "page", None)
            if page is not None:
                self.by_page[int(page)].append(ev)
        for rows in self.by_page.values():
            rows.sort(key=lambda e: int(_get(e, "ordinal", 0) or 0))

    def match(self, node: dict[str, Any], node_text: str) -> Any | None:
        explicit = str(node.get("evidence_key") or "").strip()
        if explicit and explicit in self.by_key:
            return self.by_key[explicit]
        page = node.get("page")
        if page is None:
            return None
        candidates = self.by_page.get(int(page), [])
        target = _norm_key_text(node_text)
        if target:
            exact = [
                ev
                for ev in candidates
                if _norm_key_text(_get(ev, "text", "")) == target
            ]
            if len(exact) == 1:
                return exact[0]
        node_bbox = node.get("bbox")
        if (
            isinstance(node_bbox, (list, tuple))
            and len(node_bbox) == 4
            and candidates
        ):
            best = None
            best_score = 0.0
            for ev in candidates:
                loc = _get(ev, "source_locator", None) or {}
                ev_bbox = (
                    loc.get("bbox")
                    if isinstance(loc, dict)
                    else getattr(loc, "bbox", None)
                )
                score = _bbox_overlap(node_bbox, ev_bbox)
                if score > best_score:
                    best = ev
                    best_score = score
            if best is not None:
                return best
        return None


def _bbox_overlap(a: Any, b: Any) -> float:
    if not (
        isinstance(a, (list, tuple))
        and isinstance(b, (list, tuple))
        and len(a) == 4
        and len(b) == 4
    ):
        return 0.0
    try:
        ax0, ay0, ax1, ay1 = (float(x) for x in a)
        bx0, by0, bx1, by1 = (float(x) for x in b)
    except (TypeError, ValueError):
        return 0.0
    ix = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    iy = max(0.0, min(ay1, by1) - max(ay0, by0))
    if ix <= 0 or iy <= 0:
        return 0.0
    inter = ix * iy
    area_a = max(1.0, (ax1 - ax0) * (ay1 - ay0))
    return inter / area_a


class ChunkerV2:
    """纯函数切块器：`build(...) -> ChunkerBuildResult`。"""

    version = CHUNKER_VERSION

    @staticmethod
    def build(
        document_id: int,
        artifact: Any,
        evidence: Sequence[Any],
        tables: Sequence[Any],
        options: IndexOptions | None = None,
        generation: str = "g1",
        *,
        chunker_version: str = CHUNKER_VERSION,
    ) -> ChunkerBuildResult:
        opts = options or IndexOptions()
        doc_id = int(document_id)
        artifact_id = int(_get(artifact, "parse_artifact_id", None) or 0)
        artifact_status = str(_get(artifact, "status", "ok") or "ok")
        if artifact_status in ("unavailable", "error"):
            warning = f"artifact_status_{artifact_status}"
            return ChunkerBuildResult(
                chunks=[], warnings=[warning], stats={"chunk_count": 0}
            )

        md_doc = _get(artifact, "markdown_doc", None)
        structure = _get(artifact, "structure", None)
        if not isinstance(md_doc, dict) and isinstance(structure, dict):
            mirrored = structure.get("markdown_doc")
            if isinstance(mirrored, dict):
                md_doc = mirrored
        md_doc = md_doc if isinstance(md_doc, dict) else {}
        nodes = None
        if isinstance(structure, dict) and isinstance(
            structure.get("nodes"), list
        ):
            nodes = structure.get("nodes")
        if not nodes:
            return _build_v2_fallback(
                doc_id=doc_id,
                artifact=artifact,
                evidence=evidence,
                tables=tables,
                options=opts,
                generation=generation,
                chunker_version=chunker_version,
            )

        warnings: list[str] = []
        matcher = _EvidenceMatcher(_as_evidence_list(evidence))
        tables_list = _as_table_list(tables)
        tables_by_key: dict[str, Any] = {}
        for table in tables_list:
            key = str(_get(table, "table_key", None) or "")
            if key:
                tables_by_key[key] = table
        protected_all = md_doc.get("protected_regions") or []
        if not isinstance(protected_all, list):
            protected_all = []
        default_channel = _default_channel(artifact)

        drafts: list[_Draft] = []
        section_stack: list[dict[str, Any]] = []
        emitted_tables: set[str] = set()
        node_meta: list[dict[str, Any]] = []

        for raw in nodes:
            if not isinstance(raw, dict):
                continue
            node_id = str(raw.get("node_id") or "")
            node_type = str(raw.get("node_type") or "other")
            raw_text = str(raw.get("text") or "")
            raw_md = str(raw.get("markdown") or "")
            if not node_id or not (raw_text.strip() or raw_md.strip()):
                continue
            ev = matcher.match(raw, raw_text or raw_md)
            node = dict(raw)
            node["_ev"] = ev
            node["_node_id"] = node_id
            node["_node_type"] = node_type
            node["_text"] = raw_text
            node["_md"] = raw_md
            node_meta.append(node)

        idx = 0
        while idx < len(node_meta):
            node = node_meta[idx]
            node_type = node["_node_type"]
            node_id = node["_node_id"]
            raw_text = node["_text"]
            raw_md = node["_md"]
            ev = node.get("_ev")
            evidence_key = str(
                _get(ev, "evidence_key", None)
                or node.get("evidence_key")
                or ""
            ).strip() or None
            heading_path = [
                str(x) for x in (node.get("heading_path") or []) if str(x)
            ]
            page = node.get("page")
            page_int = int(page) if isinstance(page, int) else None
            char_start = node.get("char_start")
            char_end = node.get("char_end")
            local_regions = _local_regions(
                protected_all, node_id, char_start, char_end
            )
            region_kinds = _kinds_of(local_regions)
            channel = _channel_of(ev, default_channel)
            status = _status_of(ev)

            if node_type in _SECTION_NODE_TYPES:
                level = (
                    0
                    if node_type == "title"
                    else max(
                        1,
                        int(node.get("level") or 0)
                        or len(heading_path)
                        or 1,
                    )
                )
                if opts.parent_child:
                    while section_stack and section_stack[-1]["level"] >= level:
                        section_stack.pop()
                    parent_ref = section_stack[-1]["draft"] if section_stack else None
                else:
                    parent_ref = None
                draft = _Draft(
                    chunk_type=ChunkType.SECTION.value,
                    chunk_level=(
                        ChunkLevel.DOCUMENT.value
                        if node_type == "title"
                        else ChunkLevel.SECTION.value
                    ),
                    text=raw_text or _strip_heading_md(raw_md),
                    page=page_int,
                    markdown=raw_md or None,
                    heading_path=heading_path,
                    evidence_key=evidence_key,
                    evidence_keys=[evidence_key] if evidence_key else [],
                    node_ids=[node_id],
                    protected_kinds=[],
                    editable=True,
                    source_locator=_locator_dict(
                        document_id=doc_id,
                        parse_artifact_id=artifact_id,
                        page=page_int,
                        bbox=node.get("bbox"),
                        block_id=_block_id_of(ev),
                        table_key=None,
                        table_number=None,
                        char_start=char_start if isinstance(char_start, int) else None,
                        char_end=char_end if isinstance(char_end, int) else None,
                        markdown_anchor=str(node.get("anchor") or node_id),
                    ),
                    source_channel=channel,
                    evidence_status=status,
                    logical_key=logical_key_for(
                        document_id=doc_id,
                        chunk_type=ChunkType.SECTION.value,
                        node_id=node_id,
                        evidence_key=evidence_key,
                        legacy_block_id=_legacy_block_of(ev),
                    ),
                    parent_ref=parent_ref,
                )
                drafts.append(draft)
                if opts.parent_child:
                    section_stack.append({"level": level, "draft": draft})
                idx += 1
                continue

            if node_type in _TABLE_NODE_TYPES:
                parent_ref = (
                    section_stack[-1]["draft"]
                    if opts.parent_child and section_stack
                    else None
                )
                table_key = str(
                    node.get("table_key") or ""
                ).strip() or None
                table = _resolve_table_for_node(
                    node, page_int, tables_by_key, emitted_tables
                )
                if table is not None:
                    table_key = str(_get(table, "table_key", "") or "") or table_key
                if table_key and table_key in emitted_tables:
                    idx += 1
                    continue
                if table_key:
                    emitted_tables.add(table_key)
                table_drafts, table_warnings = _build_table_drafts(
                    table=table,
                    node=node,
                    parent_ref=parent_ref,
                    options=opts,
                    document_id=doc_id,
                    artifact_id=artifact_id,
                    doc_heading_path=heading_path,
                    evidence_key=evidence_key,
                    ev=ev,
                    table_key=table_key,
                    table_number=(
                        _table_number_of(table)
                        if table is not None
                        else _table_number_of({"table_key": table_key})
                    ),
                    tables_by_key=tables_by_key,
                )
                warnings.extend(table_warnings)
                drafts.extend(table_drafts)
                idx += 1
                continue

            if (
                opts.parent_child
                and bool(getattr(opts, "min_paragraph_merge", True))
                and node_type in _PLAIN_NODE_TYPES
                and not local_regions
                and not region_kinds
                and _is_merge_candidate(node, raw_text, raw_md, opts)
                and _merge_page_consistent(node, node.get("page"))
                and not _is_structured_short_block(node, raw_text, raw_md)
            ):
                group = [node]
                merged_text = raw_text.strip()
                j = idx + 1
                while len(merged_text) < opts.chunk_size_min and j < len(
                    node_meta
                ):
                    nxt = node_meta[j]
                    if nxt["_node_type"] not in _PLAIN_NODE_TYPES:
                        break
                    if nxt.get("heading_path") != node.get("heading_path"):
                        break
                    if nxt.get("page") != node.get("page"):
                        break
                    if not _merge_page_consistent(nxt, node.get("page")):
                        break
                    if _is_structured_short_block(
                        nxt, nxt["_text"], nxt["_md"]
                    ):
                        break
                    if _local_regions(
                        protected_all,
                        nxt["_node_id"],
                        nxt.get("char_start"),
                        nxt.get("char_end"),
                    ):
                        break
                    if not _is_merge_candidate(
                        nxt, nxt["_text"], nxt["_md"], opts
                    ):
                        break
                    candidate = (
                        merged_text.rstrip()
                        + "\n\n"
                        + nxt["_text"].strip()
                    )
                    if len(candidate) > opts.chunk_size_max:
                        break
                    group.append(nxt)
                    merged_text = candidate
                    j += 1
                parent_ref = (
                    section_stack[-1]["draft"]
                    if opts.parent_child and section_stack
                    else None
                )
                _emit_merged_group(
                    group=group,
                    drafts=drafts,
                    parent_ref=parent_ref,
                    document_id=doc_id,
                    artifact_id=artifact_id,
                    default_channel=default_channel,
                )
                idx = j
                continue

            if node_type in _PLAIN_NODE_TYPES or node_type in (
                _CAPTION_NODE_TYPES + _FORMULA_NODE_TYPES + _CODE_NODE_TYPES
            ):
                parent_ref = (
                    section_stack[-1]["draft"]
                    if opts.parent_child and section_stack
                    else None
                )
                is_code = node_type in _CODE_NODE_TYPES
                is_formula = node_type in _FORMULA_NODE_TYPES
                if is_code:
                    chunk_type = ChunkType.PARAGRAPH.value
                elif is_formula:
                    chunk_type = ChunkType.FORMULA.value
                elif node_type in _CAPTION_NODE_TYPES:
                    chunk_type = ChunkType.CAPTION.value
                else:
                    chunk_type = ChunkType.PARAGRAPH.value
                caption_table_key: str | None = None
                caption_table_number: str | None = None
                caption_of_node_id: str | None = None
                if chunk_type == ChunkType.CAPTION.value:
                    raw_tk = str(node.get("table_key") or "").strip()
                    caption_table_key = raw_tk or None
                    if caption_table_key:
                        caption_table_number = _table_number_of(
                            {"table_key": caption_table_key}
                        )
                    raw_target = str(
                        node.get("caption_of_node_id") or ""
                    ).strip()
                    caption_of_node_id = raw_target or None
                protected_like = bool(region_kinds) or is_code or is_formula
                body_text = raw_md if protected_like else (raw_text or raw_md)
                body_md = raw_md or None
                if protected_like and raw_md:
                    # 保护区偏移以 markdown 为准：确保本地保护区坐标与文本一致
                    if (
                        raw_md != raw_text
                        and local_regions
                        and len(raw_md) < max(
                            (e for _s, e, _k in local_regions), default=0
                        )
                    ):
                        local_regions = []
                kinds = _kinds_of(local_regions) or list(region_kinds)
                base_key = logical_key_for(
                    document_id=doc_id,
                    chunk_type=chunk_type,
                    node_id=node_id,
                    evidence_key=evidence_key,
                    legacy_block_id=_legacy_block_of(ev),
                    code=is_code,
                )
                locator = _locator_dict(
                    document_id=doc_id,
                    parse_artifact_id=artifact_id,
                    page=page_int,
                    bbox=node.get("bbox"),
                    block_id=_block_id_of(ev),
                    table_key=caption_table_key,
                    table_number=caption_table_number,
                    char_start=char_start if isinstance(char_start, int) else None,
                    char_end=char_end if isinstance(char_end, int) else None,
                    markdown_anchor=str(node.get("anchor") or node_id),
                )
                if caption_of_node_id:
                    locator["caption_of_node_id"] = caption_of_node_id
                oversize = len(body_text) > opts.chunk_size_max
                whole_protected = bool(kinds) and (
                    len(local_regions) == 1
                    and local_regions[0][0] <= 0
                    and local_regions[0][1] >= len(body_text)
                )
                if (
                    oversize
                    and opts.parent_child
                    and not whole_protected
                    and chunk_type == ChunkType.PARAGRAPH.value
                ):
                    parent_draft = _make_draft(
                        chunk_type=chunk_type,
                        chunk_level=ChunkLevel.PARAGRAPH.value,
                        text=body_text,
                        markdown=body_md,
                        heading_path=heading_path,
                        page=page_int,
                        evidence_key=evidence_key,
                        ev=ev,
                        node_ids=[node_id],
                        protected_kinds=kinds,
                        editable=True,
                        locator=locator,
                        source_channel=channel,
                        evidence_status=status,
                        logical_key=base_key,
                        parent_ref=parent_ref,
                    )
                    drafts.append(parent_draft)
                    windows = split_paragraph_windows(
                        body_text,
                        protected_regions=local_regions,
                        max_chars=opts.chunk_size_max,
                        overlap_chars=opts.overlap_chars,
                    )
                    for window in windows:
                        if len(window.text) > opts.chunk_size_max and any(
                            k for k in window.protected_kinds
                        ):
                            warnings.append("protected_region_oversize")
                        child = _make_draft(
                            chunk_type=ChunkType.PARAGRAPH.value,
                            chunk_level="child",
                            text=window.text,
                            markdown=(
                                body_md[window.start : window.end]
                                if body_md is not None
                                and len(body_md) == len(body_text)
                                else None
                            ),
                            heading_path=heading_path,
                            page=page_int,
                            evidence_key=evidence_key,
                            ev=ev,
                            node_ids=[node_id],
                            protected_kinds=list(window.protected_kinds),
                            editable=True,
                            locator=locator,
                            source_channel=channel,
                            evidence_status=status,
                            logical_key=None,
                            parent_ref=parent_draft,
                            window_parent_ref=parent_draft,
                            window_index=window.index,
                        )
                        drafts.append(child)
                        parent_draft.child_refs.append(child)
                    idx += 1
                    continue
                if len(body_text) > opts.chunk_size_max and whole_protected:
                    warnings.append("protected_region_oversize")
                draft = _make_draft(
                    chunk_type=chunk_type,
                    chunk_level=ChunkLevel.PARAGRAPH.value,
                    text=body_text,
                    markdown=body_md,
                    heading_path=heading_path,
                    page=page_int,
                    evidence_key=evidence_key,
                    ev=ev,
                    node_ids=[node_id],
                    protected_kinds=kinds,
                    editable=True,
                    locator=locator,
                    source_channel=channel,
                    evidence_status=status,
                    logical_key=base_key,
                    parent_ref=parent_ref,
                    table_key=caption_table_key,
                    table_number=caption_table_number,
                )
                drafts.append(draft)
                idx += 1
                continue

            idx += 1

        # 节点里没出现的 Table（视觉/旧结构）补建整表父块 + 行组
        remaining = [
            table
            for table in tables_list
            if str(_get(table, "table_key", "") or "") not in emitted_tables
        ]
        remaining.sort(
            key=lambda t: (
                int(_get(t, "page", 0) or 0),
                str(_get(t, "table_key", "") or ""),
            )
        )
        for table in remaining:
            table_key = str(_get(table, "table_key", "") or "") or None
            table_drafts, table_warnings = _build_table_drafts(
                table=table,
                node=None,
                parent_ref=None,
                options=opts,
                document_id=doc_id,
                artifact_id=artifact_id,
                doc_heading_path=[],
                evidence_key=None,
                ev=None,
                table_key=table_key,
                table_number=_table_number_of(table),
                tables_by_key=tables_by_key,
            )
            warnings.extend(table_warnings)
            drafts.extend(table_drafts)

        return _finalize(
            drafts=drafts,
            document_id=doc_id,
            artifact_id=artifact_id,
            generation=generation,
            chunker_version=chunker_version,
            warnings=warnings,
        )


# ---------------------------------------------------------------------------
# 构建辅助
# ---------------------------------------------------------------------------


def _local_regions(
    protected_all: Sequence[Any],
    node_id: str,
    char_start: Any,
    char_end: Any,
) -> list[tuple[int, int, str]]:
    if not isinstance(char_start, int) or not isinstance(char_end, int):
        return []
    out: list[tuple[int, int, str]] = []
    for region in protected_all:
        if not isinstance(region, dict):
            continue
        if str(region.get("node_id") or "") != node_id:
            continue
        try:
            start = int(region.get("start"))
            end = int(region.get("end"))
        except (TypeError, ValueError):
            continue
        local_start = max(0, start - char_start)
        local_end = max(0, end - char_start)
        if local_end <= local_start:
            continue
        out.append((local_start, local_end, str(region.get("kind") or "other")))
    out.sort()
    return out


def _kinds_of(regions: Sequence[tuple[int, int, str]]) -> list[str]:
    kinds: list[str] = []
    for _s, _e, kind in regions:
        if kind and kind not in kinds:
            kinds.append(kind)
    return kinds


def _channel_of(ev: Any, default_channel: str) -> str:
    raw = str(_get(ev, "source_channel", "") or "") if ev is not None else ""
    if raw and raw in SOURCE_CHANNELS:
        return raw
    if default_channel in SOURCE_CHANNELS:
        return default_channel
    return SourceChannel.TEXT_LAYER.value


def _status_of(ev: Any) -> str:
    if ev is None:
        return "unverified"
    raw = str(_get(ev, "evidence_status", "") or "")
    return raw or "unverified"


def _block_id_of(ev: Any) -> str | None:
    if ev is None:
        return None
    return (
        _get(ev, "legacy_block_id", None)
        or _get(ev, "block_id", None)
        or None
    )


def _legacy_block_of(ev: Any) -> str | None:
    if ev is None:
        return None
    return _get(ev, "legacy_block_id", None) or _get(ev, "block_id", None)


def _strip_heading_md(md: str) -> str:
    return re.sub(r"^\s*#{1,6}\s+", "", str(md or "").strip()).strip()


def _is_merge_candidate(
    node: dict[str, Any], text: str, md: str, opts: IndexOptions
) -> bool:
    body = _norm_key_text(text or md)
    if not body:
        return False
    if len(body) > opts.chunk_size_max:
        return False
    return len(body) < opts.chunk_size_min


def _is_structured_short_block(
    node: dict[str, Any], text: str, md: str
) -> bool:
    """多行且各行均不以句末标点收尾的短块（作者/单位/图注类）不参与短段合并。"""
    body = str(md or text or "").strip()
    if not body:
        return False
    if len(_norm_key_text(text or md)) >= CHUNK_SIZE_MIN:
        return False
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if len(lines) < 2:
        return False
    if any(line[-1] in _SENTENCE_END for line in lines if line):
        return False
    return max(len(line) for line in lines) <= 60


def _merge_page_consistent(node: dict[str, Any], page: Any) -> bool:
    """合并候选页一致性：命中证据的页必须与节点页一致（页级出处不被跨页污染）。"""
    ev = node.get("_ev")
    if ev is None:
        return True
    ev_page = _get(ev, "page", None)
    if ev_page is None:
        return True
    if not isinstance(page, int):
        return False
    try:
        return int(ev_page) == page
    except (TypeError, ValueError):
        return False


def _resolve_table_for_node(
    node: dict[str, Any],
    page: int | None,
    tables_by_key: dict[str, Any],
    emitted: set[str],
) -> Any | None:
    key = str(node.get("table_key") or "").strip()
    if key and key in tables_by_key:
        if key in emitted:
            return None
        return tables_by_key[key]
    if page is None:
        return None
    candidates = [
        t
        for t in tables_by_key.values()
        if int(_get(t, "page", 0) or 0) == int(page)
        and str(_get(t, "table_key", "") or "") not in emitted
    ]
    if len(candidates) == 1:
        return candidates[0]
    return None


def _make_draft(
    *,
    chunk_type: str,
    chunk_level: str,
    text: str,
    heading_path: list[str],
    page: int | None,
    evidence_key: str | None,
    ev: Any,
    node_ids: list[str],
    protected_kinds: list[str],
    editable: bool,
    locator: dict[str, Any],
    source_channel: str,
    evidence_status: str,
    logical_key: str | None,
    parent_ref: _Draft | None,
    markdown: str | None = None,
    table_key: str | None = None,
    table_number: str | None = None,
    header_context: str | None = None,
    table_protected: bool = False,
    table_row_start: int | None = None,
    table_row_end: int | None = None,
    window_parent_ref: _Draft | None = None,
    window_index: int = 0,
) -> _Draft:
    ev_keys = [evidence_key] if evidence_key else []
    return _Draft(
        chunk_type=chunk_type,
        chunk_level=chunk_level,
        text=text,
        page=page,
        markdown=markdown,
        heading_path=list(heading_path or []),
        header_context=header_context,
        table_key=table_key,
        table_number=table_number,
        table_protected=table_protected,
        evidence_key=evidence_key,
        evidence_keys=ev_keys,
        node_ids=list(node_ids or []),
        protected_kinds=list(protected_kinds or []),
        table_row_start=table_row_start,
        table_row_end=table_row_end,
        editable=editable,
        source_locator=dict(locator or {}),
        source_channel=source_channel,
        evidence_status=evidence_status,
        logical_key=logical_key,
        parent_ref=parent_ref,
        window_parent_ref=window_parent_ref,
        window_index=window_index,
    )


def _emit_merged_group(
    *,
    group: list[dict[str, Any]],
    drafts: list[_Draft],
    parent_ref: _Draft | None,
    document_id: int,
    artifact_id: int,
    default_channel: str,
) -> None:
    parts: list[str] = []
    node_ids: list[str] = []
    ev_keys: list[str] = []
    first = group[0]
    pages: list[int] = []
    for node in group:
        text = str(node.get("_text") or node.get("_md") or "").strip()
        if text:
            parts.append(text)
        node_ids.append(str(node["_node_id"]))
        ev = node.get("_ev")
        if ev is not None:
            key = str(_get(ev, "evidence_key", "") or "")
            if key and key not in ev_keys:
                ev_keys.append(key)
        page = node.get("page")
        if isinstance(page, int):
            pages.append(page)
    text = "\n\n".join(parts)
    first_ev = first.get("_ev")
    first_ev_key = ev_keys[0] if ev_keys else None
    if len(group) == 1:
        logical_key = logical_key_for(
            document_id=document_id,
            chunk_type=ChunkType.PARAGRAPH.value,
            node_id=str(first.get("_node_id") or "") or None,
            evidence_key=first_ev_key,
            legacy_block_id=_legacy_block_of(first_ev),
        )
    else:
        logical_key = (
            f"lk:{document_id}:paragraph:{first_ev_key}"
            if first_ev_key
            else None
        )
    locator = _locator_dict(
        document_id=document_id,
        parse_artifact_id=artifact_id,
        page=pages[0] if pages else None,
        bbox=first.get("bbox"),
        block_id=_block_id_of(first_ev),
        table_key=None,
        table_number=None,
        char_start=(
            first.get("char_start")
            if isinstance(first.get("char_start"), int)
            else None
        ),
        char_end=(
            first.get("char_end")
            if isinstance(first.get("char_end"), int)
            else None
        ),
        markdown_anchor=str(first.get("anchor") or first.get("_node_id")),
    )
    draft = _Draft(
        chunk_type=ChunkType.PARAGRAPH.value,
        chunk_level=ChunkLevel.PARAGRAPH.value,
        text=text,
        page=pages[0] if pages else None,
        markdown=None,
        heading_path=[
            str(x) for x in (first.get("heading_path") or []) if str(x)
        ],
        evidence_key=first_ev_key,
        evidence_keys=ev_keys,
        node_ids=node_ids,
        protected_kinds=[],
        editable=True,
        source_locator=locator,
        source_channel=_channel_of(first_ev, default_channel),
        evidence_status=_status_of(first_ev),
        logical_key=logical_key,
        parent_ref=parent_ref,
    )
    drafts.append(draft)


def _build_table_drafts(
    *,
    table: Any,
    node: dict[str, Any] | None,
    parent_ref: _Draft | None,
    options: IndexOptions,
    document_id: int,
    artifact_id: int,
    doc_heading_path: list[str],
    evidence_key: str | None,
    ev: Any,
    table_key: str | None,
    table_number: str | None,
    tables_by_key: dict[str, Any],
) -> tuple[list[_Draft], list[str]]:
    warnings: list[str] = []
    if table is None:
        raw_text = str((node or {}).get("_text") or "").strip()
        raw_md = str((node or {}).get("_md") or "").strip()
        body = raw_md or raw_text
        if not body:
            return [], [f"table_empty:{table_key or 'unknown'}"]
        if not table_key:
            warnings.append("table_missing_object")
        heading_path = list(doc_heading_path)
        locator = _locator_dict(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            page=node.get("page") if node else None,
            bbox=node.get("bbox") if node else None,
            block_id=_block_id_of(ev),
            table_key=table_key,
            table_number=table_number,
            char_start=(
                node.get("char_start")
                if node and isinstance(node.get("char_start"), int)
                else None
            ),
            char_end=(
                node.get("char_end")
                if node and isinstance(node.get("char_end"), int)
                else None
            ),
            markdown_anchor=str(
                (node or {}).get("anchor") or (node or {}).get("_node_id") or ""
            ),
        )
        page = node.get("page") if node else None
        page_int = int(page) if isinstance(page, int) else None
        logical_key = table_logical_key(document_id, table_key)
        draft = _make_draft(
            chunk_type=ChunkType.TABLE.value,
            chunk_level=ChunkLevel.TABLE.value,
            text=body,
            markdown=body,
            heading_path=heading_path,
            page=page_int,
            evidence_key=evidence_key,
            ev=ev,
            node_ids=[str(node.get("_node_id"))] if node else [],
            protected_kinds=["table"],
            editable=False,
            locator=locator,
            source_channel=_channel_of(ev, SourceChannel.TEXT_LAYER.value),
            evidence_status=_status_of(ev),
            logical_key=logical_key,
            parent_ref=parent_ref if options.parent_child else None,
            table_key=table_key,
            table_number=table_number,
            header_context=None,
            table_protected=True,
        )
        return [draft], warnings

    body_md, md_warnings = table_body_markdown(table)
    warnings.extend(md_warnings)
    if not body_md:
        return [], warnings + [f"table_empty:{table_key or 'unknown'}"]
    header_ctx = header_context_for(table, tables_by_key)
    if header_ctx and options.header_completion:
        text = (header_ctx + "\n" + body_md).strip()
    else:
        header_ctx = header_ctx if options.header_completion else None
        text = body_md.strip()
    heading_path = list(doc_heading_path)
    page = table.page if _get(table, "page", None) is not None else (
        node.get("page") if node else None
    )
    page_int = int(page) if isinstance(page, int) else None
    source_key = evidence_key
    if not source_key and table is not None:
        cap_key = str(_get(table, "caption_evidence_key", "") or "")
        source_key = cap_key or None
    locator = _locator_dict(
        document_id=document_id,
        parse_artifact_id=artifact_id,
        page=page_int,
        bbox=_get(table, "bbox", None) or (node.get("bbox") if node else None),
        block_id=_block_id_of(ev),
        table_key=table_key,
        table_number=table_number,
        char_start=(
            node.get("char_start")
            if node and isinstance(node.get("char_start"), int)
            else None
        ),
        char_end=(
            node.get("char_end")
            if node and isinstance(node.get("char_end"), int)
            else None
        ),
        markdown_anchor=str(
            (node or {}).get("anchor") or (node or {}).get("_node_id") or ""
        ),
    )
    node_ids = [str(node["_node_id"])] if node else []
    channel = _channel_of(ev, SourceChannel.TEXT_LAYER.value)
    table_channel = str(_get(table, "source_channel", "") or "")
    if ev is None and table_channel in SOURCE_CHANNELS:
        channel = table_channel
    status = _status_of(ev) if ev is not None else str(
        _get(table, "evidence_status", "") or "unverified"
    )
    rows = list(_get(table, "rows", None) or [])
    parent_draft = _make_draft(
        chunk_type=ChunkType.TABLE.value,
        chunk_level=ChunkLevel.TABLE.value,
        text=text,
        markdown=body_md,
        heading_path=heading_path,
        page=page_int,
        evidence_key=source_key,
        ev=ev,
        node_ids=node_ids,
        protected_kinds=["table"],
        editable=False,
        locator=locator,
        source_channel=channel,
        evidence_status=status,
        logical_key=table_logical_key(document_id, table_key),
        parent_ref=parent_ref if options.parent_child else None,
        table_key=table_key,
        table_number=table_number,
        header_context=header_ctx,
        table_protected=bool(options.table_protection),
    )
    drafts: list[_Draft] = [parent_draft]
    if options.parent_child and options.table_protection and rows:
        groups = group_table_rows(
            rows,
            max_rows=options.table_row_group_max_rows,
            max_chars=options.table_row_group_max_chars,
        )
        for start, end in groups:
            row_lines = [
                " | ".join(str(cell) for cell in row)
                for row in rows[start:end]
            ]
            row_body = "\n".join(row_lines)
            if header_ctx and options.header_completion:
                row_text = (header_ctx + "\n" + row_body).strip()
            else:
                row_text = row_body
            child = _make_draft(
                chunk_type=ChunkType.TABLE_ROW.value,
                chunk_level=ChunkLevel.ROW.value,
                text=row_text,
                markdown=None,
                heading_path=heading_path,
                page=page_int,
                evidence_key=source_key,
                ev=ev,
                node_ids=list(node_ids),
                protected_kinds=["table"],
                editable=False,
                locator=locator,
                source_channel=channel,
                evidence_status=status,
                logical_key=table_row_logical_key(
                    document_id, table_key, start, end
                ),
                parent_ref=parent_draft,
                table_key=table_key,
                table_number=table_number,
                header_context=header_ctx,
                table_protected=bool(options.table_protection),
                table_row_start=start,
                table_row_end=end,
            )
            drafts.append(child)
            parent_draft.child_refs.append(child)
    return drafts, warnings


def _finalize(
    *,
    drafts: list[_Draft],
    document_id: int,
    artifact_id: int,
    generation: str,
    chunker_version: str,
    warnings: list[str],
) -> ChunkerBuildResult:
    if not drafts:
        return ChunkerBuildResult(chunks=[], warnings=warnings, stats={
            "chunk_count": 0,
            "section_count": 0,
            "paragraph_count": 0,
            "table_count": 0,
            "table_row_count": 0,
        })
    for ordinal, draft in enumerate(drafts, start=1):
        draft.ordinal = ordinal
        if draft.window_parent_ref is not None:
            parent_key = draft.window_parent_ref.logical_key or ""
            draft.logical_key = child_window_logical_key(
                document_id, parent_key, draft.window_index
            )
        elif not draft.logical_key:
            draft.logical_key = fallback_logical_key(
                document_id, draft.chunk_type, ordinal
            )
    # 同代 logical_key 必须唯一：碰撞者降级为 ordinal 兜底并记 warning
    seen_keys: set[str] = set()
    for draft in drafts:
        key = str(draft.logical_key or "")
        if key in seen_keys:
            warnings.append(f"duplicate_logical_key:{key}")
            draft.logical_key = fallback_logical_key(
                document_id, draft.chunk_type, draft.ordinal
            )
        seen_keys.add(str(draft.logical_key))
    for draft in drafts:
        draft.chunk_key = chunk_key_v2(
            document_id=document_id,
            generation=generation,
            chunk_type=draft.chunk_type,
            page=draft.page,
            ordinal=draft.ordinal,
            identity=str(draft.logical_key),
        )
    # 链接父子键：以 parent_ref 为准补全 child_refs（含章节/表格/窗口）
    for draft in drafts:
        parent = draft.parent_ref
        if parent is not None and draft not in parent.child_refs:
            parent.child_refs.append(draft)

    now_dt = utc_now()
    now = iso_utc(now_dt)
    chunks: list[RetrievalChunk] = []
    parent_key_map: dict[int, str | None] = {}
    for draft in drafts:
        if draft.parent_ref is not None:
            parent_key_map[id(draft)] = draft.parent_ref.chunk_key
        else:
            parent_key_map[id(draft)] = None
    for draft in drafts:
        child_keys = [
            child.chunk_key for child in draft.child_refs
        ]
        chunk = RetrievalChunk(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            chunk_key=draft.chunk_key,
            text=draft.text,
            schema_version=CHUNK_SCHEMA_VERSION,
            chunk_type=draft.chunk_type,
            chunk_level=draft.chunk_level,
            parent_chunk_key=parent_key_map.get(id(draft)),
            child_chunk_keys=child_keys,
            evidence_key=draft.evidence_key,
            evidence_keys=list(draft.evidence_keys),
            table_key=draft.table_key,
            table_number=draft.table_number,
            ordinal=draft.ordinal,
            page=draft.page,
            markdown=draft.markdown,
            heading_path=list(draft.heading_path),
            header_context=draft.header_context,
            table_protected=bool(draft.table_protected),
            source_locator=dict(draft.source_locator),
            source_channel=draft.source_channel,
            evidence_status=draft.evidence_status,
            editable=bool(draft.editable),
            locked=False,
            revision=1,
            content_hash=_sha256(draft.text),
            index_state="fresh",
            status="active",
            created_at=now,
            updated_at=now,
            generation=generation,
            chunker_version=chunker_version,
            logical_key=str(draft.logical_key),
            node_ids=list(draft.node_ids),
            protected_kinds=list(draft.protected_kinds),
            table_row_start=draft.table_row_start,
            table_row_end=draft.table_row_end,
            carried_from_generation=None,
            upstream_changed=False,
            source_orphaned=False,
        )
        chunks.append(chunk)
    stats = {
        "chunk_count": len(chunks),
        "section_count": sum(
            1 for c in chunks if c.chunk_type == ChunkType.SECTION.value
        ),
        "paragraph_count": sum(
            1 for c in chunks if c.chunk_type == ChunkType.PARAGRAPH.value
        ),
        "table_count": sum(
            1 for c in chunks if c.chunk_type == ChunkType.TABLE.value
        ),
        "table_row_count": sum(
            1 for c in chunks if c.chunk_type == ChunkType.TABLE_ROW.value
        ),
    }
    return ChunkerBuildResult(chunks=chunks, warnings=warnings, stats=stats)



def _build_v2_fallback(
    *,
    doc_id: int,
    artifact: Any,
    evidence: Sequence[Any],
    tables: Sequence[Any],
    options: IndexOptions,
    generation: str,
    chunker_version: str,
) -> ChunkerBuildResult:
    """无 v2 结构节点时的诚实降级：复用 v1 构建，再映射为 v2 字段。"""
    from .indexer import build_chunks  # 延迟导入避免循环

    document = {"document_id": doc_id}
    legacy_chunks, warnings = build_chunks(
        document, artifact, list(evidence or []), list(tables or []), options
    )
    artifact_id = int(_get(artifact, "parse_artifact_id", None) or 0)
    warnings = list(warnings) + ["chunker_v2_fallback_v1_structure"]
    drafts: list[_Draft] = []
    for chunk in legacy_chunks:
        page = chunk.page
        chunk_type = chunk.chunk_type
        is_table = chunk_type in (
            ChunkType.TABLE.value,
            ChunkType.TABLE_ROW.value,
        )
        if chunk_type == ChunkType.TABLE.value and chunk.table_key:
            key = table_logical_key(doc_id, chunk.table_key)
        elif chunk_type == ChunkType.TABLE_ROW.value and chunk.table_key:
            # v1 行块无行区间：按行文本哈希锚定，隔离 ordinal 座位
            key = (
                f"lk:{doc_id}:table_row:{chunk.table_key}:"
                f"v1-{_short_hash(chunk.chunk_key)[:8]}"
            )
        else:
            code = "code" in (chunk.protected_kinds or [])
            key = logical_key_for(
                document_id=doc_id,
                chunk_type=chunk_type,
                node_id=None,
                evidence_key=chunk.evidence_key,
                legacy_block_id=_locator_block(chunk.source_locator),
                code=code,
            )
        draft = _Draft(
            chunk_type=chunk_type,
            chunk_level=chunk.chunk_level,
            text=chunk.text,
            page=page,
            markdown=chunk.markdown,
            heading_path=list(chunk.heading_path or []),
            header_context=chunk.header_context,
            table_key=chunk.table_key,
            table_number=chunk.table_number,
            table_protected=bool(chunk.table_protected) or is_table,
            evidence_key=chunk.evidence_key,
            evidence_keys=list(chunk.evidence_keys or []),
            node_ids=list(chunk.node_ids or []),
            protected_kinds=list(chunk.protected_kinds or []),
            table_row_start=chunk.table_row_start,
            table_row_end=chunk.table_row_end,
            editable=bool(chunk.editable) and not is_table,
            source_locator=(
                dict(chunk.source_locator)
                if isinstance(chunk.source_locator, dict)
                else {}
            ),
            source_channel=chunk.source_channel,
            evidence_status=chunk.evidence_status,
            logical_key=key,
            parent_ref=None,
        )
        drafts.append(draft)
    result = _finalize(
        drafts=drafts,
        document_id=doc_id,
        artifact_id=artifact_id,
        generation=generation,
        chunker_version=chunker_version,
        warnings=warnings,
    )
    # 回填父键：按旧 chunk_key 映射
    old_to_new = {
        old.chunk_key: new.chunk_key
        for old, new in zip(legacy_chunks, result.chunks)
    }
    for old, chunk in zip(legacy_chunks, result.chunks):
        if old.parent_chunk_key:
            chunk.parent_chunk_key = old_to_new.get(old.parent_chunk_key)
    # 重建 child_chunk_keys 与 parse_artifact_id
    children: dict[str, list[str]] = defaultdict(list)
    for chunk in result.chunks:
        if chunk.parent_chunk_key:
            children[chunk.parent_chunk_key].append(chunk.chunk_key)
    for chunk in result.chunks:
        chunk.child_chunk_keys = children.get(chunk.chunk_key, [])
    return result


def _locator_block(locator: Any) -> str | None:
    if isinstance(locator, dict):
        return locator.get("block_id")
    if isinstance(locator, SourceLocator):
        return locator.block_id
    return None


def build_chunks_v2(
    document: Any,
    artifact: Any,
    evidence: Sequence[Any],
    tables: Sequence[Any],
    options: IndexOptions | None = None,
    *,
    generation: str = "g1",
    chunker_version: str = CHUNKER_VERSION,
) -> ChunkerBuildResult:
    doc_id = int(_get(document, "document_id", 0) or 0)
    return ChunkerV2.build(
        doc_id,
        artifact,
        evidence,
        tables,
        options,
        generation,
        chunker_version=chunker_version,
    )


__all__ = [
    "BREADCRUMB_SEPARATOR",
    "CHUNKER_VERSION",
    "CHUNK_SCHEMA_VERSION",
    "CHUNK_SIZE_MAX",
    "CHUNK_SIZE_MIN",
    "OVERLAP_CHARS",
    "TABLE_ROW_GROUP_MAX_CHARS",
    "TABLE_ROW_GROUP_MAX_ROWS",
    "ChunkerBuildResult",
    "ChunkerV2",
    "Window",
    "build_chunks_v2",
    "child_window_logical_key",
    "chunk_key_v2",
    "fallback_logical_key",
    "group_table_rows",
    "header_context_for",
    "is_fallback_logical_key",
    "logical_key_for",
    "split_paragraph_windows",
    "table_body_markdown",
    "table_logical_key",
    "table_row_logical_key",
]
