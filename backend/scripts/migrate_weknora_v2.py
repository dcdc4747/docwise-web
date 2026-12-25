"""WeKnora-style Agent/Q&A v2 数据层迁移脚本（W2-D1，契约 §11 / §15.8）。

只做"结构升级"：新增 3 张表 + 21 列 + 4 个索引，**不回写任何旧表数据**
（`logical_key` 不回填，g1 旧行保持 NULL；见契约 §15.8.1）。

- 默认 dry-run（只读，打印计划 JSON）；`--apply` 才写；
- `--rollback` 预览，`--rollback --apply` 撤销：删 3 表 + 21 列 + 4 索引，
  旧表数据零改动；
- `--verify` 单独对账；
- `--database-url sqlite:///...` 指向副本库演练（严禁对主库 `--apply`）；
- 写前自动 `VACUUM INTO` 备份并校验 `integrity_check`；
- 幂等：标记 `weknora_v2_20261225` + schema 自省双判据（只信标记会漏建/误判）；
- 主库 `backend/data/docwise.db` 写入默认拒绝，必须显式 `--allow-main`
  （对应"主库 --apply 需负责人单独批准"，契约 §10.3 / §15.9）；主库判定同时
  覆盖当前检出与 git worktree 的主检出路径（含 `DOCWISE_MAIN_DB_PATH` 覆盖）；
- 回滚遇到 v2 数据默认拒绝（预览会列出将丢弃的表/列行数），确认丢弃需显式
  `--allow-data-loss`；
- dry-run/verify 的只读连接统一 `PRAGMA query_only=ON`；备份失败会清理残留并
  在输出中记录路径/大小/sha256/计数校验。

用法（在 backend/ 下）：
    python scripts/migrate_weknora_v2.py --database-url sqlite:///...        # dry-run
    python scripts/migrate_weknora_v2.py --database-url sqlite:///... --apply
    python scripts/migrate_weknora_v2.py --database-url sqlite:///... --verify
    python scripts/migrate_weknora_v2.py --database-url sqlite:///... --rollback
    python scripts/migrate_weknora_v2.py --database-url sqlite:///... --rollback --apply
    python scripts/migrate_weknora_v2.py --database-url sqlite:///... \
        --rollback --apply --allow-data-loss

为什么不用 SQLAlchemy `engine.begin()` 做 DDL：pysqlite 默认不把 DDL 纳入事务
（实测失败后 ALTER/CREATE 仍落地）。这里用原生 sqlite3 显式 `BEGIN IMMEDIATE`
+ `COMMIT/ROLLBACK`，让整批 DDL 与写标记原子生效/整体回滚；新表 DDL 直接由
`Base.metadata` 的 `CreateTable`/`CreateIndex` 编译，与新库 `create_all` 一字不差。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.engine import make_url
from sqlalchemy.schema import CreateIndex, CreateTable

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import models  # noqa: E402,F401  (导入即把表结构注册进 Base.metadata)
from app.config import settings  # noqa: E402
from app.timeutil import utc_now  # noqa: E402

MARKER = "weknora_v2_20261225"
MAIN_DB_PATH = (BACKEND_DIR / "data" / "docwise.db").resolve()
SQLITE_DROP_COLUMN_MIN = (3, 35, 0)
BACKUP_RETRIES = 3
BACKUP_RETRY_DELAY = 0.2
MAIN_DB_ENV = "DOCWISE_MAIN_DB_PATH"

NEW_TABLES: tuple[str, ...] = (
    "chunk_generations",
    "embedding_cache",
    "vision_ingest_jobs",
)
# 回滚删表顺序（3 张新表之间无相互外键，仅指向旧表）
DROP_TABLE_ORDER: tuple[str, ...] = (
    "vision_ingest_jobs",
    "embedding_cache",
    "chunk_generations",
)


@dataclass(frozen=True)
class ColumnSpec:
    """既有表上新增列的唯一定义（DDL 与校验共用，防止"建"和"验"口径漂移）。"""

    name: str
    sql_type: str
    notnull: bool = False
    default: str | None = None  # SQL 字面量原文：'g1' / 0 / '[]'

    def ddl(self) -> str:
        parts = [f'"{self.name}"', self.sql_type]
        if self.notnull:
            parts.append("NOT NULL")
        if self.default is not None:
            parts.append(f"DEFAULT {self.default}")
        return " ".join(parts)


# 21 列（契约 §15.8.5）：NOT NULL 全部显式 SQL DEFAULT，值与 ORM 默认一致
NEW_COLUMNS: dict[str, tuple[ColumnSpec, ...]] = {
    "documents": (
        ColumnSpec("active_generation", "VARCHAR(32)"),
    ),
    "parse_artifacts": (
        ColumnSpec("markdown_doc", "JSON"),
        ColumnSpec("parser_supports", "JSON", notnull=True, default="'[]'"),
    ),
    "tables": (
        ColumnSpec("has_spans", "BOOLEAN", notnull=True, default="0"),
        ColumnSpec("render_format", "VARCHAR(16)", notnull=True, default="'gfm'"),
        ColumnSpec("gfm_markdown", "TEXT"),
        ColumnSpec("html_markdown", "TEXT"),
        ColumnSpec("cell_spans", "JSON", notnull=True, default="'[]'"),
        ColumnSpec("header_row_count", "INTEGER", notnull=True, default="0"),
        ColumnSpec("caption_text", "TEXT"),
    ),
    "retrieval_chunks": (
        ColumnSpec("generation", "VARCHAR(32)", notnull=True, default="'g1'"),
        ColumnSpec(
            "chunker_version",
            "VARCHAR(64)",
            notnull=True,
            default="'chunk-indexer-1.0.0'",
        ),
        ColumnSpec("logical_key", "VARCHAR(220)"),
        ColumnSpec("node_ids", "JSON", notnull=True, default="'[]'"),
        ColumnSpec("protected_kinds", "JSON", notnull=True, default="'[]'"),
        ColumnSpec("table_row_start", "INTEGER"),
        ColumnSpec("table_row_end", "INTEGER"),
        ColumnSpec("carried_from_generation", "VARCHAR(32)"),
        ColumnSpec("upstream_changed", "BOOLEAN", notnull=True, default="0"),
        ColumnSpec("source_orphaned", "BOOLEAN", notnull=True, default="0"),
    ),
    "retrieval_chunk_revisions": (
        ColumnSpec("generation", "VARCHAR(32)"),
    ),
}
NEW_COLUMN_COUNT = sum(len(specs) for specs in NEW_COLUMNS.values())
if NEW_COLUMN_COUNT != 21:  # pragma: no cover - 防手滑改漏
    raise SystemExit(f"NEW_COLUMNS 应为 21 列，实际 {NEW_COLUMN_COUNT}")

# 既有表上的 3 个新索引（第 4 个 uq_chunk_generations_doc_active 随新表建）
OLD_TABLE_INDEXES: tuple[tuple[str, str, str], ...] = (
    (
        "ix_retrieval_chunks_doc_generation",
        "retrieval_chunks",
        "CREATE INDEX ix_retrieval_chunks_doc_generation "
        "ON retrieval_chunks (document_id, generation, status)",
    ),
    (
        "ix_retrieval_chunks_logical_key",
        "retrieval_chunks",
        "CREATE INDEX ix_retrieval_chunks_logical_key "
        "ON retrieval_chunks (document_id, logical_key)",
    ),
    (
        "ix_retrieval_chunks_chunk_key",
        "retrieval_chunks",
        "CREATE INDEX ix_retrieval_chunks_chunk_key "
        "ON retrieval_chunks (chunk_key)",
    ),
)
PARTIAL_ACTIVE_INDEX = "uq_chunk_generations_doc_active"
MODIFIED_TABLES: tuple[str, ...] = tuple(NEW_COLUMNS)
TOUCHED_TABLES: tuple[str, ...] = MODIFIED_TABLES + NEW_TABLES

COUNT_TABLES: tuple[str, ...] = (
    "tasks",
    "task_blocks",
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

# ---------------------------------------------------------------------------
# 连接与只读工具
# ---------------------------------------------------------------------------


def resolve_db_path(database_url: str) -> Path:
    """把 sqlite URL 解析成文件路径（相对路径按 backend/ 解析，同 v1 脚本口径）。"""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        raise SystemExit(f"migrate_weknora_v2 只支持 sqlite 数据库：{database_url}")
    database = url.database
    if not database or database == ":memory:":
        raise SystemExit("--database-url 必须指向磁盘上的 SQLite 文件（不支持内存库）")
    path = Path(database)
    if not path.is_absolute():
        path = (BACKEND_DIR / path).resolve()
    return path


def _git_main_roots(repo_root: Path) -> list[Path]:
    """从当前仓库/ worktree 推导主检出根目录（worktree 的 .git 文件指向主仓 .git）。"""
    roots: list[Path] = []
    git_path = repo_root / ".git"
    try:
        if git_path.is_dir():
            roots.append(repo_root.resolve())
        elif git_path.is_file():
            raw = git_path.read_text(encoding="utf-8").strip()
            if raw.lower().startswith("gitdir:"):
                value = raw.split(":", 1)[1].strip()
                gitdir = Path(value)
                if not gitdir.is_absolute():
                    gitdir = (repo_root / gitdir).resolve()
                # <main>/.git/worktrees/<name> → 主检出 <main>
                if gitdir.parent.name == "worktrees":
                    roots.append(gitdir.parent.parent.parent.resolve())
                elif gitdir.name == ".git":
                    roots.append(gitdir.parent.resolve())
    except (OSError, ValueError):
        pass
    return roots


def _main_db_paths_for(repo_root: Path) -> set[Path]:
    """某检出（含其 git 主检出）的主库候选绝对路径。"""
    paths: set[Path] = set()
    try:
        paths.add((repo_root / "backend" / "data" / "docwise.db").resolve())
    except OSError:
        pass
    for root in _git_main_roots(repo_root):
        try:
            paths.add((root / "backend" / "data" / "docwise.db").resolve())
        except OSError:
            pass
    return paths


def _main_db_paths() -> set[Path]:
    """所有视为"主库"的绝对路径：当前检出 + git 主检出 + 环境变量覆盖。"""
    paths: set[Path] = set()
    try:
        paths.add(MAIN_DB_PATH.resolve())
    except OSError:  # pragma: no cover - Windows 盘符异常兜底
        pass
    paths.update(_main_db_paths_for(BACKEND_DIR.parent))
    raw_env = os.environ.get(MAIN_DB_ENV, "")
    for item in raw_env.split(os.pathsep):
        value = item.strip()
        if not value:
            continue
        try:
            paths.add(Path(value).resolve())
        except OSError:  # pragma: no cover
            continue
    return paths


def _is_main_db(db_path: Path) -> bool:
    try:
        target = db_path.resolve()
    except OSError:  # pragma: no cover - Windows 盘符异常兜底
        return False
    for candidate in _main_db_paths():
        try:
            if target == candidate:
                return True
            if target.exists() and candidate.exists() and os.path.samefile(
                target, candidate
            ):
                return True
        except OSError:
            continue
    return False


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    """只读连接（mode=ro + query_only，防误写）；WAL 库打不开时退回只读查询连接。"""
    uri = f"file:{quote(db_path.as_posix(), safe='/:')}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=5)
    except sqlite3.OperationalError:
        con = sqlite3.connect(str(db_path), isolation_level=None, timeout=5)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("PRAGMA query_only=ON")
    except Exception:
        con.close()
        raise
    return con


def _connect_rw(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path), isolation_level=None, timeout=5)
    con.execute("PRAGMA busy_timeout=5000")
    return con


def _dialect():
    return sqlite_dialect.dialect()


def _metadata_table(name: str):
    return models.Base.metadata.tables[name]


def _table_exists(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(con: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    rows = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    return [
        {
            "cid": row[0],
            "name": row[1],
            "type": row[2] or "",
            "notnull": bool(row[3]),
            "default": row[4],
            "pk": int(row[5]),
        }
        for row in rows
    ]


def _column_names(con: sqlite3.Connection, table: str) -> list[str]:
    return [col["name"] for col in _columns(con, table)]


def _index_names(con: sqlite3.Connection, table: str) -> list[str]:
    """显式索引名（排除 UNIQUE 约束自动生成的 sqlite_autoindex_*）。"""
    rows = con.execute(f'PRAGMA index_list("{table}")').fetchall()
    return sorted(
        row[1]
        for row in rows
        if not str(row[1]).startswith("sqlite_autoindex_")
    )


def _marker_done(con: sqlite3.Connection) -> bool:
    if not _table_exists(con, "_migration_marker"):
        return False
    row = con.execute(
        "SELECT 1 FROM _migration_marker WHERE name = ?", (MARKER,)
    ).fetchone()
    return row is not None


def _old_counts(con: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    for table in COUNT_TABLES:
        if _table_exists(con, table):
            out[table] = int(
                con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            )
    return out


def legacy_columns(con: sqlite3.Connection, table: str) -> list[str]:
    """既有表里的"旧列"（排除本脚本新增的 21 列），前后取列一致才能比数据 hash。"""
    added = {spec.name for spec in NEW_COLUMNS.get(table, ())}
    return [name for name in _column_names(con, table) if name not in added]


def _json_default(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"__bytes__": bytes(value).hex()}
    return str(value)


def _row_digest(
    con: sqlite3.Connection, table: str, columns: list[str]
) -> str:
    if not _table_exists(con, table) or not columns:
        return ""
    pk = None
    for col in _columns(con, table):
        if col["pk"] == 1:
            pk = col["name"]
            break
    order = f'"{pk}"' if pk else "rowid"
    cols_sql = ", ".join(f'"{col}"' for col in columns)
    digest = hashlib.sha256()
    for row in con.execute(
        f'SELECT {cols_sql} FROM "{table}" ORDER BY {order}'
    ):
        payload = json.dumps(
            list(row),
            ensure_ascii=False,
            separators=(",", ":"),
            default=_json_default,
        )
        digest.update(payload.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def data_digests(con: sqlite3.Connection) -> dict[str, str]:
    """5 张被改表的"旧列"数据指纹（迁移/回滚前后必须一致）。"""
    return {
        table: _row_digest(con, table, legacy_columns(con, table))
        for table in MODIFIED_TABLES
    }


def fts_snapshot(con: sqlite3.Connection) -> dict[str, str]:
    """旧 FTS 虚拟表 + 触发器的 SQL 快照（v2 不得触碰旧 FTS 结构）。"""
    rows = con.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE name LIKE 'retrieval_chunks_fts%' ORDER BY name"
    ).fetchall()
    return {name: sql or "" for name, sql in rows}


def _baseline(con: sqlite3.Connection) -> dict[str, Any]:
    return {
        "digests": data_digests(con),
        "fts": fts_snapshot(con),
        "counts": _old_counts(con),
    }


# ---------------------------------------------------------------------------
# 计划（只读）
# ---------------------------------------------------------------------------


@dataclass
class Plan:
    database: str
    db_path: str
    marker_done: bool = False
    existing_tables: list[str] = field(default_factory=list)
    missing_tables: list[str] = field(default_factory=list)
    missing_columns: dict[str, list[str]] = field(default_factory=dict)
    missing_indexes: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def pending(self) -> bool:
        return bool(
            self.missing_tables
            or any(self.missing_columns.values())
            or self.missing_indexes
            or not self.marker_done
        )


def build_plan(con: sqlite3.Connection, database_url: str, db_path: Path) -> Plan:
    plan = Plan(database=database_url, db_path=str(db_path))
    plan.marker_done = _marker_done(con)
    for name in NEW_TABLES:
        if _table_exists(con, name):
            plan.existing_tables.append(name)
        else:
            plan.missing_tables.append(name)
    for table, specs in NEW_COLUMNS.items():
        if not _table_exists(con, table):
            raise SystemExit(f"目标库缺少旧表 `{table}`，不是可迁移的解耦库")
        present = set(_column_names(con, table))
        plan.missing_columns[table] = [
            spec.name for spec in specs if spec.name not in present
        ]
    for index_name, table, _ in OLD_TABLE_INDEXES:
        if index_name not in _index_names(con, table):
            plan.missing_indexes.append(index_name)
    for table in NEW_TABLES:
        if table not in plan.existing_tables:
            continue  # 整表缺失时索引随建表一起建
        present = set(_index_names(con, table))
        for index in sorted(
            _metadata_table(table).indexes, key=lambda item: item.name or ""
        ):
            if index.name and index.name not in present:
                plan.missing_indexes.append(index.name)
    plan.counts = _old_counts(con)
    return plan


def plan_payload(plan: Plan, *, mode: str) -> dict[str, Any]:
    return {
        "database": plan.database,
        "db_path": plan.db_path,
        "mode": mode,
        "dry_run": True,
        "marker_done": plan.marker_done,
        "pending": plan.pending,
        "existing_tables": list(plan.existing_tables),
        "missing_tables": list(plan.missing_tables),
        "missing_columns": {k: list(v) for k, v in plan.missing_columns.items()},
        "missing_columns_total": int(
            sum(len(v) for v in plan.missing_columns.values())
        ),
        "missing_indexes": list(plan.missing_indexes),
        "columns_total": NEW_COLUMN_COUNT,
        "counts": dict(plan.counts),
        "backup": None,
    }


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------


def _vacuum_into(con: sqlite3.Connection, target: Path) -> None:
    escaped = str(target).replace("'", "''")
    con.execute(f"VACUUM INTO '{escaped}'")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _backup_info(
    backup_path: str, *, integrity: str, counts: dict[str, int]
) -> dict[str, Any]:
    path = Path(backup_path)
    try:
        stat = path.stat()
        return {
            "path": str(path),
            "size_bytes": int(stat.st_size),
            "sha256": _file_sha256(path),
            "integrity_check": integrity,
            "counts": dict(counts),
        }
    except OSError as exc:  # pragma: no cover - 文件刚写完即丢失
        return {
            "path": str(path),
            "size_bytes": None,
            "sha256": "",
            "integrity_check": integrity,
            "counts": dict(counts),
            "error": str(exc),
        }


def backup_sqlite(
    db_path: Path, out_dir: str | None = None, *, kind: str = "apply"
) -> str:
    """写前 `VACUUM INTO` 备份（重试 + 清理 + integrity/计数校验），返回备份路径。"""
    target_dir = Path(out_dir) if out_dir else (db_path.parent / "backups")
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = f"docwise-weknora-v2-{kind}-{stamp}"
    target = target_dir / f"{prefix}.db"
    suffix = 1
    while target.exists():
        target = target_dir / f"{prefix}-{suffix}.db"
        suffix += 1
    con = sqlite3.connect(str(db_path), timeout=5, isolation_level=None)
    try:
        con.execute("PRAGMA busy_timeout=5000")
        source_counts = _old_counts(con)
        last_error: Exception | None = None
        for attempt in range(BACKUP_RETRIES):
            try:
                target.unlink(missing_ok=True)
                _vacuum_into(con, target)
                last_error = None
                break
            except sqlite3.OperationalError as exc:
                last_error = exc
                target.unlink(missing_ok=True)
                if attempt + 1 < BACKUP_RETRIES:
                    time.sleep(BACKUP_RETRY_DELAY)
        if last_error is not None:
            target.unlink(missing_ok=True)
            raise SystemExit(f"备份失败（VACUUM INTO）：{last_error}")
    except Exception:
        target.unlink(missing_ok=True)
        raise
    finally:
        con.close()
    try:
        check = sqlite3.connect(str(target), timeout=5, isolation_level=None)
        try:
            integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
            backup_counts = _old_counts(check)
        finally:
            check.close()
        if integrity != "ok":
            raise SystemExit(f"备份校验失败（integrity={integrity}）")
        if backup_counts != source_counts:
            raise SystemExit(
                "备份校验失败（旧表行数不一致）："
                f"源={source_counts}，备份={backup_counts}"
            )
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return str(target)


# ---------------------------------------------------------------------------
# DDL 编译（新表 DDL 直接取自 Base.metadata，保证与新库 create_all 一致）
# ---------------------------------------------------------------------------


def _new_table_ddl(name: str) -> list[str]:
    table = _metadata_table(name)
    dialect = _dialect()
    stmts = [str(CreateTable(table).compile(dialect=dialect)).strip()]
    for index in sorted(table.indexes, key=lambda item: item.name or ""):
        stmts.append(str(CreateIndex(index).compile(dialect=dialect)).strip())
    return stmts


# ---------------------------------------------------------------------------
# 对账
# ---------------------------------------------------------------------------


def verify(con: sqlite3.Connection, *, require_marker: bool = True) -> dict[str, Any]:
    """核对 v2 结构是否完整：新表/21 列/索引/约束/默认值/完整性/未回填。"""
    problems: list[str] = []
    warnings: list[str] = []
    dialect = _dialect()

    for name in NEW_TABLES:
        table = _metadata_table(name)
        if not _table_exists(con, name):
            problems.append(f"缺表：{name}")
            continue
        actual = _columns(con, name)
        expected = [
            {
                "name": col.name,
                "type": str(col.type.compile(dialect=dialect)),
                "notnull": not col.nullable,
                "pk": 1 if col.primary_key else 0,
            }
            for col in table.columns
        ]
        if len(actual) != len(expected):
            problems.append(
                f"新表 {name} 列数不一致：期望 {len(expected)}，实际 {len(actual)}"
            )
        for act, exp in zip(actual, expected):
            got = (act["name"], act["type"].upper(), act["notnull"], act["pk"])
            want = (exp["name"], exp["type"].upper(), exp["notnull"], exp["pk"])
            if got != want:
                problems.append(f"新表 {name} 列定义不一致：期望 {want}，实际 {got}")
        row = con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        create_sql = (row[0] or "") if row else ""
        for constraint in table.constraints:
            cname = getattr(constraint, "name", None)
            if cname and f"CONSTRAINT {cname}" not in create_sql:
                problems.append(f"新表 {name} 缺约束：{cname}")
        if name == "chunk_generations":
            idx_row = con.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
                (PARTIAL_ACTIVE_INDEX,),
            ).fetchone()
            idx_sql = (idx_row[0] or "") if idx_row else ""
            if PARTIAL_ACTIVE_INDEX in _index_names(con, name) and (
                "WHERE status = 'active'" not in idx_sql
            ):
                problems.append(
                    f"部分唯一索引谓词不符：{PARTIAL_ACTIVE_INDEX}（{idx_sql}）"
                )

    for table, specs in NEW_COLUMNS.items():
        if not _table_exists(con, table):
            problems.append(f"缺表：{table}")
            continue
        cols = _columns(con, table)
        names = [col["name"] for col in cols]
        if len(names) != len(set(names)):
            problems.append(f"表 {table} 存在重复列名")
        by_name = {col["name"]: col for col in cols}
        for spec in specs:
            actual = by_name.get(spec.name)
            if actual is None:
                problems.append(f"缺列：{table}.{spec.name}")
                continue
            if actual["type"].upper() != spec.sql_type.upper():
                problems.append(
                    f"列类型不符：{table}.{spec.name} "
                    f"期望 {spec.sql_type}，实际 {actual['type']}"
                )
            if actual["notnull"] != spec.notnull:
                problems.append(
                    f"列 NOT NULL 不符：{table}.{spec.name} "
                    f"期望 {spec.notnull}，实际 {actual['notnull']}"
                )
            if actual["default"] != spec.default:
                if actual["default"] is None and spec.default is not None:
                    # 新库 create_all 建列不带 SQL DEFAULT（ORM 客户端默认）；
                    # 只有 ALTER 迁移路径必须有显式 DEFAULT（见 §15.8.5）。
                    warnings.append(
                        f"列 {table}.{spec.name} 无 SQL DEFAULT"
                        "（新库 create_all 口径，ORM 默认值生效）"
                    )
                else:
                    problems.append(
                        f"列默认值不符：{table}.{spec.name} "
                        f"期望 {spec.default!r}，实际 {actual['default']!r}"
                    )

    for index_name, table, _ in OLD_TABLE_INDEXES:
        if not _table_exists(con, table):
            continue
        if index_name not in _index_names(con, table):
            problems.append(f"缺索引：{index_name}")

    for table in TOUCHED_TABLES:
        if not _table_exists(con, table):
            continue
        actual_cols = set(_column_names(con, table))
        for col in _metadata_table(table).columns:
            if col.name not in actual_cols:
                problems.append(f"表 {table} 缺列：{col.name}")
        actual_idx = set(_index_names(con, table))
        expected_idx = {
            index.name
            for index in _metadata_table(table).indexes
            if index.name is not None
        }
        for name in sorted(expected_idx - actual_idx):
            problems.append(f"表 {table} 缺索引：{name}")
        for name in sorted(actual_idx - expected_idx):
            warnings.append(f"表 {table} 多出非 v2 索引：{name}")

    dup_idx = con.execute(
        "SELECT name, COUNT(*) FROM sqlite_master WHERE type='index' "
        "GROUP BY name HAVING COUNT(*) > 1"
    ).fetchall()
    for name, count in dup_idx:
        problems.append(f"索引名重复：{name} x{count}")

    if _table_exists(con, "retrieval_chunks"):
        cols = set(_column_names(con, "retrieval_chunks"))
        if {"generation", "logical_key"} <= cols:
            bad = con.execute(
                "SELECT COUNT(*) FROM retrieval_chunks "
                "WHERE generation = 'g1' AND logical_key IS NOT NULL"
            ).fetchone()[0]
            if bad:
                problems.append(
                    f"g1 行 logical_key 被回填：{bad} 行（契约 §15.8.1 禁止）"
                )

    integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        problems.append(f"PRAGMA integrity_check 失败：{integrity}")
    fk_rows = con.execute("PRAGMA foreign_key_check").fetchall()
    if fk_rows:
        warnings.append(f"PRAGMA foreign_key_check 发现 {len(fk_rows)} 条既有违规")

    if require_marker and not _marker_done(con):
        problems.append(f"缺迁移标记 {MARKER}（apply 未完成）")

    return {
        "ok": not problems,
        "problems": problems,
        "warnings": warnings,
        "integrity_check": integrity,
        "marker_done": _marker_done(con),
        "counts": _old_counts(con),
    }


def _verify_fresh(db_path: Path) -> dict[str, Any]:
    con = _connect_ro(db_path)
    try:
        return verify(con)
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 行内 DDL：剥离列（回滚；老版本 SQLite 不支持 DROP COLUMN 或列被依赖时重建表）
# ---------------------------------------------------------------------------

_CREATE_TABLE_HEAD_RE = re.compile(
    r'^(\s*CREATE\s+TABLE\s+(?:"[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_][\w$]*))',
    re.IGNORECASE,
)


def _split_top_level(text: str) -> list[str]:
    """按顶层逗号切分（跳过括号深度与引号内逗号）。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if quote == "]":
                if ch == "]":
                    quote = None
            elif ch == quote:
                if i + 1 < len(text) and text[i + 1] == quote and quote in "'\"":
                    buf.append(text[i + 1])
                    i += 1
                else:
                    quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            buf.append(ch)
        elif ch == "[":
            quote = "]"
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _leading_identifier(part: str) -> str | None:
    stripped = part.strip()
    if not stripped:
        return None
    first = stripped[0]
    if first in "\"`[":
        close = {"\"": "\"", "`": "`", "[": "]"}[first]
        end = stripped.find(close, 1)
        return stripped[1:end] if end != -1 else None
    match = re.match(r"([A-Za-z_][\w$]*)", stripped)
    return match.group(1) if match else None


