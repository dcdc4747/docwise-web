"""W4-B：长段切窗检索口径（父块仅作上下文 / 同父子窗去重）。"""

from __future__ import annotations

import pytest
from test_weknora_b_helpers import (
    USER_ID,
    add_v2_artifact,
    block,
    build_gen,
    seed_document,
)

from app.config import settings
from app.db import SessionLocal
from app.decouple.contracts import RetrievalQuery
from app.decouple.retrieval_backend import ChunksRetrievalService
from app.services import embeddings


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    embeddings.clear_embedding_cache()
    yield monkeypatch
    embeddings.clear_embedding_cache()


def _long_paragraph_doc(monkeypatch, *, task_id: int = 120):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    long_text = " ".join(
        f"windowtoken segment {i} alpha beta gamma." for i in range(80)
    )
    other_text = "sidetoken paragraph " + "content " * 20
    with SessionLocal() as db:
        doc = seed_document(db, task_id=task_id)
        add_v2_artifact(
            db,
            doc,
            [
                block("b1", long_text, "body"),
                block("b2", other_text, "body"),
            ],
            version=1,
        )
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    return doc_id, long_text


def test_window_parent_not_retrieved_and_child_windows_dedup(v2_on) -> None:
    doc_id, long_text = _long_paragraph_doc(v2_on)
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="windowtoken",
            mode="fts",
            document_ids=[doc_id],
            top_k=8,
        )
    )
    assert result.items
    assert all(h.chunk_level == "child" for h in result.items)
    parent_keys = [h.parent_chunk_key for h in result.items]
    assert len(parent_keys) == len(set(parent_keys))
    assert all(h.page == 1 for h in result.items)
    # 父段落块仍在库里（供上下文），只是不参与召回
    chunks = service.list_chunks(
        user_id=USER_ID, document_id=doc_id, limit=200
    ).items
    parents = [
        c
        for c in chunks
        if c.chunk_level == "paragraph" and "windowtoken" in c.text
    ]
    assert len(parents) == 1
    assert parents[0].child_chunk_keys
    # 其他普通段落不受影响
    other = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="sidetoken",
            mode="fts",
            document_ids=[doc_id],
            top_k=8,
        )
    )
    assert other.items
    assert any("sidetoken" in h.text for h in other.items)
    # include_parent 仍以完整父段落作上下文
    expanded = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="windowtoken",
            mode="fts",
            document_ids=[doc_id],
            top_k=8,
            include_parent=True,
        )
    )
    hit = expanded.items[0]
    assert "parent_expanded" in hit.flags
    assert hit.parent_text == long_text
    assert hit.parent_page == 1


def test_hybrid_dense_and_rerank_keep_only_leaf_windows(v2_on) -> None:
    doc_id, long_text = _long_paragraph_doc(v2_on, task_id=121)
    v2_on.setattr(settings, "docwise_stage1_hybrid_retrieval", True)

    def fake_embed(texts, **kwargs):
        return [
            [1.0, 0.0] if "windowtoken" in text else [0.0, 1.0]
            for text in texts
        ]

    v2_on.setattr(embeddings, "embed_texts", fake_embed)
    v2_on.setattr(
        embeddings,
        "rerank",
        lambda query, docs, **kwargs: [1.0 for _ in docs],
    )
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="windowtoken",
            mode="auto",
            document_ids=[doc_id],
            top_k=8,
        )
    )
    assert result.used == "chunk_hybrid_rerank"
    assert result.degraded is False
    assert result.items
    window_hits = [h for h in result.items if "windowtoken" in h.text]
    assert window_hits
    assert all(h.chunk_level == "child" for h in window_hits)
    parent_keys = [h.parent_chunk_key for h in window_hits]
    assert len(parent_keys) == len(set(parent_keys))
    assert all(
        "windowtoken" not in h.text
        for h in result.items
        if h.chunk_level == "paragraph"
    )
    # 父段落仍在库内，文本完整
    chunks = service.list_chunks(
        user_id=USER_ID, document_id=doc_id, limit=200
    ).items
    assert any(
        c.chunk_level == "paragraph" and c.text == long_text for c in chunks
    )


def test_active_only_fts_scores_independent_of_history_generations(v2_on) -> None:
    from app import models

    def build_two_gens(task_id: int, g1_text: str) -> int:
        with SessionLocal() as db:
            doc = seed_document(db, task_id=task_id)
            blocks_g1 = [
                block(f"h{i}", f"{g1_text} historical filler text. " * 6, "body")
                for i in range(12)
            ]
            add_v2_artifact(db, doc, blocks_g1, version=1)
            db.commit()
            doc_id = doc.document_id
        with SessionLocal() as db:
            build_gen(db, doc_id)
        with SessionLocal() as db:
            old = db.query(models.ParseArtifact).filter(
                models.ParseArtifact.document_id == doc_id,
                models.ParseArtifact.is_current.is_(True),
            ).one()
            old.is_current = False
            doc = db.get(models.Document, doc_id)
            add_v2_artifact(
                db,
                doc,
                [
                    block(
                        "a1",
                        "targettoken active alpha content. " * 6,
                        "body",
                    )
                ],
                version=2,
                is_current=True,
            )
            db.commit()
        with SessionLocal() as db:
            build_gen(db, doc_id)
        return doc_id

    doc_a = build_two_gens(130, "targettoken")
    doc_b = build_two_gens(131, "otherword")
    service = ChunksRetrievalService()
    hits = {}
    for doc_id in (doc_a, doc_b):
        res = service.retrieve(
            RetrievalQuery(
                user_id=USER_ID,
                query="targettoken",
                mode="fts",
                document_ids=[doc_id],
                top_k=8,
            )
        )
        assert res.items
        assert all(h.generation == "g2" for h in res.items)
        assert res.items[0].scores
        hits[doc_id] = res.items[0].scores["fts"]
    # 历史代 g1 是否含目标词不影响 active g2 的 bm25 语料统计
    assert hits[doc_a] == pytest.approx(hits[doc_b], rel=1e-6)
    # 显式 generation=g1 仍可查询历史代
    explicit = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="targettoken",
            mode="fts",
            document_ids=[doc_a],
            generation="g1",
            top_k=8,
        )
    )
    assert explicit.items
    assert all(h.generation == "g1" for h in explicit.items)
    assert any("historical" in h.text for h in explicit.items)
