"""W2-D1：Agent 工具适配测试（packs/library → agent_adapter → RetrievalService）。"""

from __future__ import annotations

import pytest
from helpers import TEST_ADMIN_ID, TEST_USER_ID

from app.agent.contracts import ToolContext
from app.agent.packs import library as library_pack
from app.agent.packs._budget import reset_all
from app.db import SessionLocal, engine, ensure_fts
from app.decouple.adapters import agent_adapter
from app.decouple.adapters.legacy_adapter import LegacyRetrievalService
from app.decouple.retrieval_backend import ChunksRetrievalService
from app.decouple.retrieval_service import RetrievalServiceFacade
from app.engine import BlockState
from app.models import (
    Document,
    EvidenceItem,
    ParseArtifact,
    RetrievalChunk,
    Task,
    TaskBlock,
)
from app.services.search import blocks_of, search_blocks
from scripts import migrate_decouple_v1 as mig

B1_ORIG = "experiment method CNN"
B1_TR = "实验方法使用卷积神经网络进行图像分类"
B2_ORIG = "conclusion accuracy"
B2_TR = "结论精度达到百分之九十九"


def _make_task(blocks: list[dict], *, user_id: int = TEST_USER_ID) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=user_id,
            filename="paper.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source="text-layer",
        )
        session.add(task)
        session.flush()
        for item in blocks:
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=item["block_id"],
                    text=item.get("text", "orig"),
                    translated=item.get("translated"),
                    layout=item.get("layout"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def _standard_blocks() -> list[dict]:
    return [
        {"block_id": "p0_b1", "text": B1_ORIG, "translated": B1_TR},
        {"block_id": "p0_b2", "text": B2_ORIG, "translated": B2_TR},
    ]


def test_search_library_matches_legacy_search_blocks() -> None:
    task_id = _make_task(_standard_blocks())
    with SessionLocal() as session:
        old_all = search_blocks(
            session, TEST_USER_ID, "实验方法是什么", limit=6
        )
        old_scoped = search_blocks(
            session, TEST_USER_ID, "实验方法是什么", limit=6, task_id=task_id
        )
        old_other = search_blocks(
            session, TEST_ADMIN_ID, "实验方法是什么", limit=6
        )
        new_all = agent_adapter.search_library(
            user_id=TEST_USER_ID, query="实验方法是什么", limit=6, db=session
        )
        new_scoped = agent_adapter.search_library(
            user_id=TEST_USER_ID,
            query="实验方法是什么",
            limit=6,
            task_id=task_id,
            db=session,
        )
        new_other = agent_adapter.search_library(
            user_id=TEST_ADMIN_ID, query="实验方法是什么", limit=6, db=session
        )
        new_empty = agent_adapter.search_library(
            user_id=TEST_USER_ID, query="   ", db=session
        )
    assert old_all and new_all
    assert sorted(new_all, key=lambda row: row["block_id"]) == sorted(
        old_all, key=lambda row: row["block_id"]
    )
    assert new_scoped == old_scoped
    assert new_other == old_other == []
    assert new_empty == []
    assert set(new_all[0]) == {"task_id", "filename", "block_id", "snippet"}
    row = next(item for item in new_all if item["block_id"] == "p0_b1")
    assert row["task_id"] == task_id
    assert row["filename"] == "paper.pdf"
    assert row["snippet"] == B1_TR[:240]


def test_read_blocks_matches_legacy_blocks_of() -> None:
    task_id = _make_task(_standard_blocks())
    with SessionLocal() as session:
        old_all = blocks_of(session, TEST_USER_ID, task_id)
        old_filtered = blocks_of(
            session, TEST_USER_ID, task_id, block_ids=["p0_b2"]
        )
        old_other = blocks_of(session, TEST_ADMIN_ID, task_id)
        new_all = agent_adapter.read_blocks(
            user_id=TEST_USER_ID, task_id=task_id, db=session
        )
        new_filtered = agent_adapter.read_blocks(
            user_id=TEST_USER_ID,
            task_id=task_id,
            block_ids=["p0_b2"],
            db=session,
        )
        new_other = agent_adapter.read_blocks(
            user_id=TEST_ADMIN_ID, task_id=task_id, db=session
        )
        missing = agent_adapter.read_blocks(
            user_id=TEST_USER_ID, task_id=99999, db=session
        )
    assert new_all == old_all
    assert new_filtered == old_filtered
    assert new_other == old_other == []
    assert missing == []
    assert new_all == [
        {"block_id": "p0_b1", "text": B1_TR},
        {"block_id": "p0_b2", "text": B2_TR},
    ]


def test_legacy_adapter_list_chunks_scope_and_order() -> None:
    task_id = _make_task(_standard_blocks())
    service = LegacyRetrievalService()
    chunks = service.list_chunks(user_id=TEST_USER_ID, document_id=task_id)
    assert [chunk.chunk_key.split(":")[2] for chunk in chunks] == [
        "paragraph",
        "paragraph",
    ]
    assert [chunk.evidence_key for chunk in chunks] == [
        f"ev:{task_id}:p0_b1",
        f"ev:{task_id}:p0_b2",
    ]
    assert service.list_chunks(user_id=TEST_ADMIN_ID, document_id=task_id) == []


def _seed_chunks_document() -> dict:
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="chunk-doc.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
        )
        session.add(task)
        session.flush()
        doc = Document(
            user_id=TEST_USER_ID,
            legacy_task_id=task.id,
            filename="chunk-doc.pdf",
            status="active",
        )
        session.add(doc)
        session.flush()
        artifact = ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="structured",
            status="ok",
            page_count=1,
            pages=[],
            structure=None,
            warnings=[],
        )
        session.add(artifact)
        session.flush()
        keys = []
        for ordinal, (block_id, text) in enumerate(
            [
                ("p0_b1", "chunk one 1.771 0.374 body"),
                ("p0_b2", "chunk two 4.314 0.310 body"),
            ],
            start=1,
        ):
            chunk_key = f"chk:{doc.document_id}:paragraph:1:{ordinal}:abcd000{ordinal}"
            keys.append(chunk_key)
            session.add(
                RetrievalChunk(
                    document_id=doc.document_id,
                    parse_artifact_id=artifact.parse_artifact_id,
                    chunk_key=chunk_key,
                    chunk_type="paragraph",
                    chunk_level="paragraph",
                    evidence_key=f"ev:{doc.document_id}:{block_id}",
                    evidence_keys=[f"ev:{doc.document_id}:{block_id}"],
                    ordinal=ordinal,
                    page=1,
                    text=text,
                    heading_path=[],
                    table_protected=False,
                    source_locator={
                        "document_id": doc.document_id,
                        "block_id": block_id,
                    },
                    source_channel="text-layer",
                    evidence_status="unverified",
                    revision=1,
                    content_hash="x",
                    status="active",
                )
            )
            session.add(
                EvidenceItem(
                    document_id=doc.document_id,
                    parse_artifact_id=artifact.parse_artifact_id,
                    evidence_key=f"ev:{doc.document_id}:{block_id}",
                    legacy_block_id=block_id,
                    page=1,
                    block_id=block_id,
                    source_channel="text-layer",
                    evidence_status="unverified",
                    text=text,
                    heading_path=[],
                    source_locator={
                        "document_id": doc.document_id,
                        "block_id": block_id,
                    },
                    ordinal=ordinal,
                    status="active",
                )
            )
        session.commit()
        return {
            "task_id": task.id,
            "document_id": doc.document_id,
            "chunk_keys": keys,
        }


