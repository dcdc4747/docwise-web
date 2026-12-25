"""Indexer（解耦契约 §7 / §10）：Evidence + Table → RetrievalChunk[]。

职责：
- 段落/章节/图注/公式块 + 标题面包屑 + 父子块（section → paragraph/table →
  table_row）；
- 表格保护：整表合并为一个 `chunk_type="table"` 块（`table_protected=true`，
  不按字数硬切），必要时按行拆 `table_row` 子块并继承 `header_context`；
- 表头补齐：`header_context` 取自 Table.header_rows，文本前置表头；
- 幂等落库、修订历史、FTS 同步与 `locked` 保护由 `chunk_store` 完成。

字段契约见 `docs/contracts/decoupling-v1.md` §7（`retrieval_chunk.v1`）。
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy.orm import Session

from ..services.evidence_coverage import parse_table_caption
from ..timeutil import iso_utc, utc_now
from . import chunk_store
from .contracts import (
    SCHEMA_VERSIONS,
    SOURCE_CHANNELS,
    Evidence,
    IndexOptions,
    IndexReport,
    RetrievalChunk,
    Table,
)
from .evidence_builder import looks_like_table_caption
from .parsers.table_extractor import resolve_header_rows

INDEXER_NAME = "chunk-indexer"
INDEXER_VERSION = "chunk-indexer-1.0.0"

_LOCATOR_KEYS = (
    "document_id",
    "parse_artifact_id",
    "page",
    "bbox",
    "block_id",
    "table_key",
    "table_number",
    "char_start",
    "char_end",
    "markdown_anchor",
)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def _as_evidence(obj: Any) -> Evidence:
    if isinstance(obj, Evidence):
        return obj
    return Evidence(
        document_id=int(_get(obj, "document_id")),
        parse_artifact_id=int(_get(obj, "parse_artifact_id")),
        evidence_key=str(_get(obj, "evidence_key")),
        text=str(_get(obj, "text") or ""),
        evidence_id=_get(obj, "evidence_id"),
        schema_version=str(
            _get(obj, "schema_version") or SCHEMA_VERSIONS["evidence"]
        ),
        legacy_block_id=_get(obj, "legacy_block_id"),
        version=int(_get(obj, "version") or 1),
        supersedes_id=_get(obj, "supersedes_id"),
        page=_get(obj, "page"),
        block_id=_get(obj, "block_id"),
        source_channel=str(_get(obj, "source_channel") or "legacy-task-blocks"),
        evidence_status=str(_get(obj, "evidence_status") or "unverified"),
        translated_text=_get(obj, "translated_text"),
        table_key=_get(obj, "table_key"),
        table_number=_get(obj, "table_number"),
        parent_evidence_key=_get(obj, "parent_evidence_key"),
        heading_path=list(_get(obj, "heading_path") or []),
        source_locator=_get(obj, "source_locator"),
        ordinal=int(_get(obj, "ordinal") or 0),
        status=str(_get(obj, "status") or "active"),
        created_at=_get(obj, "created_at"),
        updated_at=_get(obj, "updated_at"),
    )


def _as_table(obj: Any) -> Table:
    if isinstance(obj, Table):
        return obj
    return chunk_store.table_to_contract(obj)


def _locator_dict(
    value: Any,
    *,
    document_id: int,
    parse_artifact_id: int,
    page: int | None,
    block_id: str | None,
    table_key: str | None,
    table_number: str | None,
) -> dict[str, Any]:
    if hasattr(value, "to_dict"):
        base = dict(value.to_dict())
    elif isinstance(value, dict):
        base = dict(value)
    else:
        base = {}
    fallback = {
        "document_id": document_id,
        "parse_artifact_id": parse_artifact_id,
        "page": page,
        "block_id": block_id,
        "table_key": table_key,
        "table_number": table_number,
    }
    out: dict[str, Any] = {}
    for key in _LOCATOR_KEYS:
        current = base.get(key)
        if current is None:
            current = fallback.get(key)
        out[key] = current
    return out


def _block_types(artifact: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    for page in _get(artifact, "pages", []) or []:
        for block in _get(page, "blocks", []) or []:
            block_id = _get(block, "block_id")
            if block_id:
                out[str(block_id)] = str(_get(block, "block_type") or "body")
    return out


def _structure_heading_ids(artifact: Any) -> set[str]:
    ids: set[str] = set()
    structure = _get(artifact, "structure")
    if isinstance(structure, dict):
        for entry in structure.get("headings") or []:
            if isinstance(entry, dict) and entry.get("block_id"):
                ids.add(str(entry["block_id"]))
    for page in _get(artifact, "pages", []) or []:
        for entry in _get(page, "headings", []) or []:
            if isinstance(entry, dict) and entry.get("block_id"):
                ids.add(str(entry["block_id"]))
    return ids


def _header_context(
    table: Table | None, tables_by_key: dict[str, Table] | None = None
) -> str | None:
    if table is None:
        return None
    rows = table.header_rows or []
    if not rows and table.parent_table_key:
        rows = resolve_header_rows(table, tables_by_key or {})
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


def _classify_evidence(
    ev: Evidence,
    *,
    table_by_key: dict[str, Table],
    block_types: dict[str, str],
    heading_ids: set[str],
) -> str:
    block_id = str(ev.legacy_block_id or ev.block_id or "")
    block_type = block_types.get(block_id, "")
    table = table_by_key.get(ev.table_key) if ev.table_key else None
    caption_ev = bool(
        table
        and (
            ev.evidence_key == table.caption_evidence_key
            or (block_id and block_id == table.caption_block_id)
        )
    )
    if caption_ev or block_type == "caption":
        return "caption"
    if block_type in ("title", "heading") or block_id in heading_ids:
        return "heading"
    if not block_type and looks_like_table_caption(ev.text) and (
        table is not None or ev.table_number is not None
    ):
        return "caption"
    if block_type == "formula":
        return "formula"
    if ev.table_key or block_type == "table":
        return "table"
    return "paragraph"


def _build_table_chunk(
    *,
    document_id: int,
    parse_artifact_id: int,
    table: Table | None,
    group: list[Evidence],
    fallback: Evidence | None,
    options: IndexOptions,
    parent_key: str | None,
    ordinal: int,
    tables_by_key: dict[str, Table] | None = None,
) -> tuple[RetrievalChunk | None, list[RetrievalChunk], str | None]:
    """构造整表保护块 + 可选 table_row 子块；返回 (表块, 行块, 警告)。"""
    header_ctx = _header_context(table, tables_by_key)
    body_parts: list[str] = []
    if table is not None:
        if table.raw_text:
            body_parts.append(table.raw_text)
        elif group:
            body_parts.extend(ev.text for ev in group)
        elif table.rows:
            body_parts.append(
                "\n".join(" | ".join(str(c) for c in row) for row in table.rows)
            )
        elif table.markdown:
            body_parts.append(table.markdown)
        elif table.caption:
            body_parts.append(table.caption)
    else:
        body_parts.extend(ev.text for ev in group)
    body_text = "\n".join(part for part in body_parts if part).strip()
    if not body_text:
        return None, [], "表格缺少可用文本，未生成检索块"
    if header_ctx and options.header_completion:
        text = (header_ctx + "\n" + body_text).strip()
    else:
        text = body_text

    table_key = table.table_key if table is not None else (
        fallback.table_key if fallback is not None else None
    )
    table_number = table.table_number if table is not None else (
        fallback.table_number if fallback is not None else None
    )
    page = table.page if table is not None else (
        group[0].page if group else (fallback.page if fallback else None)
    )
    source_ev = group[0] if group else fallback
    locator = _locator_dict(
        source_ev.source_locator if source_ev is not None else None,
        document_id=document_id,
        parse_artifact_id=parse_artifact_id,
        page=page,
        block_id=source_ev.legacy_block_id if source_ev is not None else None,
        table_key=table_key,
        table_number=table_number,
    )
    if table is not None and table.bbox and locator.get("bbox") is None:
        locator["bbox"] = list(table.bbox)
    source_channel = (
        source_ev.source_channel
        if source_ev is not None
        else (table.source_channel if table is not None else "text-layer")
    )
    if source_channel not in SOURCE_CHANNELS:
        source_channel = "text-layer"
    evidence_status = (
        source_ev.evidence_status
        if source_ev is not None
        else (table.evidence_status if table is not None else "unverified")
    )
    if (
        table is not None
        and table.source_channel == "vision"
        and evidence_status not in ("visual_only", "conflict")
        and source_ev is None
    ):
        evidence_status = "visual_only"
    heading_path = (
        list(group[0].heading_path)
        if group
        else (list(fallback.heading_path) if fallback is not None else [])
    )
    evidence_key = (
        group[0].evidence_key
        if group
        else (
            table.caption_evidence_key
            if table is not None
            else None
        )
    )
    evidence_keys = [ev.evidence_key for ev in group]
    identity = table_key or (source_ev.evidence_key if source_ev else "table")
    page_part = str(page) if page is not None else "na"
    chunk_key = (
        f"chk:{document_id}:table:{page_part}:{ordinal}:"
        f"{_short_hash(f'{document_id}|{identity}')}"
    )
    now = iso_utc(utc_now())
    table_chunk = RetrievalChunk(
        document_id=document_id,
        parse_artifact_id=parse_artifact_id,
        chunk_key=chunk_key,
        chunk_type="table",
        chunk_level="table",
        parent_chunk_key=parent_key,
        child_chunk_keys=[],
        evidence_key=evidence_key,
        evidence_keys=evidence_keys,
        table_key=table_key,
        table_number=table_number,
        ordinal=ordinal,
        page=page,
        text=text,
        markdown=table.markdown if table is not None else None,
        heading_path=heading_path,
        header_context=header_ctx,
        table_protected=bool(options.table_protection),
        source_locator=locator,
        source_channel=source_channel,
        evidence_status=evidence_status,
        editable=False,
        locked=False,
        revision=1,
        content_hash=_sha256(text),
        index_state="fresh",
        status="active",
        created_at=now,
        updated_at=now,
    )

    row_chunks: list[RetrievalChunk] = []
    if (
        table is not None
        and options.parent_child
        and options.table_protection
        and table.rows
    ):
        next_ordinal = ordinal
        for index, row in enumerate(table.rows):
            next_ordinal += 1
            row_body = " | ".join(str(cell) for cell in row)
            if header_ctx and options.header_completion:
                row_text = (header_ctx + "\n" + row_body).strip()
            else:
                row_text = row_body
            row_locator = dict(locator)
            row_page_part = str(page) if page is not None else "na"
            row_key = (
                f"chk:{document_id}:table_row:{row_page_part}:{next_ordinal}:"
                f"{_short_hash(f'{document_id}|{identity}|row:{index}')}"
            )
            row_chunks.append(
                RetrievalChunk(
                    document_id=document_id,
                    parse_artifact_id=parse_artifact_id,
                    chunk_key=row_key,
                    chunk_type="table_row",
                    chunk_level="row",
                    parent_chunk_key=chunk_key,
                    child_chunk_keys=[],
                    evidence_key=evidence_key,
                    evidence_keys=list(evidence_keys),
                    table_key=table_key,
                    table_number=table_number,
                    ordinal=next_ordinal,
                    page=page,
                    text=row_text,
                    markdown=None,
                    heading_path=list(heading_path),
                    header_context=header_ctx,
                    table_protected=True,
                    source_locator=row_locator,
                    source_channel=source_channel,
                    evidence_status=evidence_status,
                    editable=False,
                    locked=False,
                    revision=1,
                    content_hash=_sha256(row_text),
                    index_state="fresh",
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
        table_chunk.child_chunk_keys = [row.chunk_key for row in row_chunks]
    return table_chunk, row_chunks, None


def build_chunks(
    document: Any,
    artifact: Any,
    evidence: list[Any],
    tables: list[Any],
    options: IndexOptions | None = None,
) -> tuple[list[RetrievalChunk], list[str]]:
    """纯构建：返回 `(chunks, warnings)`；不写库。"""
    options = options or IndexOptions()
    document_id = int(_get(document, "document_id"))
    artifact_id = int(_get(artifact, "parse_artifact_id"))
    status = str(_get(artifact, "status", "ok") or "ok")
    if status in ("unavailable", "error"):
        return [], [f"解析产物状态为 {status}，不生成检索块"]

    tables_list = [_as_table(item) for item in (tables or [])]
    table_by_key = {table.table_key: table for table in tables_list}
    block_types = _block_types(artifact)
    heading_ids = _structure_heading_ids(artifact)

    evidence_list = [_as_evidence(item) for item in (evidence or [])]
    evidence_list = [ev for ev in evidence_list if (ev.text or "").strip()]
    evidence_list.sort(
        key=lambda ev: (ev.ordinal, ev.page or 0, ev.evidence_key)
    )

    chunks: list[RetrievalChunk] = []
    chunk_map: dict[str, RetrievalChunk] = {}
    warnings: list[str] = []
    ordinal = 0
    section_stack: list[dict[str, Any]] = []
    emitted_table_groups: set[str] = set()
    table_body_groups: dict[str, list[Evidence]] = {}
    kinds: dict[str, str] = {}
    for ev in evidence_list:
        kind = _classify_evidence(
            ev,
            table_by_key=table_by_key,
            block_types=block_types,
            heading_ids=heading_ids,
        )
        kinds[ev.evidence_key] = kind
        if kind == "table":
            group_key = ev.table_key or ev.evidence_key
            table_body_groups.setdefault(group_key, []).append(ev)

    def next_ordinal() -> int:
        nonlocal ordinal
        ordinal += 1
        return ordinal

    def register_parent(parent_key: str | None, child: RetrievalChunk) -> None:
        if not parent_key:
            return
        parent = chunk_map.get(parent_key)
        if parent is not None and child.chunk_key not in parent.child_chunk_keys:
            parent.child_chunk_keys.append(child.chunk_key)

    def make_evidence_key(ev: Evidence, chunk_type: str, page: int | None,
                          ord_: int) -> str:
        page_part = str(page) if page is not None else "na"
        identity = ev.legacy_block_id or ev.evidence_key
        return (
            f"chk:{document_id}:{chunk_type}:{page_part}:{ord_}:"
            f"{_short_hash(f'{document_id}|{identity}')}"
        )

    def heading_path_of(ev: Evidence) -> list[str]:
        if not options.heading_breadcrumbs:
            return []
        return list(ev.heading_path or [])

    def make_simple_chunk(
        ev: Evidence, chunk_type: str, parent_key: str | None, ord_: int
    ) -> RetrievalChunk:
        page = ev.page
        now = iso_utc(utc_now())
        text = ev.text or ""
        table_key = ev.table_key
        table_number = ev.table_number
        if chunk_type == "caption":
            table = table_by_key.get(table_key) if table_key else None
            if table is not None:
                table_key = table.table_key
                table_number = table.table_number or table_number
            if not table_number:
                parsed = parse_table_caption(text)
                if parsed:
                    table_number = parsed[0]
                    table_key = table_key or f"tbl:{document_id}:{table_number}"
        locator = _locator_dict(
            ev.source_locator,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            page=page,
            block_id=ev.legacy_block_id,
            table_key=table_key,
            table_number=table_number,
        )
        source_channel = ev.source_channel
        if source_channel not in SOURCE_CHANNELS:
            source_channel = "text-layer"
        return RetrievalChunk(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            chunk_key=make_evidence_key(ev, chunk_type, page, ord_),
            chunk_type=chunk_type,
            chunk_level="paragraph",
            parent_chunk_key=parent_key,
            child_chunk_keys=[],
            evidence_key=ev.evidence_key,
            evidence_keys=[ev.evidence_key],
            table_key=table_key,
            table_number=table_number,
            ordinal=ord_,
            page=page,
            text=text,
            markdown=None,
            heading_path=heading_path_of(ev),
            header_context=None,
            table_protected=False,
            source_locator=locator,
            source_channel=source_channel,
            evidence_status=ev.evidence_status,
            editable=True,
            locked=False,
            revision=1,
            content_hash=_sha256(text),
            index_state="fresh",
            status="active",
            created_at=now,
            updated_at=now,
        )

    for ev in evidence_list:
        kind = kinds.get(ev.evidence_key, "paragraph")
        if kind == "table":
            group_key = ev.table_key or ev.evidence_key
            if group_key in emitted_table_groups:
                continue
            emitted_table_groups.add(group_key)
            group = table_body_groups.get(group_key, [])
            table = table_by_key.get(ev.table_key) if ev.table_key else None
            parent_key = (
                section_stack[-1]["key"]
                if options.parent_child and section_stack
                else None
            )
            ord_ = next_ordinal()
            table_chunk, row_chunks, warning = _build_table_chunk(
                document_id=document_id,
                parse_artifact_id=artifact_id,
                table=table,
                group=group,
                fallback=ev,
                options=options,
                parent_key=parent_key,
                ordinal=ord_,
                tables_by_key=table_by_key,
            )
            if warning:
                warnings.append(warning)
            if table_chunk is not None:
                chunks.append(table_chunk)
                chunk_map[table_chunk.chunk_key] = table_chunk
                register_parent(parent_key, table_chunk)
                for row_chunk in row_chunks:
                    chunks.append(row_chunk)
                    chunk_map[row_chunk.chunk_key] = row_chunk
            continue

        if kind == "heading":
            block_id = str(ev.legacy_block_id or ev.block_id or "")
            block_type = block_types.get(block_id, "")
            level = 0 if block_type == "title" else max(
                1, len(ev.heading_path or []) or 1
            )
            if options.parent_child:
                while section_stack and section_stack[-1]["level"] >= level:
                    section_stack.pop()
                parent_key = section_stack[-1]["key"] if section_stack else None
            else:
                parent_key = None
            ord_ = next_ordinal()
            page = ev.page
            now = iso_utc(utc_now())
            text = ev.text or ""
            locator = _locator_dict(
                ev.source_locator,
                document_id=document_id,
                parse_artifact_id=artifact_id,
                page=page,
                block_id=ev.legacy_block_id,
                table_key=None,
                table_number=None,
            )
            source_channel = ev.source_channel
            if source_channel not in SOURCE_CHANNELS:
                source_channel = "text-layer"
            chunk = RetrievalChunk(
                document_id=document_id,
                parse_artifact_id=artifact_id,
                chunk_key=make_evidence_key(ev, "section", page, ord_),
                chunk_type="section",
                chunk_level="document" if block_type == "title" else "section",
                parent_chunk_key=parent_key,
                child_chunk_keys=[],
                evidence_key=ev.evidence_key,
                evidence_keys=[ev.evidence_key],
                table_key=None,
                table_number=None,
                ordinal=ord_,
                page=page,
                text=text,
                markdown=None,
                heading_path=heading_path_of(ev),
                header_context=None,
                table_protected=False,
                source_locator=locator,
                source_channel=source_channel,
                evidence_status=ev.evidence_status,
                editable=True,
                locked=False,
                revision=1,
                content_hash=_sha256(text),
                index_state="fresh",
                status="active",
                created_at=now,
                updated_at=now,
            )
            chunks.append(chunk)
            chunk_map[chunk.chunk_key] = chunk
            register_parent(parent_key, chunk)
            if options.parent_child:
                section_stack.append({"level": level, "key": chunk.chunk_key})
            continue

        chunk_type = kind if kind in ("caption", "formula") else "paragraph"
        parent_key = (
            section_stack[-1]["key"]
            if options.parent_child and section_stack
            else None
        )
        ord_ = next_ordinal()
        chunk = make_simple_chunk(ev, chunk_type, parent_key, ord_)
        chunks.append(chunk)
        chunk_map[chunk.chunk_key] = chunk
        register_parent(parent_key, chunk)

    # 没有表体 Evidence 的 Table（结构化解析产物）也要生成整表保护块
    remaining_tables = [
        table
        for table in tables_list
        if table.table_key not in emitted_table_groups
    ]
    for table in sorted(remaining_tables, key=lambda t: (t.page, t.table_key)):
        ord_ = next_ordinal()
        table_chunk, row_chunks, warning = _build_table_chunk(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            table=table,
            group=[],
            fallback=None,
            options=options,
            parent_key=None,
            ordinal=ord_,
            tables_by_key=table_by_key,
        )
        if warning:
            warnings.append(warning)
        if table_chunk is not None:
            chunks.append(table_chunk)
            chunk_map[table_chunk.chunk_key] = table_chunk
            for row_chunk in row_chunks:
                chunks.append(row_chunk)
                chunk_map[row_chunk.chunk_key] = row_chunk

    return chunks, warnings


class Indexer:
    """Indexer 协议实现；`db` 为空时只做纯构建，不落库。"""

    name = INDEXER_NAME
    version = INDEXER_VERSION

    def __init__(self, db: Session | None = None) -> None:
        self.db = db

    def index(
        self,
        document: Any,
        artifact: Any,
        evidence: list[Any],
        tables: list[Any],
        options: IndexOptions | None = None,
    ) -> IndexReport:
        options = options or IndexOptions()
        document_id = int(_get(document, "document_id"))
        artifact_id = int(_get(artifact, "parse_artifact_id"))
        chunks, warnings = build_chunks(
            document, artifact, evidence, tables, options
        )
        if self.db is None:
            return IndexReport(
                created=len(chunks),
                chunks=chunks,
                errors=list(warnings) if not chunks else [],
            )
        if not chunks:
            return IndexReport(errors=list(warnings))
        report = chunk_store.persist_chunks(
            self.db,
            document_id=document_id,
            parse_artifact_id=artifact_id,
            chunks=chunks,
            options=options,
        )
        return report


__all__ = [
    "INDEXER_NAME",
    "INDEXER_VERSION",
    "Indexer",
    "build_chunks",
]
