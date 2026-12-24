"""W1-A1：解耦共享类型、Parser 协议、RetrievalService facade、新表与迁移脚本测试。"""

from __future__ import annotations

import json

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.db import Base
from app.decouple import contracts
from app.decouple.parsers.base import Parser
from app.decouple.retrieval_service import (
    RetrievalServiceFacade,
    configured_backend,
    result_to_legacy_ask,
)
from app.engine import BlockState
from scripts import migrate_decouple_v1 as mig

CAP_E5 = "Table E.5: Neutral PAH flux ratios for log 3.00."
BODY_E5 = (
    "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17 "
    "small low 1.771 0.374 4.314 0.310 3.952"
)


def _fresh_legacy_db(tmp_path):
    """造一个“旧库”：create_all 后摘掉解耦新表/FTS，只留旧表。"""
    db_path = tmp_path / "legacy.db"
    url = f"sqlite:///{db_path.as_posix()}"
    engine = create_engine(url)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as conn:
        for name in mig.FTS_TRIGGERS:
            conn.execute(text(f"DROP TRIGGER IF EXISTS {name}"))
        conn.execute(text(f'DROP TABLE IF EXISTS "{mig.FTS_TABLE}"'))
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in mig.NEW_TABLES:
                conn.execute(text(f'DROP TABLE IF EXISTS "{table.name}"'))
    return engine, url


def _seed_legacy(engine) -> None:
    with Session(engine) as session:
        user = models.User(
            id=1, username="u1", password_hash="x", role="user", is_active=True
        )
        session.add(user)
        session.flush()
        done = models.Task(
            id=50,
            user_id=1,
            filename="paper.pdf",
            original_path="D:/fake/paper.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source="text-layer",
            structure={"headings": [{"block_id": "p21_b152", "level": 2, "text": "E"}]},
        )
        failed = models.Task(
            id=51,
            user_id=1,
            filename="bad.pdf",
            original_path="D:/fake/bad.pdf",
            status="failed",
            error_message="boom",
        )
        orphan = models.Task(
            id=52,
            user_id=None,
            filename="orphan.pdf",
            status="completed",
        )
        session.add_all([done, failed, orphan])
        session.flush()
        session.add_all(
            [
                models.TaskBlock(
                    task_id=50,
                    block_id="p21_b152",
                    text=CAP_E5,
                    status=BlockState.SUCCESS,
                    translated=None,
                    layout={"y0": 53.6, "y1": 63.6, "page_h": 842.0},
                ),
                models.TaskBlock(
                    task_id=50,
                    block_id="p21_b9001",
                    text=BODY_E5,
                    status=BlockState.SUCCESS,
                    translated=None,
                    layout={
                        "source": "text-layer-backfill",
                        "page": 22,
                        "x0": 72.0,
                        "y0": 79.6,
                        "x1": 520.0,
                        "y1": 188.7,
                        "table_id": "E.5",
                        "table_label": "Table E.5",
                        "table_caption": CAP_E5,
                        "table_caption_block_id": "p21_b152",
                        "table_header": "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6",
                    },
                ),
                models.TaskBlock(
                    task_id=50,
                    block_id="p21_b1",
                    text="正文原文",
                    status=BlockState.SUCCESS,
                    translated="正文译文",
                    layout={"source": "text-layer", "y0": 200.0, "y1": 220.0},
                ),
                models.TaskBlock(
                    task_id=51,
                    block_id="p0_b1",
                    text="failed block",
                    status=BlockState.FAILED,
                    translated=None,
                    layout=None,
                ),
            ]
        )
        session.commit()


def _snapshot_old(engine) -> dict[str, list[tuple]]:
    out = {}
    with engine.connect() as conn:
        for table in ("tasks", "task_blocks", "users"):
            rows = conn.execute(text(f'SELECT * FROM "{table}" ORDER BY 1')).fetchall()
            out[table] = [tuple(r) for r in rows]
    return out


def test_contract_types_and_enums() -> None:
    assert contracts.CONTRACT_VERSION == "decoupling-v1.1"
    assert "text-layer-backfill" in contracts.SOURCE_CHANNELS
    assert "verified_cross_modal" in contracts.EVIDENCE_STATUSES
    assert "table" in contracts.CHUNK_TYPES
    loc = contracts.SourceLocator(
        document_id=50, parse_artifact_id=501, page=22, block_id="p21_b9001",
        table_key="tbl:50:E.5", table_number="E.5",
    )
    ev = contracts.Evidence(
        document_id=50, parse_artifact_id=501, evidence_key="ev:50:p21_b9001",
        text="x", source_locator=loc,
        evidence_status=contracts.EvidenceStatus.UNVERIFIED,
    )
    data = ev.to_dict()
    assert data["schema_version"] == "evidence.v1"
    assert data["source_locator"]["page"] == 22
    assert data["evidence_status"] == "unverified"
    chunk = contracts.RetrievalChunk(
        document_id=50, parse_artifact_id=501, chunk_key="chk:1", text="t",
        chunk_type="table", table_protected=True, header_context="h",
    )
    cdata = chunk.to_dict()
    assert cdata["schema_version"] == "retrieval_chunk.v1"
    assert cdata["table_protected"] is True
    assert cdata["editable"] is True
    assert cdata["locked"] is False


