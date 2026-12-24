"""给存量回填块补写表题/表号/表头绑定（阶段1 串表修复）。

默认 dry-run；``--apply`` 才写库（写前 VACUUM INTO 备份）；``--rollback`` 只移除
回填块 layout 的 table_* 键（保留 source/bbox 等）。幂等：重复执行 bound=0。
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
    bind_existing_backfill_blocks,
    unbind_backfill_tables,
)


def _sqlite_path_from_url(url: str) -> Path:
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        raise SystemExit(f"只支持 SQLite 数据库，当前 URL={url}")
    path = Path(url[len(prefix):])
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
        raise SystemExit(f"备份校验失败（integrity={integrity}）")
    return target


def _make_session(db_url: str) -> tuple[Session, object]:
    connect_args = {"check_same_thread": False} if db_url.startswith("sqlite") else {}
    engine = create_engine(db_url, connect_args=connect_args)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    return factory(), engine


def _parse_task_ids(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    ids = []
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
        description="给回填块补写表题/表号/表头绑定（默认 dry-run；--apply 才写）"
    )
    parser.add_argument("--apply", action="store_true", help="真正写入数据库")
    parser.add_argument(
        "--rollback", action="store_true", help="移除回填块的 table_* 绑定"
    )
    parser.add_argument("--task-id", help="限定任务 ID（单个或逗号分隔）")
    parser.add_argument("--db-url", help="覆盖 DATABASE_URL")
    parser.add_argument("--backup-dir", help="备份目录")
    args = parser.parse_args(argv)

    db_url = args.db_url or settings.database_url
    task_ids_filter = _parse_task_ids(args.task_id)
    db, engine = _make_session(db_url)
    counts = {"scanned": 0, "bound": 0, "unchanged": 0, "no_binding": 0,
              "rolled_back": 0, "tasks": 0, "errors": []}
    backup_path = None
    try:
        if task_ids_filter is not None:
            found = set(
                db.scalars(
                    select(Task.id).where(Task.id.in_(task_ids_filter))
                ).all()
            )
            task_ids = [tid for tid in task_ids_filter if tid in found]
        else:
            task_ids = list(
                db.scalars(
                    select(Task.id).where(Task.original_path.is_not(None)).order_by(Task.id)
                ).all()
            )
        counts["tasks"] = len(task_ids)

        if args.apply and not args.rollback:
            backup_path = _backup_sqlite(
                _sqlite_path_from_url(db_url), _backup_dir(db_url, args.backup_dir)
            )
            print(f"备份：{backup_path}")

        for task_id in task_ids:
            try:
                if args.rollback:
                    if args.apply:
                        changed = unbind_backfill_tables(db, task_id=task_id)
                    else:
                        changed = unbind_backfill_tables(db, task_id=task_id)
                        db.rollback()
                    counts["rolled_back"] += changed
                    continue
                result = bind_existing_backfill_blocks(
                    task_id, db=db, commit=bool(args.apply)
                )
                if not args.apply:
                    db.rollback()
                for key in ("scanned", "bound", "unchanged", "no_binding"):
                    counts[key] += int(result.get(key, 0))
                if result.get("reason") not in (None, "bound", "no-table-bindings"):
                    counts["errors"].append(
                        {"task_id": task_id, "reason": result.get("reason")}
                    )
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                counts["errors"].append(
                    {"task_id": task_id, "error": type(exc).__name__}
                )
        payload = {
            **counts,
            "dry_run": not args.apply,
            "mode": (
                "rollback" if args.rollback else ("apply" if args.apply else "dry-run")
            ),
            "backup": str(backup_path) if backup_path else None,
        }
        print(json.dumps(payload, ensure_ascii=False))
        return 0
    finally:
        db.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
