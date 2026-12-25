"""W2-B：embedding 持久化缓存（规范化/float32/读写/命中不发 HTTP/降级）。"""

from __future__ import annotations

import hashlib
import struct

import pytest
from sqlalchemy import select, text
from test_weknora_b_helpers import (
    USER_ID,
    add_v2_artifact,
    build_gen,
    seed_document,
    standard_blocks,
)

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import embedding_cache
from app.decouple.contracts import RetrievalQuery
from app.decouple.retrieval_backend import ChunksRetrievalService
from app.services import embeddings
from app.services.embeddings import ProviderCallError

SIX_KEYS = {
    "persisted",
    "query_embed_calls",
    "candidate_total",
    "cache_hits",
    "cache_misses",
    "embedded_texts",
}


@pytest.fixture(autouse=True)
def _clean_mem():
    embeddings.clear_embedding_cache()
    embedding_cache.clear_memory_cache()
    yield
    embeddings.clear_embedding_cache()
    embedding_cache.clear_memory_cache()


@pytest.fixture
def hybrid_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)


def _fake_embed(calls, *, fail=None):
    def fake(texts, **kwargs):
        calls.append(list(texts))
        if fail is not None:
            raise ProviderCallError(fail, "fake failure")
        out = []
        for item in texts:
            digest = hashlib.sha256(str(item).encode("utf-8")).digest()
            out.append([b / 255.0 for b in digest[:8]])
        return out

    return fake


def _fake_rerank(calls):
    def fake(query, docs, **kwargs):
        calls.append((query, list(docs)))
        return [0.5 for _ in docs]

    return fake


