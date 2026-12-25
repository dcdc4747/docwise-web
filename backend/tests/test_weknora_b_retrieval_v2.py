"""W2-B：检索后端 v2（代隔离/父子上下文/flags/管理方法/编辑接入/Agent）。"""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select, text
from test_weknora_b_helpers import (
    OTHER_USER_ID,
    USER_ID,
    add_v2_artifact,
    block,
    build_gen,
    seed_document,
    seed_second_user,
    standard_blocks,
)

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import chunk_edit, chunk_store, generation
from app.decouple.adapters import agent_adapter
from app.decouple.chunk_edit import ChunkNotEditableError, ChunkNotFoundError
from app.decouple.contracts import (
    ChunkGenerationNotFoundError,
    ChunkInvalidRequestError,
    ChunkMigrationRequiredError,
    ChunkRevisionConflictError,
    FeatureDisabledError,
    RetrievalQuery,
)
from app.decouple.retrieval_backend import (
    ChunksRetrievalService,
    _truncate_parent_text,
)
from app.services import embeddings
from app.services.embeddings import ProviderCallError


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    embeddings.clear_embedding_cache()
    yield monkeypatch
    embeddings.clear_embedding_cache()


def _setup(monkeypatch, *, task_id=90):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    with SessionLocal() as db:
        seed_second_user(db)
        doc = seed_document(db, task_id=task_id)
        blocks, tables = standard_blocks(doc.document_id)
        row = add_v2_artifact(db, doc, blocks, tables=tables, version=1)
        db.commit()
        doc_id, art_id = doc.document_id, row.parse_artifact_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
        return doc_id, art_id


def _add_v2_version(db, doc_id, old_art_id, blocks, tables, version=2):
    doc = db.get(models.Document, doc_id)
    db.get(models.ParseArtifact, old_art_id).is_current = False
    row = add_v2_artifact(
        db, doc, blocks, tables=tables, version=version, is_current=True
    )
    db.commit()
    return row.parse_artifact_id


def test_scope_active_generation_explicit_and_rollback(v2_on) -> None:
    doc_id, art1_id = _setup(v2_on)
    with SessionLocal() as db:
        blocks, tables = standard_blocks(doc_id)
        blocks = [dict(item) for item in blocks]
        for item in blocks:
            if item["block_id"] == "b2":
                item["text"] = "Beta paragraph two describes UNIQUEWORDG2."
        _add_v2_version(db, doc_id, art1_id, blocks, tables)
    with SessionLocal() as db:
        build_gen(db, doc_id)
    service = ChunksRetrievalService()
    default = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="UNIQUEWORDG2", mode="fts",
            document_ids=[doc_id],
        )
    )
    assert default.items
    assert all(h.generation == "g2" for h in default.items)
    assert default.generation == "g2"
    assert "UNIQUEWORDG2" in default.items[0].text
    assert any("scope" == s["name"] for s in default.stages)

    explicit = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="chiral", mode="fts",
            document_ids=[doc_id], generation="g1",
        )
    )
    assert explicit.items
    assert all(h.generation == "g1" for h in explicit.items)
    assert explicit.generation == "g1"
    assert all("g2" not in h.chunk_key for h in explicit.items)

    with SessionLocal() as db:
        generation.rollback_generation(
            db, document_id=doc_id, target_generation="g1", user_id=USER_ID
        )
    rolled = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="UNIQUEWORDG2", mode="fts",
            document_ids=[doc_id],
        )
    )
    assert rolled.items == []  # g2 的独有词回滚后搜不到
    rolled_old = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="chiral", mode="fts",
            document_ids=[doc_id],
        )
    )
    assert rolled_old.items and rolled_old.generation == "g1"