def _strip_columns_from_create_sql(create_sql: str, columns: list[str]) -> str:
    """从 CREATE TABLE 语句里删掉指定列定义（只删列定义，表级约束保留）。"""
    drop = {col.lower() for col in columns}
    open_idx = create_sql.find("(")
    if open_idx == -1:
        raise ValueError(f"无法解析建表语句：{create_sql[:80]}")
    depth = 0
    quote: str | None = None
    close_idx = -1
    for idx in range(open_idx, len(create_sql)):
        ch = create_sql[idx]
        if quote:
            if quote == "]":
                if ch == "]":
                    quote = None
            elif ch == quote:
                quote = None
            continue
        if ch in "'\"`":
            quote = ch
        elif ch == "[":
            quote = "]"
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                close_idx = idx
                break
    if close_idx == -1:
        raise ValueError("建表语句括号不匹配")
    inner = create_sql[open_idx + 1 : close_idx]
    tail = create_sql[close_idx + 1 :]
    kept: list[str] = []
    for part in _split_top_level(inner):
        ident = _leading_identifier(part)
        if ident and ident.lower() in drop:
            continue
        if part.strip():
            kept.append(part.strip())
    return f"{create_sql[:open_idx]}({', '.join(kept)}){tail}"


def _replace_create_table_name(create_sql: str, new_name: str) -> str:
    return _CREATE_TABLE_HEAD_RE.sub(
        f'CREATE TABLE "{new_name}"', create_sql, count=1
    )


