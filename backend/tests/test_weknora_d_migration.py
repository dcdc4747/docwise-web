"""W2-D1：WeKnora v2 迁移脚本 `migrate_weknora_v2.py` 测试。

所有用例只在 `tmp_path` 里自建 SQLite 副本：**不访问主库 `backend/data/docwise.db`**
（`_legacy_db` 内显式断言路径不等于主库），不调任何模型，不触碰 FTS 旧结构之外的库。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app import models
from app.db import Base
from scripts import migrate_decouple_v1 as decouple_mig
from scripts import migrate_weknora_v2 as mig

BACKEND_DIR = Path(__file__).resolve().parent.parent
MAIN_DB = (BACKEND_DIR / "data" / "docwise.db").resolve()

LEGACY_COLS = {
    "documents": ["document_id", "user_id", "filename", "status"],
    "parse_artifacts": ["parse_artifact_id", "document_id", "markdown"],
    "tables": ["table_uid", "table_key", "header_rows", "rows", "markdown"],
    "retrieval_chunks": [
        "chunk_id",
        "chunk_key",
        "chunk_type",
        "text",
        "revision",
        "status",
    ],
    "retrieval_chunk_revisions": [
        "revision_id",
        "chunk_key",
        "revision",
        "action",
        "after_json",
    ],
}


# ---------------------------------------------------------------------------
# 夹具：一份"已走完 decouple_v1、尚未迁 v2"的副本库（带 v1 数据与 FTS）
# ---------------------------------------------------------------------------


def _engine(db_path: Path):
    return create_engine(f"sqlite:///{db_path.as_posix()}")


def _seed_legacy(engine) -> None:
    with Session(engine) as session:
        session.add(
            models.User(
                id=1,
                username="u1",
                password_hash="x",
                role="user",
                is_active=True,
            )
        )
        session.add(
            models.Task(
                id=50,
                user_id=1,
                filename="paper.pdf",
                status="completed",
                source_lang="en",
                target_lang="zh",
                text_source="text-layer",
            )
        )
        session.flush()
        session.add(
            models.Document(
                document_id=1,
                legacy_task_id=50,
                user_id=1,
                filename="paper.pdf",
                mime="application/pdf",
                source_lang="en",
                target_lang="zh",
                status="active",
            )
        )
        session.add(
            models.ParseArtifact(
                parse_artifact_id=1,
                document_id=1,
                version=1,
                is_current=True,
                parser="pymupdf",
                parser_version="1.0.0",
                mode="text-layer",
                status="ok",
                page_count=3,
                markdown="# Title",
            )
        )
        session.add(
            models.ParsedTable(
                table_uid=1,
                document_id=1,
                parse_artifact_id=1,
                table_key="tbl:1:1",
                table_number="1",
                page=1,
                header_rows=[["A", "B"]],
                rows=[["1", "2"]],
                markdown="| A | B |\n| --- | --- |\n| 1 | 2 |",
                n_rows=1,
                n_cols=2,
            )
        )
        session.add(
            models.RetrievalChunk(
                chunk_id=1,
                document_id=1,
                parse_artifact_id=1,
                chunk_key="chk:1:paragraph:1:1:abcd1234",
                chunk_type="paragraph",
                chunk_level="paragraph",
                ordinal=1,
                page=1,
                text="hello world",
                content_hash="h1",
                status="active",
                editable=True,
                locked=False,
                revision=2,
                index_state="fresh",
            )
        )
        session.add(
            models.RetrievalChunk(
                chunk_id=2,
                document_id=1,
                parse_artifact_id=1,
                chunk_key="chk:1:table:1:2:beef5678",
                chunk_type="table",
                chunk_level="table",
                ordinal=2,
                page=1,
                text="A B 1 2",
                content_hash="h2",
                status="active",
                editable=False,
                table_protected=True,
                table_key="tbl:1:1",
                revision=1,
            )
        )
        session.add(
            models.RetrievalChunkRevision(
                revision_id=1,
                chunk_key="chk:1:paragraph:1:1:abcd1234",
                revision=1,
                action="create",
                after_json={"text": "hello"},
                actor="system",
            )
        )
        session.add(
            models.RetrievalChunkRevision(
                revision_id=2,
                chunk_key="chk:1:paragraph:1:1:abcd1234",
                revision=2,
                action="edit",
                before_json={"text": "hello"},
                after_json={"text": "hello world"},
                actor="user",
                actor_user_id=1,
                note="manual",
            )
        )
        session.commit()


def _strip_v2(engine) -> None:
    """把 create_all 的库还原成"未迁 v2"：删 3 索引 → 21 列 → 3 新表。"""
    with engine.begin() as conn:
        for index_name, _, _ in mig.OLD_TABLE_INDEXES:
            conn.execute(text(f'DROP INDEX IF EXISTS "{index_name}"'))
        for table, specs in mig.NEW_COLUMNS.items():
            for spec in specs:
                conn.execute(
                    text(f'ALTER TABLE "{table}" DROP COLUMN "{spec.name}"')
                )
        for table in mig.DROP_TABLE_ORDER:
            conn.execute(text(f'DROP TABLE IF EXISTS "{table}"'))


def _legacy_db(tmp_path: Path, name: str = "legacy.db") -> tuple[Path, str]:
    db_path = (tmp_path / name).resolve()
    assert db_path != MAIN_DB, "测试禁止指向主库"
    engine = _engine(db_path)
    Base.metadata.create_all(bind=engine)
    _seed_legacy(engine)
    _strip_v2(engine)
    with engine.begin() as conn:
        decouple_mig.ensure_decouple_fts(conn)
    engine.dispose()
    return db_path, f"sqlite:///{db_path.as_posix()}"


def _fresh_db(tmp_path: Path, name: str = "fresh.db") -> tuple[Path, str]:
    db_path = (tmp_path / name).resolve()
    assert db_path != MAIN_DB, "测试禁止指向主库"
    engine = _engine(db_path)
    Base.metadata.create_all(bind=engine)
    engine.dispose()
    return db_path, f"sqlite:///{db_path.as_posix()}"


# ---------------------------------------------------------------------------
# 独立快照（不调用被测脚本的哈希实现）
# ---------------------------------------------------------------------------


def _con(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    return con


def _snapshot(db_path: Path) -> dict:
    """旧表的表结构 + 全量行 + FTS 对象 SQL（排除共享的 _migration_marker）。"""
    con = _con(db_path)
    try:
        tables = sorted(
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
            if not row[0].startswith("sqlite_")
            and not row[0].startswith("retrieval_chunks_fts")
            and row[0] != "_migration_marker"
        )
        data = {}
        for table in tables:
            cols = [
                row[1]
                for row in con.execute(f'PRAGMA table_info("{table}")')
            ]
            rows = con.execute(
                f'SELECT * FROM "{table}" ORDER BY 1'
            ).fetchall()
            data[table] = {
                "columns": cols,
                "rows": [tuple(row) for row in rows],
            }
        fts = con.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE name LIKE 'retrieval_chunks_fts%' ORDER BY name"
        ).fetchall()
        return {
            "tables": data,
            "fts": [tuple(row) for row in fts],
        }
    finally:
        con.close()


def _fts_state(db_path: Path) -> dict:
    con = _con(db_path)
    try:
        hits = con.execute(
            "SELECT rowid, chunk_key FROM retrieval_chunks_fts "
            "WHERE retrieval_chunks_fts MATCH 'hello' ORDER BY rowid"
        ).fetchall()
        count = con.execute(
            "SELECT COUNT(*) FROM retrieval_chunks_fts"
        ).fetchone()[0]
        objs = con.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE name LIKE 'retrieval_chunks_fts%' ORDER BY name"
        ).fetchall()
        return {
            "hits": [tuple(row) for row in hits],
            "count": count,
            "objects": [tuple(row) for row in objs],
        }
    finally:
        con.close()


def _projected_rows(
    db_path: Path, table: str, columns: list[str]
) -> list[tuple]:
    con = _con(db_path)
    try:
        cols_sql = ", ".join(f'"{col}"' for col in columns)
        return [
            tuple(row)
            for row in con.execute(
                f'SELECT {cols_sql} FROM "{table}" ORDER BY 1'
            )
        ]
    finally:
        con.close()


def _column_names(db_path: Path, table: str) -> list[str]:
    con = _con(db_path)
    try:
        return [
            row[1] for row in con.execute(f'PRAGMA table_info("{table}")')
        ]
    finally:
        con.close()


def _index_names(db_path: Path, table: str) -> list[str]:
    con = _con(db_path)
    try:
        rows = con.execute(f'PRAGMA index_list("{table}")').fetchall()
        return sorted(
            row[1]
            for row in rows
            if not str(row[1]).startswith("sqlite_autoindex_")
        )
    finally:
        con.close()


def _run(capsys, argv: list[str]) -> tuple[int, dict]:
    code = mig.main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    assert out, "脚本应输出 JSON"
    return code, json.loads(out[-1])


def _apply(capsys, tmp_path: Path, url: str) -> dict:
    code, payload = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0, payload
    return payload


# ---------------------------------------------------------------------------
# 1. dry-run 只读
# ---------------------------------------------------------------------------


def test_dry_run_prints_plan_and_writes_nothing(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    before = _snapshot(db_path)
    backup_dir = tmp_path / "backups"

    code, payload = _run(
        capsys, ["--database-url", url, "--backup-dir", str(backup_dir)]
    )
    assert code == 0
    assert payload["mode"] == "dry-run"
    assert payload["dry_run"] is True
    assert payload["marker_done"] is False
    assert payload["pending"] is True
    assert payload["missing_tables"] == list(mig.NEW_TABLES)
    assert payload["missing_columns_total"] == 21
    assert payload["columns_total"] == 21
    assert sum(len(v) for v in payload["missing_columns"].values()) == 21
    assert payload["missing_indexes"] == [
        name for name, _, _ in mig.OLD_TABLE_INDEXES
    ]
    assert payload["counts"]["retrieval_chunks"] == 2
    assert payload["backup"] is None
    assert not backup_dir.exists()
    assert _snapshot(db_path) == before
    assert "_migration_marker" not in _snapshot(db_path)["tables"]


# ---------------------------------------------------------------------------
# 2. apply：结构、默认值、备份、对账、旧数据零改动
# ---------------------------------------------------------------------------


def test_apply_creates_schema_defaults_and_preserves_old_data(
    tmp_path, capsys
) -> None:
    db_path, url = _legacy_db(tmp_path)
    before = _snapshot(db_path)
    fts_before = _fts_state(db_path)

    payload = _apply(capsys, tmp_path, url)
    assert payload["noop"] is False
    assert payload["created_tables"] == list(mig.NEW_TABLES)
    assert payload["added_columns"] == {
        "documents": ["active_generation"],
        "parse_artifacts": ["markdown_doc", "parser_supports"],
        "tables": [
            "has_spans",
            "render_format",
            "gfm_markdown",
            "html_markdown",
            "cell_spans",
            "header_row_count",
            "caption_text",
        ],
        "retrieval_chunks": [
            "generation",
            "chunker_version",
            "logical_key",
            "node_ids",
            "protected_kinds",
            "table_row_start",
            "table_row_end",
            "carried_from_generation",
            "upstream_changed",
            "source_orphaned",
        ],
        "retrieval_chunk_revisions": ["generation"],
    }
    assert payload["created_indexes"] == [
        name for name, _, _ in mig.OLD_TABLE_INDEXES
    ]
    assert payload["verify"]["ok"] is True
    assert payload["verify"]["marker_done"] is True
    assert payload["verify"]["problems"] == []

    backup = Path(payload["backup"])
    assert backup.exists() and backup.parent == tmp_path / "backups"
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1
    assert mig.MARKER == "weknora_v2_20261225"
    assert sqlite3.connect(str(backup)).execute(
        "PRAGMA integrity_check"
    ).fetchone()[0] == "ok"

    # 旧表数据零改动（按迁移前的旧列逐表全量比对）
    after = _snapshot(db_path)
    for table, info in before["tables"].items():
        assert table in after["tables"], table
        assert (
            _projected_rows(db_path, table, info["columns"]) == info["rows"]
        ), table
    # FTS 结构与可用性未动
    assert _fts_state(db_path) == fts_before
    assert _fts_state(db_path)["count"] == 2
    assert len(_fts_state(db_path)["hits"]) == 1

    # 21 列全部落地、默认值正确、logical_key 不回填
    con = _con(db_path)
    try:
        chunk = con.execute(
            "SELECT generation, chunker_version, logical_key, node_ids, "
            "protected_kinds, table_row_start, table_row_end, "
            "carried_from_generation, upstream_changed, source_orphaned "
            "FROM retrieval_chunks WHERE chunk_id = 1"
        ).fetchone()
        assert tuple(chunk) == (
            "g1",
            "chunk-indexer-1.0.0",
            None,
            "[]",
            "[]",
            None,
            None,
            None,
            0,
            0,
        )
        assert (
            con.execute(
                "SELECT COUNT(*) FROM retrieval_chunks "
                "WHERE logical_key IS NOT NULL"
            ).fetchone()[0]
            == 0
        )
        table_row = con.execute(
            "SELECT has_spans, render_format, gfm_markdown, html_markdown, "
            "cell_spans, header_row_count, caption_text FROM tables"
        ).fetchone()
        assert tuple(table_row) == (0, "gfm", None, None, "[]", 0, None)
        art = con.execute(
            "SELECT markdown_doc, parser_supports FROM parse_artifacts"
        ).fetchone()
        assert tuple(art) == (None, "[]")
        assert (
            con.execute("SELECT active_generation FROM documents").fetchone()[0]
            is None
        )
        assert (
            con.execute(
                "SELECT generation FROM retrieval_chunk_revisions"
            ).fetchone()[0]
            is None
        )
    finally:
        con.close()


def test_orm_roundtrip_after_apply(tmp_path, capsys) -> None:
    """迁移后的库能被现有 ORM 模型正常读取，也能写入 v2 新代行。"""
    db_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)

    engine = _engine(db_path)
    try:
        with Session(engine) as session:
            doc = session.get(models.Document, 1)
            assert doc is not None and doc.active_generation is None
            table = session.get(models.ParsedTable, 1)
            assert table is not None
            assert table.has_spans is False
            assert table.render_format == "gfm"
            assert table.cell_spans == []
            assert table.header_row_count == 0
            assert table.gfm_markdown is None
            art = session.get(models.ParseArtifact, 1)
            assert art is not None
            assert art.parser_supports == []
            assert art.markdown_doc is None
            chunk = session.get(models.RetrievalChunk, 1)
            assert chunk is not None
            assert chunk.generation == "g1"
            assert chunk.chunker_version == "chunk-indexer-1.0.0"
            assert chunk.logical_key is None
            assert chunk.node_ids == []
            assert chunk.protected_kinds == []
            assert chunk.upstream_changed is False
            assert chunk.source_orphaned is False
            rev = session.get(models.RetrievalChunkRevision, 1)
            assert rev is not None and rev.generation is None

            session.add(
                models.RetrievalChunk(
                    document_id=1,
                    parse_artifact_id=1,
                    chunk_key="chk2:1:g2:paragraph:1:1:deadbeef",
                    chunk_type="paragraph",
                    chunk_level="paragraph",
                    ordinal=3,
                    page=1,
                    text="new gen text",
                    content_hash="h3",
                    status="active",
                    generation="g2",
                    chunker_version="weknora-chunker-2.0.0",
                    logical_key="lk:1:paragraph:n:1:p1:1",
                    node_ids=["n:1:p1:3"],
                    protected_kinds=["formula"],
                    table_row_start=None,
                    table_row_end=None,
                )
            )
            session.add(
                models.RetrievalChunkRevision(
                    chunk_key="chk2:1:g2:paragraph:1:1:deadbeef",
                    revision=1,
                    action="create",
                    generation="g2",
                    after_json={"text": "new gen text"},
                    actor="system",
                )
            )
            session.commit()
            saved = session.query(models.RetrievalChunk).filter_by(
                chunk_key="chk2:1:g2:paragraph:1:1:deadbeef"
            ).one()
            assert saved.generation == "g2"
            assert saved.logical_key == "lk:1:paragraph:n:1:p1:1"
            assert saved.node_ids == ["n:1:p1:3"]
            assert saved.protected_kinds == ["formula"]
            rev2 = session.query(models.RetrievalChunkRevision).filter_by(
                chunk_key="chk2:1:g2:paragraph:1:1:deadbeef"
            ).one()
            assert rev2.generation == "g2"
        # 新代行不影响对账（g1 行仍未回填）
        code, verified = _run(capsys, ["--database-url", url, "--verify"])
        assert code == 0 and verified["verify"]["ok"] is True
    finally:
        engine.dispose()


def test_spec_ddl_defaults_enforced_by_sqlite(tmp_path) -> None:
    """每个 NOT NULL 新列的 SQL DEFAULT 必须真的生效（不靠 ORM 默认值）。"""
    db_path = tmp_path / "scratch.db"
    con = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        for table, specs in mig.NEW_COLUMNS.items():
            scratch = f"scratch_{table}"
            con.execute(f"CREATE TABLE {scratch} (id INTEGER PRIMARY KEY)")
            for spec in specs:
                con.execute(f"ALTER TABLE {scratch} ADD COLUMN {spec.ddl()}")
            con.execute(f"INSERT INTO {scratch} (id) VALUES (1)")
            cols = [row[1] for row in con.execute(f"PRAGMA table_info({scratch})")]
            row = con.execute(f"SELECT * FROM {scratch}").fetchone()
            data = dict(zip(cols, row))
            for spec in specs:
                if spec.notnull:
                    expected = spec.default.strip("'")
                    assert str(data[spec.name]) == expected
                else:
                    assert data[spec.name] is None
    finally:
        con.close()


# ---------------------------------------------------------------------------
# 3. 幂等 / 部分状态 / 标记
# ---------------------------------------------------------------------------


def test_second_apply_is_noop_without_new_backup(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    first = _apply(capsys, tmp_path, url)
    assert first["backup"] is not None
    snap = _snapshot(db_path)

    code, second = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0
    assert second["noop"] is True
    assert second["backup"] is None
    assert second["created_tables"] == []
    assert second["added_columns"] == {}
    assert second["created_indexes"] == []
    assert second["verify"]["ok"] is True
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1
    assert _snapshot(db_path) == snap


def test_partial_state_resumes_without_duplicates(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    con = sqlite3.connect(str(db_path), isolation_level=None)
    con.execute(
        'ALTER TABLE documents ADD COLUMN active_generation VARCHAR(32)'
    )
    con.execute(
        "CREATE INDEX ix_retrieval_chunks_chunk_key "
        "ON retrieval_chunks (chunk_key)"
    )
    con.close()

    code, dry = _run(capsys, ["--database-url", url])
    assert code == 0
    assert dry["missing_tables"] == list(mig.NEW_TABLES)
    assert dry["missing_columns"]["documents"] == []
    assert sum(len(v) for v in dry["missing_columns"].values()) == 20
    assert dry["missing_indexes"] == [
        "ix_retrieval_chunks_doc_generation",
        "ix_retrieval_chunks_logical_key",
    ]

    applied = _apply(capsys, tmp_path, url)
    assert applied["verify"]["ok"] is True
    assert "documents" not in applied["added_columns"]
    assert "ix_retrieval_chunks_chunk_key" not in applied["created_indexes"]
    assert "ix_retrieval_chunks_chunk_key" in _index_names(
        db_path, "retrieval_chunks"
    )
    # 迁移后旧行默认值仍正确
    con = _con(db_path)
    try:
        assert con.execute(
            "SELECT generation FROM retrieval_chunks WHERE chunk_id = 1"
        ).fetchone()[0] == "g1"
    finally:
        con.close()

    code, again = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0 and again["noop"] is True


def test_marker_without_schema_is_repaired(tmp_path, capsys) -> None:
    """标记在但结构缺（只信标记会漏建）→ 必须补齐结构并重写标记。"""
    db_path, url = _legacy_db(tmp_path)
    con = sqlite3.connect(str(db_path), isolation_level=None)
    con.execute(
        "CREATE TABLE _migration_marker (name TEXT PRIMARY KEY, done_at TEXT)"
    )
    con.execute(
        "INSERT INTO _migration_marker(name, done_at) VALUES (?, ?)",
        (mig.MARKER, "2026-01-01T00:00:00"),
    )
    con.close()

    code, dry = _run(capsys, ["--database-url", url])
    assert code == 0
    assert dry["marker_done"] is True
    assert dry["pending"] is True
    assert dry["missing_tables"] == list(mig.NEW_TABLES)

    applied = _apply(capsys, tmp_path, url)
    assert applied["noop"] is False
    assert applied["created_tables"] == list(mig.NEW_TABLES)
    assert applied["verify"]["ok"] is True

    code, again = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0 and again["noop"] is True


def test_fresh_create_all_db_only_writes_marker(tmp_path, capsys) -> None:
    db_path, url = _fresh_db(tmp_path)
    code, dry = _run(capsys, ["--database-url", url])
    assert code == 0
    assert dry["missing_tables"] == []
    assert dry["missing_columns_total"] == 0
    assert dry["missing_indexes"] == []
    assert dry["marker_done"] is False
    assert dry["pending"] is True

    applied = _apply(capsys, tmp_path, url)
    assert applied["created_tables"] == []
    assert applied["added_columns"] == {}
    assert applied["created_indexes"] == []
    assert applied["verify"]["ok"] is True
    assert applied["verify"]["marker_done"] is True
    code, again = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0 and again["noop"] is True


# ---------------------------------------------------------------------------
# 4. verify 对账与自愈
# ---------------------------------------------------------------------------


def test_verify_fails_before_apply_and_after_drift(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    code, before = _run(capsys, ["--database-url", url, "--verify"])
    assert code == 1
    assert before["ok"] is False
    assert any("缺表" in item for item in before["verify"]["problems"])

    _apply(capsys, tmp_path, url)
    code, ok = _run(capsys, ["--database-url", url, "--verify"])
    assert code == 0 and ok["ok"] is True

    # 制造漂移：删一个索引 + 删一列
    con = sqlite3.connect(str(db_path), isolation_level=None)
    con.execute("DROP INDEX ix_retrieval_chunks_logical_key")
    con.execute("ALTER TABLE tables DROP COLUMN caption_text")
    con.close()
    code, drifted = _run(capsys, ["--database-url", url, "--verify"])
    assert code == 1
    assert drifted["ok"] is False
    problems = "\n".join(drifted["verify"]["problems"])
    assert "ix_retrieval_chunks_logical_key" in problems
    assert "tables.caption_text" in problems

    # 再 apply 自愈（补列/补索引）
    repaired = _apply(capsys, tmp_path, url)
    assert repaired["noop"] is False
    assert repaired["created_indexes"] == ["ix_retrieval_chunks_logical_key"]
    assert repaired["added_columns"] == {"tables": ["caption_text"]}
    assert repaired["verify"]["ok"] is True
    code, ok = _run(capsys, ["--database-url", url, "--verify"])
    assert code == 0 and ok["ok"] is True


def test_partial_unique_active_generation_index_enforced(
    tmp_path, capsys
) -> None:
    db_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)
    con = _con(db_path)
    try:
        idx_sql = con.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
            (mig.PARTIAL_ACTIVE_INDEX,),
        ).fetchone()[0]
        assert "WHERE status = 'active'" in idx_sql
        insert = (
            "INSERT INTO chunk_generations (document_id, parse_artifact_id, "
            "schema_version, generation, chunker_version, status, stats, "
            "warnings, created_by, created_at) VALUES "
            "(1, 1, 'chunk_generation.v2', ?, 'weknora-chunker-2.0.0', ?, "
            "'{}', '[]', 'system', '2026-12-25T00:00:00')"
        )
        con.execute(insert, ("g2", "active"))
        # 同一文档第二个 active → 部分唯一索引拒绝
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(insert, ("g3", "active"))
        # 多个 superseded 允许
        con.execute(insert, ("g4", "superseded"))
        con.execute(insert, ("g5", "superseded"))
        # 同 (document_id, generation) 唯一约束
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(insert, ("g4", "building"))
        assert con.execute(
            "SELECT COUNT(*) FROM chunk_generations WHERE status = 'active'"
        ).fetchone()[0] == 1
        con.commit()
    finally:
        con.close()
    # 新代登记不破坏 verify（g1 行 logical_key 仍为空）
    code, verified = _run(capsys, ["--database-url", url, "--verify"])
    assert code == 0 and verified["verify"]["ok"] is True


# ---------------------------------------------------------------------------
# 5. Modle 元数据对齐（新表 DDL 与 create_all 一字不差）
# ---------------------------------------------------------------------------


def test_migrated_schema_matches_fresh_create_all(tmp_path, capsys) -> None:
    fresh_path, _ = _fresh_db(tmp_path)
    migrated_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)

    for table in mig.TOUCHED_TABLES:
        fresh_idx = _index_names(fresh_path, table)
        migrated_idx = _index_names(migrated_path, table)
        assert migrated_idx == fresh_idx, table

    # 7 张受影响表：列名集合一致
    for table in mig.TOUCHED_TABLES:
        assert set(_column_names(fresh_path, table)) == set(
            _column_names(migrated_path, table)
        ), table

    # 新表：CREATE TABLE 语句/列定义与 create_all 完全一致
    fresh_con = _con(fresh_path)
    migrated_con = _con(migrated_path)
    try:
        for table in mig.NEW_TABLES:
            fresh_sql = fresh_con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()[0]
            migrated_sql = migrated_con.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()[0]
            assert migrated_sql == fresh_sql, table
            fresh_cols = [
                (r[1], r[2], r[3], r[4], r[5])
                for r in fresh_con.execute(f'PRAGMA table_info("{table}")')
            ]
            migrated_cols = [
                (r[1], r[2], r[3], r[4], r[5])
                for r in migrated_con.execute(f'PRAGMA table_info("{table}")')
            ]
            assert migrated_cols == fresh_cols, table

        # 既有表新增列：类型/非空与 models 一致；默认值按 §15.8.5 显式落 SQL
        for table, specs in mig.NEW_COLUMNS.items():
            fresh_by_name = {
                r[1]: r
                for r in fresh_con.execute(f'PRAGMA table_info("{table}")')
            }
            migrated_by_name = {
                r[1]: r
                for r in migrated_con.execute(f'PRAGMA table_info("{table}")')
            }
            for spec in specs:
                fresh_row = fresh_by_name[spec.name]
                migrated_row = migrated_by_name[spec.name]
                assert migrated_row[2] == fresh_row[2], (table, spec.name)
                assert migrated_row[3] == fresh_row[3], (table, spec.name)
                assert migrated_row[4] == spec.default, (table, spec.name)
                if spec.notnull:
                    assert migrated_row[4] is not None
    finally:
        fresh_con.close()
        migrated_con.close()

    # 模型侧核对：元数据列名/索引名/约束名与脚本常量一致
    for table in mig.NEW_TABLES:
        meta_table = models.Base.metadata.tables[table]
        assert {c.name for c in meta_table.columns} == set(
            _column_names(migrated_path, table)
        )
    assert mig.NEW_COLUMN_COUNT == 21
    assert len(mig.NEW_TABLES) == 3
    assert len(mig.OLD_TABLE_INDEXES) == 3
    assert mig.PARTIAL_ACTIVE_INDEX in _index_names(
        migrated_path, "chunk_generations"
    )


# ---------------------------------------------------------------------------
# 6. 回滚：预览 / 执行 / 旧表零改动 / 重迁
# ---------------------------------------------------------------------------


def test_rollback_preview_does_not_write(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)
    snap = _snapshot(db_path)
    backups_before = len(list((tmp_path / "backups").glob("*.db")))

    code, preview = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0
    assert preview["mode"] == "rollback"
    assert preview["dry_run"] is True
    assert preview["pending"] is True
    assert preview["backup"] is None
    assert preview["drop_tables"] == list(mig.DROP_TABLE_ORDER)
    assert preview["drop_columns"] == {
        "documents": ["active_generation"],
        "parse_artifacts": ["markdown_doc", "parser_supports"],
        "tables": [
            "has_spans",
            "render_format",
            "gfm_markdown",
            "html_markdown",
            "cell_spans",
            "header_row_count",
            "caption_text",
        ],
        "retrieval_chunks": [
            "generation",
            "chunker_version",
            "logical_key",
            "node_ids",
            "protected_kinds",
            "table_row_start",
            "table_row_end",
            "carried_from_generation",
            "upstream_changed",
            "source_orphaned",
        ],
        "retrieval_chunk_revisions": ["generation"],
    }
    assert len(preview["drop_columns"]) == 5
    assert sum(len(v) for v in preview["drop_columns"].values()) == 21
    assert sorted(preview["drop_indexes"]) == sorted(
        [name for name, _, _ in mig.OLD_TABLE_INDEXES]
        + [mig.PARTIAL_ACTIVE_INDEX]
    )
    assert _snapshot(db_path) == snap
    assert len(list((tmp_path / "backups").glob("*.db"))) == backups_before


def test_rollback_apply_restores_legacy_state(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    before = _snapshot(db_path)
    fts_before = _fts_state(db_path)
    _apply(capsys, tmp_path, url)

    code, rolled = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0
    assert rolled["mode"] == "rollback"
    assert rolled["noop"] is False
    assert rolled["backup"] is not None
    assert len(list((tmp_path / "backups").glob("*.db"))) == 2
    assert rolled["dropped_tables"] == list(mig.DROP_TABLE_ORDER)
    assert sum(len(v) for v in rolled["dropped_columns"].values()) == 21
    assert len(rolled["dropped_indexes"]) == 4
    assert rolled["verify"]["ok"] is True
    assert rolled["verify"]["problems"] == []
    assert rolled["verify"]["digests_match"] is True
    assert rolled["verify"]["fts_untouched"] is True

    # 3 表 / 21 列 / 4 索引 / 标记全没了
    con = _con(db_path)
    try:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert not (tables & set(mig.NEW_TABLES))
        assert tables & set(mig.TOUCHED_TABLES) == set(mig.MODIFIED_TABLES)
        for table, specs in mig.NEW_COLUMNS.items():
            cols = set(_column_names(db_path, table))
            assert not ({spec.name for spec in specs} & cols), table
        for index_name, table, _ in mig.OLD_TABLE_INDEXES:
            assert index_name not in _index_names(db_path, table)
        if "chunk_generations" in tables:
            assert mig.PARTIAL_ACTIVE_INDEX not in _index_names(
                db_path, "chunk_generations"
            )
        # 既有旧索引保留（例如 doc_status / parent / table / unique）
        assert "ix_retrieval_chunks_doc_status" in _index_names(
            db_path, "retrieval_chunks"
        )
        assert "ix_tables_document_number" in _index_names(db_path, "tables")
        # 标记行删除，共享表 _migration_marker 保留为空表
        assert (
            con.execute(
                "SELECT COUNT(*) FROM _migration_marker WHERE name = ?",
                (mig.MARKER,),
            ).fetchone()[0]
            == 0
        )
    finally:
        con.close()

    after = _snapshot(db_path)
    assert after["tables"] == before["tables"]
    assert after["fts"] == before["fts"]
    assert _fts_state(db_path) == fts_before
    assert _fts_state(db_path)["count"] == 2

    code, verified = _run(capsys, ["--database-url", url, "--verify"])
    assert code == 1  # 回滚后 v2 结构不存在，verify 如实不通过


def test_rollback_noop_when_clean_and_idempotent(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    # 未迁移库直接 rollback --apply → noop、不备份
    code, clean = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0
    assert clean["noop"] is True
    assert clean["backup"] is None
    assert not (tmp_path / "backups").exists()

    _apply(capsys, tmp_path, url)
    code, first = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0 and first["noop"] is False
    backups_after_first = len(list((tmp_path / "backups").glob("*.db")))

    code, second = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0
    assert second["noop"] is True
    assert second["backup"] is None
    assert len(list((tmp_path / "backups").glob("*.db"))) == backups_after_first


def test_rollback_then_reapply_is_consistent(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    before = _snapshot(db_path)
    first = _apply(capsys, tmp_path, url)
    schema_first = {
        table: _column_names(db_path, table) for table in mig.MODIFIED_TABLES
    }
    code, rolled = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0 and rolled["verify"]["ok"] is True
    assert _snapshot(db_path)["tables"] == before["tables"]

    second = _apply(capsys, tmp_path, url)
    assert second["noop"] is False
    assert second["created_tables"] == list(mig.NEW_TABLES)
    assert second["verify"]["ok"] is True
    schema_second = {
        table: _column_names(db_path, table) for table in mig.MODIFIED_TABLES
    }
    assert schema_second == schema_first
    assert second["verify"]["counts"] == first["verify"]["counts"]
    assert len(list((tmp_path / "backups").glob("*.db"))) == 3

    code, again = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--backup-dir",
            str(tmp_path / "backups"),
        ],
    )
    assert code == 0 and again["noop"] is True


# ---------------------------------------------------------------------------
# 7. 原子性 / 重建表回退 / 主库保护 / 非法 URL
# ---------------------------------------------------------------------------


def test_apply_failure_rolls_back_atomically(
    tmp_path, capsys, monkeypatch
) -> None:
    db_path, url = _legacy_db(tmp_path)
    before = _snapshot(db_path)
    real_verify = mig.verify

    def broken_verify(con, *, require_marker=True):
        result = real_verify(con, require_marker=require_marker)
        if result["ok"]:
            result = dict(result)
            result["ok"] = False
            result["problems"] = list(result["problems"]) + ["注入失败"]
        return result

    monkeypatch.setattr(mig, "verify", broken_verify)
    with pytest.raises(RuntimeError, match="注入失败"):
        mig.apply_changes(db_path, url, backup_dir=str(tmp_path / "backups"))

    # DDL 整批回滚：表/列/索引/标记都不残留，旧数据不变（备份文件保留）
    assert _snapshot(db_path) == before
    con = _con(db_path)
    try:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert not (tables & set(mig.NEW_TABLES))
        assert "_migration_marker" not in tables
        for table, specs in mig.NEW_COLUMNS.items():
            cols = set(_column_names(db_path, table))
            assert not ({spec.name for spec in specs} & cols), table
    finally:
        con.close()
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1


def test_force_rebuild_fallback_preserves_data_indexes_triggers(
    tmp_path, capsys
) -> None:
    """老版本 SQLite 无 DROP COLUMN 的退路：重建表仍保住数据/索引/FTS 触发器。"""
    db_path, url = _legacy_db(tmp_path)
    before_apply = _snapshot(db_path)["tables"]
    _apply(capsys, tmp_path, url)

    con = sqlite3.connect(str(db_path), isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        con.execute("BEGIN IMMEDIATE")
        for index_name, table, _ in mig.OLD_TABLE_INDEXES:
            if table == "retrieval_chunks":
                con.execute(f'DROP INDEX IF EXISTS "{index_name}"')
        mig._drop_columns(
            con,
            "retrieval_chunks",
            [spec.name for spec in mig.NEW_COLUMNS["retrieval_chunks"]],
            force_rebuild=True,
        )
        mig._drop_columns(
            con,
            "tables",
            [spec.name for spec in mig.NEW_COLUMNS["tables"]],
            force_rebuild=True,
        )
        mig._drop_columns(
            con,
            "documents",
            [spec.name for spec in mig.NEW_COLUMNS["documents"]],
            force_rebuild=True,
        )
        con.execute("COMMIT")
    finally:
        con.close()

    # 列已删、旧列数据不变
    assert "generation" not in _column_names(db_path, "retrieval_chunks")
    for table in ("retrieval_chunks", "tables", "documents"):
        legacy = before_apply[table]
        assert _column_names(db_path, table) == legacy["columns"], table
        assert (
            _projected_rows(db_path, table, legacy["columns"]) == legacy["rows"]
        ), table
    # 旧索引与 FTS 触发器都被重建，FTS 仍可查
    idx = _index_names(db_path, "retrieval_chunks")
    assert "ix_retrieval_chunks_doc_status" in idx
    assert "ix_retrieval_chunks_parent" in idx
    assert "ix_retrieval_chunks_table" in idx
    assert "ix_retrieval_chunks_chunk_key" not in idx
    fts = _fts_state(db_path)
    assert fts["count"] == 2
    assert [hit[1] for hit in fts["hits"]] == [
        "chk:1:paragraph:1:1:abcd1234"
    ]
    trigger_names = {
        row[1] for row in fts["objects"] if row[0] == "trigger"
    }
    assert trigger_names == {
        "retrieval_chunks_fts_ai",
        "retrieval_chunks_fts_ad",
        "retrieval_chunks_fts_au",
    }


def test_main_db_guard_blocks_write_but_dry_run_allowed(
    tmp_path, capsys, monkeypatch
) -> None:
    assert mig.MAIN_DB_PATH == MAIN_DB
    assert mig._is_main_db(MAIN_DB) is True
    assert mig._is_main_db((tmp_path / "other.db").resolve()) is False

    db_path, url = _legacy_db(tmp_path, name="fake_main.db")
    monkeypatch.setattr(mig, "MAIN_DB_PATH", db_path.resolve())
    before = _snapshot(db_path)
    backup_dir = tmp_path / "backups"

    # dry-run / verify 只读允许
    code, dry = _run(capsys, ["--database-url", url])
    assert code == 0 and dry["dry_run"] is True

    # 写操作默认拒绝（退出码 2），不写库、不备份
    for argv in (
        ["--database-url", url, "--apply"],
        ["--database-url", url, "--rollback", "--apply"],
    ):
        code, blocked = _run(
            capsys, [*argv, "--backup-dir", str(backup_dir)]
        )
        assert code == 2
        assert blocked["blocked"] == "main_db_guard"
        assert blocked["backup"] is None
    assert not backup_dir.exists()
    assert _snapshot(db_path) == before

    # 显式 --allow-main（仅假主库路径）才放行
    code, allowed = _run(
        capsys,
        [
            "--database-url",
            url,
            "--apply",
            "--allow-main",
            "--backup-dir",
            str(backup_dir),
        ],
    )
    assert code == 0 and allowed["verify"]["ok"] is True


def test_non_sqlite_or_missing_db_is_rejected(tmp_path) -> None:
    with pytest.raises(SystemExit):
        mig.resolve_db_path("postgresql://u:p@localhost/db")
    with pytest.raises(SystemExit):
        mig.resolve_db_path("sqlite:///:memory:")
    with pytest.raises(SystemExit):
        mig.main(
            ["--database-url", f"sqlite:///{(tmp_path / 'nope.db').as_posix()}"]
        )
    # 缺少旧表的空库 / 别的库：明确拒绝，不乱建表
    bogus = tmp_path / "bogus.db"
    bogus_con = sqlite3.connect(str(bogus))
    try:
        bogus_con.execute("CREATE TABLE unrelated (id INTEGER PRIMARY KEY)")
        bogus_con.commit()
    finally:
        bogus_con.close()
    with pytest.raises(SystemExit):
        mig.main(["--database-url", f"sqlite:///{bogus.as_posix()}"])


def test_cli_flag_combinations_rejected(tmp_path) -> None:
    _, url = _legacy_db(tmp_path)
    with pytest.raises(SystemExit):
        mig.main(["--database-url", url, "--apply", "--verify"])
    with pytest.raises(SystemExit):
        mig.main(["--database-url", url, "--rollback", "--verify"])
