"""W1-D1：legacy 适配器测试（旧 task_blocks → RetrievalService 协议）。"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from helpers import TEST_ADMIN_ID, TEST_USER_ID
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.db import Base, SessionLocal, ensure_fts
from app.decouple.adapters.legacy_adapter import (
    LegacyRetrievalService,
    requested_table_ids,
)
from app.decouple.contracts import RetrievalQuery
from app.decouple.retrieval_service import (
    RetrievalService,
    RetrievalServiceFacade,
    result_to_legacy_ask,
)
from app.engine import BlockState
from scripts import migrate_decouple_v1 as mig

CAP_E5 = "Table E.5: Neutral PAH flux ratios for log 3.00."
BODY_E5 = (
    "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17 "
    "small low 1.771 0.374 4.314 0.310 3.952"
)
HEADER_E5 = "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6"


def _make_task(
    blocks: list[dict],
    *,
    user_id: int = TEST_USER_ID,
    archived_at=None,
    deleted_at=None,
    text_source: str = "text-layer",
) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = models.Task(
            user_id=user_id,
            filename="paper.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source=text_source,
            archived_at=archived_at,
            deleted_at=deleted_at,
        )
        session.add(task)
        session.flush()
        for item in blocks:
            session.add(
                models.TaskBlock(
                    task_id=task.id,
                    block_id=item["block_id"],
                    text=item.get("text", ""),
                    translated=item.get("translated"),
                    layout=item.get("layout"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def _standard_blocks() -> list[dict]:
    return [
        {
            "block_id": "p21_b152",
            "text": CAP_E5,
            "layout": {"y0": 53.6, "y1": 63.6, "page_h": 842.0},
        },
        {
            "block_id": "p21_b9001",
            "text": BODY_E5,
            "layout": {
                "source": "text-layer-backfill",
                "page": 22,
                "x0": 72.0,
                "y0": 79.6,
                "x1": 520.0,
                "y1": 188.7,
                "table_id": "E.5",
                "table_label": "Table E.5",
                "table_caption": CAP_E5,
                "table_header": HEADER_E5,
            },
        },
        {
            "block_id": "p21_b1",
            "text": "正文原文",
            "translated": "正文译文",
            "layout": {"source": "text-layer", "y0": 200.0, "y1": 220.0},
        },
    ]


def _hash8(document_id: int, block_id: str) -> str:
    return hashlib.sha256(f"{document_id}|{block_id}".encode()).hexdigest()[:8]


def test_legacy_adapter_implements_protocol_and_maps_hits() -> None:
    task_id = _make_task(_standard_blocks())
    service = LegacyRetrievalService()
    assert isinstance(service, RetrievalService)

    result = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[task_id],
            query="1.771",
            mode="fts",
        )
    )
    assert result.contract_version == "decoupling-v1.1"
    assert result.used == "legacy_fts"
    assert result.degraded is False
    assert result.trace_id

    by_block = {hit.legacy_block_id: hit for hit in result.items}
    assert "p21_b9001" in by_block
    table_hit = by_block["p21_b9001"]
    # 未迁移时 document_id 退回旧 task_id（兼容且如实）
    assert table_hit.document_id == task_id
    assert table_hit.legacy_task_id == task_id
    assert table_hit.evidence_key == f"ev:{task_id}:p21_b9001"
    expected_chunk_key = (
        f"chk:{task_id}:table:22:2:{_hash8(task_id, 'p21_b9001')}"
    )
    assert table_hit.chunk_key == expected_chunk_key
    assert table_hit.table_number == "E.5"
    assert table_hit.table_key == f"tbl:{task_id}:E.5"
    assert table_hit.page == 22
    assert table_hit.chunk_type == "table"
    assert table_hit.chunk_level == "table"
    assert table_hit.text == f"{HEADER_E5}\n{BODY_E5}"
    assert table_hit.text.startswith(HEADER_E5)
    assert {"legacy", "table_body", "table_protected"} <= set(table_hit.flags)
    assert table_hit.source_locator.block_id == "p21_b9001"
    assert table_hit.source_locator.page == 22
    assert table_hit.source_locator.bbox == [72.0, 79.6, 520.0, 188.7]
    assert table_hit.source_locator.table_number == "E.5"
    assert table_hit.source_channel == "text-layer-backfill"
    assert table_hit.evidence_status == "unverified"
    assert table_hit.revision == 1
    assert "fts" in table_hit.scores and "fts" in table_hit.ranks

    # 旧 /ask 兼容形状可直接由适配器结果生成
    legacy = result_to_legacy_ask(result)
    assert legacy["mode"] == "fts"
    assert "p21_b9001" in legacy["source_block_ids"]
    assert legacy["retrieval"]["used"] == "legacy_fts"

    # caption 块（文字形如表题）与普通段落
    cap = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[task_id],
            query="Neutral PAH flux ratios",
            mode="fts",
        )
    )
    cap_blocks = {hit.legacy_block_id: hit for hit in cap.items}
    assert cap_blocks["p21_b152"].chunk_type == "caption"
    assert "table_caption" in cap_blocks["p21_b152"].flags
    assert cap_blocks["p21_b152"].table_number == "E.5"

    para = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[task_id],
            query="正文译文",
            mode="fts",
        )
    )
    para_hit = {hit.legacy_block_id: hit for hit in para.items}["p21_b1"]
    assert para_hit.chunk_type == "paragraph"
    assert para_hit.table_number is None
    assert para_hit.evidence_key == f"ev:{task_id}:p21_b1"


def test_legacy_adapter_scope_ownership_trash_archive() -> None:
    own_id = _make_task(_standard_blocks())
    other_id = _make_task(_standard_blocks(), user_id=TEST_ADMIN_ID)
    archived_id = _make_task(
        _standard_blocks(), archived_at=__import__("datetime").datetime(2026, 1, 1)
    )
    deleted_id = _make_task(
        _standard_blocks(), deleted_at=__import__("datetime").datetime(2026, 1, 1)
    )
    service = LegacyRetrievalService()
    for foreign in (other_id, archived_id, deleted_id):
        result = service.retrieve(
            RetrievalQuery(
                user_id=TEST_USER_ID,
                document_ids=[foreign],
                query="1.771",
                mode="fts",
            )
        )
        assert result.items == []

    # 全库范围只返回本人的有效文献
    library = service.retrieve(
        RetrievalQuery(user_id=TEST_USER_ID, query="1.771", mode="fts")
    )
    assert {hit.legacy_task_id for hit in library.items} == {own_id}
    assert library.used == "legacy_fts"


def test_legacy_adapter_library_scope_and_table_number_filter() -> None:
    first_id = _make_task(_standard_blocks())
    second_id = _make_task(
        [
            {
                "block_id": "p0_b1",
                "text": "another 1.771 body",
                "layout": {"source": "text-layer"},
            }
        ]
    )
    service = LegacyRetrievalService()
    result = service.retrieve(
        RetrievalQuery(user_id=TEST_USER_ID, query="1.771", mode="auto")
    )
    assert {hit.legacy_task_id for hit in result.items} == {first_id, second_id}
    assert result.used == "legacy_fts"
    assert result.degraded is False

    # requested=hybrid 在全库范围只做 FTS → 如实标 degraded
    hybrid = service.retrieve(
        RetrievalQuery(user_id=TEST_USER_ID, query="1.771", mode="hybrid")
    )
    assert hybrid.used == "legacy_fts"
    assert hybrid.degraded is True
    assert hybrid.fallback_reason == "legacy_library_scope_fts_only"

    # 显式表号筛选：保留同表号块与非表块，排除其它表
    with SessionLocal() as session:
        other_table = models.Task(
            user_id=TEST_USER_ID,
            filename="t2.pdf",
            status="completed",
            text_source="text-layer",
        )
        session.add(other_table)
        session.flush()
        session.add(
            models.TaskBlock(
                task_id=other_table.id,
                block_id="p0_b9",
                text="1.771 other table",
                layout={"table_id": "E.6", "table_header": "a b"},
                status=BlockState.SUCCESS,
            )
        )
        session.commit()
        other_table_id = other_table.id
    filtered = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            query="1.771",
            mode="fts",
            table_numbers=["E.5"],
        )
    )
    assert all(
        hit.table_number in (None, "E.5") for hit in filtered.items
    )
    assert all(hit.legacy_task_id != other_table_id for hit in filtered.items)
    assert any(hit.table_number == "E.5" for hit in filtered.items)
    assert requested_table_ids("看 Table E.5 的数值") == {"E.5"}


def test_legacy_adapter_get_chunks_roundtrip_and_ownership() -> None:
    task_id = _make_task(_standard_blocks())
    service = LegacyRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[task_id],
            query="1.771",
            mode="fts",
        )
    )
    table_hit = next(
        hit for hit in result.items if hit.legacy_block_id == "p21_b9001"
    )
    chunks = service.get_chunks(
        user_id=TEST_USER_ID, chunk_keys=[table_hit.chunk_key]
    )
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.chunk_key == table_hit.chunk_key
    assert chunk.evidence_key == table_hit.evidence_key
    assert chunk.text == table_hit.text
    assert chunk.table_protected is True
    assert chunk.header_context == HEADER_E5
    assert chunk.parse_artifact_id == 0  # 未迁移：无 ParseArtifact，如实占位
    assert chunk.editable is True and chunk.locked is False
    assert chunk.content_hash == hashlib.sha256(chunk.text.encode()).hexdigest()

    # 非本人取不到（不暴露存在性）
    assert service.get_chunks(user_id=TEST_ADMIN_ID, chunk_keys=[chunk.chunk_key]) == []
    assert service.get_chunks(user_id=TEST_USER_ID, chunk_keys=[]) == []
    assert service.get_chunks(user_id=TEST_USER_ID, chunk_keys=["bogus"]) == []


def test_legacy_adapter_uses_migrated_document_id_and_artifact() -> None:
    task_id = _make_task(_standard_blocks())
    with SessionLocal() as session:
        doc = models.Document(
            user_id=TEST_USER_ID,
            legacy_task_id=task_id,
            filename="paper.pdf",
            status="active",
        )
        session.add(doc)
        session.flush()
        artifact = models.ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="legacy-task-blocks",
            parser_version="legacy-task-blocks-1.0.0",
            mode="legacy",
            status="ok",
            page_count=22,
            pages=[],
            structure=None,
            warnings=["legacy-migration"],
        )
        session.add(artifact)
        session.commit()
        doc_id, artifact_id = doc.document_id, artifact.parse_artifact_id

    service = LegacyRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[doc_id],
            query="1.771",
            mode="fts",
        )
    )
    hit = next(hit for hit in result.items if hit.legacy_block_id == "p21_b9001")
    assert hit.document_id == doc_id
    assert hit.legacy_task_id == task_id
    assert hit.evidence_key == f"ev:{doc_id}:p21_b9001"
    assert hit.chunk_key == (
        f"chk:{doc_id}:table:22:2:{_hash8(doc_id, 'p21_b9001')}"
    )
    chunks = service.get_chunks(user_id=TEST_USER_ID, chunk_keys=[hit.chunk_key])
    assert chunks and chunks[0].parse_artifact_id == artifact_id


def test_legacy_adapter_honest_unsupported_operations() -> None:
    service = LegacyRetrievalService()
    report = service.rebuild_index(user_id=TEST_USER_ID, document_id=1)
    assert report.created == 0 and report.errors
    with pytest.raises(NotImplementedError):
        service.edit_chunk(user_id=TEST_USER_ID, chunk_key="k", text="t")
    with pytest.raises(NotImplementedError):
        service.rollback_chunk(user_id=TEST_USER_ID, chunk_key="k", revision=1)


def test_legacy_adapter_empty_query_and_filters() -> None:
    _make_task(_standard_blocks(), text_source="ocr")
    service = LegacyRetrievalService()
    empty = service.retrieve(
        RetrievalQuery(user_id=TEST_USER_ID, query="   ", mode="fts")
    )
    assert empty.items == [] and empty.used == "legacy_fts"

    ocr_only = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            query="1.771",
            mode="fts",
            filters={"source_channel": ["ocr"]},
        )
    )
    # 表体块的 layout.source 明确是 text-layer-backfill，不应被 ocr 过滤命中
    assert all(hit.source_channel == "ocr" for hit in ocr_only.items)

    text_layer = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            query="1.771",
            mode="fts",
            filters={"source_channel": ["text-layer-backfill"]},
        )
    )
    assert text_layer.items
    assert all(
        hit.source_channel == "text-layer-backfill" for hit in text_layer.items
    )


def test_legacy_adapter_hybrid_mode_maps_legacy_result(monkeypatch) -> None:
    task_id = _make_task(_standard_blocks())
    fake_candidate = SimpleNamespace(
        block_id="p21_b9001",
        scores={"rerank": 0.9},
        ranks={"rerank": 1},
        flags=["table_body"],
    )
    fake_result = SimpleNamespace(
        used="hybrid_rerank",
        items=[fake_candidate],
        stages=[{"name": "rerank", "ok": True, "n_in": 1, "n_out": 1, "ms": 1.0}],
        degraded=False,
        fallback_reason=None,
        error=None,
    )
    calls: list[dict] = []

    def fake_retrieve(db, **kwargs):
        calls.append(kwargs)
        return fake_result

    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    monkeypatch.setattr(
        "app.services.retrieval.retrieve", fake_retrieve, raising=False
    )
    service = LegacyRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[task_id],
            query="1.771",
            mode="auto",
        )
    )
    assert calls and calls[0]["task_id"] == task_id
    assert result.used == "legacy_hybrid_rerank"
    assert result.degraded is False
    assert len(result.items) == 1
    hit = result.items[0]
    assert hit.legacy_block_id == "p21_b9001"
    assert hit.scores == {"rerank": 0.9}
    assert hit.ranks == {"rerank": 1}
    assert "legacy" in hit.flags and "table_body" in hit.flags


def test_legacy_adapter_keys_match_migration_output(tmp_path) -> None:
    """同一份旧数据：适配器视图与迁移脚本产出的 chunk 键/文本口径一致。"""
    engine = create_engine(f"sqlite:///{(tmp_path / 'parity.db').as_posix()}")
    Base.metadata.create_all(bind=engine)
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
        session.flush()
        task = models.Task(
            id=50,
            user_id=1,
            filename="paper.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source="text-layer",
        )
        session.add(task)
        session.flush()
        for item in _standard_blocks():
            session.add(
                models.TaskBlock(
                    task_id=50,
                    block_id=item["block_id"],
                    text=item.get("text", ""),
                    translated=item.get("translated"),
                    layout=item.get("layout"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()

    with engine.connect() as conn:
        todo = mig.plan(conn, "")
    mig.apply(engine, todo)

    with Session(engine) as session:
        doc = session.scalar(
            select(models.Document).where(models.Document.legacy_task_id == 50)
        )
        assert doc is not None
        migrated = {
            row.chunk_key: row
            for row in session.scalars(select(models.RetrievalChunk)).all()
        }
        migrated_evidence = {
            row.legacy_block_id: row.evidence_key
            for row in session.scalars(select(models.EvidenceItem)).all()
        }
        doc_id = doc.document_id

    service = LegacyRetrievalService(session_factory=lambda: Session(engine))
    chunks = service.get_chunks(
        user_id=1, chunk_keys=sorted(migrated.keys())
    )
    assert len(chunks) == 3
    for chunk in chunks:
        row = migrated[chunk.chunk_key]
        assert chunk.evidence_key == row.evidence_key
        assert chunk.text == row.text
        assert chunk.chunk_type == row.chunk_type
        assert chunk.chunk_level == row.chunk_level
        assert chunk.table_key == row.table_key
        assert chunk.table_protected == row.table_protected
        assert chunk.header_context == row.header_context
        assert chunk.page == row.page
        assert chunk.source_channel == row.source_channel
        assert chunk.evidence_status == row.evidence_status
        assert chunk.document_id == doc_id
        block_id = row.source_locator["block_id"]
        assert chunk.evidence_key == migrated_evidence[block_id]
    engine.dispose()


def test_legacy_adapter_facade_delegates_and_handles_errors(monkeypatch) -> None:
    task_id = _make_task(_standard_blocks())
    facade = RetrievalServiceFacade(LegacyRetrievalService(), name="legacy")
    result = facade.retrieve(
        RetrievalQuery(
            user_id=TEST_USER_ID,
            document_ids=[task_id],
            query="1.771",
            mode="fts",
        )
    )
    assert result.items and result.contract_version == "decoupling-v1.1"

    class _BrokenSession:
        def __enter__(self):
            raise RuntimeError("db_down")

        def __exit__(self, *args):
            return False

    broken = LegacyRetrievalService(session_factory=lambda: _BrokenSession())
    degraded = broken.retrieve(
        RetrievalQuery(user_id=TEST_USER_ID, query="1.771", mode="fts")
    )
    assert degraded.degraded is True
    assert degraded.fallback_reason == "legacy_adapter_error"
    assert degraded.error == "RuntimeError"
    assert degraded.items == []

    with SessionLocal() as session:
        assert session.scalar(select(models.Task.id).where(models.Task.id == task_id))