def _rebuild_table_without_columns(
    con: sqlite3.Connection, table: str, columns: list[str]
) -> None:
    """重建表以删除列：保留旧列数据、既有索引与触发器（含 FTS 同步触发器）。"""
    existing = [col for col in columns if col in _column_names(con, table)]
    if not existing:
        return
    row = con.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    create_sql = (row[0] if row else None) or ""
    if not create_sql:
        raise RuntimeError(f"找不到建表语句：{table}")
    index_rows = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
        "AND sql IS NOT NULL ORDER BY name",
        (table,),
    ).fetchall()
    trigger_rows = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND tbl_name=? "
        "ORDER BY name",
        (table,),
    ).fetchall()
    keep_cols = [
        col for col in _column_names(con, table) if col not in set(existing)
    ]
    before_count = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    tmp = f"{table}__v2_rebuild"
    con.execute(f'DROP TABLE IF EXISTS "{tmp}"')
    new_sql = _strip_columns_from_create_sql(create_sql, existing)
    con.execute(_replace_create_table_name(new_sql, tmp))
    col_sql = ", ".join(f'"{col}"' for col in keep_cols)
    con.execute(
        f'INSERT INTO "{tmp}" ({col_sql}) SELECT {col_sql} FROM "{table}"'
    )
    con.execute(f'DROP TABLE "{table}"')
    con.execute(f'ALTER TABLE "{tmp}" RENAME TO "{table}"')
    for _, sql in index_rows:
        con.execute(sql)
    for _, sql in trigger_rows:
        con.execute(sql)
    after_count = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    if after_count != before_count:
        raise RuntimeError(
            f"重建表 {table} 后行数不一致：{before_count} -> {after_count}"
        )


