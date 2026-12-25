"""EvidenceBuilder（解耦契约 §6 / §10）：ParseArtifact + Table → Evidence[]。

纯函数式构建：
- 不改 ParseArtifact、不依赖翻译、不编造页码/状态；
- 表题/表号/表头绑定到表体 Evidence（沿用阶段1 B1 的 y 坐标就近口径）；
- 标题面包屑来自 `structure.headings` / 解析器块的 `heading_path` / 标题块堆栈；
- 输出可交给 `chunk_store.persist_evidence` 幂等落库。

字段契约见 `docs/contracts/decoupling-v1.md` §6（`evidence.v1`）。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from ..services.evidence_coverage import (
    looks_like_table_body,
    normalize_table_id,
    parse_table_caption,
)
from ..timeutil import iso_utc, utc_now
from .contracts import (
    EVIDENCE_STATUSES,
    SCHEMA_VERSIONS,
    SOURCE_CHANNELS,
    Evidence,
    EvidenceBuildResult,
    EvidenceStatus,
    ParseStatus,
    SourceChannel,
    SourceLocator,
    Table,
)
from .parsers.markdown_builder import detect_heading_level
from .parsers.table_extractor import resolve_header_rows

BUILDER_NAME = "evidence-builder"
BUILDER_VERSION = "evidence-builder-1.0.0"

_TABLE_KEY_RE = re.compile(r"^tbl:(?P<doc>\d+):(?P<tail>.+)$")
_AUTO_TABLE_TAIL_RE = re.compile(r"^p\d+:(?:v?\d+)$", re.IGNORECASE)
_VISION_AUTO_TAIL_RE = re.compile(r"^p\d+:v\d+$", re.IGNORECASE)
_CONTINUED_TAIL_RE = re.compile(r"^(?P<num>.+?):p\d+(?::\d+)?$")
_TABLE_CAP_TAIL_RE = re.compile(
    r"^\s*(?:table|tab\.?|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_HEADING_NUM_RE = re.compile(r"^(\d+(?:\.\d+)*)[.、)．]?\s+\S")
_HEADING_LETTER_RE = re.compile(r"^[A-Za-z][.)．]\s+\S")
_CJK_NUM_RE = re.compile(r"^[一二三四五六七八九十]+[、.．]\s*\S")
_CJK_PAREN_RE = re.compile(r"^[（(]\s*[一二三四五六七八九十\d]+\s*[）)]\s*\S")

_CAPTION_SEPS = ".．:：,，、)]）】-—–(（"


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _opt_nonneg_int(value: Any) -> int | None:
    number = _as_int(value)
    if number is None or number < 0:
        return None
    return number


def _norm_bbox(value: Any) -> list[float] | None:
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return [float(item) for item in value]
        except (TypeError, ValueError):
            return None
    return None


def _norm_channel(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if text in SOURCE_CHANNELS else None


def _default_channel(artifact: Any) -> str:
    parser = str(_get(artifact, "parser", "") or "").strip().lower()
    mode = str(_get(artifact, "mode", "") or "").strip().lower()
    if mode == "ocr":
        return SourceChannel.OCR.value
    mapping = {
        "pymupdf": SourceChannel.TEXT_LAYER.value,
        "ocr": SourceChannel.OCR.value,
        "docling": SourceChannel.DOCLING.value,
        "mineru": SourceChannel.MINERU.value,
        "vision": SourceChannel.VISION.value,
        "docx": SourceChannel.DOCX.value,
        "markdown": SourceChannel.TEXT_LAYER.value,
        "legacy-task-blocks": SourceChannel.LEGACY_TASK_BLOCKS.value,
    }
    if parser in mapping:
        return mapping[parser]
    if mode in ("text-layer", "structured"):
        return SourceChannel.TEXT_LAYER.value
    return SourceChannel.LEGACY_TASK_BLOCKS.value


def _vision_evidence_status(explicit: Any = None) -> str:
    """视觉草稿状态（不走 `_status_for`）：保留草稿状态，缺失/非法回落 visual_only。"""
    raw = str(explicit or "").strip()
    if raw in (
        EvidenceStatus.VISUAL_ONLY.value,
        EvidenceStatus.VERIFIED_CROSS_MODAL.value,
        EvidenceStatus.CONFLICT.value,
    ):
        return raw
    return EvidenceStatus.VISUAL_ONLY.value


def _status_for(channel: str, explicit: Any = None) -> str:
    """非视觉来源渠道 → 默认证据状态；显式合法状态原样保留。

    OCR → `ocr_unverified`、其余 → `unverified`；**视觉草稿状态不走本函数**
    （见 `_vision_evidence_status`，避免降为 `unverified`）。
    """
    if channel == SourceChannel.VISION.value:
        return _vision_evidence_status(explicit)
    raw = str(explicit or "").strip()
    if raw in EVIDENCE_STATUSES:
        return raw
    if channel == SourceChannel.OCR.value:
        return EvidenceStatus.OCR_UNVERIFIED.value
    return EvidenceStatus.UNVERIFIED.value


def _table_status(channel: str, explicit: Any = None) -> str:
    """表状态：视觉表封顶 `visual_only` / `conflict`；其它渠道保留显式合法值。"""
    raw = str(explicit or "").strip()
    if channel == SourceChannel.VISION.value:
        if raw == EvidenceStatus.CONFLICT.value:
            return EvidenceStatus.CONFLICT.value
        return EvidenceStatus.VISUAL_ONLY.value
    if raw in EVIDENCE_STATUSES:
        return raw
    if channel == SourceChannel.OCR.value:
        return EvidenceStatus.OCR_UNVERIFIED.value
    return EvidenceStatus.UNVERIFIED.value


def normalize_table_number(value: Any) -> str | None:
    """表号归一化；自动键尾（`p{page}:{seq}` / `p{page}:v{seq}`）一律视为无表号。"""
    if value is None:
        return None
    text = normalize_table_id(str(value))
    if not text:
        return None
    if _AUTO_TABLE_TAIL_RE.match(text.lower()):
        return None
    if ":" in text:
        return None
    return text


def _is_vision_auto_table_key(table_key: str | None) -> bool:
    match = _TABLE_KEY_RE.match(str(table_key or "").strip())
    return bool(match and _VISION_AUTO_TAIL_RE.match(match.group("tail")))


def table_number_from_key(table_key: str | None) -> str | None:
    """从 table_key 解析表号；自动键 `tbl:{doc}:p{page}:{seq}` 返回 None。

    - `tbl:{doc}:p{page}:{seq}` → None（无表题自动键，不得把页码当表号）；
    - `tbl:{doc}:p{page}:v{seq}` → None（W3-C1 视觉表自动键，同样不是表号）；
    - `tbl:{doc}:{number}:p{page}`（及 `:p{page}:{suffix}`）→ `{number}`；
    - `tbl:{doc}:{number}` → `{number}`。
    """
    key = str(table_key or "").strip()
    if not key:
        return None
    match = _TABLE_KEY_RE.match(key)
    if not match:
        return None
    tail = match.group("tail")
    if _AUTO_TABLE_TAIL_RE.match(tail):
        return None
    continued = _CONTINUED_TAIL_RE.match(tail)
    if continued:
        tail = continued.group("num")
    number = normalize_table_id(tail)
    return number or None


def _is_auto_table_key(table_key: str | None) -> bool:
    match = _TABLE_KEY_RE.match(str(table_key or "").strip())
    return bool(match and _AUTO_TABLE_TAIL_RE.match(match.group("tail")))


def _caption_info(text: str | None) -> tuple[str, str] | None:
    """表题解析（兼容 `续表 1 ...` 前缀；其余沿用 evidence_coverage 口径）。"""
    parsed = parse_table_caption(text)
    if parsed:
        return parsed
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if raw.startswith("续表"):
        return parse_table_caption(raw[1:])
    return None


def looks_like_table_caption(text: str | None) -> bool:
    """表题行判定：`Table E.5: ...` / `表 1 ...`；排除正文 `Table 2 shows ...`。"""
    parsed = _caption_info(text)
    if not parsed:
        return False
    raw = unicodedata.normalize("NFKC", text or "").strip()
    if raw.startswith("续表"):
        raw = raw[1:]
    match = _TABLE_CAP_TAIL_RE.match(raw)
    if not match:
        return False
    rest = (match.group(2) or "").strip()
    if not rest:
        return True
    first = rest[0]
    if first in _CAPTION_SEPS:
        return True
    if first.isupper():
        return True
    return "\u4e00" <= first <= "\u9fff"


def _heading_level(text: str, explicit: Any) -> int | None:
    """标题层级：显式 level 优先；否则与 markdown_builder 同口径（判不出返回 None）。"""
    level = _as_int(explicit)
    if level is not None and level >= 1:
        return level
    return detect_heading_level(text)


def _to_table(
    obj: Any,
    *,
    document_id: int,
    parse_artifact_id: int,
    seq: int,
    default_channel: str,
) -> Table:
    if isinstance(obj, Table):
        table = Table(
            document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            table_key=obj.table_key,
            page=obj.page,
            table_uid=obj.table_uid,
            schema_version=obj.schema_version or SCHEMA_VERSIONS["table"],
            table_number=normalize_table_number(obj.table_number),
            table_label=obj.table_label,
            caption=obj.caption,
            caption_block_id=obj.caption_block_id,
            caption_evidence_key=obj.caption_evidence_key,
            bbox=list(obj.bbox) if isinstance(obj.bbox, list) else None,
            header_rows=[list(row) for row in (obj.header_rows or [])],
            rows=[list(row) for row in (obj.rows or [])],
            raw_text=obj.raw_text,
            markdown=obj.markdown,
            n_rows=int(obj.n_rows or 0),
            n_cols=int(obj.n_cols or 0),
            source_channel=obj.source_channel,
            evidence_status=obj.evidence_status,
            quality=dict(obj.quality) if isinstance(obj.quality, dict) else None,
            parent_table_key=obj.parent_table_key,
            created_at=obj.created_at,
            updated_at=obj.updated_at,
        )
    else:
        number = normalize_table_number(_get(obj, "table_number"))
        key = str(_get(obj, "table_key") or "").strip()
        page = _as_int(_get(obj, "page")) or 1
        if not number and key:
            number = table_number_from_key(key)
        if not key:
            key = (
                f"tbl:{document_id}:{number}"
                if number
                else f"tbl:{document_id}:p{page}:{seq}"
            )
        label = _get(obj, "table_label") or (f"Table {number}" if number else None)
        raw_headers = _get(obj, "header_rows") or []
        header_rows = [
            [str(cell) for cell in row]
            for row in raw_headers
            if isinstance(row, (list, tuple))
        ]
        raw_rows = _get(obj, "rows") or []
        rows = [
            [str(cell) for cell in row]
            for row in raw_rows
            if isinstance(row, (list, tuple))
        ]
        channel = _norm_channel(_get(obj, "source_channel")) or default_channel
        status = _table_status(channel, _get(obj, "evidence_status"))
        quality = _get(obj, "quality")
        table = Table(
            document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            table_key=key,
            page=page,
            table_uid=_as_int(_get(obj, "table_uid")),
            table_number=number,
            table_label=label,
            caption=_get(obj, "caption"),
            caption_block_id=_get(obj, "caption_block_id"),
            caption_evidence_key=_get(obj, "caption_evidence_key"),
            bbox=_norm_bbox(_get(obj, "bbox")),
            header_rows=header_rows,
            rows=rows,
            raw_text=_get(obj, "raw_text"),
            markdown=_get(obj, "markdown"),
            n_rows=_as_int(_get(obj, "n_rows")) or 0,
            n_cols=_as_int(_get(obj, "n_cols")) or 0,
            source_channel=channel,
            evidence_status=status,
            quality=dict(quality) if isinstance(quality, dict) else None,
            parent_table_key=_get(obj, "parent_table_key"),
            created_at=_get(obj, "created_at"),
            updated_at=_get(obj, "updated_at"),
        )
    if not table.table_key:
        table.table_key = (
            f"tbl:{document_id}:{table.table_number}"
            if table.table_number
            else f"tbl:{document_id}:p{table.page}:{seq}"
        )
    if not table.table_number and table.table_key:
        derived = table_number_from_key(table.table_key)
        if derived:
            table.table_number = derived
    if _is_vision_auto_table_key(table.table_key):
        table.table_number = None
    if not table.table_label and table.table_number:
        table.table_label = f"Table {table.table_number}"
    if table.source_channel not in SOURCE_CHANNELS:
        table.source_channel = default_channel
    table.evidence_status = _table_status(
        table.source_channel, table.evidence_status
    )
    return table


def _nearest_table(
    item: dict[str, Any],
    page_tables: list[Table],
    block_by_id: dict[str, dict[str, Any]],
) -> Table | None:
    bbox = _norm_bbox(_get(item["block"], "bbox"))
    if bbox is None:
        return None
    y0, y1 = bbox[1], bbox[3]
    candidates: list[tuple[Table, float, float]] = []
    for table in page_tables:
        cap_block = block_by_id.get(table.caption_block_id or "")
        anchor = _norm_bbox(_get(cap_block["block"], "bbox")) if cap_block else None
        if anchor is None:
            anchor = _norm_bbox(table.bbox)
        if anchor is None:
            continue
        candidates.append((table, anchor[1], anchor[3]))
    if not candidates:
        return None
    above = [c for c in candidates if c[2] <= y0 + 6]
    if above:
        chosen = max(above, key=lambda c: c[2])
        if y0 - chosen[2] <= 750:
            return chosen[0]
    below = [c for c in candidates if c[1] >= y1 - 6]
    if below:
        chosen = min(below, key=lambda c: c[1])
        if chosen[1] - y1 <= 750:
            return chosen[0]
    return None


def _root_priority(table: Table, by_key: dict[str, Table]) -> tuple[int, int, str]:
    """表号→Table 选择优先级：根表优先（无父/父不在表集合内），其次页码最小。"""
    parent = table.parent_table_key
    is_root = not parent or parent not in by_key
    return (0 if is_root else 1, table.page or 0, table.table_key)


def _root_table_by_number(
    tables: list[Table], by_key: dict[str, Table]
) -> dict[str, Table]:
    grouped: dict[str, list[Table]] = {}
    for table in tables:
        if table.table_number:
            grouped.setdefault(table.table_number, []).append(table)
    return {
        number: min(group, key=lambda t: _root_priority(t, by_key))
        for number, group in grouped.items()
    }


def _inherited_table_number(
    table: Table, by_key: dict[str, Table], *, max_depth: int = 5
) -> str | None:
    """沿 parent_table_key 继承根表表号（无表题续表自动键不解析页码当表号）。"""
    current = table
    seen: set[str] = set()
    for _ in range(max_depth):
        if current.table_number:
            return current.table_number
        key = current.table_key
        if not key or key in seen:
            break
        seen.add(key)
        parent_key = current.parent_table_key
        if not parent_key:
            break
        parent = by_key.get(parent_key)
        if parent is None:
            break
        current = parent
    return None


def _align_nodes(
    artifact: Any, blocks: list[dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """把 `structure.nodes` 对齐到证据块（按页 + 归一化文本顺序匹配，容错少量跳块）。"""
    structure = _get(artifact, "structure")
    if not isinstance(structure, dict):
        return {}
    nodes = structure.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        return {}

    def _norm(value: Any) -> str:
        return " ".join(str(value or "").split())

    by_page: dict[int, list[dict[str, Any]]] = {}
    for node in nodes:
        if not isinstance(node, dict):
            continue
        page = _as_int(node.get("page"))
        if page is None:
            continue
        by_page.setdefault(page, []).append(node)
    aligned: dict[str, dict[str, Any]] = {}
    for page, page_nodes in by_page.items():
        page_blocks = [it for it in blocks if int(it["page"]) == page]
        if not page_blocks:
            continue
        cursor = 0
        for node in page_nodes:
            if cursor >= len(page_blocks):
                break
            ntext = _norm(node.get("text"))
            nmd = _norm(node.get("markdown"))
            found: int | None = None
            for j in range(cursor, min(len(page_blocks), cursor + 4)):
                btext = _norm(page_blocks[j]["text"])
                if btext and (btext == ntext or btext == nmd):
                    found = j
                    break
            if found is None:
                continue
            aligned[page_blocks[found]["evidence_key"]] = node
            cursor = found + 1
    return aligned


class EvidenceBuilder:
    """ParseArtifact + Table → Evidence[]（契约 §10 EvidenceBuilder 协议）。"""

    name = BUILDER_NAME
    version = BUILDER_VERSION

    def build(self, artifact: Any, tables: list[Any]) -> EvidenceBuildResult:
        document_id = _as_int(_get(artifact, "document_id"))
        artifact_id = _as_int(_get(artifact, "parse_artifact_id"))
        if document_id is None:
            raise ValueError("ParseArtifact 缺少 document_id，无法构建证据")
        if artifact_id is None:
            raise ValueError("ParseArtifact 缺少 parse_artifact_id，无法构建可追溯证据")

        status = str(_get(artifact, "status", ParseStatus.OK.value) or "")
        if status in (ParseStatus.UNAVAILABLE.value, ParseStatus.ERROR.value):
            return EvidenceBuildResult(
                warnings=[f"解析产物状态为 {status}，不构建证据"]
            )

        default_channel = _default_channel(artifact)
        norm_tables: list[Table] = [
            _to_table(
                table,
                document_id=document_id,
                parse_artifact_id=artifact_id,
                seq=index,
                default_channel=default_channel,
            )
            for index, table in enumerate(tables or [], start=1)
        ]
        table_by_key: dict[str, Table] = {t.table_key: t for t in norm_tables}
        # 无表题续表：沿 parent_table_key 继承根表表号（key 保持唯一，不伪造表号）
        for table in norm_tables:
            if table.table_number or not table.parent_table_key:
                continue
            inherited = _inherited_table_number(table, table_by_key)
            if inherited:
                table.table_number = inherited
                if not table.table_label:
                    table.table_label = f"Table {inherited}"
        table_by_number: dict[str, Table] = _root_table_by_number(
            norm_tables, table_by_key
        )

        pages = _get(artifact, "pages", []) or []
        blocks: list[dict[str, Any]] = []
        for page_index, page in enumerate(pages):
            page_no = _as_int(_get(page, "page")) or (page_index + 1)
            for block in _get(page, "blocks", []) or []:
                text = str(_get(block, "text", "") or "")
                if not text.strip():
                    continue
                block_id = str(_get(block, "block_id") or "").strip() or None
                blocks.append(
                    {
                        "page": page_no,
                        "block": block,
                        "text": text,
                        "block_id": block_id,
                    }
                )
        if not blocks:
            return EvidenceBuildResult(
                tables=norm_tables, warnings=["解析产物没有可用的文本块"]
            )

        used_keys: set[str] = set()
        for ordinal, item in enumerate(blocks, start=1):
            item["ordinal"] = ordinal
            block_id = item["block_id"]
            if block_id:
                key = f"ev:{document_id}:{block_id}"
            else:
                key = f"ev:{document_id}:p{item['page']}:{ordinal}"
            if key in used_keys:
                key = f"{key}:{ordinal}"
            used_keys.add(key)
            item["evidence_key"] = key

        block_by_id = {
            item["block_id"]: item for item in blocks if item["block_id"]
        }
        aligned_nodes = _align_nodes(artifact, blocks)
        node_ev_keys = {
            str(node.get("node_id")): ev_key
            for ev_key, node in aligned_nodes.items()
            if node.get("node_id")
        }
        node_info_by_id = {
            str(node.get("node_id")): (ev_key, str(node.get("node_type") or ""))
            for ev_key, node in aligned_nodes.items()
            if node.get("node_id")
        }

        # 结构标题表（structure.headings 优先于页级 headings）
        structure_entries: dict[str, dict[str, Any]] = {}
        structure = _get(artifact, "structure")
        if isinstance(structure, dict):
            for entry in structure.get("headings") or []:
                if isinstance(entry, dict) and entry.get("block_id"):
                    structure_entries[str(entry["block_id"])] = entry
        for page in pages:
            for entry in _get(page, "headings", []) or []:
                if isinstance(entry, dict) and entry.get("block_id"):
                    structure_entries.setdefault(str(entry["block_id"]), entry)

        # 表题块识别：无 Table 对象的表题块补一个诚实的最小 Table（rows/header 为空）
        warnings: list[str] = []
        for item in blocks:
            if not looks_like_table_caption(item["text"]):
                continue
            parsed = _caption_info(item["text"])
            if not parsed:
                continue
            number = parsed[0]
            if number in table_by_number:
                continue
            page = item["page"]
            key = f"tbl:{document_id}:{number}"
            if key in table_by_key:
                existing = table_by_key[key]
                existing.table_number = existing.table_number or number
                table_by_number = _root_table_by_number(norm_tables, table_by_key)
                continue
            channel = (
                _norm_channel(_get(item["block"], "source_channel"))
                or default_channel
            )
            table = Table(
                document_id=document_id,
                parse_artifact_id=artifact_id,
                table_key=key,
                page=page,
                table_number=number,
                table_label=f"Table {number}",
                caption=item["text"].strip(),
                caption_block_id=item["block_id"],
                caption_evidence_key=item["evidence_key"],
                bbox=None,
                header_rows=[],
                rows=[],
                raw_text=None,
                markdown=None,
                n_rows=0,
                n_cols=0,
                source_channel=channel,
                evidence_status=_table_status(channel),
                quality=None,
                parent_table_key=None,
            )
            norm_tables.append(table)
            table_by_key[key] = table
            table_by_number = _root_table_by_number(norm_tables, table_by_key)

        # 表题绑定：caption_block_id / caption_evidence_key / 同号表题块
        for table in norm_tables:
            if table.caption_block_id and table.caption_block_id in block_by_id:
                cap_item = block_by_id[table.caption_block_id]
                table.caption_evidence_key = cap_item["evidence_key"]
                if not table.caption:
                    table.caption = cap_item["text"].strip()
            if table.caption_evidence_key and not table.caption_block_id:
                for item in blocks:
                    if item["evidence_key"] == table.caption_evidence_key:
                        table.caption_block_id = item["block_id"]
                        if not table.caption:
                            table.caption = item["text"].strip()
                        break
            if not table.caption_evidence_key and table.table_number:
                candidates = [
                    item
                    for item in blocks
                    if looks_like_table_caption(item["text"])
                    and (_caption_info(item["text"]) or ("", ""))[0]
                    == table.table_number
                ]
                if candidates:
                    same_page = [c for c in candidates if c["page"] == table.page]
                    if same_page:
                        chosen = same_page[0]
                    elif (
                        not table.parent_table_key
                        or table.parent_table_key not in table_by_key
                    ):
                        chosen = sorted(
                            candidates, key=lambda c: (c["page"], c["ordinal"])
                        )[0]
                    else:
                        chosen = None
                    if chosen is not None:
                        table.caption_block_id = chosen["block_id"]
                        table.caption_evidence_key = chosen["evidence_key"]
                        if not table.caption:
                            table.caption = chosen["text"].strip()

        # 表号缺失时从表题回填（仅改自动生成的键；不覆盖已存在的表键）
        for table in norm_tables:
            if table.table_number:
                continue
            if not table.caption:
                continue
            parsed = _caption_info(table.caption)
            if not parsed:
                continue
            number = parsed[0]
            table.table_number = number
            if _is_auto_table_key(table.table_key):
                old_key = table.table_key
                new_key = f"tbl:{document_id}:{number}"
                if new_key == old_key or new_key not in table_by_key:
                    table.table_key = new_key
                    for other in norm_tables:
                        if other is not table and other.parent_table_key == old_key:
                            other.parent_table_key = new_key
            if not table.table_label:
                table.table_label = f"Table {number}"
        table_by_key = {t.table_key: t for t in norm_tables}
        for table in norm_tables:
            if table.table_number or not table.parent_table_key:
                continue
            inherited = _inherited_table_number(table, table_by_key)
            if inherited:
                table.table_number = inherited
                if not table.table_label:
                    table.table_label = f"Table {inherited}"
        table_by_number = _root_table_by_number(norm_tables, table_by_key)

        caption_binding: dict[str, Table] = {}
        tables_by_number: dict[str, list[Table]] = {}
        for table in norm_tables:
            if table.table_number:
                tables_by_number.setdefault(table.table_number, []).append(table)
        for item in blocks:
            if not looks_like_table_caption(item["text"]):
                continue
            parsed = _caption_info(item["text"])
            if not parsed:
                continue
            candidates = tables_by_number.get(parsed[0]) or []
            if not candidates:
                continue
            same_page = [t for t in candidates if t.page == item["page"]]
            if same_page:
                unbound = [
                    t
                    for t in same_page
                    if not t.caption_evidence_key
                    or t.caption_evidence_key == item["evidence_key"]
                ]
                table = (unbound or same_page)[0]
            else:
                table = table_by_number.get(parsed[0])
            if table is None:
                continue
            if (
                table.caption_evidence_key
                and table.caption_evidence_key != item["evidence_key"]
            ):
                continue
            if table.caption_block_id and table.caption_block_id != item["block_id"]:
                continue
            caption_binding[item["evidence_key"]] = table
            table.caption_block_id = item["block_id"]
            table.caption_evidence_key = item["evidence_key"]
            if not table.caption:
                table.caption = item["text"].strip()

        # 表体绑定：显式 table_key → 同页唯一表 → 同页最近表
        tables_by_page: dict[int, list[Table]] = {}
        for table in norm_tables:
            tables_by_page.setdefault(table.page, []).append(table)

        block_table: dict[str, tuple[Table, bool]] = {}
        for item in blocks:
            if item["evidence_key"] in caption_binding:
                block_table[item["evidence_key"]] = (
                    caption_binding[item["evidence_key"]],
                    True,
                )
                continue
            block = item["block"]
            raw_key = str(_get(block, "table_key") or "").strip()
            table: Table | None = None
            if raw_key:
                table = table_by_key.get(raw_key)
                if table is None:
                    number = table_number_from_key(raw_key)
                    if number:
                        table = table_by_number.get(number)
            if table is None:
                page_tables = tables_by_page.get(item["page"], [])
                block_type = str(_get(block, "block_type") or "body")
                if page_tables and (
                    block_type == "table" or looks_like_table_body(item["text"])
                ):
                    if len(page_tables) == 1:
                        table = page_tables[0]
                    else:
                        table = _nearest_table(item, page_tables, block_by_id)
            if table is not None:
                block_table[item["evidence_key"]] = (table, False)

        body_texts: dict[str, list[str]] = {}
        body_bbox: dict[str, list[float]] = {}
        for item in blocks:
            pair = block_table.get(item["evidence_key"])
            if not pair or pair[1]:
                continue
            body_texts.setdefault(pair[0].table_key, []).append(item["text"])
            bbox = _norm_bbox(_get(item["block"], "bbox"))
            if bbox is not None and pair[0].table_key not in body_bbox:
                body_bbox[pair[0].table_key] = bbox
            channel = (
                _norm_channel(_get(item["block"], "source_channel"))
                or default_channel
            )
            if (
                pair[0].source_channel == SourceChannel.LEGACY_TASK_BLOCKS.value
                and channel != SourceChannel.LEGACY_TASK_BLOCKS.value
            ):
                pair[0].source_channel = channel

        # 表对象补齐：raw_text / 有效表头（缺表头不编造；续表沿 parent 继承根表表头）
        for table in norm_tables:
            texts = body_texts.get(table.table_key, [])
            if not table.raw_text and texts:
                table.raw_text = "\n".join(texts)
            if table.bbox is None and table.table_key in body_bbox:
                table.bbox = list(body_bbox[table.table_key])
            effective_header = list(table.header_rows or [])
            if not effective_header and table.parent_table_key:
                effective_header = resolve_header_rows(table, table_by_key)
            if table.rows:
                table.n_rows = len(table.rows)
                widths = [len(row) for row in table.rows]
                widths += [len(row) for row in effective_header]
                table.n_cols = max(widths) if widths else 0
            if not table.caption:
                warnings.append(f"表 {table.table_key} 缺少表题")
            if not effective_header:
                warnings.append(f"表 {table.table_key} 缺少表头（未编造）")

        evidence_list: list[Evidence] = []
        heading_stack: list[dict[str, Any]] = []
        now = iso_utc(utc_now())

        for item in blocks:
            block = item["block"]
            block_id = item["block_id"]
            block_type = str(_get(block, "block_type") or "body")
            entry = structure_entries.get(block_id) if block_id else None
            node = aligned_nodes.get(item["evidence_key"])
            node_type = str(_get(node or {}, "node_type") or "")
            is_heading = (
                block_type in ("title", "heading")
                or entry is not None
                or node_type in ("title", "heading")
            )
            page = item["page"]
            channel = (
                _norm_channel(_get(block, "source_channel")) or default_channel
            )
            bbox = _norm_bbox(_get(block, "bbox"))
            heading_path: list[str] = []
            explicit_path = _get(block, "heading_path")
            if isinstance(explicit_path, (list, tuple)) and explicit_path:
                heading_path = [str(x) for x in explicit_path if str(x).strip()]

            if is_heading:
                heading_text = (
                    str(_get(entry or {}, "text") or "").strip()
                    or str(_get(node or {}, "text") or "").strip()
                    or item["text"].strip()
                )
                level = _heading_level(
                    heading_text,
                    _get(entry or {}, "level", None)
                    or _get(block, "level", None)
                    or _get(node or {}, "level", None),
                )
                if level is None:
                    level = heading_stack[-1]["level"] if heading_stack else 1
                if block_type == "title" or node_type == "title":
                    level = 0
                while heading_stack and heading_stack[-1]["level"] >= level:
                    heading_stack.pop()
                struct_path = _get(entry or {}, "heading_path")
                node_path = _get(node or {}, "heading_path")
                if isinstance(struct_path, (list, tuple)) and struct_path:
                    heading_path = [str(x) for x in struct_path]
                elif isinstance(node_path, (list, tuple)):
                    heading_path = [str(x) for x in node_path if str(x).strip()]
                elif not heading_path:
                    if block_type == "title" or node_type == "title":
                        heading_path = []
                    else:
                        heading_path = [
                            str(entry_["text"])
                            for entry_ in heading_stack
                            if entry_["level"] > 0
                        ] + [heading_text]
                parent_key = (
                    heading_stack[-1]["evidence_key"] if heading_stack else None
                )
                node_parent = _get(node or {}, "parent_node_id")
                if node_parent and str(node_parent) in node_ev_keys:
                    parent_key = node_ev_keys[str(node_parent)]
                heading_stack.append(
                    {
                        "level": level,
                        "text": heading_text,
                        "evidence_key": item["evidence_key"],
                    }
                )
            else:
                node_path = _get(node or {}, "heading_path")
                if isinstance(node_path, (list, tuple)) and node_path:
                    heading_path = [str(x) for x in node_path if str(x).strip()]
                elif not heading_path:
                    heading_path = [
                        str(entry_["text"])
                        for entry_ in heading_stack
                        if entry_["level"] > 0
                    ]
                parent_key = (
                    heading_stack[-1]["evidence_key"] if heading_stack else None
                )
                node_parent = _get(node or {}, "parent_node_id")
                if node_parent and str(node_parent) in node_ev_keys:
                    parent_key = node_ev_keys[str(node_parent)]
                caption_of = _get(node or {}, "caption_of_node_id")
                if caption_of and str(caption_of) in node_info_by_id:
                    target_key, target_type = node_info_by_id[str(caption_of)]
                    if target_type == "figure":
                        parent_key = target_key

            pair = block_table.get(item["evidence_key"])
            table = pair[0] if pair else None
            is_caption = pair[1] if pair else False
            table_key = table.table_key if table else None
            table_number = table.table_number if table else None
            if (
                table is not None
                and not is_caption
                and table.caption_evidence_key
            ):
                parent_key = table.caption_evidence_key

            anchor = _get(block, "markdown_anchor")
            if (
                not anchor
                and table is not None
                and table_number
                and not is_caption
                and _get(artifact, "markdown")
            ):
                anchor = f"page-{page}-table-{table_number}"
            locator = SourceLocator(
                document_id=document_id,
                parse_artifact_id=artifact_id,
                page=page,
                bbox=bbox,
                block_id=block_id,
                table_key=table_key,
                table_number=table_number,
                char_start=_opt_nonneg_int(_get(block, "char_start")),
                char_end=_opt_nonneg_int(_get(block, "char_end")),
                markdown_anchor=str(anchor) if anchor else None,
            )

            evidence_list.append(
                Evidence(
                    document_id=document_id,
                    parse_artifact_id=artifact_id,
                    evidence_key=item["evidence_key"],
                    legacy_block_id=block_id,
                    version=1,
                    page=page,
                    block_id=block_id,
                    source_channel=channel,
                    evidence_status=(
                        _vision_evidence_status(
                            _get(block, "evidence_status")
                        )
                        if channel == SourceChannel.VISION.value
                        else _status_for(
                            channel, _get(block, "evidence_status")
                        )
                    ),
                    text=item["text"],
                    translated_text=None,
                    table_key=table_key,
                    table_number=table_number,
                    parent_evidence_key=parent_key,
                    heading_path=heading_path,
                    source_locator=locator.to_dict(),
                    ordinal=item["ordinal"],
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )

        return EvidenceBuildResult(
            evidence=evidence_list, tables=norm_tables, warnings=warnings
        )


__all__ = [
    "BUILDER_NAME",
    "BUILDER_VERSION",
    "EvidenceBuilder",
    "looks_like_table_caption",
    "table_number_from_key",
]
