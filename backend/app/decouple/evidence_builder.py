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
    table_header_of,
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

BUILDER_NAME = "evidence-builder"
BUILDER_VERSION = "evidence-builder-1.0.0"

_TABLE_KEY_NUM_RE = re.compile(r"^tbl:\d+:(?P<num>.+)$")
_AUTO_TABLE_KEY_RE = re.compile(r"^tbl:\d+:p\d+:\d+$")
_TABLE_CAP_TAIL_RE = re.compile(
    r"^\s*(?:table|tab\.?|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_HEADING_NUM_RE = re.compile(r"^(\d+(?:\.\d+)*)[.、)．]?\s+\S")
_HEADING_LETTER_RE = re.compile(r"^[A-Za-z][.)．]\s+\S")
_CJK_NUM_RE = re.compile(r"^[一二三四五六七八九十]+[、.．]\s*\S")
_CJK_PAREN_RE = re.compile(r"^[（(]\s*[一二三四五六七八九十\d]+\s*[）)]\s*\S")

_CAPTION_SEPS = ".．:：,，、)]）】-—–"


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
        "legacy-task-blocks": SourceChannel.LEGACY_TASK_BLOCKS.value,
    }
    if parser in mapping:
        return mapping[parser]
    if mode in ("text-layer", "structured"):
        return SourceChannel.TEXT_LAYER.value
    return SourceChannel.LEGACY_TASK_BLOCKS.value


def _status_for(channel: str) -> str:
    if channel == SourceChannel.OCR.value:
        return EvidenceStatus.OCR_UNVERIFIED.value
    return EvidenceStatus.UNVERIFIED.value


