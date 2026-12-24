"""解耦新表落库与读取：Evidence / Table / RetrievalChunk / Revision / FTS。

- 幂等：Evidence 按 `(document_id, parse_artifact_id, evidence_key)` 去重，
  Table 按 `(parse_artifact_id, table_key)` 去重，Chunk 按
  `(parse_artifact_id, chunk_key)` 去重；
- `locked` / 用户编辑（revision>1）块重建时**不覆盖文本**，仅在上游变化时标
  `index_state="stale"` 并写 `locked_conflict:<chunk_key>`；
- Revision append-only；`retrieval_chunks_fts` 外部内容表 + 触发器与迁移脚本同构。
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from .. import models
from ..timeutil import iso_utc, utc_now
from .contracts import (
    SCHEMA_VERSIONS,
    Document,
    Evidence,
    IndexOptions,
    IndexReport,
    ParseArtifact,
    ParsePage,
    RetrievalChunk,
    SourceLocator,
    Table,
)

FTS_TABLE = "retrieval_chunks_fts"
FTS_TRIGGERS = (
    "retrieval_chunks_fts_ai",
    "retrieval_chunks_fts_ad",
    "retrieval_chunks_fts_au",
)

_SNAPSHOT_FIELDS = (
    "chunk_key",
    "chunk_type",
    "chunk_level",
    "parent_chunk_key",
    "child_chunk_keys",
    "evidence_key",
    "evidence_keys",
    "table_key",
    "table_number",
    "ordinal",
    "page",
    "text",
    "markdown",
    "heading_path",
    "header_context",
    "table_protected",
    "source_locator",
    "source_channel",
    "evidence_status",
    "editable",
    "locked",
    "revision",
    "content_hash",
    "index_state",
    "status",
)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return iso_utc(value)
    if hasattr(value, "to_dict"):
        return _jsonable(value.to_dict())
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# ORM → 契约 dataclass
# ---------------------------------------------------------------------------


def chunk_to_contract(row: models.RetrievalChunk) -> RetrievalChunk:
    return RetrievalChunk(
        document_id=row.document_id,
        parse_artifact_id=row.parse_artifact_id,
        chunk_key=row.chunk_key,
        text=row.text or "",
        chunk_id=row.chunk_id,
        schema_version=row.schema_version
        or SCHEMA_VERSIONS["retrieval_chunk"],
        chunk_type=row.chunk_type,
        chunk_level=row.chunk_level,
        parent_chunk_key=row.parent_chunk_key,
        child_chunk_keys=list(row.child_chunk_keys or []),
        evidence_key=row.evidence_key,
        evidence_keys=list(row.evidence_keys or []),
        table_key=row.table_key,
        table_number=row.table_number,
        ordinal=row.ordinal,
        page=row.page,
        markdown=row.markdown,
        heading_path=list(row.heading_path or []),
        header_context=row.header_context,
        table_protected=bool(row.table_protected),
        source_locator=dict(row.source_locator or {}),
        source_channel=row.source_channel,
        evidence_status=row.evidence_status,
        editable=bool(row.editable),
        locked=bool(row.locked),
        revision=row.revision,
        content_hash=row.content_hash or "",
        index_state=row.index_state,
        status=row.status,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def evidence_to_contract(row: models.EvidenceItem) -> Evidence:
    return Evidence(
        document_id=row.document_id,
        parse_artifact_id=row.parse_artifact_id,
        evidence_key=row.evidence_key,
        text=row.text or "",
        evidence_id=row.evidence_id,
        schema_version=row.schema_version or SCHEMA_VERSIONS["evidence"],
        legacy_block_id=row.legacy_block_id,
        version=row.version,
        supersedes_id=row.supersedes_id,
        page=row.page,
        block_id=row.block_id,
        source_channel=row.source_channel,
        evidence_status=row.evidence_status,
        translated_text=row.translated_text,
        table_key=row.table_key,
        table_number=row.table_number,
        parent_evidence_key=row.parent_evidence_key,
        heading_path=list(row.heading_path or []),
        source_locator=dict(row.source_locator or {}),
        ordinal=row.ordinal,
        status=row.status,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def table_to_contract(row: models.ParsedTable) -> Table:
    return Table(
        document_id=row.document_id,
        parse_artifact_id=row.parse_artifact_id,
        table_key=row.table_key,
        page=row.page,
        table_uid=row.table_uid,
        schema_version=row.schema_version or SCHEMA_VERSIONS["table"],
        table_number=row.table_number,
        table_label=row.table_label,
        caption=row.caption,
        caption_block_id=row.caption_block_id,
        caption_evidence_key=row.caption_evidence_key,
        bbox=list(row.bbox) if isinstance(row.bbox, list) else None,
        header_rows=[list(r) for r in (row.header_rows or [])],
        rows=[list(r) for r in (row.rows or [])],
        raw_text=row.raw_text,
        markdown=row.markdown,
        n_rows=row.n_rows,
        n_cols=row.n_cols,
        source_channel=row.source_channel,
        evidence_status=row.evidence_status,
        quality=dict(row.quality) if isinstance(row.quality, dict) else None,
        parent_table_key=row.parent_table_key,
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def document_to_contract(row: models.Document) -> Document:
    return Document(
        document_id=row.document_id,
        user_id=row.user_id,
        filename=row.filename,
        legacy_task_id=row.legacy_task_id,
        source_path=row.source_path,
        source_sha256=row.source_sha256,
        mime=row.mime,
        source_lang=row.source_lang,
        target_lang=row.target_lang,
        page_count=row.page_count,
        status=row.status,
        archived_at=iso_utc(row.archived_at),
        deleted_at=iso_utc(row.deleted_at),
        created_at=iso_utc(row.created_at),
        updated_at=iso_utc(row.updated_at),
    )


def artifact_to_contract(row: models.ParseArtifact) -> ParseArtifact:
    pages: list[ParsePage] = []
    for raw in row.pages or []:
        if isinstance(raw, dict):
            pages.append(
                ParsePage(
                    page=int(raw.get("page") or 0),
                    width=raw.get("width"),
                    height=raw.get("height"),
                    markdown=raw.get("markdown"),
                    blocks=list(raw.get("blocks") or []),
                    tables=list(raw.get("tables") or []),
                    formulas=list(raw.get("formulas") or []),
                    headings=list(raw.get("headings") or []),
                )
            )
        else:
            pages.append(raw)
    return ParseArtifact(
        document_id=row.document_id,
        parser=row.parser,
        parser_version=row.parser_version or "",
        version=row.version,
        is_current=bool(row.is_current),
        parent_artifact_id=row.parent_artifact_id,
        parse_artifact_id=row.parse_artifact_id,
        schema_version=row.schema_version or SCHEMA_VERSIONS["parse_artifact"],
        mode=row.mode,
        status=row.status,
        page_count=row.page_count,
        source_sha256=row.source_sha256,
        markdown=row.markdown,
        pages=pages,
        structure=row.structure if isinstance(row.structure, dict) else None,
        warnings=list(row.warnings or []),
        created_at=iso_utc(row.created_at),
        superseded_at=iso_utc(row.superseded_at),
    )


# ---------------------------------------------------------------------------
# FTS
# ---------------------------------------------------------------------------


def _is_sqlite(db: Session) -> bool:
    bind = db.get_bind()
    return bind is not None and bind.dialect.name == "sqlite"


def _fts_exists(db: Session) -> bool:
    if not _is_sqlite(db):
        return False
    row = db.execute(
        text(
            "SELECT 1 FROM sqlite_master "
            "WHERE type = 'table' AND name = :name"
        ),
        {"name": FTS_TABLE},
    ).first()
    return row is not None


def _fts_triggers_exist(db: Session) -> set[str]:
    if not _is_sqlite(db):
        return set()
    rows = db.execute(
        text(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' "
            "AND name IN (:a, :b, :c)"
        ),
        {
            "a": FTS_TRIGGERS[0],
            "b": FTS_TRIGGERS[1],
            "c": FTS_TRIGGERS[2],
        },
    ).fetchall()
    return {str(row[0]) for row in rows}


def ensure_retrieval_fts(db: Session) -> bool:
    """确保 `retrieval_chunks_fts` 外部内容表与触发器存在；返回是否新建。

    若 FTS 表已存在但触发器缺失（例如测试/重建过程中主表被重建导致触发器被
    级联删除），或 FTS 表刚建好而主表已有数据，则触发一次 `rebuild` 以对齐索引，
    避免旧索引残留导致 MATCH 命中已删除/旧文本。
    """
    if not _is_sqlite(db):
        return False
    created = False
    if not _fts_exists(db):
        db.execute(
            text(
                f"CREATE VIRTUAL TABLE {FTS_TABLE} USING fts5("
                "chunk_key UNINDEXED, text, markdown, "
                "content='retrieval_chunks', content_rowid='chunk_id', "
                "tokenize='trigram')"
            )
        )
        created = True
    had_triggers = _fts_triggers_exist(db)
    db.execute(
        text(
            f"CREATE TRIGGER IF NOT EXISTS {FTS_TRIGGERS[0]} "
            f"AFTER INSERT ON retrieval_chunks BEGIN "
            f"INSERT INTO {FTS_TABLE}(rowid, chunk_key, text, markdown) "
            "VALUES (new.chunk_id, new.chunk_key, new.text, new.markdown); END"
        )
    )
    db.execute(
        text(
            f"CREATE TRIGGER IF NOT EXISTS {FTS_TRIGGERS[1]} "
            f"AFTER DELETE ON retrieval_chunks BEGIN "
            f"INSERT INTO {FTS_TABLE}({FTS_TABLE}, rowid, chunk_key, text, "
            "markdown) VALUES ('delete', old.chunk_id, old.chunk_key, "
            "old.text, old.markdown); END"
        )
    )
    db.execute(
        text(
            f"CREATE TRIGGER IF NOT EXISTS {FTS_TRIGGERS[2]} "
            f"AFTER UPDATE ON retrieval_chunks BEGIN "
            f"INSERT INTO {FTS_TABLE}({FTS_TABLE}, rowid, chunk_key, text, "
            "markdown) VALUES ('delete', old.chunk_id, old.chunk_key, "
            "old.text, old.markdown); "
            f"INSERT INTO {FTS_TABLE}(rowid, chunk_key, text, markdown) "
            "VALUES (new.chunk_id, new.chunk_key, new.text, new.markdown); END"
        )
    )
    if created or len(had_triggers) < len(FTS_TRIGGERS):
        rebuild_fts(db)
    return created


def rebuild_fts(db: Session) -> None:
    if not _is_sqlite(db):
        return
    db.execute(
        text(f"INSERT INTO {FTS_TABLE}({FTS_TABLE}) VALUES ('rebuild')")
    )


# ---------------------------------------------------------------------------
# Snapshot / apply helpers
# ---------------------------------------------------------------------------


def snapshot_chunk(obj: Any) -> dict[str, Any]:
    return {
        name: _jsonable(_get(obj, name))
        for name in _SNAPSHOT_FIELDS
    }


def _chunk_matches(row: models.RetrievalChunk, chunk: RetrievalChunk) -> bool:
    pairs = [
        (row.chunk_type, chunk.chunk_type),
        (row.chunk_level, chunk.chunk_level),
        (row.parent_chunk_key, chunk.parent_chunk_key),
        (list(row.child_chunk_keys or []), list(chunk.child_chunk_keys or [])),
        (row.evidence_key, chunk.evidence_key),
        (list(row.evidence_keys or []), list(chunk.evidence_keys or [])),
        (row.table_key, chunk.table_key),
        (row.table_number, chunk.table_number),
        (row.ordinal, chunk.ordinal),
        (row.page, chunk.page),
        (row.text or "", chunk.text or ""),
        (row.markdown, chunk.markdown),
        (list(row.heading_path or []), list(chunk.heading_path or [])),
        (row.header_context, chunk.header_context),
        (bool(row.table_protected), bool(chunk.table_protected)),
        (dict(row.source_locator or {}), dict(chunk.source_locator or {})),
        (row.source_channel, chunk.source_channel),
        (row.evidence_status, chunk.evidence_status),
        (bool(row.editable), bool(chunk.editable)),
        (row.content_hash or "", chunk.content_hash or ""),
    ]
    return all(left == right for left, right in pairs)


def _apply_chunk(row: models.RetrievalChunk, chunk: RetrievalChunk) -> None:
    row.schema_version = chunk.schema_version
    row.chunk_type = chunk.chunk_type
    row.chunk_level = chunk.chunk_level
    row.parent_chunk_key = chunk.parent_chunk_key
    row.child_chunk_keys = list(chunk.child_chunk_keys or [])
    row.evidence_key = chunk.evidence_key
    row.evidence_keys = list(chunk.evidence_keys or [])
    row.table_key = chunk.table_key
    row.table_number = chunk.table_number
    row.ordinal = chunk.ordinal
    row.page = chunk.page
    row.text = chunk.text
    row.markdown = chunk.markdown
    row.heading_path = list(chunk.heading_path or [])
    row.header_context = chunk.header_context
    row.table_protected = bool(chunk.table_protected)
    row.source_locator = dict(chunk.source_locator or {})
    row.source_channel = chunk.source_channel
    row.evidence_status = chunk.evidence_status
    row.editable = bool(chunk.editable)
    row.content_hash = chunk.content_hash or _sha256(chunk.text or "")
    row.status = chunk.status


def _new_chunk_row(
    chunk: RetrievalChunk, *, document_id: int, parse_artifact_id: int, revision: int,
    now: datetime,
) -> models.RetrievalChunk:
    return models.RetrievalChunk(
        document_id=document_id,
        parse_artifact_id=parse_artifact_id,
        schema_version=chunk.schema_version,
        chunk_key=chunk.chunk_key,
        chunk_type=chunk.chunk_type,
        chunk_level=chunk.chunk_level,
        parent_chunk_key=chunk.parent_chunk_key,
        child_chunk_keys=list(chunk.child_chunk_keys or []),
        evidence_key=chunk.evidence_key,
        evidence_keys=list(chunk.evidence_keys or []),
        table_key=chunk.table_key,
        table_number=chunk.table_number,
        ordinal=chunk.ordinal,
        page=chunk.page,
        text=chunk.text,
        markdown=chunk.markdown,
        heading_path=list(chunk.heading_path or []),
        header_context=chunk.header_context,
        table_protected=bool(chunk.table_protected),
        source_locator=dict(chunk.source_locator or {}),
        source_channel=chunk.source_channel,
        evidence_status=chunk.evidence_status,
        editable=bool(chunk.editable),
        locked=bool(chunk.locked),
        revision=revision,
        content_hash=chunk.content_hash or _sha256(chunk.text or ""),
        index_state=chunk.index_state or "fresh",
        status=chunk.status,
        created_at=now,
        updated_at=now,
    )


def _max_revision(db: Session, chunk_key: str) -> int | None:
    return db.scalar(
        select(func.max(models.RetrievalChunkRevision.revision)).where(
            models.RetrievalChunkRevision.chunk_key == chunk_key
        )
    )


def _initial_revision(db: Session, chunk_key: str) -> int:
    """新块首次落库的 revision：跨 ParseArtifact 同 chunk_key 全局递增，不撞唯一键。"""
    max_rev = _max_revision(db, chunk_key)
    if max_rev is None:
        return 1
    return int(max_rev) + 1


def _next_revision(db: Session, chunk_key: str, current: int) -> int:
    """编辑/回滚/重建产生新 revision：恒大于历史最大值与当前行 revision。"""
    max_rev = _max_revision(db, chunk_key)
    return max(int(max_rev or 0), int(current or 0)) + 1


def _is_user_edited(db: Session, row: models.RetrievalChunk) -> bool:
    """当前行内容是否来自用户编辑/回滚（而非系统重建）。

    跨 ParseArtifact 重建会沿用全局 revision 编号（`revision` 可能 >1 却并非
    用户编辑），因此不能只看 `revision > 1`：取最近一次 `edit`/`rollback`
    快照，比较其 `content_hash` 是否与当前行一致。用户编辑后被上游覆盖
    （`preserve_edits=false`）的块 hash 不一致，不再视为用户编辑。
    """
    latest = db.scalar(
        select(models.RetrievalChunkRevision)
        .where(
            models.RetrievalChunkRevision.chunk_key == row.chunk_key,
            models.RetrievalChunkRevision.action.in_(("edit", "rollback")),
        )
        .order_by(models.RetrievalChunkRevision.revision.desc())
        .limit(1)
    )
    if latest is None:
        return False
    after = latest.after_json or {}
    snapshot_hash = str(after.get("content_hash") or "")
    if not snapshot_hash and "text" in after:
        snapshot_hash = _sha256(str(after.get("text") or ""))
    return snapshot_hash == (row.content_hash or "")


def _latest_revision_snapshot(
    db: Session, chunk_key: str, revision: int
) -> dict[str, Any] | None:
    row = db.scalar(
        select(models.RetrievalChunkRevision).where(
            models.RetrievalChunkRevision.chunk_key == chunk_key,
            models.RetrievalChunkRevision.revision == revision,
        )
    )
    if row is None:
        return None
    return dict(row.after_json or {})


def _find_preserved_chunk(
    db: Session,
    *,
    document_id: int,
    chunk_key: str,
    parse_artifact_id: int,
    preserve_edits: bool,
) -> models.RetrievalChunk | None:
    """跨 ParseArtifact 重建时找回被锁定/用户编辑过的同键块。"""
    stmt = (
        select(models.RetrievalChunk)
        .where(
            models.RetrievalChunk.document_id == document_id,
            models.RetrievalChunk.chunk_key == chunk_key,
            models.RetrievalChunk.parse_artifact_id != parse_artifact_id,
            models.RetrievalChunk.status == "active",
        )
        .order_by(models.RetrievalChunk.chunk_id.desc())
    )
    for row in db.scalars(stmt).all():
        if row.locked or (preserve_edits and _is_user_edited(db, row)):
            return row
    return None


def _has_upstream_conflict(
    existing: Any, chunk: RetrievalChunk
) -> bool:
    """被保护块与上游新构建内容是否存在差异（文本/结构化视图/面包屑/表头）。"""
    pairs = [
        (existing.text or "", chunk.text or ""),
        (existing.markdown, chunk.markdown),
        (list(existing.heading_path or []), list(chunk.heading_path or [])),
        (existing.header_context, chunk.header_context),
        (
            existing.content_hash or "",
            chunk.content_hash or _sha256(chunk.text or ""),
        ),
    ]
    return any(left != right for left, right in pairs)


# ---------------------------------------------------------------------------
# Evidence / Table persistence
# ---------------------------------------------------------------------------


def _evidence_matches(row: models.EvidenceItem, ev: Evidence) -> bool:
    pairs = [
        (row.text or "", ev.text or ""),
        (row.page, ev.page),
        (row.block_id, ev.block_id),
        (row.legacy_block_id, ev.legacy_block_id),
        (row.source_channel, ev.source_channel),
        (row.evidence_status, ev.evidence_status),
        (row.table_key, ev.table_key),
        (row.table_number, ev.table_number),
        (row.parent_evidence_key, ev.parent_evidence_key),
        (list(row.heading_path or []), list(ev.heading_path or [])),
        (dict(row.source_locator or {}), dict(_locator_dict(ev.source_locator))),
        (row.ordinal, ev.ordinal),
    ]
    return all(left == right for left, right in pairs)


def _locator_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, SourceLocator):
        return value.to_dict()
    if isinstance(value, dict):
        return dict(value)
    return {}


def _table_values(table: Table) -> dict[str, Any]:
    return {
        "table_number": table.table_number,
        "table_label": table.table_label,
        "caption": table.caption,
        "caption_block_id": table.caption_block_id,
        "caption_evidence_key": table.caption_evidence_key,
        "page": table.page,
        "bbox": list(table.bbox) if isinstance(table.bbox, list) else None,
        "header_rows": [list(r) for r in (table.header_rows or [])],
        "rows": [list(r) for r in (table.rows or [])],
        "raw_text": table.raw_text,
        "markdown": table.markdown,
        "n_rows": table.n_rows,
        "n_cols": table.n_cols,
        "source_channel": table.source_channel,
        "evidence_status": table.evidence_status,
        "quality": table.quality,
        "parent_table_key": table.parent_table_key,
    }


def persist_evidence(
    db: Session,
    *,
    document_id: int,
    parse_artifact_id: int,
    result: Any,
) -> dict[str, int]:
    """幂等写入 EvidenceBuilder 结果（Evidence + Table）；返回计数。"""
    counts = {
        "evidence_created": 0,
        "evidence_updated": 0,
        "evidence_skipped": 0,
        "tables_created": 0,
        "tables_updated": 0,
    }
    now = utc_now()

    for table in result.tables or []:
        values = _table_values(table)
        row = db.scalar(
            select(models.ParsedTable).where(
                models.ParsedTable.parse_artifact_id == parse_artifact_id,
                models.ParsedTable.table_key == table.table_key,
            )
        )
        if row is None:
            row = models.ParsedTable(
                document_id=document_id,
                parse_artifact_id=parse_artifact_id,
                table_key=table.table_key,
                created_at=now,
                updated_at=now,
                **values,
            )
            db.add(row)
            counts["tables_created"] += 1
        else:
            changed = False
            for key, value in values.items():
                if getattr(row, key) != value:
                    setattr(row, key, value)
                    changed = True
            if changed:
                row.updated_at = now
                counts["tables_updated"] += 1
        db.flush()
        table.table_uid = row.table_uid

    for ev in result.evidence or []:
        existing = db.scalars(
            select(models.EvidenceItem)
            .where(
                models.EvidenceItem.document_id == document_id,
                models.EvidenceItem.parse_artifact_id == parse_artifact_id,
                models.EvidenceItem.evidence_key == ev.evidence_key,
            )
            .order_by(models.EvidenceItem.version.desc())
        ).first()
        supersedes_id: int | None = None
        if existing is not None:
            if _evidence_matches(existing, ev):
                counts["evidence_skipped"] += 1
                ev.evidence_id = existing.evidence_id
                ev.version = existing.version
                continue
            new_version = existing.version + 1
            supersedes_id = existing.evidence_id
            existing.status = "archived"
            existing.updated_at = now
            counts["evidence_updated"] += 1
        else:
            latest = db.scalars(
                select(models.EvidenceItem)
                .where(
                    models.EvidenceItem.document_id == document_id,
                    models.EvidenceItem.evidence_key == ev.evidence_key,
                )
                .order_by(models.EvidenceItem.version.desc())
            ).first()
            if latest is not None:
                new_version = latest.version + 1
                supersedes_id = latest.evidence_id
            else:
                new_version = 1
            counts["evidence_created"] += 1
        row = models.EvidenceItem(
            document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            schema_version=ev.schema_version,
            evidence_key=ev.evidence_key,
            legacy_block_id=ev.legacy_block_id,
            version=new_version,
            supersedes_id=supersedes_id,
            page=ev.page,
            block_id=ev.block_id,
            source_channel=ev.source_channel,
            evidence_status=ev.evidence_status,
            text=ev.text,
            translated_text=ev.translated_text,
            table_key=ev.table_key,
            table_number=ev.table_number,
            parent_evidence_key=ev.parent_evidence_key,
            heading_path=list(ev.heading_path or []),
            source_locator=_locator_dict(ev.source_locator),
            ordinal=ev.ordinal,
            status=ev.status,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
        ev.evidence_id = row.evidence_id
        ev.version = new_version
    return counts


# ---------------------------------------------------------------------------
# Chunk persistence
# ---------------------------------------------------------------------------


def persist_chunks(
    db: Session,
    *,
    document_id: int,
    parse_artifact_id: int,
    chunks: list[RetrievalChunk],
    options: IndexOptions | None = None,
) -> IndexReport:
    """幂等落库检索块 + 修订历史 + FTS；保留 locked/用户编辑块。"""
    options = options or IndexOptions()
    report = IndexReport()
    ensure_retrieval_fts(db)
    now = utc_now()
    built_keys: list[str] = []

    for chunk in chunks or []:
        built_keys.append(chunk.chunk_key)
        existing = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.parse_artifact_id == parse_artifact_id,
                models.RetrievalChunk.chunk_key == chunk.chunk_key,
            )
        )
        if existing is None:
            revision = _initial_revision(db, chunk.chunk_key)
            row = _new_chunk_row(
                chunk,
                document_id=document_id,
                parse_artifact_id=parse_artifact_id,
                revision=revision,
                now=now,
            )
            preserved = _find_preserved_chunk(
                db,
                document_id=document_id,
                chunk_key=chunk.chunk_key,
                parse_artifact_id=parse_artifact_id,
                preserve_edits=options.preserve_edits,
            )
            if preserved is not None:
                row.text = preserved.text
                row.content_hash = preserved.content_hash or _sha256(
                    preserved.text or ""
                )
                if preserved.markdown is not None:
                    row.markdown = preserved.markdown
                row.heading_path = list(preserved.heading_path or [])
                if preserved.header_context is not None:
                    row.header_context = preserved.header_context
                row.locked = bool(preserved.locked)
                if _has_upstream_conflict(preserved, chunk):
                    row.index_state = "stale"
                    report.skipped_locked += 1
                    report.errors.append(f"locked_conflict:{chunk.chunk_key}")
            db.add(row)
            db.flush()
            before = (
                _latest_revision_snapshot(db, chunk.chunk_key, revision - 1)
                if revision > 1
                else None
            )
            db.add(
                models.RetrievalChunkRevision(
                    chunk_key=chunk.chunk_key,
                    revision=revision,
                    action="create" if revision == 1 else "rebuild",
                    before_json=before,
                    after_json=snapshot_chunk(row),
                    actor="system",
                    note="indexer",
                    created_at=now,
                )
            )
            report.created += 1
            chunk.chunk_id = row.chunk_id
            chunk.revision = revision
            report.chunks.append(chunk_to_contract(row))
            continue

        if existing.locked or (
            options.preserve_edits and _is_user_edited(db, existing)
        ):
            report.skipped_locked += 1
            if _has_upstream_conflict(existing, chunk):
                existing.index_state = "stale"
                existing.updated_at = now
                report.errors.append(f"locked_conflict:{chunk.chunk_key}")
            report.chunks.append(chunk_to_contract(existing))
            continue

        if _chunk_matches(existing, chunk):
            if existing.index_state != "fresh":
                existing.index_state = "fresh"
                existing.updated_at = now
            report.skipped_unchanged += 1
            report.chunks.append(chunk_to_contract(existing))
            continue

        before = snapshot_chunk(existing)
        new_revision = _next_revision(db, chunk.chunk_key, existing.revision)
        _apply_chunk(existing, chunk)
        existing.revision = new_revision
        existing.index_state = "fresh"
        existing.updated_at = now
        db.flush()
        db.add(
            models.RetrievalChunkRevision(
                chunk_key=chunk.chunk_key,
                revision=new_revision,
                action="rebuild",
                before_json=before,
                after_json=snapshot_chunk(existing),
                actor="system",
                note="indexer",
                created_at=now,
            )
        )
        report.updated += 1
        report.chunks.append(chunk_to_contract(existing))

    # 旧块不在本次构建里：未锁定/未用户编辑的软归档（不硬删），保留历史。
    # 覆盖同文档全部 ParseArtifact：跨版本重建时被上游移除的旧块同样软归档。
    built_set = set(built_keys)
    rows = db.scalars(
        select(models.RetrievalChunk).where(
            models.RetrievalChunk.document_id == document_id
        )
    ).all()
    for row in rows:
        if row.chunk_key in built_set:
            continue
        if row.locked or _is_user_edited(db, row):
            continue
        if row.status != "archived":
            row.status = "archived"
            row.index_state = "stale"
            row.updated_at = now

    db.flush()
    if options.rebuild_fts:
        rebuild_fts(db)
    return report


__all__ = [
    "FTS_TABLE",
    "FTS_TRIGGERS",
    "artifact_to_contract",
    "chunk_to_contract",
    "document_to_contract",
    "ensure_retrieval_fts",
    "evidence_to_contract",
    "persist_chunks",
    "persist_evidence",
    "rebuild_fts",
    "snapshot_chunk",
    "table_to_contract",
]
