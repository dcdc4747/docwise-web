"""task_blocks 证据覆盖回填脚本（阶段 1 · B1）。

默认 **dry-run**（只诊断并打印将补多少块）；``--apply`` 才写库；``--rollback``
只删除 ``layout.source == "text-layer-backfill"`` 的块（不碰原有块）。幂等。

用法（在 backend/ 目录下，后端 venv 即可；PyMuPDF 走引擎 Python 子进程）：

    python scripts/backfill_evidence_blocks.py                 # dry-run 全库
    python scripts/backfill_evidence_blocks.py --task-id 50    # 只诊断任务 50
    python scripts/backfill_evidence_blocks.py --apply --task-id 50
    python scripts/backfill_evidence_blocks.py --rollback --task-id 50
    python scripts/backfill_evidence_blocks.py --db-url sqlite:///D:/tmp/copy.db --apply

写库前用 ``VACUUM INTO``（与 ``backup_db.py`` 同口径）备份并打印备份路径；
不手动改 ``task_blocks_fts``（插入触发器自动索引）；零 schema 变更。
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import storage  # noqa: E402
from app.config import settings  # noqa: E402
from app.models import Task  # noqa: E402
from app.services.evidence_coverage import (  # noqa: E402
    apply_backfill_blocks,
    plan_backfill,
    rollback_backfill_blocks,
)


def _sqlite_path_from_url(url: str) -> Path:
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        raise SystemExit(f"只支持 SQLite 数据库，当前 URL={url}")
    path = Path(url[len(prefix) :])
    if not path.is_absolute():
        path = storage.BASE_DIR / path
    return path


def _backup_dir(db_url: str, override: str | None) -> Path:
    if override:
        return Path(override)
    if db_url != settings.database_url:
        return _sqlite_path_from_url(db_url).parent / "backups"
    return storage.BACKUPS_DIR


def _backup_sqlite(source: Path, out_dir: Path) -> Path:
    """VACUUM INTO 备份并校验（与 backup_db.py 同口径）。"""
    if not source.exists():
        raise SystemExit(f"数据库文件不存在：{source}")
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"docwise-{stamp}.db"
    suffix = 1
    while target.exists():
        target = out_dir / f"docwise-{stamp}-{suffix}.db"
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
        raise SystemExit(f"备份校验失败（integrity={integrity}），已删除该文件")
    return target


def _make_session(db_url: str) -> tuple[Session, object]:
    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
    engine = create_engine(db_url, connect_args=connect_args)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return factory(), engine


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


def _select_task_ids(db: Session, task_ids: list[int] | None) -> list[int]:
    if task_ids is not None:
        found = set(db.scalars(select(Task.id).where(Task.id.in_(task_ids))).all())
        return [tid for tid in task_ids if tid in found]
    rows = db.scalars(
        select(Task.id).where(Task.original_path.is_not(None)).order_by(Task.id)
    ).all()
    return list(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="task_blocks 证据覆盖回填（默认 dry-run；--apply 才写）"
    )
    parser.add_argument("--apply", action="store_true", help="真正写入数据库")
    parser.add_argument("--rollback", action="store_true", help="只删除回填块")
    parser.add_argument(
        "--task-id",
        help="限定任务 ID（单个或逗号分隔，如 50 或 50,56）",
    )
    parser.add_argument("--db-url", help="覆盖 DATABASE_URL（例如在 DB 副本上验证）")
    parser.add_argument("--backup-dir", help="备份目录（默认沿用 backup_db 口径）")
    args = parser.parse_args(argv)

    db_url = args.db_url or settings.database_url
    task_ids_filter = _parse_task_ids(args.task_id)
    db, engine = _make_session(db_url)
    counts = {
        "scanned": 0,
        "missing": 0,
        "inserted": 0,
        "skipped": 0,
        "rolled_back": 0,
    }
    errors: list[dict] = []
    backup_path: str | None = None
    try:
        ids = _select_task_ids(db, task_ids_filter)
        counts["scanned"] = len(ids)

        if args.rollback:
            backup_path = str(
                _backup_sqlite(
                    _sqlite_path_from_url(db_url),
                    _backup_dir(db_url, args.backup_dir),
                )
            )
            print(f"备份：{backup_path}")
            for task_id in ids:
                counts["rolled_back"] += rollback_backfill_blocks(db, task_id=task_id)
            payload = {
                **counts,
                "dry_run": False,
                "mode": "rollback",
                "backup": backup_path,
                "errors": errors,
            }
            print(json.dumps(payload, ensure_ascii=False))
            return 0

        if args.apply:
            backup_path = str(
                _backup_sqlite(
                    _sqlite_path_from_url(db_url),
                    _backup_dir(db_url, args.backup_dir),
                )
            )
            print(f"备份：{backup_path}")

        for task_id in ids:
            plan = plan_backfill(task_id, db=db)
            report = plan.report
            counts["missing"] += report.missing_blocks
            counts["skipped"] += plan.skipped
            if report.error:
                errors.append(
                    {
                        "task_id": task_id,
                        "reason": report.reason,
                        "error": report.error,
                    }
                )
            if args.apply and plan.blocks:
                result = apply_backfill_blocks(task_id, db=db, plan=plan)
                counts["inserted"] += result["inserted"]
                counts["skipped"] += result["skipped"] - plan.skipped
            if report.missing_blocks:
                print(
                    f"[task {task_id}] missing={report.missing_blocks} "
                    f"source={report.source_text_blocks} "
                    f"existing={report.existing_blocks} "
                    f"filtered={report.filtered_blocks} reason={report.reason}",
                    flush=True,
                )

        payload = {
            **counts,
            "dry_run": not args.apply,
            "mode": "apply" if args.apply else "dry-run",
            "backup": backup_path,
            "errors": errors,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    finally:
        db.close()
        engine.dispose()  # type: ignore[union-attr]


if __name__ == "__main__":
    raise SystemExit(main())