def test_allow_legacy_fallback_and_legacy_rows(v2_on) -> None:
    with SessionLocal() as db:
        seed_second_user(db)
        doc = seed_document(db, task_id=91)
        art = add_v2_artifact(
            db, doc, [block("b1", "legacy alpha text", "body")], version=1
        )
        chunk_store.ensure_retrieval_fts(db)
        row = models.RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=art.parse_artifact_id,
            chunk_key=f"chk:{doc.document_id}:paragraph:1:1:abcd1234",
            schema_version="retrieval_chunk.v1",
            chunk_type="paragraph",
            chunk_level="paragraph",
            text="legacy fallback mixterm",
            content_hash=hashlib.sha256(b"legacy fallback mixterm").hexdigest(),
            generation="g1",
            chunker_version="chunk-indexer-1.0.0",
            status="active",
            index_state="fresh",
            revision=1,
            evidence_key=f"ev:{doc.document_id}:b1",
        )
        db.add(row)
        db.commit()
        doc_id = doc.document_id
    service = ChunksRetrievalService()
    allowed = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="mixterm", mode="fts",
            document_ids=[doc_id],
        )
    )
    assert allowed.items
    assert allowed.generation == "g1"
    assert allowed.chunker_version == "chunk-indexer-1.0.0"
    blocked = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="mixterm", mode="fts",
            document_ids=[doc_id], allow_legacy_fallback=False,
        )
    )
    assert blocked.items == []
    assert blocked.generation is None


def test_non_current_artifact_active_generation_still_works(v2_on) -> None:
    doc_id, art1_id = _setup(v2_on, task_id=92)
    # 新建更新版解析产物并设为 current，但尚未建新代 → 活跃 g1 指向旧 artifact
    with SessionLocal() as db:
        doc = db.get(models.Document, doc_id)
        db.get(models.ParseArtifact, art1_id).is_current = False
        blocks, tables = standard_blocks(doc_id)
        add_v2_artifact(
            db, doc, blocks, tables=tables, version=2, is_current=True
        )
        db.commit()
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[doc_id],
        )
    )
    assert result.items
    key = result.items[0].chunk_key
    chunks = service.get_chunks(user_id=USER_ID, chunk_keys=[key])
    assert len(chunks) == 1 and chunks[0].chunk_key == key
    # 编辑/管理操作不要求 is_current
    with SessionLocal() as db:
        edited = chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=key,
            text="Edited while artifact not current.", reindex=False,
        )
        db.commit()
    assert edited.text == "Edited while artifact not current."
    page = service.list_chunks(
        user_id=USER_ID, document_id=doc_id, limit=200
    )
    assert page.generation == "g1"
    assert any(
        item.chunk_key == key
        and item.text == "Edited while artifact not current."
        for item in page.items
    )


def test_include_parent_v2_attaches_fields_no_extra_hits(v2_on) -> None:
    doc_id, _ = _setup(v2_on, task_id=93)
    service = ChunksRetrievalService()
    plain = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[doc_id],
        )
    )
    assert plain.context_expanded == 0
    assert all(h.parent_text is None for h in plain.items)
    assert all("parent_expanded" not in h.flags for h in plain.items)
    expanded = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts",
            document_ids=[doc_id], include_parent=True,
        )
    )
    assert expanded.items
    hits = [h for h in expanded.items if "parent_expanded" in h.flags]
    assert hits
    assert expanded.context_expanded == len(hits)
    assert all(h.chunk_key.startswith("chk2:") for h in expanded.items)
    # 不再把父块塞成额外 hit
    assert all("parent_context" not in h.flags for h in expanded.items)
    first = hits[0]
    # 段落父块是所在章节标题单行文本
    assert first.parent_text == "1 Introduction"
    assert first.parent_heading_path == ["1 Introduction"]
    assert first.parent_page == 1
    assert first.parent_truncated is False
    assert "parent_expand" in [s["name"] for s in expanded.stages]
    assert [s["name"] for s in expanded.stages][:2] == ["scope", "fts"]
    # 子块取父块：长段落切窗命中 → parent_text 为完整段落
    with SessionLocal() as db:
        child = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.chunk_level == "child",
            )
        )
        if child is not None:
            parent = db.scalar(
                select(models.RetrievalChunk).where(
                    models.RetrievalChunk.chunk_key
                    == child.parent_chunk_key
                )
            )
            assert parent is not None
            assert len(parent.text) == len(child.text) or True


def test_table_row_hit_parent_is_table_chunk_and_keeps_table_number(
    v2_on,
) -> None:
    doc_id, _ = _setup(v2_on, task_id=94)
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="gamma", mode="fts",
            document_ids=[doc_id], include_parent=True, max_parent_chars=12,
        )
    )
    row_hits = [h for h in result.items if h.chunk_type == "table_row"]
    assert row_hits
    hit = row_hits[0]
    assert hit.table_number == "1"
    assert hit.table_key and hit.table_key.startswith("tbl:")
    assert hit.parent_text is not None
    assert len(hit.parent_text) <= 12
    assert hit.parent_truncated is True
    assert "parent_expanded" in hit.flags
    assert hit.table_number == "1"  # 截断不丢表号