def test_parser_protocol_runtime_check() -> None:
    class DummyParser:
        name = "dummy"
        version = "1.0.0"

        def parse(self, document, source_path, options=None):
            raise NotImplementedError

    assert isinstance(DummyParser(), Parser)


class _FakeBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def retrieve(self, query):
        self.calls.append(("retrieve", query))
        return contracts.RetrievalResult(
            requested=query.mode,
            used="chunk_hybrid_rerank",
            items=[
                contracts.RetrievalHit(
                    chunk_key="chk:50:paragraph:22:1:abcd",
                    document_id=50,
                    legacy_block_id="p21_b9001",
                    text="t",
                )
            ],
        )

    def get_chunks(self, *, user_id, chunk_keys, include_parent=False):
        self.calls.append(("get_chunks", user_id, tuple(chunk_keys), include_parent))
        return []

    def rebuild_index(self, *, user_id, document_id, parse_artifact_id=None,
                      preserve_edits=True):
        self.calls.append(("rebuild", document_id))
        return contracts.IndexReport(created=1)

    def edit_chunk(self, *, user_id, chunk_key, text, note=None):
        self.calls.append(("edit", chunk_key, text))
        return contracts.RetrievalChunk(
            document_id=50, parse_artifact_id=501, chunk_key=chunk_key, text=text
        )

    def rollback_chunk(self, *, user_id, chunk_key, revision):
        self.calls.append(("rollback", chunk_key, revision))
        return contracts.RetrievalChunk(
            document_id=50, parse_artifact_id=501, chunk_key=chunk_key, text="old"
        )


def test_retrieval_service_facade_delegates_and_defaults_legacy(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    assert configured_backend() == "legacy"
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    assert configured_backend() == "chunks"
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "bogus")
    assert configured_backend() == "legacy"

    backend = _FakeBackend()
    facade = RetrievalServiceFacade(backend, name="chunks")
    result = facade.retrieve(contracts.RetrievalQuery(user_id=1, query="q"))
    assert result.contract_version == "decoupling-v1.1"
    assert facade.get_chunks(user_id=1, chunk_keys=["k"]) == []
    assert facade.rebuild_index(user_id=1, document_id=50).created == 1
    assert facade.edit_chunk(user_id=1, chunk_key="k", text="new").text == "new"
    assert facade.rollback_chunk(user_id=1, chunk_key="k", revision=1).text == "old"
    assert [c[0] for c in backend.calls] == [
        "retrieve", "get_chunks", "rebuild", "edit", "rollback"
    ]
    legacy = result_to_legacy_ask(result)
    assert legacy["mode"] == "hybrid"
    assert legacy["source_block_ids"] == ["p21_b9001"]


