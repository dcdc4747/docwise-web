"""B-W3-1：真实 `parse_artifact_v2_sample.json` 端到端链路测试。

fixture → ChunkerV2 / build_generation → retrieve(include_parent) →
edit/rollback/revisions/list/get → /ask 与 Agent 接入。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app import models
from app.config import settings
from app.db import SessionLocal, ensure_fts
from app.decouple import chunk_store, chunker, generation
from app.decouple.adapters import agent_adapter, api_adapter
from app.decouple.chunk_edit import ChunkNotEditableError
from app.decouple.contracts import (
    ChunkRevisionConflictError,
    IndexOptions,
    RetrievalQuery,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import extract_tables
from app.decouple.retrieval_backend import ChunksRetrievalService
from app.engine import BlockState
from app.main import app
from app.services import embeddings

FIXTURE_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs/weknora/fixtures/parse_artifact_v2_sample.json"
)
DOC_ID = 1001
USER_ID = 1
PARA_MD = "能量满足 $E=mc^2$，推导见 [论文](https://example.org/paper) 的说明。"
CODE_TEXT = "def add(a, b):\n    return a + b"
OLD_KEYS = {"requested", "used", "degraded", "fallback_reason", "stages", "error"}
V2_KEYS = {"generation", "chunker_version", "embedding_cache", "context_expanded"}


@pytest.fixture(autouse=True)
def _v2_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    embeddings.clear_embedding_cache()
    yield
    embeddings.clear_embedding_cache()


def fixture_dict() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def load_fixture_document(
    db, *, seed_task_blocks: bool = False
) -> models.ParseArtifact:
    fx = fixture_dict()
    ensure_fts()
    task = models.Task(
        id=DOC_ID,
        user_id=USER_ID,
        filename="fixture.docx",
        status="completed",
        source_lang="zh",
        target_lang="zh",
        text_source="text-layer",
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        document_id=DOC_ID,
        legacy_task_id=DOC_ID,
        user_id=USER_ID,
        filename="fixture.docx",
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        status="active",
    )
    db.add(doc)
    db.flush()
    row = models.ParseArtifact(
        document_id=DOC_ID,
        version=fx.get("version") or 1,
        is_current=True,
        parser=fx["parser"],
        parser_version=fx.get("parser_version") or "",
        schema_version=fx["schema_version"],
        mode=fx["mode"],
        status=fx["status"],
        page_count=fx["page_count"],
        source_sha256=fx.get("source_sha256"),
        markdown=fx.get("markdown"),
        pages=fx["pages"],
        structure=fx["structure"],
        warnings=fx.get("warnings") or [],
        markdown_doc=fx["markdown_doc"],
        parser_supports=fx.get("parser_supports") or [],
    )
    db.add(row)
    db.flush()
    art = chunk_store.artifact_to_contract(row)
    tables = extract_tables(
        art, parse_artifact_id=row.parse_artifact_id, table_v2=True
    )
    build = EvidenceBuilder().build(art, tables)
    chunk_store.persist_evidence(
        db,
        document_id=DOC_ID,
        parse_artifact_id=row.parse_artifact_id,
        result=build,
    )
    if seed_task_blocks:
        for idx, blk in enumerate(fx["pages"][0]["blocks"], start=1):
            db.add(
                models.TaskBlock(
                    task_id=DOC_ID,
                    block_id=blk["block_id"],
                    text=blk.get("text") or "",
                    translated=None,
                    layout=None,
                    status=BlockState.SUCCESS,
                )
            )
    db.flush()
    return row


def build_fixture_gen(db) -> generation.IndexReport:
    return generation.build_generation(db, user_id=USER_ID, document_id=DOC_ID)


def test_fixture_chunker_v2_nodes_regions_and_tables() -> None:
    with SessionLocal() as db:
        row = load_fixture_document(db)
        art = chunk_store.artifact_to_contract(row)
        tables_rows = db.scalars(
            select(models.ParsedTable).where(
                models.ParsedTable.parse_artifact_id == row.parse_artifact_id
            )
        ).all()
        tables = [chunk_store.table_to_contract(t) for t in tables_rows]
        ev_rows = db.scalars(
            select(models.EvidenceItem).where(
                models.EvidenceItem.document_id == DOC_ID,
                models.EvidenceItem.parse_artifact_id == row.parse_artifact_id,
            )
        ).all()
        evidence = [chunk_store.evidence_to_contract(e) for e in ev_rows]
        db.rollback()
    assert len((art.structure or {})["nodes"]) == 6
    assert len((art.markdown_doc or {})["protected_regions"]) == 5
    assert "table_v2" in art.parser_supports and "docx" in art.parser_supports
    res = chunker.ChunkerV2.build(
        DOC_ID,
        art,
        evidence,
        tables,
        IndexOptions(
            preserve_edits=True,
            chunker_version="weknora-chunker-2.0.0",
            protect_spans=True,
        ),
        generation="g1",
    )
    assert res.warnings == []
    chunks = res.chunks
    types = [c.chunk_type for c in chunks]
    assert types.count("section") == 2
    assert types.count("paragraph") == 2
    assert types.count("table") == 2
    assert types.count("table_row") == 2
    assert all(c.generation == "g1" for c in chunks)
    assert all(c.chunker_version == "weknora-chunker-2.0.0" for c in chunks)
    assert all(c.source_channel == "docx" for c in chunks)

    para = next(c for c in chunks if "$E=mc^2$" in c.text)
    assert "[论文](https://example.org/paper)" in para.text
    assert set(para.protected_kinds) >= {"formula", "link"}
    assert para.node_ids == ["n:1001:p1:3"]
    assert para.heading_path == ["1 引言"]
    assert "1 引言" not in para.text

    code = next(c for c in chunks if "def add(a, b)" in c.text)
    assert CODE_TEXT in code.text
    assert "code" in code.protected_kinds
    assert code.logical_key == "lk:1001:code:n:1001:p1:4"

    table1 = next(c for c in chunks if c.table_key == "tbl:1001:1")
    assert table1.chunk_type == "table"
    assert table1.table_number == "1"
    assert table1.editable is False and table1.table_protected is True
    assert table1.protected_kinds == ["table"]
    assert table1.markdown.startswith("| Name | Value |")
    assert "| --- | --- |" in table1.text
    assert "alpha | 1" in table1.text
    row1 = next(
        c for c in chunks
        if c.chunk_type == "table_row" and c.table_key == "tbl:1001:1"
    )
    assert row1.logical_key == "lk:1001:table_row:tbl:1001:1:0-2"
    assert (row1.table_row_start, row1.table_row_end) == (0, 2)
    assert row1.parent_chunk_key == table1.chunk_key
    assert row1.header_context == "Name | Value"
    assert row1.text == "Name | Value\nalpha | 1\nbeta | 2"
    assert row1.editable is False

    table2 = next(c for c in chunks if c.table_key == "tbl:1001:2")
    assert table2.table_number == "2"
    assert "<table>" in table2.markdown
    assert 'rowspan="2"' in table2.markdown
    assert "| --- |" not in table2.text  # has_spans 不伪造 GFM
    assert table2.table_protected is True
    row2 = next(
        c for c in chunks
        if c.chunk_type == "table_row" and c.table_key == "tbl:1001:2"
    )
    assert row2.header_context == "Merged header"
    assert row2.text == "Merged header\nGroup A | 1\n | 2"
    assert (row2.table_row_start, row2.table_row_end) == (0, 2)


def test_fixture_build_generation_and_retrieve_parent_context() -> None:
    with SessionLocal() as db:
        load_fixture_document(db)
        report = build_fixture_gen(db)
        assert report.generation == "g1"
        assert report.created == 8
        assert report.errors == []
        db.commit()
    service = ChunksRetrievalService()
    plain = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[DOC_ID],
        )
    )
    assert plain.items
    assert all(h.generation == "g1" for h in plain.items)
    assert plain.generation == "g1"
    assert plain.chunker_version == "weknora-chunker-2.0.0"
    assert plain.context_expanded == 0
    assert all(h.parent_text is None for h in plain.items)

    expanded = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[DOC_ID], include_parent=True,
        )
    )
    assert expanded.items
    row_hits = [h for h in expanded.items if h.chunk_type == "table_row"]
    assert row_hits
    hit = row_hits[0]
    assert hit.parent_text is not None
    assert "| Name | Value |" in hit.parent_text
    assert "alpha | 1" in hit.parent_text
    assert hit.table_number == "1"
    assert hit.table_key == "tbl:1001:1"
    assert "parent_expanded" in hit.flags
    assert expanded.context_expanded == sum(
        1 for h in expanded.items if h.parent_text
    )
    stage_names = [s["name"] for s in expanded.stages]
    assert stage_names[:2] == ["scope", "fts"]
    assert "parent_expand" in stage_names
    # get_chunks include_parent 展开表父块
    with SessionLocal() as db:
        row_chunk = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == DOC_ID,
                models.RetrievalChunk.chunk_type == "table_row",
                models.RetrievalChunk.table_key == "tbl:1001:1",
            )
        )
        assert row_chunk is not None
        row_key = row_chunk.chunk_key
        parent_key = row_chunk.parent_chunk_key
    chunks = service.get_chunks(
        user_id=USER_ID, chunk_keys=[row_key], include_parent=True
    )
    assert [c.chunk_key for c in chunks] == [row_key, parent_key]
    assert chunks[1].chunk_type == "table"


def test_fixture_edit_rollback_revisions_list_get(monkeypatch) -> None:
    with SessionLocal() as db:
        load_fixture_document(db)
        build_fixture_gen(db)
        db.commit()
    service = ChunksRetrievalService()
    page = service.list_chunks(user_id=USER_ID, document_id=DOC_ID, limit=50)
    assert page.generation == "g1"
    assert len(page.items) == 8
    assert [c.ordinal for c in page.items] == sorted(
        c.ordinal for c in page.items
    )
    # 游标分页覆盖全部块
    collected: list[str] = []
    cursor = None
    for _ in range(10):
        pg = service.list_chunks(
            user_id=USER_ID, document_id=DOC_ID, limit=3, cursor=cursor
        )
        collected.extend(c.chunk_key for c in pg.items)
        cursor = pg.next_cursor
        if not cursor:
            break
    assert len(collected) == 8 and len(set(collected)) == 8

    para = next(
        c for c in page.items
        if c.chunk_type == "paragraph" and "$E=mc^2$" in c.text
    )
    table_chunk = next(c for c in page.items if c.chunk_type == "table")
    got = service.get_chunk(user_id=USER_ID, chunk_key=para.chunk_key)
    assert got.text == para.text
    revs0 = service.list_chunk_revisions(
        user_id=USER_ID, chunk_key=para.chunk_key, limit=10
    )
    assert [r.revision for r in revs0] == [1]
    assert revs0[0].action == "create"
    assert revs0[0].generation == "g1"

    # 表格块/受保护块不可编辑、不可归档；锁定允许
    with pytest.raises(ChunkNotEditableError):
        service.edit_chunk(
            user_id=USER_ID, chunk_key=table_chunk.chunk_key, text="nope"
        )
    with pytest.raises(ChunkNotEditableError):
        service.archive_chunk(user_id=USER_ID, chunk_key=table_chunk.chunk_key)
    locked_table = service.set_chunk_locked(
        user_id=USER_ID, chunk_key=table_chunk.chunk_key, locked=True
    )
    assert locked_table.locked is True

    # 冲突修订号
    with pytest.raises(ChunkRevisionConflictError):
        service.edit_chunk(
            user_id=USER_ID, chunk_key=para.chunk_key, text="conflict",
            expected_revision=99, reindex=False,
        )
    edited_text = "用户编辑后的段落内容 alpha"
    edited = service.edit_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key, text=edited_text,
        expected_revision=1, reindex=False, note="fixture edit",
    )
    assert edited.revision == 2
    assert edited.text == edited_text
    assert edited.index_state == "stale"
    # FTS 同事务生效
    fts_hits = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="用户编辑后的段落内容",
            mode="fts", document_ids=[DOC_ID],
        )
    )
    assert any(h.chunk_key == para.chunk_key for h in fts_hits.items)

    # reindex=true 成功 → fresh（mock 嵌入）
    calls: list = []

    def fake_embed(texts, **kwargs):
        calls.append(list(texts))
        return [[0.2, 0.8] for _ in texts]

    monkeypatch.setattr(embeddings, "embed_texts", fake_embed)
    fresh = service.edit_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key,
        text="用户编辑后再次重索引 alpha", expected_revision=2,
        reindex=True,
    )
    assert fresh.revision == 3
    assert fresh.index_state == "fresh"
    assert calls and "用户编辑后再次重索引 alpha" in calls[0][0]
    with SessionLocal() as db:
        cache_count = db.execute(
            text("SELECT count(*) FROM embedding_cache")
        ).scalar()
        assert cache_count >= 1

    # 回滚到原始修订 1 → 新修订 4
    rolled = service.rollback_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key, revision=1,
        expected_revision=3, reindex=False,
    )
    assert rolled.revision == 4
    assert rolled.text == para.text
    assert rolled.index_state == "stale"
    revs = service.list_chunk_revisions(
        user_id=USER_ID, chunk_key=para.chunk_key, limit=10
    )
    assert [r.revision for r in revs] == [4, 3, 2, 1]
    assert [r.action for r in revs] == [
        "rollback", "edit", "edit", "create"
    ]
    assert revs[0].note == "rollback to r1"
    assert revs[1].generation == "g1"
    assert service.get_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key
    ).text == para.text

    # 归档/恢复
    archived = service.archive_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key
    )
    assert archived.status == "archived"
    with pytest.raises(ChunkNotEditableError):
        service.edit_chunk(
            user_id=USER_ID, chunk_key=para.chunk_key, text="after archive"
        )
    restored = service.restore_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key
    )
    assert restored.status == "active"


def test_fixture_ask_end_to_end_with_parent_context(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)
    monkeypatch.setattr(
        embeddings, "embed_texts", lambda texts, **k: [[1.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(
        embeddings,
        "rerank",
        lambda q, docs, **k: [float(len(docs) - i) for i in range(len(docs))],
    )
    with SessionLocal() as db:
        load_fixture_document(db, seed_task_blocks=True)
        build_fixture_gen(db)
        db.commit()
    seen_items: list = []

    def fake_answer(items, question, **kwargs):
        seen_items.append(list(items))
        return {
            "answer": "fixture 回答",
            "source_block_ids": [items[0][0]],
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        resp = client.post(
            f"/api/tasks/{DOC_ID}/ask",
            json={"question": "alpha 的实际取值是什么"},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["answer"] == "fixture 回答"
    assert data["mode"] == "hybrid"
    assert data["source_block_ids"] == [seen_items[0][0][0]]
    retrieval = data["retrieval"]
    assert set(retrieval) == OLD_KEYS | V2_KEYS
    assert retrieval["used"] == "hybrid_rerank"
    assert retrieval["generation"] == "g1"
    assert retrieval["chunker_version"] == "weknora-chunker-2.0.0"
    assert set(retrieval["embedding_cache"]) == {
        "persisted",
        "query_embed_calls",
        "candidate_total",
        "cache_hits",
        "cache_misses",
        "embedded_texts",
    }
    assert retrieval["context_expanded"] >= 1
    # /ask 上下文按 §16.2 使用父块，且 evidence/chunks 保留出处与 v2 字段
    direct = ChunksRetrievalService().retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha 的实际取值是什么", mode="auto",
            document_ids=[DOC_ID], include_parent=True, top_k=8,
        )
    )
    expected = [
        (api_adapter.source_id_of(hit), api_adapter.compose_hit_context(hit))
        for hit in direct.items
        if api_adapter.compose_hit_context(hit)
    ]
    assert seen_items[0][0][0] == expected[0][0]
    assert seen_items[0][0][1] == expected[0][1]
    assert data["chunks"]
    assert any(
        "parent_text" in row for row in data["chunks"]
    ) or all(
        hit.parent_text is None for hit in direct.items
    )


def test_fixture_generation_switch_rollback_and_explicit_generation() -> None:
    with SessionLocal() as db:
        load_fixture_document(db)
        first = build_fixture_gen(db)
        second = build_fixture_gen(db)
        assert first.generation == "g1"
        assert second.generation == "g2"
        gens = generation.list_generations(
            db, user_id=USER_ID, document_id=DOC_ID
        )
        assert [(g.generation, g.status) for g in gens] == [
            ("g1", "superseded"),
            ("g2", "active"),
        ]
        rolled = generation.rollback_generation(
            db, document_id=DOC_ID, target_generation="g1",
            user_id=USER_ID,
        )
        assert rolled.generation == "g1"
        assert db.get(models.Document, DOC_ID).active_generation == "g1"
    service = ChunksRetrievalService()
    default = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[DOC_ID],
        )
    )
    assert default.items and all(h.generation == "g1" for h in default.items)
    explicit = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[DOC_ID], generation="g2",
        )
    )
    assert explicit.items and all(h.generation == "g2" for h in explicit.items)
    assert explicit.generation == "g2"


def test_fixture_agent_adapter_uses_parent_context_and_v2_scope() -> None:
    with SessionLocal() as db:
        load_fixture_document(db)
        build_fixture_gen(db)
        db.commit()
    service = ChunksRetrievalService()
    direct = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[DOC_ID], include_parent=True,
        )
    )
    expected_snippets = {
        api_adapter.compose_hit_context(hit)[:240]
        for hit in direct.items
        if api_adapter.compose_hit_context(hit)
    }
    rows = agent_adapter.search_library(
        user_id=USER_ID, query="alpha", limit=8, task_id=DOC_ID,
        service=service,
    )
    assert rows
    assert any(
        "Name | Value" in row["snippet"] and "alpha" in row["snippet"]
        for row in rows
    )
    # 命中带 parent_text 时 snippet 为 §16.2 组装结果；block_id 保持出处
    for row in rows:
        assert row["snippet"] in expected_snippets
        assert row["task_id"] == DOC_ID
        assert row["filename"] == "fixture.docx"

    blocks = agent_adapter.document_blocks(
        user_id=USER_ID, task_id=DOC_ID, service=service
    )
    assert blocks
    assert len(blocks) == 8
    assert all("chk2:" in blk.chunk_key for blk in blocks)
    assert any("Merged header" in blk.text for blk in blocks)
    # read_blocks 保持旧形状且可按 block_id 读取
    one = agent_adapter.read_blocks(
        user_id=USER_ID, task_id=DOC_ID,
        block_ids=[rows[0]["block_id"]], service=service,
    )
    assert one and set(one[0]) == {"block_id", "text"}
    assert one[0]["block_id"] == rows[0]["block_id"]