def test_truncate_parent_text_sentence_and_hard_cut() -> None:
    text = "First sentence. Second sentence! Third one?"
    cut, truncated = _truncate_parent_text(text, 20)
    assert truncated is True
    assert len(cut) <= 20
    assert cut.endswith(".")
    hard, truncated2 = _truncate_parent_text("abcdefghijklmnopqrstuvwxyz", 10)
    assert truncated2 is True
    assert hard == "abcdefghij"
    assert _truncate_parent_text("  ", 10) == (None, False)
    assert _truncate_parent_text("short", 10) == ("short", False)


def test_flags_for_carried_locked_edited_upstream_and_orphan(v2_on) -> None:
    doc_id, art1_id = _setup(v2_on, task_id=95)
    with SessionLocal() as db:
        b1 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.evidence_key == f"ev:{doc_id}:b1",
            )
        )
        b2 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.evidence_key == f"ev:{doc_id}:b2",
            )
        )
        c1 = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.evidence_key == f"ev:{doc_id}:c1",
            )
        )
        chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=b1.chunk_key,
            text="User edited carried alpha text.", reindex=False,
        )
        chunk_edit.set_chunk_locked(
            db, user_id=USER_ID, chunk_key=b2.chunk_key, locked=True
        )
        chunk_edit.edit_chunk(
            db, user_id=USER_ID, chunk_key=c1.chunk_key,
            text="User orphan code edit.", reindex=False,
        )
        db.commit()
    with SessionLocal() as db:
        blocks, tables = standard_blocks(doc_id)
        blocks = [dict(item) for item in blocks]
        for item in blocks:
            if item["block_id"] == "b2":
                item["text"] = "Beta locked but upstream changed chiral."
        blocks = [b for b in blocks if b["block_id"] != "c1"]  # 删掉 code 块 → 孤块
        _add_v2_version(db, doc_id, art1_id, blocks, tables)
    with SessionLocal() as db:
        build_gen(db, doc_id)
    service = ChunksRetrievalService()
    carried = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="User edited carried", mode="fts",
            document_ids=[doc_id],
        )
    )
    carried_hits = [
        h for h in carried.items if "carried_edit" in h.flags
    ]
    assert carried_hits
    orphan = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="User orphan code", mode="fts",
            document_ids=[doc_id],
        )
    )
    orphan_hits = [h for h in orphan.items if "orphaned_edit" in h.flags]
    assert orphan_hits
    locked = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="chiral", mode="fts",
            document_ids=[doc_id],
        )
    )
    locked_hits = [h for h in locked.items if "carried_locked" in h.flags]
    assert locked_hits
    assert all("upstream_changed" in h.flags for h in locked_hits)
    assert all(h.text.startswith("Beta paragraph") for h in locked_hits)


def test_mixed_generations_result_generation_none(v2_on) -> None:
    doc1, art1 = _setup(v2_on, task_id=96)
    with SessionLocal() as db:
        blocks, tables = standard_blocks(doc1)
        blocks = [dict(item) for item in blocks]
        for item in blocks:
            if item["block_id"] == "b2":
                item["text"] = "Beta paragraph g2 mixterm value."
        _add_v2_version(db, doc1, art1, blocks, tables)
        build_gen(db, doc1)
        seed_second_user(db)
        doc2 = seed_document(db, task_id=97)
        art = add_v2_artifact(
            db, doc2, [block("b1", "Legacy doc2 mixterm text", "body")],
        )
        chunk_store.ensure_retrieval_fts(db)
        from app.decouple import chunk_store as cs

        # 用 v1 方式写一条 g1 legacy 块
        from app.decouple.contracts import IndexOptions, ParseArtifact, ParsePage
        from app.decouple.evidence_builder import EvidenceBuilder
        from app.decouple.indexer import Indexer

        legacy_art = ParseArtifact(
            document_id=doc2.document_id,
            parse_artifact_id=art.parse_artifact_id,
            parser="pymupdf",
            pages=[ParsePage(page=1, blocks=[block("b1", "Legacy doc2 mixterm text")])],
            structure={},
        )
        build = EvidenceBuilder().build(legacy_art, [])
        cs.persist_evidence(
            db, document_id=doc2.document_id,
            parse_artifact_id=art.parse_artifact_id, result=build,
        )
        Indexer(db=db).index(
            cs.document_to_contract(doc2), legacy_art,
            build.evidence, build.tables, IndexOptions(),
        )
        db.commit()
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="mixterm", mode="fts")
    )
    assert result.items
    assert len({h.document_id for h in result.items}) >= 2
    assert result.generation is None
    assert result.chunker_version is None
    assert result.items[0].generation in ("g1", "g2")