def _drop_columns(
    con: sqlite3.Connection,
    table: str,
    columns: list[str],
    *,
    force_rebuild: bool = False,
) -> None:
    """删列：SQLite ≥ 3.35 用 DROP COLUMN，否则（或失败时）退回重建表。"""
    todo = [col for col in columns if col in _column_names(con, table)]
    if not todo:
        return
    own_tx = not con.in_transaction
    if own_tx:
        con.execute("BEGIN IMMEDIATE")
    try:
        if (
            not force_rebuild
            and sqlite3.sqlite_version_info >= SQLITE_DROP_COLUMN_MIN
        ):
            for col in todo:
                try:
                    con.execute(f'ALTER TABLE "{table}" DROP COLUMN "{col}"')
                except sqlite3.OperationalError:
                    break  # 被依赖/版本行为差异 → 重建剩余列
        remaining = [
            col for col in todo if col in _column_names(con, table)
        ]
        if remaining:
            _rebuild_table_without_columns(con, table, remaining)
        if own_tx:
            con.execute("COMMIT")
    except Exception:
        if own_tx:
            con.execute("ROLLBACK")
        raise


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


def _ensure_marker_written(con: sqlite3.Connection) -> None:
    con.execute(
        "CREATE TABLE IF NOT EXISTS _migration_marker "
        "(name TEXT PRIMARY KEY, done_at TEXT)"
    )
    con.execute(
        "INSERT OR REPLACE INTO _migration_marker(name, done_at) VALUES (?, ?)",
        (MARKER, utc_now().isoformat(timespec="seconds")),
    )