def _seeded_v2(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    with SessionLocal() as db:
        doc = seed_document(db, task_id=80)
        blocks, tables = standard_blocks(doc.document_id)
        add_v2_artifact(db, doc, blocks, tables=tables)
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
        return doc_id


def test_canonical_text_and_hash_rules() -> None:
    assert embedding_cache.canonical_text("  a\r\nb\rc  ") == "a\nb\nc"
    assert embedding_cache.canonical_text("  a   b  ") == "a   b"
    # NFC 规范化：e + combining acute == é
    composed = "caf\u00e9"
    decomposed = "cafe\u0301"
    assert embedding_cache.canonical_text(decomposed) == composed
    assert embedding_cache.text_sha256(
        embedding_cache.canonical_text(decomposed)
    ) == embedding_cache.text_sha256(composed)
    assert embedding_cache.text_sha256("x") == hashlib.sha256(b"x").hexdigest()


def test_model_version_and_cache_key_formula() -> None:
    from app.decouple.contracts import embedding_cache_key

    mv = embedding_cache.model_version_for("BAAI/bge-m3", "embed-input-v2")
    assert mv == "BAAI/bge-m3@embed-input-v2"
    key = embedding_cache.cache_key_for("BAAI/bge-m3", mv, "a" * 64)
    assert key == embedding_cache_key("BAAI/bge-m3", mv, "a" * 64)
    assert len(key) == 64


def test_float32_blob_pack_unpack_and_validation() -> None:
    vec = [0.5, -1.25, 3.0, 0.0]
    dim, blob = embedding_cache.pack_vector(vec)
    assert dim == 4
    assert len(blob) == 16
    assert blob == struct.pack("<4f", *vec)
    back = embedding_cache.unpack_vector(blob, 4)
    assert back == pytest.approx(vec)
    assert embedding_cache.unpack_vector(blob, 3) is None  # len != dim*4
    assert embedding_cache.unpack_vector(blob, 0) is None
    assert embedding_cache.unpack_vector(b"xx", 1) is None
    bad = struct.pack("<2f", float("nan"), 1.0)
    assert embedding_cache.unpack_vector(bad, 2) is None


def test_store_load_vectors_roundtrip_and_hit_count() -> None:
    with SessionLocal() as db:
        from test_weknora_b_helpers import seed_second_user

        seed_second_user(db)
        sha = embedding_cache.text_sha256("hello cache")
        mv = "BAAI/bge-m3@embed-input-v2"
        ok = embedding_cache.store_vectors(
            db,
            model="BAAI/bge-m3",
            model_version=mv,
            entries={sha: [0.25, 0.75, -0.5]},
        )
        assert ok is True
        key = embedding_cache.cache_key_for("BAAI/bge-m3", mv, sha)
        embedding_cache.store_vectors(
            db, model="BAAI/bge-m3", model_version=mv,
            entries={}, hit_keys=[key],
        )
        db.commit()
        loaded = embedding_cache.load_vectors(
            db, model="BAAI/bge-m3", model_version=mv, text_hashes=[sha]
        )
        assert loaded[sha] == pytest.approx([0.25, 0.75, -0.5])
        row = db.scalar(
            select(models.EmbeddingCache).where(
                models.EmbeddingCache.cache_key == key
            )
        )
        assert row.dim == 3
        assert row.hit_count == 1
        assert not hasattr(row, "text")
        # 版本/模型隔离
        assert embedding_cache.load_vectors(
            db, model="BAAI/bge-m3", model_version="v3", text_hashes=[sha]
        ) == {}
        # 坏行按 miss，随后写回覆盖修复
        db.execute(
            text("UPDATE embedding_cache SET vector = :v WHERE cache_key = :k"),
            {"v": b"bad", "k": key},
        )
        db.commit()
        assert embedding_cache.load_vectors(
            db, model="BAAI/bge-m3", model_version=mv, text_hashes=[sha]
        ) == {}
        embedding_cache.store_vectors(
            db, model="BAAI/bge-m3", model_version=mv,
            entries={sha: [0.1, 0.2, 0.3]},
        )
        db.commit()
        assert embedding_cache.load_vectors(
            db, model="BAAI/bge-m3", model_version=mv, text_hashes=[sha]
        )[sha] == pytest.approx([0.1, 0.2, 0.3])


def test_retrieval_cache_hits_second_time_no_http(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)
    embed_calls: list = []
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank(rerank_calls))
    service = ChunksRetrievalService()
    query = RetrievalQuery(
        user_id=USER_ID, query="chiral time", mode="auto",
        document_ids=[doc_id],
    )
    first = service.retrieve(query)
    assert first.used == "chunk_hybrid_rerank"
    assert set(first.embedding_cache) == SIX_KEYS
    stats1 = first.embedding_cache
    assert stats1["persisted"] is True
    assert stats1["query_embed_calls"] == 1
    assert stats1["candidate_total"] > 0
    assert stats1["cache_hits"] == 0
    assert stats1["cache_misses"] == stats1["candidate_total"]
    assert stats1["embedded_texts"] == stats1["candidate_total"]
    assert len(embed_calls) == 1
    assert embed_calls[0][0] == "chiral time"
    # 同批文本二次检索：候选全命中、不再调用嵌入、query 只嵌入一次语义
    embeddings.clear_embedding_cache()
    second = service.retrieve(query)
    assert second.used == "chunk_hybrid_rerank"
    stats2 = second.embedding_cache
    assert stats2["persisted"] is True
    assert stats2["query_embed_calls"] == 1
    assert stats2["cache_hits"] == stats2["candidate_total"]
    assert stats2["cache_misses"] == 0
    assert stats2["embedded_texts"] == 0
    assert len(embed_calls) == 1  # 没有新的嵌入调用
    assert second.items and first.items
    assert [h.chunk_key for h in second.items] == [
        h.chunk_key for h in first.items
    ]


def test_cache_corrupt_row_is_miss_and_repaired(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)
    embed_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank([]))
    service = ChunksRetrievalService()
    query = RetrievalQuery(
        user_id=USER_ID, query="alpha paragraph", mode="auto",
        document_ids=[doc_id],
    )
    first = service.retrieve(query)
    total = first.embedding_cache["candidate_total"]
    q_sha = embedding_cache.text_sha256(
        embedding_cache.canonical_text("alpha paragraph")
    )
    with SessionLocal() as db:
        row = db.execute(
            text(
                "SELECT cache_key FROM embedding_cache "
                "WHERE text_sha256 != :q LIMIT 1"
            ),
            {"q": q_sha},
        ).first()
        assert row is not None
        key = str(row[0])
        db.execute(
            text("UPDATE embedding_cache SET vector = :v WHERE cache_key = :k"),
            {"v": b"\x00\x01", "k": key},
        )
        db.commit()
    embeddings.clear_embedding_cache()
    embed_calls.clear()
    second = service.retrieve(query)
    stats = second.embedding_cache
    assert stats["cache_hits"] == total - 1
    assert stats["cache_misses"] == 1
    assert stats["embedded_texts"] == 1
    assert len(embed_calls) == 1
    assert len(embed_calls[0]) == 1  # 只补算坏掉的那一条（query 已命中）
    with SessionLocal() as db:
        fixed = db.execute(
            text(
                "SELECT dim, length(vector) FROM embedding_cache "
                "WHERE cache_key = :k"
            ),
            {"k": key},
        ).first()
        assert fixed[0] > 0 and fixed[1] == fixed[0] * 4