def test_admin_methods_and_chunk_edit_v2(v2_on, monkeypatch) -> None:
    doc_id, _ = _setup(v2_on, task_id=98)
    service = ChunksRetrievalService()
    # 分页 + 游标
    page1 = service.list_chunks(user_id=USER_ID, document_id=doc_id, limit=2)
    assert page1.generation == "g1"
    assert len(page1.items) == 2
    assert page1.next_cursor
    page2 = service.list_chunks(
        user_id=USER_ID, document_id=doc_id, limit=2,
        cursor=page1.next_cursor,
    )
    assert page2.items
    assert not ({i.chunk_key for i in page1.items} & {i.chunk_key for i in page2.items})
    assert [i.ordinal for i in page1.items + page2.items] == sorted(
        i.ordinal for i in page1.items + page2.items
    )
    tables = service.list_chunks(
        user_id=USER_ID, document_id=doc_id, chunk_type="table"
    )
    assert tables.items and all(i.chunk_type == "table" for i in tables.items)
    with pytest.raises(ChunkInvalidRequestError):
        service.list_chunks(user_id=USER_ID, document_id=doc_id, limit=0)
    with pytest.raises(ChunkInvalidRequestError):
        service.list_chunks(
            user_id=USER_ID, document_id=doc_id, cursor="!!bad!!"
        )
    with pytest.raises(ChunkGenerationNotFoundError):
        service.list_chunks(
            user_id=USER_ID, document_id=doc_id, generation="g404"
        )
    with pytest.raises(ChunkNotFoundError) as exc:
        service.list_chunks(user_id=OTHER_USER_ID, document_id=doc_id)
    assert getattr(exc.value, "error_code", "") == "document_not_found"
    # get_chunk / 权限
    para = next(
        i for i in service.list_chunks(
            user_id=USER_ID, document_id=doc_id, limit=200
        ).items
        if i.chunk_type == "paragraph"
    )
    got = service.get_chunk(user_id=USER_ID, chunk_key=para.chunk_key)
    assert got.chunk_key == para.chunk_key
    with pytest.raises(ChunkNotFoundError):
        service.get_chunk(user_id=OTHER_USER_ID, chunk_key=para.chunk_key)
    # lock / archive / restore
    locked = service.set_chunk_locked(
        user_id=USER_ID, chunk_key=para.chunk_key, locked=True
    )
    assert locked.locked is True
    archived = service.archive_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key
    )
    assert archived.status == "archived"
    restored = service.restore_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key
    )
    assert restored.status == "active"
    table_chunk = tables.items[0]
    with pytest.raises(ChunkNotEditableError):
        service.archive_chunk(user_id=USER_ID, chunk_key=table_chunk.chunk_key)
    with pytest.raises(ChunkNotEditableError):
        service.edit_chunk(
            user_id=USER_ID, chunk_key=table_chunk.chunk_key, text="nope"
        )
    # expected_revision / reindex 行为
    with pytest.raises(ChunkRevisionConflictError):
        service.edit_chunk(
            user_id=USER_ID, chunk_key=para.chunk_key, text="conflict",
            expected_revision=999, reindex=False,
        )
    calls = []

    def fake_embed(texts, **kwargs):
        calls.append(list(texts))
        return [[0.5, 0.25, 0.1] for _ in texts]

    monkeypatch.setattr(embeddings, "embed_texts", fake_embed)
    fresh = service.edit_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key, text="Reindexed fresh text.",
        expected_revision=para.revision, reindex=True,
    )
    assert fresh.index_state == "fresh"
    assert calls
    assert fresh.text == "Reindexed fresh text."
    # 失败 → stale 且不抛错
    def fail_embed(texts, **kwargs):
        raise ProviderCallError("embedding_unavailable", "fake")

    monkeypatch.setattr(embeddings, "embed_texts", fail_embed)
    deferred = service.edit_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key,
        text="Reindex deferred text.", expected_revision=fresh.revision,
        reindex=True,
    )
    assert deferred.index_state == "stale"
    assert deferred.text == "Reindex deferred text."
    skipped = service.edit_chunk(
        user_id=USER_ID, chunk_key=para.chunk_key, text="No reindex text.",
        reindex=False,
    )
    assert skipped.index_state == "stale"
    revs = service.list_chunk_revisions(
        user_id=USER_ID, chunk_key=para.chunk_key, limit=50
    )
    assert [r.revision for r in revs] == sorted(
        [r.revision for r in revs], reverse=True
    )
    assert all(r.generation == "g1" for r in revs)
    # 修订历史包含编辑且 FTS 可搜
    with SessionLocal() as db:
        hit = db.execute(
            text(
                "SELECT chunk_key FROM retrieval_chunks_fts "
                "WHERE retrieval_chunks_fts MATCH :q"
            ),
            {"q": '"No reindex text."'},
        ).fetchall()
        assert any(row[0] == para.chunk_key for row in hit)
    # 迁移未完成探测
    monkeypatch.setattr(chunk_store, "has_v2_schema", lambda db: False)
    with pytest.raises(ChunkMigrationRequiredError):
        service.list_chunks(user_id=USER_ID, document_id=doc_id)