def apply_changes(
    db_path: Path, database_url: str, *, backup_dir: str | None = None
) -> dict[str, Any]:
    con = _connect_ro(db_path)
    try:
        plan = build_plan(con, database_url, db_path)
        baseline = _baseline(con)
    finally:
        con.close()
    summary: dict[str, Any] = {
        "database": database_url,
        "db_path": str(db_path),
        "mode": "apply",
        "dry_run": False,
        "marker_done": plan.marker_done,
        "noop": False,
        "ok": False,
        "created_tables": [],
        "added_columns": {},
        "created_indexes": [],
        "backup": None,
        "backup_info": None,
        "sqlite_version": sqlite3.sqlite_version,
        "counts": dict(baseline["counts"]),
        "verify": None,
    }
    if not plan.pending:
        summary["noop"] = True
        summary["verify"] = _verify_fresh(db_path)
        summary["ok"] = bool(summary["verify"].get("ok"))
        return summary

    summary["backup"] = backup_sqlite(db_path, backup_dir, kind="apply")
    summary["backup_info"] = _backup_info(
        summary["backup"],
        integrity="ok",
        counts=baseline["counts"],
    )
    con = _connect_rw(db_path)
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            current = build_plan(con, database_url, db_path)
            # 1) 新表（DDL 取自 Base.metadata；索引随建表一起建）
            for name in current.missing_tables:
                for stmt in _new_table_ddl(name):
                    con.execute(stmt)
                summary["created_tables"].append(name)
            # 2) 加列（NOT NULL 一律显式 SQL DEFAULT）
            for table, specs in NEW_COLUMNS.items():
                present = set(_column_names(con, table))
                added: list[str] = []
                for spec in specs:
                    if spec.name in present:
                        continue
                    con.execute(f'ALTER TABLE "{table}" ADD COLUMN {spec.ddl()}')
                    added.append(spec.name)
                if added:
                    summary["added_columns"][table] = added
            # 3) 索引：既有表 3 个 + 已存在新表上缺失的索引
            for index_name, table, ddl in OLD_TABLE_INDEXES:
                if index_name not in _index_names(con, table):
                    con.execute(ddl)
                    summary["created_indexes"].append(index_name)
            for table in NEW_TABLES:
                if not _table_exists(con, table):
                    continue
                present = set(_index_names(con, table))
                for index in sorted(
                    _metadata_table(table).indexes,
                    key=lambda item: item.name or "",
                ):
                    if index.name and index.name not in present:
                        con.execute(
                            str(CreateIndex(index).compile(dialect=_dialect()))
                        )
                        summary["created_indexes"].append(index.name)
            # 4) 事务内对账：旧列数据 hash / FTS 快照 / 结构完整
            after = _baseline(con)
            problems: list[str] = []
            if after["digests"] != baseline["digests"]:
                problems.append("旧表旧列数据哈希发生变化")
            if after["fts"] != baseline["fts"]:
                problems.append("retrieval_chunks FTS 对象发生意外变化")
            result = verify(con, require_marker=False)
            if not result["ok"]:
                problems.extend(result["problems"])
            if problems:
                raise RuntimeError("；".join(problems))
            # 5) 最后写标记
            _ensure_marker_written(con)
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    summary["marker_done"] = True
    summary["verify"] = _verify_fresh(db_path)
    summary["ok"] = bool(summary["verify"].get("ok"))
    return summary


