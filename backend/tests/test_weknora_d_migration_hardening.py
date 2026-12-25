"""D-W4.5-1：迁移脚本安全加固测试（H1/H2/M1/M2/M3/L1/L3）。

全部只在 tmp_path 副本/合成目录上运行：**不访问主库**、不调任何模型。
旧 20 个迁移用例保持原样（test_weknora_d_migration.py）。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_weknora_d_migration import (
    _apply,
    _con,
    _legacy_db,
    _run,
    _snapshot,
)

from app import models
from scripts import migrate_weknora_v2 as mig

# ---------------------------------------------------------------------------
# H1：worktree 主库保护（当前检出 + git 主检出 + 环境变量覆盖）
# ---------------------------------------------------------------------------


def test_h1_main_db_paths_cover_git_main_checkout(tmp_path, monkeypatch) -> None:
    main_root = tmp_path / "main-repo"
    (main_root / ".git" / "worktrees" / "platform").mkdir(parents=True)
    main_db = main_root / "backend" / "data" / "docwise.db"
    main_db.parent.mkdir(parents=True)
    main_db.write_bytes(b"")

    wt_root = tmp_path / "platform-worktree"
    (wt_root / "backend" / "data").mkdir(parents=True)
    (wt_root / ".git").write_text(
        f"gitdir: {(main_root / '.git' / 'worktrees' / 'platform').as_posix()}\n",
        encoding="utf-8",
    )

    paths = mig._main_db_paths_for(wt_root)
    assert main_db.resolve() in paths
    assert (wt_root / "backend" / "data" / "docwise.db").resolve() in paths

    env_db = tmp_path / "env-main.db"
    monkeypatch.setenv(mig.MAIN_DB_ENV, str(env_db))
    monkeypatch.setattr(mig, "BACKEND_DIR", wt_root / "backend")
    monkeypatch.setattr(
        mig, "MAIN_DB_PATH", (wt_root / "backend" / "data" / "docwise.db").resolve()
    )
    assert mig._is_main_db(main_db) is True
    assert mig._is_main_db(env_db) is True
    assert mig._is_main_db((tmp_path / "other.db").resolve()) is False


def test_h1_main_guard_blocks_git_main_checkout_write(
    tmp_path, capsys, monkeypatch
) -> None:
    main_root = tmp_path / "main-repo"
    (main_root / ".git" / "worktrees" / "platform").mkdir(parents=True)
    main_db = main_root / "backend" / "data" / "docwise.db"
    main_db.parent.mkdir(parents=True)
    main_db.write_bytes(b"")

    wt_root = tmp_path / "platform-worktree"
    (wt_root / "backend" / "data").mkdir(parents=True)
    (wt_root / ".git").write_text(
        f"gitdir: {(main_root / '.git' / 'worktrees' / 'platform').as_posix()}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(mig, "BACKEND_DIR", wt_root / "backend")
    monkeypatch.setattr(
        mig, "MAIN_DB_PATH", (wt_root / "backend" / "data" / "docwise.db").resolve()
    )
    monkeypatch.delenv(mig.MAIN_DB_ENV, raising=False)

    url = f"sqlite:///{main_db.as_posix()}"
    code, payload = _run(capsys, ["--database-url", url, "--apply"])
    assert code == 2
    assert payload["blocked"] == "main_db_guard"
    assert payload["backup"] is None
    assert main_db.read_bytes() == b""
    assert not (main_db.parent / "backups").exists()


def test_h1_env_main_db_override_is_blocked(tmp_path, capsys, monkeypatch) -> None:
    env_db = tmp_path / "custom-main.db"
    env_db.write_bytes(b"")
    monkeypatch.setenv(mig.MAIN_DB_ENV, str(env_db))
    url = f"sqlite:///{env_db.as_posix()}"
    code, payload = _run(capsys, ["--database-url", url, "--apply"])
    assert code == 2
    assert payload["blocked"] == "main_db_guard"


# ---------------------------------------------------------------------------
# M1：只读连接 query_only（含 WAL 回退路径）
# ---------------------------------------------------------------------------


def test_m1_connect_ro_sets_query_only_and_blocks_writes(tmp_path) -> None:
    db_path = tmp_path / "ro.db"
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE t (id INTEGER)")
    con.commit()
    con.close()

    ro = mig._connect_ro(db_path)
    try:
        assert ro.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t VALUES (1)")
    finally:
        ro.close()


def test_m1_connect_ro_fallback_also_query_only(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "wal.db"
    con = sqlite3.connect(str(db_path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t (id INTEGER)")
    con.commit()
    con.close()

    real_connect = sqlite3.connect

    def fake_connect(*args, **kwargs):
        if kwargs.get("uri"):
            raise sqlite3.OperationalError("unable to open database file")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(mig.sqlite3, "connect", fake_connect)
    ro = mig._connect_ro(db_path)
    try:
        assert ro.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO t VALUES (1)")
    finally:
        ro.close()


# ---------------------------------------------------------------------------
# M3 / L1 / L3：备份元数据、按模式命名、失败清理与重试
# ---------------------------------------------------------------------------


def test_m3_backup_metadata_and_mode_naming(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    applied = _apply(capsys, tmp_path, url)
    info = applied["backup_info"]
    assert info is not None
    assert info["path"] == applied["backup"]
    assert "-apply-" in Path(info["path"]).name
    assert info["size_bytes"] > 0
    assert len(info["sha256"]) == 64
    assert info["integrity_check"] == "ok"
    assert info["counts"] == applied["counts"]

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
    assert code == 0, rolled
    rinfo = rolled["backup_info"]
    assert rinfo is not None
    assert "-rollback-" in Path(rinfo["path"]).name
    assert rinfo["integrity_check"] == "ok"
    assert rinfo["counts"] == rolled["counts"]


def test_m3_backup_failure_cleans_partial_and_retries(
    tmp_path, monkeypatch
) -> None:
    db_path, _ = _legacy_db(tmp_path)
    out_dir = tmp_path / "backups-fail"
    real_vacuum = mig._vacuum_into
    monkeypatch.setattr(mig.time, "sleep", lambda _seconds: None)

    def always_fail(con, target):
        target.write_bytes(b"partial")
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(mig, "_vacuum_into", always_fail)
    with pytest.raises(SystemExit, match="备份失败"):
        mig.backup_sqlite(db_path, str(out_dir))
    assert list(out_dir.glob("*.db")) == []

    # 第一次失败（留下半成品）→ 清理后重试成功，目录里只有完整备份
    calls = {"n": 0}

    def flaky(con, target):
        calls["n"] += 1
        if calls["n"] == 1:
            target.write_bytes(b"partial")
            raise sqlite3.OperationalError("database is locked")
        return real_vacuum(con, target)

    monkeypatch.setattr(mig, "_vacuum_into", flaky)
    backup = mig.backup_sqlite(db_path, str(out_dir), kind="apply")
    assert calls["n"] == 2
    assert Path(backup).exists()
    assert list(out_dir.glob("*.db")) == [Path(backup)]


# ---------------------------------------------------------------------------
# H2：回滚遇 v2 数据默认拒绝 + 预览 + --allow-data-loss
# ---------------------------------------------------------------------------


def _seed_v2_data(db_path: Path) -> None:
    con = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        con.execute(
            "UPDATE retrieval_chunks SET generation = 'g2', "
            "logical_key = 'lk:1:paragraph:ev', node_ids = '[\"n1\"]' "
            "WHERE chunk_id = 1"
        )
        con.execute(
            "UPDATE documents SET active_generation = 'g2' WHERE document_id = 1"
        )
        con.execute(
            "UPDATE retrieval_chunk_revisions SET generation = 'g2' "
            "WHERE revision_id = 1"
        )
    finally:
        con.close()


def test_h2_rollback_preview_and_default_refuse_with_data(
    tmp_path, capsys
) -> None:
    db_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)
    _seed_v2_data(db_path)
    before = _snapshot(db_path)
    backup_dir = tmp_path / "rollback-backups"

    code, preview = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--backup-dir",
            str(backup_dir),
        ],
    )
    assert code == 0
    assert preview["v2_data"]["has_data"] is True
    assert preview["requires_allow_data_loss"] is True
    assert preview["would_block"] is True
    assert preview["v2_data"]["columns"]["retrieval_chunks"]["generation"] == 1
    assert preview["v2_data"]["columns"]["retrieval_chunks"]["logical_key"] == 1
    assert preview["v2_data"]["columns"]["retrieval_chunks"]["node_ids"] == 1
    assert preview["v2_data"]["columns"]["documents"]["active_generation"] == 1
    assert (
        preview["v2_data"]["columns"]["retrieval_chunk_revisions"]["generation"]
        == 1
    )
    assert _snapshot(db_path) == before
    assert not backup_dir.exists()

    code, blocked = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--backup-dir",
            str(backup_dir),
        ],
    )
    assert code == 3
    assert blocked["blocked"] == "v2_data_present"
    assert "--allow-data-loss" in blocked["error"]
    assert blocked["backup"] is None
    assert blocked["v2_data"]["has_data"] is True
    assert _snapshot(db_path) == before
    assert not backup_dir.exists()

    code, allowed = _run(
        capsys,
        [
            "--database-url",
            url,
            "--rollback",
            "--apply",
            "--allow-data-loss",
            "--backup-dir",
            str(backup_dir),
        ],
    )
    assert code == 0, allowed
    assert allowed["noop"] is False
    assert allowed["ok"] is True
    assert allowed["data_loss_acknowledged"] is True
    assert allowed["v2_data"]["has_data"] is True
    assert allowed["backup"] is not None
    assert allowed["verify"]["ok"] is True
    con = _con(db_path)
    try:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert not (tables & set(mig.NEW_TABLES))
    finally:
        con.close()


def test_h2_v2_data_counts_new_tables(tmp_path, capsys) -> None:
    db_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)
    engine = create_engine(f"sqlite:///{db_path.as_posix()}")
    try:
        with Session(engine) as session:
            session.add(
                models.ChunkGeneration(
                    document_id=1,
                    parse_artifact_id=1,
                    generation="g2",
                    chunker_version="weknora-chunker-2.0.0",
                    status="building",
                    created_by="system",
                )
            )
            session.add(
                models.EmbeddingCache(
                    cache_key="k1",
                    model="bge-m3",
                    model_version="v",
                    text_sha256="sha",
                    dim=2,
                    vector=b"\x00\x01",
                )
            )
            session.add(
                models.VisionIngestJob(
                    document_id=1,
                    user_id=1,
                    status="queued",
                )
            )
            session.commit()
    finally:
        engine.dispose()

    con = _con(db_path)
    try:
        counts = mig._v2_data_counts(con)
    finally:
        con.close()
    assert counts["has_data"] is True
    assert counts["tables"]["chunk_generations"] == 1
    assert counts["tables"]["embedding_cache"] == 1
    assert counts["tables"]["vision_ingest_jobs"] == 1
    assert any("chunk_generations" in item for item in counts["details"])


def test_h2_allow_data_loss_rejected_without_rollback(tmp_path, capsys) -> None:
    _, url = _legacy_db(tmp_path)
    with pytest.raises(SystemExit):
        mig.main(
            ["--database-url", url, "--allow-data-loss"]
        )


# ---------------------------------------------------------------------------
# M2：apply/verify 退出码
# ---------------------------------------------------------------------------


def test_m2_apply_exit_code_nonzero_when_verify_fails(
    tmp_path, capsys, monkeypatch
) -> None:
    db_path, url = _legacy_db(tmp_path)
    monkeypatch.setattr(
        mig,
        "_verify_fresh",
        lambda _path: {
            "ok": False,
            "problems": ["injected"],
            "warnings": [],
            "integrity_check": "ok",
            "marker_done": True,
            "counts": {},
        },
    )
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
    assert code == 1
    assert payload["ok"] is False
    assert payload["verify"]["ok"] is False
    # 事务已提交但退出码如实非零；结构已落地
    con = _con(db_path)
    try:
        assert mig._marker_done(con)
    finally:
        con.close()


def test_m2_noop_apply_exit_code_nonzero_when_verify_fails(
    tmp_path, capsys, monkeypatch
) -> None:
    db_path, url = _legacy_db(tmp_path)
    _apply(capsys, tmp_path, url)
    monkeypatch.setattr(
        mig,
        "_verify_fresh",
        lambda _path: {
            "ok": False,
            "problems": ["drift"],
            "warnings": [],
            "integrity_check": "ok",
            "marker_done": True,
            "counts": {},
        },
    )
    code, payload = _run(capsys, ["--database-url", url, "--apply"])
    assert code == 1
    assert payload["noop"] is True
    assert payload["ok"] is False
    assert payload["verify"]["ok"] is False


def test_m2_apply_cli_error_returns_nonzero_json(
    tmp_path, capsys, monkeypatch
) -> None:
    _, url = _legacy_db(tmp_path)
    real_verify = mig.verify

    def broken_verify(con, *, require_marker=True):
        result = real_verify(con, require_marker=require_marker)
        if result["ok"]:
            result = dict(result)
            result["ok"] = False
            result["problems"] = list(result["problems"]) + ["注入失败"]
        return result

    monkeypatch.setattr(mig, "verify", broken_verify)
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
    assert code == 1
    assert payload["ok"] is False
    assert "注入失败" in payload["error"]