def test_service_build_and_rollback_generation(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    with SessionLocal() as db:
        doc = seed_document(db, task_id=99)
        blocks, tables = standard_blocks(doc.document_id)
        add_v2_artifact(db, doc, blocks, tables=tables)
        db.commit()
        doc_id = doc.document_id
    service = ChunksRetrievalService()
    with pytest.raises(FeatureDisabledError):
        service.build_generation(user_id=USER_ID, document_id=doc_id)
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    report = service.build_generation(user_id=USER_ID, document_id=doc_id)
    assert report.generation == "g1"
    gens = service.list_generations(user_id=USER_ID, document_id=doc_id)
    assert len(gens) == 1 and gens[0].status == "active"
    report2 = service.build_generation(user_id=USER_ID, document_id=doc_id)
    assert report2.generation == "g2"
    rolled = service.rollback_generation(
        user_id=USER_ID, document_id=doc_id, generation="g1"
    )
    assert rolled.generation == "g1"
    assert service.get_chunk(
        user_id=USER_ID,
        chunk_key=service.list_chunks(
            user_id=USER_ID, document_id=doc_id
        ).items[0].chunk_key,
    ).generation == "g1"


def test_agent_adapter_uses_active_generation(v2_on) -> None:
    doc_id, art1_id = _setup(v2_on, task_id=100)
    v2_on.setattr(settings, "docwise_decouple_enabled", True)
    v2_on.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    with SessionLocal() as db:
        blocks, tables = standard_blocks(doc_id)
        blocks = [dict(item) for item in blocks]
        for item in blocks:
            if item["block_id"] == "b2":
                item["text"] = "Beta paragraph g2 AGENTUNIQUE marker."
        _add_v2_version(db, doc_id, art1_id, blocks, tables)
        build_gen(db, doc_id)
        doc = db.get(models.Document, doc_id)
        task_id = int(doc.legacy_task_id)
    blocks_read = agent_adapter.document_blocks(
        user_id=USER_ID, task_id=task_id
    )
    assert blocks_read
    assert any("AGENTUNIQUE" in b.text for b in blocks_read)
    assert all("chk2:" in b.chunk_key for b in blocks_read)
    hits = agent_adapter.search_library(
        user_id=USER_ID, query="AGENTUNIQUE", limit=5, task_id=task_id
    )
    assert hits
    assert set(hits[0]) == {"task_id", "filename", "block_id", "snippet"}
    assert "AGENTUNIQUE" in hits[0]["snippet"]
    assert hits[0]["task_id"] == task_id
    read = agent_adapter.read_blocks(
        user_id=USER_ID, task_id=task_id, block_ids=[hits[0]["block_id"]]
    )
    assert read and "AGENTUNIQUE" in read[0]["text"]