# ---------------------------------------------------------------------------
# Rollback
# ---------------------------------------------------------------------------


def _v2_data_counts(con: sqlite3.Connection) -> dict[str, Any]:
    """回滚会丢弃的 v2 数据预览（新表行数 + 既有表 v2 列非默认/非空计数）。"""
    tables: dict[str, int] = {}
    columns: dict[str, dict[str, int]] = {}
    extra: dict[str, int] = {}
    details: list[str] = []
    has_data = False
    for name in NEW_TABLES:
        if not _table_exists(con, name):
            continue
        count = int(con.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])
        tables[name] = count
        if count:
            has_data = True
            details.append(f"{name}: {count} 行")
    for table, specs in NEW_COLUMNS.items():
        if not _table_exists(con, table):
            continue
        present = set(_column_names(con, table))
        table_cols: dict[str, int] = {}
        for spec in specs:
            if spec.name not in present:
                continue
            col = f'"{spec.name}"'
            if spec.default is None:
                where = f"{col} IS NOT NULL"
            else:
                where = f"{col} IS NOT NULL AND {col} <> {spec.default}"
            count = int(
                con.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE {where}'
                ).fetchone()[0]
            )
            if count:
                table_cols[spec.name] = count
                has_data = True
                details.append(f"{table}.{spec.name}: {count} 行")
        if table_cols:
            columns[table] = table_cols
    if _table_exists(con, "retrieval_chunks") and "chunk_key" in set(
        _column_names(con, "retrieval_chunks")
    ):
        count = int(
            con.execute(
                "SELECT COUNT(*) FROM retrieval_chunks "
                "WHERE chunk_key LIKE 'chk2:%'"
            ).fetchone()[0]
        )
        extra["retrieval_chunks_chk2"] = count
        if count:
            has_data = True
            details.append(f"retrieval_chunks(chk2: 键): {count} 行")
    return {
        "has_data": has_data,
        "tables": tables,
        "columns": columns,
        "extra": extra,
        "details": details,
    }