def test_model_version_change_isolates_cache(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)
    embed_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank([]))
    service = ChunksRetrievalService()
    query = RetrievalQuery(
        user_id=USER_ID, query="beta paragraph", mode="auto",
        document_ids=[doc_id],
    )
    first = service.retrieve(query)
    assert first.embedding_cache["cache_hits"] == 0
    embeddings.clear_embedding_cache()
    monkeypatch.setattr(
        settings, "docwise_embedding_input_version", "embed-input-v3"
    )
    second = service.retrieve(query)
    assert second.embedding_cache["cache_hits"] == 0
    assert second.embedding_cache["embedded_texts"] == (
        second.embedding_cache["candidate_total"]
    )
    assert len(embed_calls) == 2
    assert len(second.embedding_cache) == 6


def test_embedding_failure_degrades_and_not_cached(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)
    embed_calls: list = []
    monkeypatch.setattr(
        embeddings,
        "embed_texts",
        _fake_embed(embed_calls, fail="embedding_unavailable"),
    )
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank([]))
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="chiral", mode="auto", document_ids=[doc_id]
        )
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == "embedding_unavailable"
    stats = result.embedding_cache
    assert set(stats) == SIX_KEYS
    assert stats["query_embed_calls"] == 1
    assert stats["cache_hits"] == 0
    with SessionLocal() as db:
        count = db.execute(
            text("SELECT count(*) FROM embedding_cache")
        ).scalar()
        assert count == 0


def test_missing_cache_table_falls_back_to_memory(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)
    with SessionLocal() as db:
        db.execute(text("DROP TABLE embedding_cache"))
        db.commit()
    embed_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank([]))
    service = ChunksRetrievalService()
    query = RetrievalQuery(
        user_id=USER_ID, query="alpha", mode="auto", document_ids=[doc_id]
    )
    first = service.retrieve(query)
    stats1 = first.embedding_cache
    assert set(stats1) == SIX_KEYS
    assert stats1["persisted"] is False
    assert stats1["query_embed_calls"] == 1
    assert stats1["embedded_texts"] == stats1["candidate_total"]
    len_after_first = len(embed_calls)
    second = service.retrieve(query)
    stats2 = second.embedding_cache
    assert stats2["persisted"] is False
    assert stats2["cache_hits"] == stats2["candidate_total"]
    assert stats2["cache_misses"] == 0
    assert stats2["embedded_texts"] == 0
    assert len(embed_calls) == len_after_first


def test_mode_fts_never_embeds_and_cache_dict_empty(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)

    def forbid(*args, **kwargs):
        raise AssertionError("fts 不应调用嵌入/重排")

    monkeypatch.setattr(embeddings, "embed_texts", forbid)
    monkeypatch.setattr(embeddings, "rerank", forbid)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="fts", document_ids=[doc_id]
        )
    )
    assert result.used == "chunk_fts"
    assert result.embedding_cache == {}


def test_rerank_failure_still_query_embedded_once(hybrid_on, monkeypatch) -> None:
    doc_id = _seeded_v2(monkeypatch)
    embed_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))

    def fail_rerank(*args, **kwargs):
        raise ProviderCallError("rerank_unavailable", "fake")

    monkeypatch.setattr(embeddings, "rerank", fail_rerank)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="alpha", mode="auto", document_ids=[doc_id]
        )
    )
    assert result.used == "chunk_hybrid_rrf"
    assert result.degraded is True
    assert result.embedding_cache["query_embed_calls"] == 1
    assert len(embed_calls) == 1
    assert embed_calls[0][0] == "alpha"
    assert len(result.embedding_cache) == 6