def test_new_models_create_all_has_all_tables(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
    tables = set(inspect(engine).get_table_names())
    for name in mig.NEW_TABLES:
        assert name in tables, name
    assert "tasks" in tables and "task_blocks" in tables


def test_migration_dry_run_apply_idempotent_rollback(tmp_path, capsys) -> None:
    engine, url = _fresh_legacy_db(tmp_path)
    _seed_legacy(engine)
    before_old = _snapshot_old(engine)
    backup_dir = tmp_path / "backups"

    # dry-run：不建表、不写数据
    assert mig.main(["--database-url", url, "--backup-dir", str(backup_dir)]) == 0
    dry = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert dry["dry_run"] is True
    assert dry["mode"] == "dry-run"
    assert dry["missing_tables"] == list(mig.NEW_TABLES)
    assert dry["counts"]["tasks"] == 3
    assert dry["counts"]["documents_est"] == 2
    assert dry["counts"]["evidence_est"] == 3
    tables_after_dry = set(inspect(engine).get_table_names())
    assert not (tables_after_dry & set(mig.NEW_TABLES))
    assert _snapshot_old(engine) == before_old

    # apply：建表 + 迁移 + 备份
    assert (
        mig.main(["--database-url", url, "--apply", "--backup-dir", str(backup_dir)])
        == 0
    )
    applied = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert applied["dry_run"] is False
    assert applied["backup"] and (tmp_path / "backups").exists()
    assert len(list(backup_dir.glob("*.db"))) == 1
    c = applied["counts"]
    assert c["documents"] == 2
    assert c["tasks_skipped_no_owner"] == 1
    assert c["tasks_skipped_non_completed"] == 1
    assert c["parse_artifacts"] == 1
    assert c["tables"] == 1
    assert c["evidence"] == 3
    assert c["chunks"] == 3
    assert c["translation_jobs"] == 2
    assert c["translation_artifacts"] == 2
    assert c["translation_bindings"] == 1  # 仅 p21_b1 有译文
    assert _snapshot_old(engine) == before_old  # 旧表零改动

    tables_after = set(inspect(engine).get_table_names())
    for name in mig.NEW_TABLES:
        assert name in tables_after
    assert mig.FTS_TABLE in tables_after

    with Session(engine) as session:
        doc = session.scalar(
            select(models.Document).where(models.Document.legacy_task_id == 50)
        )
        assert doc is not None and doc.user_id == 1 and doc.status == "active"
        artifact = session.scalar(
            select(models.ParseArtifact).where(
                models.ParseArtifact.document_id == doc.document_id
            )
        )
        assert artifact is not None
        assert artifact.parser == "legacy-task-blocks"
        assert artifact.markdown is None
        assert artifact.page_count == 22
        assert artifact.structure and artifact.structure["headings"][0]["level"] == 2
        table = session.scalar(select(models.ParsedTable))
        assert table is not None
        assert table.table_key == f"tbl:{doc.document_id}:E.5"
        assert table.table_number == "E.5"
        assert table.caption_block_id == "p21_b152"
        assert table.header_rows == [
            ["Size", "Ionization", "3.3/6.2", "6.2/7.7", "7.7/8.6"]
        ]
        assert table.rows == [] and table.raw_text and "1.771" in table.raw_text
        assert table.quality["trust"] == "legacy_unstructured"
        evidence = {
            e.legacy_block_id: e
            for e in session.scalars(select(models.EvidenceItem)).all()
        }
        assert evidence["p21_b9001"].table_number == "E.5"
        assert evidence["p21_b9001"].evidence_status == "unverified"
        assert evidence["p21_b1"].translated_text == "正文译文"
        assert evidence["p21_b1"].evidence_key == f"ev:{doc.document_id}:p21_b1"
        chunks = {
            c.evidence_key: c
            for c in session.scalars(select(models.RetrievalChunk)).all()
        }
        table_chunk = chunks[f"ev:{doc.document_id}:p21_b9001"]
        assert table_chunk.chunk_type == "table"
        assert table_chunk.table_protected is True
        assert table_chunk.header_context.startswith("Size Ionization")
        assert table_chunk.text.startswith("Size Ionization")
        assert table_chunk.revision == 1 and table_chunk.editable is True
        para_chunk = chunks[f"ev:{doc.document_id}:p21_b1"]
        assert para_chunk.chunk_type == "paragraph"
        assert para_chunk.table_protected is False
        revs = session.scalars(select(models.RetrievalChunkRevision)).all()
        assert len(revs) == 3 and all(r.action == "create" for r in revs)
        bindings = session.scalars(select(models.TranslationBinding)).all()
        assert len(bindings) == 1 and bindings[0].translated_text == "正文译文"

    # FTS 可检索（trigram）
    with engine.connect() as conn:
        hit = conn.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                'WHERE retrieval_chunks_fts MATCH \'"1.771"\''
            )
        ).fetchall()
    assert hit

    # 二次 apply：幂等（noop）
    assert (
        mig.main(["--database-url", url, "--apply", "--backup-dir", str(backup_dir)])
        == 0
    )
    again = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert again.get("noop") is True
    assert again["counts"]["documents"] == 0
    with Session(engine) as session:
        assert len(session.scalars(select(models.Document)).all()) == 2

    # rollback 预览：不删
    assert mig.main(["--database-url", url, "--rollback"]) == 0
    preview = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert preview["dry_run"] is True and preview["drop_tables"]
    assert mig.FTS_TABLE in set(inspect(engine).get_table_names())

    # rollback 执行：新表/FTS 消失，旧表仍零改动
    assert mig.main(
        [
            "--database-url", url, "--rollback", "--apply",
            "--backup-dir", str(backup_dir),
        ]
    ) == 0
    rolled = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rolled["mode"] == "rollback" and rolled["dropped"]
    tables_final = set(inspect(engine).get_table_names())
    assert not (tables_final & set(mig.NEW_TABLES))
    assert mig.FTS_TABLE not in tables_final
    assert _snapshot_old(engine) == before_old
    assert len(list(backup_dir.glob("*.db"))) == 2  # apply + rollback 各备份一次