def build_rollback_plan(con: sqlite3.Connection) -> dict[str, Any]:
    drop_tables = [
        name for name in DROP_TABLE_ORDER if _table_exists(con, name)
    ]
    drop_columns: dict[str, list[str]] = {}
    for table, specs in NEW_COLUMNS.items():
        if not _table_exists(con, table):
            continue
        present = set(_column_names(con, table))
        cols = [spec.name for spec in specs if spec.name in present]
        if cols:
            drop_columns[table] = cols
    drop_indexes: list[str] = []
    for index_name, table, _ in OLD_TABLE_INDEXES:
        if _table_exists(con, table) and index_name in _index_names(con, table):
            drop_indexes.append(index_name)
    if _table_exists(con, "chunk_generations") and (
        PARTIAL_ACTIVE_INDEX in _index_names(con, "chunk_generations")
    ):
        drop_indexes.append(PARTIAL_ACTIVE_INDEX)
    marker_done = _marker_done(con)
    v2_data = _v2_data_counts(con)
    return {
        "marker_done": marker_done,
        "pending": bool(drop_tables or drop_columns or drop_indexes or marker_done),
        "drop_tables": drop_tables,
        "drop_columns": drop_columns,
        "drop_indexes": drop_indexes,
        "v2_data": v2_data,
        "requires_allow_data_loss": bool(v2_data["has_data"]),
    }


def _rollback_problems(
    con: sqlite3.Connection, baseline: dict[str, Any]
) -> dict[str, Any]:
    problems: list[str] = []
    warnings: list[str] = []
    for name in NEW_TABLES:
        if _table_exists(con, name):
            problems.append(f"回滚后仍存在新表：{name}")
    for table, specs in NEW_COLUMNS.items():
        present = set(_column_names(con, table))
        leftover = [spec.name for spec in specs if spec.name in present]
        if leftover:
            problems.append(f"回滚后 {table} 仍残留新列：{leftover}")
        actual_idx = set(_index_names(con, table))
        expected_old_idx = {
            index.name
            for index in _metadata_table(table).indexes
            if index.name is not None
            and index.name not in {name for name, _, _ in OLD_TABLE_INDEXES}
        }
        for name in sorted(expected_old_idx - actual_idx):
            problems.append(f"回滚后旧索引丢失：{table}.{name}")
        for name in sorted(actual_idx - expected_old_idx):
            warnings.append(f"回滚后 {table} 多出索引：{name}")
    for index_name, table, _ in OLD_TABLE_INDEXES:
        if _table_exists(con, table) and index_name in _index_names(con, table):
            problems.append(f"回滚后仍存在新索引：{index_name}")
    if _marker_done(con):
        problems.append("回滚后迁移标记仍存在")
    after = _baseline(con)
    if after["digests"] != baseline["digests"]:
        problems.append("回滚后旧表旧列数据哈希与迁移前不一致")
    if after["fts"] != baseline["fts"]:
        problems.append("回滚后 FTS 对象与迁移前不一致")
    if after["counts"] != baseline["counts"]:
        problems.append("回滚后旧表行数与迁移前不一致")
    integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        problems.append(f"PRAGMA integrity_check 失败：{integrity}")
    return {
        "ok": not problems,
        "problems": problems,
        "warnings": warnings,
        "integrity_check": integrity,
        "digests_match": after["digests"] == baseline["digests"],
        "fts_untouched": after["fts"] == baseline["fts"],
        "counts": after["counts"],
    }