def looks_like_table_caption(text: str | None) -> bool:
    """表题行判定：`Table E.5: ...` / `表 1 ...`；排除正文 `Table 2 shows ...`。"""
    parsed = parse_table_caption(text)
    if not parsed:
        return False
    raw = unicodedata.normalize("NFKC", text or "").strip()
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
    level = _as_int(explicit)
    if level is not None and level >= 1:
        return level
    raw = (text or "").strip()
    match = _HEADING_NUM_RE.match(raw)
    if match:
        return match.group(1).count(".") + 1
    if _CJK_PAREN_RE.match(raw):
        return 2
    if _CJK_NUM_RE.match(raw):
        return 1
    if _HEADING_LETTER_RE.match(raw):
        return 1
    return None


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
            table_number=obj.table_number,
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
        number = normalize_table_id(_get(obj, "table_number")) or None
        key = str(_get(obj, "table_key") or "").strip()
        page = _as_int(_get(obj, "page")) or 1
        if not number and key:
            match = _TABLE_KEY_NUM_RE.match(key)
            if match and not re.match(r"^p\d+$", match.group("num")):
                number = normalize_table_id(match.group("num"))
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
        status = str(_get(obj, "evidence_status") or "")
        if status not in EVIDENCE_STATUSES:
            status = EvidenceStatus.UNVERIFIED.value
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
    if not table.table_label and table.table_number:
        table.table_label = f"Table {table.table_number}"
    if table.source_channel not in SOURCE_CHANNELS:
        table.source_channel = default_channel
    if table.evidence_status not in EVIDENCE_STATUSES:
        table.evidence_status = EvidenceStatus.UNVERIFIED.value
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
        table_by_number: dict[str, Table] = {
            t.table_number: t for t in norm_tables if t.table_number
        }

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
            parsed = parse_table_caption(item["text"])
            if not parsed:
                continue
            number = parsed[0]
            if number in table_by_number:
                continue
            page = item["page"]
            key = f"tbl:{document_id}:{number}"
            if key in table_by_key:
                table_by_key[key].table_number = number
                table_by_number[number] = table_by_key[key]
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
                evidence_status=_status_for(channel),
                quality=None,
                parent_table_key=None,
            )
            norm_tables.append(table)
            table_by_key[key] = table
            table_by_number[number] = table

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
                    and (parse_table_caption(item["text"]) or ("", ""))[0]
                    == table.table_number
                ]
                if candidates:
                    same_page = [c for c in candidates if c["page"] == table.page]
                    chosen = (same_page or candidates)[0]
                    table.caption_block_id = chosen["block_id"]
                    table.caption_evidence_key = chosen["evidence_key"]
                    if not table.caption:
                        table.caption = chosen["text"].strip()

        # 表号缺失时从表题回填（仅改自动生成的键）
        for table in norm_tables:
            if table.table_number:
                continue
            if not table.caption:
                continue
            parsed = parse_table_caption(table.caption)
            if not parsed:
                continue
            table.table_number = parsed[0]
            if _AUTO_TABLE_KEY_RE.match(table.table_key):
                table.table_key = f"tbl:{document_id}:{table.table_number}"
            if not table.table_label:
                table.table_label = f"Table {table.table_number}"
            table_by_number[table.table_number] = table
        table_by_key = {t.table_key: t for t in norm_tables}

        caption_binding: dict[str, Table] = {}
        for item in blocks:
            if not looks_like_table_caption(item["text"]):
                continue
            parsed = parse_table_caption(item["text"])
            if not parsed:
                continue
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
                    match = _TABLE_KEY_NUM_RE.match(raw_key)
                    if match:
                        table = table_by_number.get(
                            normalize_table_id(match.group("num"))
                        )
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

        # 表对象补齐：raw_text / 表头（仅在表体像表体时从文本推导，不编造结构）
        for table in norm_tables:
            texts = body_texts.get(table.table_key, [])
            if not table.raw_text and texts:
                table.raw_text = "\n".join(texts)
            if table.bbox is None and table.table_key in body_bbox:
                table.bbox = list(body_bbox[table.table_key])
            if not table.header_rows:
                header_source = None
                for candidate in texts:
                    if looks_like_table_body(candidate):
                        header_source = candidate
                        break
                if header_source is None and table.raw_text:
                    if looks_like_table_body(table.raw_text):
                        header_source = table.raw_text
                if header_source:
                    header_text = table_header_of(header_source)
                    if header_text:
                        table.header_rows = [header_text.split()]
            if table.rows:
                table.n_rows = len(table.rows)
                widths = [len(row) for row in table.rows]
                widths += [len(row) for row in table.header_rows]
                table.n_cols = max(widths) if widths else 0
            if not table.caption:
                warnings.append(f"表 {table.table_key} 缺少表题")
            if not table.header_rows:
                warnings.append(f"表 {table.table_key} 缺少表头（未编造）")

        evidence_list: list[Evidence] = []
        heading_stack: list[dict[str, Any]] = []
        now = iso_utc(utc_now())

        for item in blocks:
            block = item["block"]
            block_id = item["block_id"]
            block_type = str(_get(block, "block_type") or "body")
            entry = structure_entries.get(block_id) if block_id else None
            is_heading = block_type in ("title", "heading") or entry is not None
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
                    or item["text"].strip()
                )
                level = _heading_level(
                    heading_text,
                    _get(entry or {}, "level", None)
                    or _get(block, "level", None),
                )
                if level is None:
                    level = heading_stack[-1]["level"] if heading_stack else 1
                if block_type == "title":
                    level = 0
                while heading_stack and heading_stack[-1]["level"] >= level:
                    heading_stack.pop()
                struct_path = _get(entry or {}, "heading_path")
                if isinstance(struct_path, (list, tuple)) and struct_path:
                    heading_path = [str(x) for x in struct_path]
                elif not heading_path:
                    if block_type == "title":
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
                heading_stack.append(
                    {
                        "level": level,
                        "text": heading_text,
                        "evidence_key": item["evidence_key"],
                    }
                )
            else:
                if not heading_path:
                    heading_path = [
                        str(entry_["text"])
                        for entry_ in heading_stack
                        if entry_["level"] > 0
                    ]
                parent_key = (
                    heading_stack[-1]["evidence_key"] if heading_stack else None
                )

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
                    evidence_status=_status_for(channel),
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
]