def test_chunks_backend_read_blocks_and_search() -> None:
    seeded = _seed_chunks_document()
    with engine.begin() as conn:
        mig.ensure_decouple_fts(conn)
    facade = RetrievalServiceFacade(ChunksRetrievalService(), name="chunks")

    rows = agent_adapter.read_blocks(
        user_id=TEST_USER_ID,
        task_id=seeded["task_id"],
        service=facade,
    )
    assert rows == [
        {"block_id": "p0_b1", "text": "chunk one 1.771 0.374 body"},
        {"block_id": "p0_b2", "text": "chunk two 4.314 0.310 body"},
    ]
    # 支持按 chunk_key 过滤（search_library 在无旧块号时给的是 chunk_key）
    by_key = agent_adapter.read_blocks(
        user_id=TEST_USER_ID,
        task_id=seeded["task_id"],
        block_ids=[seeded["chunk_keys"][1]],
        service=facade,
    )
    assert by_key == [
        {"block_id": "p0_b2", "text": "chunk two 4.314 0.310 body"}
    ]
    assert (
        agent_adapter.read_blocks(
            user_id=TEST_ADMIN_ID,
            task_id=seeded["task_id"],
            service=facade,
        )
        == []
    )

    hits = agent_adapter.search_library(
        user_id=TEST_USER_ID, query="1.771", limit=6, service=facade
    )
    assert hits
    assert hits[0]["task_id"] == seeded["task_id"]
    assert hits[0]["filename"] == "chunk-doc.pdf"
    assert hits[0]["block_id"] == "p0_b1"  # 经 EvidenceItem 映射回旧块号
    assert hits[0]["snippet"].startswith("chunk one 1.771")


def test_library_pack_tools_call_adapter() -> None:
    reset_all()
    task_id = _make_task(_standard_blocks())
    specs = {spec.name: spec for spec in library_pack.PACK.tools}
    with SessionLocal() as session:
        ctx = ToolContext(
            db=session, user_id=TEST_USER_ID, scene_id="read_ask", scope={}
        )
        search = specs["search_library"].handler(
            ctx, {"query": "实验方法是什么", "limit": 2}
        )
        assert search.data
        assert search.data[0]["block_id"] == "p0_b1"
        assert search.data[0]["task_id"] == task_id
        assert "task_id" in search.data[0]

        read = specs["read_blocks"].handler(
            ctx, {"task_id": task_id, "block_ids": ["p0_b1"]}
        )
        assert read.data == [{"block_id": "p0_b1", "text": B1_TR}]

        empty = specs["search_library"].handler(ctx, {"query": "zzqqxx"})
        assert empty.data == []
        assert "没有匹配" in empty.note

        foreign = ToolContext(
            db=session, user_id=TEST_ADMIN_ID, scene_id="read_ask", scope={}
        )
        denied = specs["read_blocks"].handler(
            foreign, {"task_id": task_id, "block_ids": ["p0_b1"]}
        )
        assert denied.data == []
        assert "不是你的文献" in denied.note
    reset_all()


@pytest.mark.parametrize("bad_task_id", [None, "1", 1.5])
def test_read_blocks_rejects_non_int_task_id(bad_task_id) -> None:
    with SessionLocal() as session:
        assert (
            agent_adapter.read_blocks(
                user_id=TEST_USER_ID, task_id=bad_task_id, db=session
            )
            == []
        )