def rollback_changes(
    db_path: Path,
    database_url: str,
    *,
    backup_dir: str | None = None,
    allow_data_loss: bool = False,
) -> dict[str, Any]:
    con = _connect_ro(db_path)
    try:
        plan = build_rollback_plan(con)
        baseline = _baseline(con)
    finally:
        con.close()
    summary: dict[str, Any] = {
        "database": database_url,
        "db_path": str(db_path),
        "mode": "rollback",
        "dry_run": False,
        "noop": False,
        "ok": False,
        "dropped_tables": [],
        "dropped_columns": {},
        "dropped_indexes": [],
        "backup": None,
        "backup_info": None,
        "v2_data": plan["v2_data"],
        "requires_allow_data_loss": bool(plan["v2_data"]["has_data"]),
        "allow_data_loss": bool(allow_data_loss),
        "verify": None,
    }
    if not plan["pending"]:
        summary["noop"] = True
        summary["ok"] = True
        return summary
    if plan["v2_data"]["has_data"] and not allow_data_loss:
        summary["blocked"] = "v2_data_present"
        summary["error"] = (
            "检测到 v2 数据（详见 v2_data）：回滚会丢弃新表行/新列值，默认拒绝；"
            "确认丢弃请显式加 --allow-data-loss"
        )
        return summary
    summary["backup"] = backup_sqlite(db_path, backup_dir, kind="rollback")
    summary["backup_info"] = _backup_info(
        summary["backup"],
        integrity="ok",
        counts=baseline["counts"],
    )
    if allow_data_loss and plan["v2_data"]["has_data"]:
        summary["data_loss_acknowledged"] = True
    con = _connect_rw(db_path)
    dropped_tables: list[str] = []
    dropped_columns: dict[str, list[str]] = {}
    dropped_indexes: list[str] = []
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            current = build_rollback_plan(con)
            # 1) 先删新索引（否则 DROP COLUMN 会因列被索引引用而失败）
            for index_name, table, _ in OLD_TABLE_INDEXES:
                if (
                    _table_exists(con, table)
                    and index_name in _index_names(con, table)
                ):
                    con.execute(f'DROP INDEX IF EXISTS "{index_name}"')
                    dropped_indexes.append(index_name)
            if _table_exists(con, "chunk_generations") and (
                PARTIAL_ACTIVE_INDEX in _index_names(con, "chunk_generations")
            ):
                con.execute(f'DROP INDEX IF EXISTS "{PARTIAL_ACTIVE_INDEX}"')
                dropped_indexes.append(PARTIAL_ACTIVE_INDEX)
            # 2) 删 21 列（不支持 DROP COLUMN 时重建表）
            for table, specs in NEW_COLUMNS.items():
                present = set(_column_names(con, table))
                cols = [spec.name for spec in specs if spec.name in present]
                if cols:
                    _drop_columns(con, table, cols)
                    dropped_columns[table] = cols
            # 3) 删 3 张新表
            for table in DROP_TABLE_ORDER:
                if _table_exists(con, table):
                    con.execute(f'DROP TABLE "{table}"')
                    dropped_tables.append(table)
            # 4) 删标记行（_migration_marker 表与其他迁移共用，保留表本身）
            if _table_exists(con, "_migration_marker"):
                con.execute(
                    "DELETE FROM _migration_marker WHERE name = ?", (MARKER,)
                )
            # 5) 事务内对账
            result = _rollback_problems(con, baseline)
            if not result["ok"]:
                raise RuntimeError("；".join(result["problems"]))
            summary["verify"] = result
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    summary["dropped_tables"] = dropped_tables
    summary["dropped_columns"] = dropped_columns
    summary["dropped_indexes"] = dropped_indexes
    summary["planned"] = {
        "drop_tables": current["drop_tables"],
        "drop_columns": current["drop_columns"],
        "drop_indexes": current["drop_indexes"],
    }
    summary["counts"] = dict(baseline["counts"])
    summary["ok"] = bool(
        summary["verify"].get("ok") if summary.get("verify") else False
    )
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WeKnora v2 数据层迁移（默认 dry-run；--apply 才写）"
    )
    parser.add_argument("--apply", action="store_true", help="真正写入数据库")
    parser.add_argument(
        "--rollback", action="store_true", help="回滚（删 v2 新增表/列/索引）"
    )
    parser.add_argument(
        "--verify", action="store_true", help="只做对账检查，不写库"
    )
    parser.add_argument(
        "--database-url",
        "--db-url",
        dest="database_url",
        help="目标数据库 URL（建议指向副本库；默认 settings.database_url）",
    )
    parser.add_argument(
        "--backup-dir", help="备份目录（默认 <库所在目录>/backups）"
    )
    parser.add_argument(
        "--allow-main",
        action="store_true",
        help=(
            "允许写主库（当前检出/git 主检出 backend/data/docwise.db；"
            "需负责人单独批准）"
        ),
    )
    parser.add_argument(
        "--allow-data-loss",
        action="store_true",
        help="回滚时允许丢弃已存在的 v2 数据（默认拒绝并输出预览）",
    )
    return parser.parse_args(argv)


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.apply and args.verify:
        raise SystemExit("--verify 不能与 --apply 同用")
    if args.verify and args.rollback:
        raise SystemExit("--verify 不能与 --rollback 同用")
    if args.allow_data_loss and not args.rollback:
        raise SystemExit("--allow-data-loss 仅用于 --rollback")
    database_url = args.database_url or settings.database_url
    db_path = resolve_db_path(database_url)
    if not db_path.exists():
        raise SystemExit(f"数据库文件不存在：{db_path}")
    if args.apply and not args.allow_main and _is_main_db(db_path):
        _print_json(
            {
                "database": database_url,
                "db_path": str(db_path),
                "mode": "rollback" if args.rollback else "apply",
                "dry_run": False,
                "blocked": "main_db_guard",
                "error": (
                    "拒绝写入主库 backend/data/docwise.db："
                    "需负责人批准并显式加 --allow-main"
                ),
                "backup": None,
            }
        )
        return 2
    if args.verify:
        result = _verify_fresh(db_path)
        _print_json(
            {
                "database": database_url,
                "db_path": str(db_path),
                "mode": "verify",
                "dry_run": True,
                "ok": result["ok"],
                "verify": result,
                "backup": None,
            }
        )
        return 0 if result["ok"] else 1
    if args.rollback:
        if not args.apply:
            con = _connect_ro(db_path)
            try:
                plan = build_rollback_plan(con)
            finally:
                con.close()
            _print_json(
                {
                    "database": database_url,
                    "db_path": str(db_path),
                    "mode": "rollback",
                    "dry_run": True,
                    "backup": None,
                    "allow_data_loss": bool(args.allow_data_loss),
                    "would_block": bool(
                        plan["v2_data"]["has_data"]
                        and not args.allow_data_loss
                    ),
                    **plan,
                }
            )
            return 0
        try:
            payload = rollback_changes(
                db_path,
                database_url,
                backup_dir=args.backup_dir,
                allow_data_loss=args.allow_data_loss,
            )
        except (RuntimeError, sqlite3.Error, OSError) as exc:
            _print_json(
                {
                    "database": database_url,
                    "db_path": str(db_path),
                    "mode": "rollback",
                    "dry_run": False,
                    "ok": False,
                    "error": str(exc),
                    "backup": None,
                }
            )
            return 1
        _print_json(payload)
        if payload.get("blocked") == "v2_data_present":
            return 3
        return 0 if payload.get("ok", True) else 1
    if not args.apply:
        con = _connect_ro(db_path)
        try:
            plan = build_plan(con, database_url, db_path)
        finally:
            con.close()
        _print_json(plan_payload(plan, mode="dry-run"))
        return 0
    try:
        payload = apply_changes(db_path, database_url, backup_dir=args.backup_dir)
    except (RuntimeError, sqlite3.Error, OSError) as exc:
        _print_json(
            {
                "database": database_url,
                "db_path": str(db_path),
                "mode": "apply",
                "dry_run": False,
                "ok": False,
                "error": str(exc),
                "backup": None,
            }
        )
        return 1
    _print_json(payload)
    return 0 if payload.get("ok", True) and payload.get("verify", {}).get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
