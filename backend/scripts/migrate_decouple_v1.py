"""解耦重构 v1 迁移脚本（阶段 W1-A1）。

默认 dry-run（只打印计划，不写库）；``--apply`` 才建新表/FTS 并把旧
``tasks/task_blocks`` 迁移到新表；``--rollback --apply`` 删除新表/FTS/标记。
写前自动 ``VACUUM INTO`` 备份；幂等；**不修改旧表任何数据/结构**。

用法（在 backend/ 下）：
    python scripts/migrate_decouple_v1.py                 # dry-run
    python scripts/migrate_decouple_v1.py --apply         # 建表 + 迁移
    python scripts/migrate_decouple_v1.py --rollback      # 预览回滚
    python scripts/migrate_decouple_v1.py --rollback --apply
    python scripts/migrate_decouple_v1.py --database-url sqlite:///... --apply
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, inspect, select, text
from sqlalchemy.orm import Session

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import models  # noqa: E402,F401  (注册全部 ORM 表)
from app.config import settings  # noqa: E402
from app.db import Base  # noqa: E402
from app.engine import is_native_pair  # noqa: E402
from app.services.evidence_coverage import (  # noqa: E402
    normalize_table_id,
    parse_table_caption,
)
from app.timeutil import utc_now  # noqa: E402

MARKER = "decouple_v1_20261225"
NEW_TABLES: tuple[str, ...] = (
    "documents",
    "parse_artifacts",
    "tables",
    "evidence_items",
    "retrieval_chunks",
    "retrieval_chunk_revisions",
    "translation_jobs",
    "translation_artifacts",
    "translation_bindings",
)
FTS_TABLE = "retrieval_chunks_fts"
FTS_TRIGGERS = (
    "retrieval_chunks_fts_ai",
    "retrieval_chunks_fts_ad",
    "retrieval_chunks_fts_au",
)
_BLOCK_ID_RE = re.compile(r"^p(\d+)_b\d+$")


@dataclass
class Plan:
    database: str
    marker_done: bool = False
    missing_tables: list[str] = field(default_factory=list)
    missing_fts: bool = False
    counts: dict[str, int] = field(default_factory=dict)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    drop_tables: list[str] = field(default_factory=list)

    def is_noop(self) -> bool:
        return not (self.missing_tables or self.missing_fts)


def connect(database_url: str | None = None) -> Engine:
    return create_engine(database_url or settings.database_url)


def _sqlite_file(database_url: str) -> Path | None:
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return None
    raw = database_url[len(prefix):]
    if not raw or raw == ":memory:":
        return None
    path = Path(raw)
    return path if path.is_absolute() else (BACKEND_DIR / path).resolve()


def backup_sqlite(database_url: str, out_dir: str | None = None) -> str | None:
    source = _sqlite_file(database_url)
    if source is None or not source.exists():
        return None
    target_dir = Path(out_dir) if out_dir else (source.parent / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = target_dir / f"docwise-decouple-{stamp}.db"
    suffix = 1
    while target.exists():
        target = target_dir / f"docwise-decouple-{stamp}-{suffix}.db"
        suffix += 1
    con = sqlite3.connect(str(source))
    try:
        escaped = str(target).replace("'", "''")
        con.execute(f"VACUUM INTO '{escaped}'")
    finally:
        con.close()
    check = sqlite3.connect(str(target))
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        check.close()
    if integrity != "ok":
        target.unlink(missing_ok=True)
        raise SystemExit(f"备份校验失败（integrity={integrity}）")
    return str(target)


def _marker_done(conn, marker: str = MARKER) -> bool:
    if not inspect(conn).has_table("_migration_marker"):
        return False
    row = conn.execute(
        text("SELECT 1 FROM _migration_marker WHERE name = :name"), {"name": marker}
    ).first()
    return row is not None


def _write_marker(conn) -> None:
    conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS _migration_marker "
            "(name TEXT PRIMARY KEY, done_at TEXT)"
        )
    )
    conn.execute(
        text("INSERT OR REPLACE INTO _migration_marker(name, done_at) VALUES (:n, :d)"),
        {"n": MARKER, "d": utc_now().isoformat(timespec="seconds")},
    )


def _fts_exists(conn) -> bool:
    return inspect(conn).has_table(FTS_TABLE)


def _counts(conn) -> dict[str, int]:
    tables = set(inspect(conn).get_table_names())
    out: dict[str, int] = {
        "tasks": 0,
        "documents_est": 0,
        "parse_artifacts_est": 0,
        "evidence_est": 0,
        "chunks_est": 0,
        "tables_est": 0,
        "translation_jobs_est": 0,
        "translation_bindings_est": 0,
    }
    if "tasks" in tables:
        out["tasks"] = conn.execute(text("SELECT COUNT(*) FROM tasks")).scalar_one()
        out["documents_est"] = conn.execute(
            text("SELECT COUNT(*) FROM tasks WHERE user_id IS NOT NULL")
        ).scalar_one()
        out["parse_artifacts_est"] = conn.execute(
            text(
                "SELECT COUNT(*) FROM tasks WHERE user_id IS NOT NULL "
                "AND status = 'completed'"
            )
        ).scalar_one()
        out["translation_jobs_est"] = out["documents_est"]
        if "task_blocks" in tables:
            out["evidence_est"] = conn.execute(
                text(
                    "SELECT COUNT(*) FROM task_blocks tb "
                    "JOIN tasks t ON t.id = tb.task_id "
                    "WHERE t.user_id IS NOT NULL AND t.status = 'completed'"
                )
            ).scalar_one()
            out["chunks_est"] = out["evidence_est"]
            out["translation_bindings_est"] = conn.execute(
                text(
                    "SELECT COUNT(*) FROM task_blocks tb "
                    "JOIN tasks t ON t.id = tb.task_id "
                    "WHERE t.user_id IS NOT NULL AND t.status = 'completed' "
                    "AND tb.translated IS NOT NULL AND TRIM(tb.translated) != ''"
                )
            ).scalar_one()
            out["tables_est"] = conn.execute(
                text(
                    "SELECT COUNT(DISTINCT t.id || ':' || "
                    "json_extract(tb.layout, '$.table_id')) "
                    "FROM task_blocks tb JOIN tasks t ON t.id = tb.task_id "
                    "WHERE t.user_id IS NOT NULL AND t.status = 'completed' "
                    "AND json_extract(tb.layout, '$.table_id') IS NOT NULL"
                )
            ).scalar_one()
    return out


def plan(conn, database: str = "") -> Plan:
    existing = set(inspect(conn).get_table_names())
    result = Plan(
        database=database,
        marker_done=_marker_done(conn),
        missing_tables=[name for name in NEW_TABLES if name not in existing],
        missing_fts=not _fts_exists(conn),
        counts=_counts(conn),
        drop_tables=[name for name in NEW_TABLES if name in existing],
    )
    return result


def _create_tables(conn, names: list[str]) -> None:
    wanted = set(names)
    for table in Base.metadata.sorted_tables:
        if table.name in wanted:
            table.create(bind=conn, checkfirst=True)


def ensure_decouple_fts(conn) -> None:
    for name in FTS_TRIGGERS:
        conn.execute(text(f"DROP TRIGGER IF EXISTS {name}"))
    conn.execute(text(f"DROP TABLE IF EXISTS {FTS_TABLE}"))
    conn.execute(
        text(
            "CREATE VIRTUAL TABLE retrieval_chunks_fts USING fts5("
            "chunk_key UNINDEXED, text, markdown, "
            "content='retrieval_chunks', content_rowid='chunk_id', "
            "tokenize='trigram')"
        )
    )
    conn.execute(
        text(
            "CREATE TRIGGER retrieval_chunks_fts_ai AFTER INSERT ON "
            "retrieval_chunks BEGIN "
            "INSERT INTO retrieval_chunks_fts(rowid, chunk_key, text, markdown) "
            "VALUES (new.chunk_id, new.chunk_key, new.text, new.markdown); END"
        )
    )
    conn.execute(
        text(
            "CREATE TRIGGER retrieval_chunks_fts_ad AFTER DELETE ON "
            "retrieval_chunks BEGIN "
            "INSERT INTO retrieval_chunks_fts(retrieval_chunks_fts, rowid, "
            "chunk_key, text, markdown) "
            "VALUES ('delete', old.chunk_id, old.chunk_key, old.text, "
            "old.markdown); END"
        )
    )
    conn.execute(
        text(
            "CREATE TRIGGER retrieval_chunks_fts_au AFTER UPDATE ON "
            "retrieval_chunks BEGIN "
            "INSERT INTO retrieval_chunks_fts(retrieval_chunks_fts, rowid, "
            "chunk_key, text, markdown) "
            "VALUES ('delete', old.chunk_id, old.chunk_key, old.text, "
            "old.markdown); "
            "INSERT INTO retrieval_chunks_fts(rowid, chunk_key, text, markdown) "
            "VALUES (new.chunk_id, new.chunk_key, new.text, new.markdown); END"
        )
    )
    conn.execute(
        text(
            "INSERT INTO retrieval_chunks_fts(retrieval_chunks_fts) "
            "VALUES ('rebuild')"
        )
    )


def _page_of(block_id: str, layout: dict | None) -> int | None:
    match = _BLOCK_ID_RE.match(block_id or "")
    if match:
        return int(match.group(1)) + 1
    if isinstance(layout, dict):
        page = layout.get("page")
        if isinstance(page, int) and page >= 1:
            return page
    return None


def _bbox_of(layout: dict | None) -> list[float] | None:
    if not isinstance(layout, dict):
        return None
    if isinstance(layout.get("bbox"), list) and len(layout["bbox"]) == 4:
        return [float(x) for x in layout["bbox"]]
    coords = [layout.get(k) for k in ("x0", "y0", "x1", "y1")]
    if all(isinstance(v, (int, float)) for v in coords):
        return [float(v) for v in coords]
    return None


def _source_channel(task, layout: dict | None) -> str:
    if isinstance(layout, dict):
        raw = layout.get("source")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    if (task.text_source or "").strip().lower() == "ocr":
        return "ocr"
    if is_native_pair(task.source_lang, task.target_lang):
        return "text-layer"
    return "engine"


def _evidence_status(channel: str) -> str:
    return "ocr_unverified" if channel == "ocr" else "unverified"


def _short_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:8]


def _chunk_key(
    document_id: int, chunk_type: str, page: int | None, ordinal: int, block_id: str
) -> str:
    page_part = str(page) if page is not None else "na"
    return (
        f"chk:{document_id}:{chunk_type}:{page_part}:{ordinal}:"
        f"{_short_hash(f'{document_id}|{block_id}')}"
    )


def _migrate_task(session: Session, task, blocks: list, counts: dict) -> None:
    existing_doc = session.scalar(
        select(models.Document).where(models.Document.legacy_task_id == task.id)
    )
    if existing_doc is not None:
        counts["documents_skipped_existing"] += 1
        return
    status = "active"
    if task.deleted_at is not None:
        status = "trashed"
    elif task.archived_at is not None:
        status = "archived"
    doc = models.Document(
        legacy_task_id=task.id,
        user_id=task.user_id,
        filename=task.filename,
        source_path=task.original_path,
        source_sha256=None,
        mime="application/pdf",
        source_lang=task.source_lang or "en",
        target_lang=task.target_lang or "zh",
        page_count=None,
        status=status,
        archived_at=task.archived_at,
        deleted_at=task.deleted_at,
        created_at=task.created_at or utc_now(),
        updated_at=task.updated_at or utc_now(),
    )
    session.add(doc)
    session.flush()
    counts["documents"] += 1

    job = models.TranslationJob(
        document_id=doc.document_id,
        legacy_task_id=task.id,
        tier=task.tier or "fast",
        source_lang=task.source_lang or "en",
        target_lang=task.target_lang or "zh",
        engine="legacy-worker",
        status=task.status or "pending",
        progress=float(task.progress or 0.0),
        error=task.error_message,
        created_at=task.created_at or utc_now(),
        started_at=task.started_at,
        finished_at=task.finished_at,
    )
    session.add(job)
    session.flush()
    counts["translation_jobs"] += 1
    art = models.TranslationArtifact(
        translation_job_id=job.translation_job_id,
        document_id=doc.document_id,
        translated_path=task.translated_path,
        dual_path=task.dual_translated_path,
        created_at=task.finished_at or task.created_at or utc_now(),
    )
    session.add(art)
    session.flush()
    counts["translation_artifacts"] += 1

    if task.status != "completed":
        counts["tasks_skipped_non_completed"] += 1
        return

    # ---- ParseArtifact ----
    page_max = 0
    page_map: dict[int, list[dict[str, Any]]] = {}
    table_groups: dict[str, dict[str, Any]] = {}
    caption_map: dict[str, dict[str, Any]] = {}
    for block in blocks:
        layout = block.layout if isinstance(block.layout, dict) else {}
        page = _page_of(block.block_id, layout)
        if page is not None:
            page_max = max(page_max, page)
        parsed_caption = parse_table_caption(block.text)
        if parsed_caption:
            caption_map.setdefault(
                parsed_caption[0],
                {
                    "block_id": block.block_id,
                    "caption": parsed_caption[1],
                    "page": page,
                },
            )
        table_number = None
        if layout.get("table_id"):
            table_number = normalize_table_id(str(layout["table_id"]))
            group = table_groups.setdefault(
                table_number,
                {
                    "page": page or 1,
                    "texts": [],
                    "bbox": _bbox_of(layout),
                    "header": layout.get("table_header") or "",
                    "channel": _source_channel(task, layout),
                },
            )
            if group["page"] == 1 and page:
                group["page"] = page
            if block.text:
                group["texts"].append(block.text)
            if not group["header"] and layout.get("table_header"):
                group["header"] = layout["table_header"]
        table_key = f"tbl:{doc.document_id}:{table_number}" if table_number else None
        channel = _source_channel(task, layout)
        if page is not None:
            page_map.setdefault(page, []).append(
                {
                    "block_id": block.block_id,
                    "text": block.text or "",
                    "bbox": _bbox_of(layout),
                    "block_type": (
                        "table"
                        if table_key
                        else ("caption" if parsed_caption else "body")
                    ),
                    "source_channel": channel,
                    "table_key": table_key,
                    "heading_path": [],
                }
            )

    artifact = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parent_artifact_id=None,
        parser="legacy-task-blocks",
        parser_version="legacy-task-blocks-1.0.0",
        mode=(
            task.text_source
            if task.text_source in ("text-layer", "ocr")
            else "legacy"
        ),
        status="ok",
        page_count=page_max,
        source_sha256=None,
        markdown=None,
        pages=[
            {
                "page": page,
                "width": None,
                "height": None,
                "markdown": None,
                "blocks": page_map[page],
                "tables": sorted(
                    {b["table_key"] for b in page_map[page] if b.get("table_key")}
                ),
                "formulas": [],
                "headings": [],
            }
            for page in sorted(page_map)
        ],
        structure=task.structure if isinstance(task.structure, dict) else None,
        warnings=["legacy-migration"],
        created_at=utc_now(),
    )
    session.add(artifact)
    session.flush()
    counts["parse_artifacts"] += 1
    doc.page_count = page_max or None

    # ---- Tables ----
    table_key_by_number: dict[str, str] = {}
    for number, group in sorted(table_groups.items()):
        table_key = f"tbl:{doc.document_id}:{number}"
        table_key_by_number[number] = table_key
        caption_info = caption_map.get(number) or {}
        header_text = (group.get("header") or "").strip()
        header_rows = [header_text.split()] if header_text else []
        table = models.ParsedTable(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            table_key=table_key,
            table_number=number,
            table_label=f"Table {number}",
            caption=caption_info.get("caption"),
            caption_block_id=caption_info.get("block_id"),
            caption_evidence_key=(
                f"ev:{doc.document_id}:{caption_info['block_id']}"
                if caption_info.get("block_id")
                else None
            ),
            page=group.get("page") or 1,
            bbox=group.get("bbox"),
            header_rows=header_rows,
            rows=[],
            raw_text="\n".join(group["texts"]) or None,
            markdown=None,
            n_rows=0,
            n_cols=0,
            source_channel=group.get("channel") or "text-layer-backfill",
            evidence_status="unverified",
            quality={
                "trust": "legacy_unstructured",
                "issues": ["legacy-no-cell-structure"],
            },
            parent_table_key=None,
        )
        session.add(table)
        counts["tables"] += 1

    # ---- Evidence + RetrievalChunk + Revision + TranslationBinding ----
    ordinal = 0
    for block in blocks:
        ordinal += 1
        layout = block.layout if isinstance(block.layout, dict) else {}
        page = _page_of(block.block_id, layout)
        channel = _source_channel(task, layout)
        table_number = None
        table_key = None
        if layout.get("table_id"):
            table_number = normalize_table_id(str(layout["table_id"]))
            table_key = table_key_by_number.get(
                table_number, f"tbl:{doc.document_id}:{table_number}"
            )
        ev_key = f"ev:{doc.document_id}:{block.block_id}"
        bbox = _bbox_of(layout)
        locator = {
            "document_id": doc.document_id,
            "parse_artifact_id": artifact.parse_artifact_id,
            "page": page,
            "bbox": bbox,
            "block_id": block.block_id,
            "table_key": table_key,
            "table_number": table_number,
            "char_start": None,
            "char_end": None,
            "markdown_anchor": None,
        }
        evidence = models.EvidenceItem(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            evidence_key=ev_key,
            legacy_block_id=block.block_id,
            version=1,
            page=page,
            block_id=block.block_id,
            source_channel=channel,
            evidence_status=_evidence_status(channel),
            text=block.text or "",
            translated_text=block.translated,
            table_key=table_key,
            table_number=table_number,
            heading_path=[],
            source_locator=locator,
            ordinal=ordinal,
            status="active",
        )
        session.add(evidence)
        counts["evidence"] += 1

        parsed_caption = parse_table_caption(block.text)
        header_context = layout.get("table_header") or None
        if table_key:
            chunk_type = "table"
            chunk_level = "table"
            table_protected = True
            chunk_text = (
                f"{header_context}\n{block.text}"
                if header_context
                else (block.text or "")
            ).strip()
        elif parsed_caption:
            chunk_type = "caption"
            chunk_level = "paragraph"
            table_protected = False
            chunk_text = block.text or ""
        else:
            chunk_type = "paragraph"
            chunk_level = "paragraph"
            table_protected = False
            chunk_text = block.text or ""
        chunk_key = _chunk_key(
            doc.document_id, chunk_type, page, ordinal, block.block_id
        )
        chunk = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            chunk_key=chunk_key,
            chunk_type=chunk_type,
            chunk_level=chunk_level,
            parent_chunk_key=None,
            child_chunk_keys=[],
            evidence_key=ev_key,
            evidence_keys=[ev_key],
            table_key=table_key,
            table_number=table_number,
            ordinal=ordinal,
            page=page,
            text=chunk_text,
            markdown=None,
            heading_path=[],
            header_context=header_context if table_key else None,
            table_protected=table_protected,
            source_locator=locator,
            source_channel=channel,
            evidence_status=_evidence_status(channel),
            editable=True,
            locked=False,
            revision=1,
            content_hash=hashlib.sha256(chunk_text.encode("utf-8")).hexdigest(),
            index_state="fresh",
            status="active",
        )
        session.add(chunk)
        counts["chunks"] += 1
        session.add(
            models.RetrievalChunkRevision(
                chunk_key=chunk_key,
                revision=1,
                action="create",
                before_json=None,
                after_json={
                    "chunk_key": chunk_key,
                    "text": chunk_text,
                    "chunk_type": chunk_type,
                    "table_key": table_key,
                    "header_context": header_context if table_key else None,
                },
                actor="system",
                note="legacy-migration",
            )
        )
        counts["chunk_revisions"] += 1
        if block.translated and str(block.translated).strip():
            session.add(
                models.TranslationBinding(
                    translation_artifact_id=art.translation_artifact_id,
                    evidence_key=ev_key,
                    translated_text=block.translated,
                    status="ok",
                )
            )
            counts["translation_bindings"] += 1


def apply(
    engine: Engine, todo: Plan, task_ids: list[int] | None = None
) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "database": todo.database,
        "mode": "apply",
        "dry_run": False,
        "created_tables": [],
        "fts_created": False,
        "marker_done": todo.marker_done,
        "counts": {
            "documents": 0,
            "parse_artifacts": 0,
            "tables": 0,
            "evidence": 0,
            "chunks": 0,
            "chunk_revisions": 0,
            "translation_jobs": 0,
            "translation_artifacts": 0,
            "translation_bindings": 0,
            "documents_skipped_existing": 0,
            "tasks_skipped_non_completed": 0,
            "tasks_skipped_no_owner": 0,
        },
    }
    with engine.begin() as conn:
        if todo.missing_tables:
            _create_tables(conn, todo.missing_tables)
            summary["created_tables"] = list(todo.missing_tables)
        if todo.missing_fts:
            ensure_decouple_fts(conn)
            summary["fts_created"] = True
    if todo.marker_done and task_ids is None:
        summary["noop"] = True
        return summary

    with Session(engine) as session:
        stmt = select(models.Task).order_by(models.Task.id)
        if task_ids is not None:
            stmt = stmt.where(models.Task.id.in_(task_ids))
        tasks = list(session.scalars(stmt).all())
        for task in tasks:
            if task.user_id is None:
                summary["counts"]["tasks_skipped_no_owner"] += 1
                continue
            blocks = list(
                session.scalars(
                    select(models.TaskBlock)
                    .where(models.TaskBlock.task_id == task.id)
                    .order_by(models.TaskBlock.id)
                ).all()
            )
            _migrate_task(session, task, blocks, summary["counts"])
        session.commit()
    if task_ids is None:
        with engine.begin() as conn:
            _write_marker(conn)
        summary["marker_done"] = True
    return summary


def rollback(engine: Engine) -> dict[str, Any]:
    dropped: list[str] = []
    with engine.begin() as conn:
        existing = set(inspect(conn).get_table_names())
        for name in FTS_TRIGGERS:
            conn.execute(text(f"DROP TRIGGER IF EXISTS {name}"))
        if FTS_TABLE in existing:
            conn.execute(text(f'DROP TABLE IF EXISTS "{FTS_TABLE}"'))
            dropped.append(FTS_TABLE)
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in NEW_TABLES and table.name in existing:
                conn.execute(text(f'DROP TABLE IF EXISTS "{table.name}"'))
                dropped.append(table.name)
        if inspect(conn).has_table("_migration_marker"):
            conn.execute(
                text("DELETE FROM _migration_marker WHERE name = :name"),
                {"name": MARKER},
            )
    return {"mode": "rollback", "dry_run": False, "dropped": dropped}


def _parse_task_ids(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    ids: list[int] = []
    for chunk in raw.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            ids.append(int(chunk))
        except ValueError:
            raise SystemExit(f"--task-id 不是整数：{chunk}") from None
    return ids or None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="解耦重构 v1 迁移（默认 dry-run；--apply 才写）"
    )
    parser.add_argument("--apply", action="store_true", help="真正写入数据库")
    parser.add_argument(
        "--rollback", action="store_true", help="回滚（删新表/FTS/标记）"
    )
    parser.add_argument("--task-id", help="只迁移指定任务（逗号分隔）")
    parser.add_argument(
        "--database-url", "--db-url", dest="database_url", help="目标数据库 URL"
    )
    parser.add_argument("--backup-dir", help="备份目录")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    database_url = args.database_url or settings.database_url
    engine = connect(database_url)
    task_ids = _parse_task_ids(args.task_id)
    backup_path = None
    try:
        with engine.connect() as conn:
            todo = plan(conn, database_url)
        if args.rollback:
            if not args.apply:
                payload = {
                    "database": database_url,
                    "mode": "rollback",
                    "dry_run": True,
                    "marker_done": todo.marker_done,
                    "drop_tables": list(todo.drop_tables),
                    "backup": None,
                }
            else:
                backup_path = backup_sqlite(database_url, args.backup_dir)
                payload = rollback(engine)
                payload["database"] = database_url
                payload["backup"] = backup_path
            print(json.dumps(payload, ensure_ascii=False))
            return 0
        if not args.apply:
            payload = {
                "database": database_url,
                "mode": "dry-run",
                "dry_run": True,
                "marker_done": todo.marker_done,
                "missing_tables": todo.missing_tables,
                "missing_fts": todo.missing_fts,
                "counts": todo.counts,
                "backup": None,
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0
        if (
            todo.marker_done
            and task_ids is None
            and not todo.missing_tables
            and not todo.missing_fts
        ):
            payload = apply(engine, todo, task_ids=None)
            payload["backup"] = None
            print(json.dumps(payload, ensure_ascii=False))
            return 0
        backup_path = backup_sqlite(database_url, args.backup_dir)
        payload = apply(engine, todo, task_ids=task_ids)
        payload["backup"] = backup_path
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
