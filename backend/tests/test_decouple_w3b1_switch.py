"""W3-B1：显式 chunks 后端切换、全链路降级矩阵与回退开关测试。"""

from __future__ import annotations

from sqlalchemy import select

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.adapters.legacy_adapter import LegacyRetrievalService
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParsePage,
    RetrievalQuery,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.retrieval_backend import (
    ChunksRetrievalService,
    DualRetrievalService,
)
from app.decouple.retrieval_service import (
    configured_backend,
    get_retrieval_service,
)
from app.services import embeddings

USER_ID = 1


def _block(
    block_id: str,
    text: str,
    block_type: str = "body",
    bbox: list[float] | None = None,
) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "bbox": bbox,
        "block_type": block_type,
        "source_channel": "text-layer",
        "table_key": None,
        "heading_path": [],
    }


def _seed(db) -> int:
    task = models.Task(
        id=60, user_id=USER_ID, filename="paper.pdf", status="completed"
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=60,
        user_id=USER_ID,
        filename="paper.pdf",
        source_path="D:/fake/paper.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    pages = [
        {
            "page": 1,
            "blocks": [
                _block("p0_b1", "1 Introduction", "heading"),
                _block(
                    "p0_b2",
                    "Chiral molecules rotate in a chiral time structure.",
                    "body",
                ),
                _block(
                    "p0_b3",
                    "Table E.5: Neutral PAH flux ratios.",
                    "caption",
                    bbox=[72.0, 300.0, 400.0, 312.0],
                ),
                _block(
                    "p0_b4",
                    "Size Ionization 3.3/6.2 small low 1.771 0.374",
                    "table",
                    bbox=[72.0, 320.0, 400.0, 380.0],
                ),
            ],
        }
    ]
    artifact_row = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=pages,
    )
    db.add(artifact_row)
    db.flush()
    artifact = ParseArtifact(
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=[ParsePage(**page) for page in pages],
    )
    table = Table(
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        table_key=f"tbl:{doc.document_id}:E.5",
        page=1,
        table_number="E.5",
        header_rows=[["Size", "Ionization", "3.3/6.2"]],
        rows=[["small", "low", "1.771"]],
        raw_text="Size Ionization 3.3/6.2 small low 1.771 0.374",
        n_rows=1,
        n_cols=3,
        source_channel="text-layer",
    )
    build = EvidenceBuilder().build(artifact, [table])
    chunk_store.persist_evidence(
        db,
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        result=build,
    )
    Indexer(db=db).index(
        chunk_store.document_to_contract(doc),
        artifact,
        build.evidence,
        build.tables,
        IndexOptions(),
    )
    db.commit()
    return doc.document_id


def test_default_switch_values_unchanged() -> None:
    assert settings.docwise_decouple_enabled is False
    assert settings.docwise_decouple_retrieval_backend == "legacy"
    assert configured_backend() == "legacy"


def test_switch_matrix_explicit_chunks_and_rollback(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    assert configured_backend() == "legacy"
    assert get_retrieval_service().name == "legacy"

    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    assert configured_backend() == "chunks"
    service = get_retrieval_service()
    assert service.name == "chunks"
    assert isinstance(service.backend, ChunksRetrievalService)

    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "dual")
    assert configured_backend() == "dual"
    dual = get_retrieval_service()
    assert dual.name == "dual"
    assert isinstance(dual.backend, DualRetrievalService)

    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "legacy")
    assert configured_backend() == "legacy"
    legacy = get_retrieval_service()
    assert legacy.name == "legacy"
    assert isinstance(legacy.backend, LegacyRetrievalService)

    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "bogus")
    assert configured_backend() == "legacy"


def test_facade_chunks_full_chain_and_degradation_matrix(monkeypatch) -> None:
    with SessionLocal() as db:
        document_id = _seed(db)

    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    calls: list[str] = []

    def fail_embed(texts, **kwargs):
        calls.append("embed")
        raise AssertionError("开关关闭/mode=fts 不应调用外部嵌入")

    def fail_rerank(query, docs, **kwargs):
        calls.append("rerank")
        raise AssertionError("开关关闭/mode=fts 不应调用外部重排")

    monkeypatch.setattr(embeddings, "embed_texts", fail_embed)
    monkeypatch.setattr(embeddings, "rerank", fail_rerank)

    service = get_retrieval_service()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time structure",
            document_ids=[document_id],
            mode="auto",
        )
    )
    assert result.used == "chunk_fts"
    assert result.degraded is False
    assert result.items
    assert calls == []

    # 显式 mode=fts 在 hybrid 开启时也不调外部模型
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    fts_result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time structure",
            document_ids=[document_id],
            mode="fts",
        )
    )
    assert fts_result.used == "chunk_fts"
    assert fts_result.degraded is False
    assert fts_result.items
    assert calls == []

    # embedding 失败 → chunk_fts 降级（不 500）
    def embed_fail(texts, **kwargs):
        calls.append("embed")
        raise embeddings.ProviderCallError(
            "embedding_config_missing", "missing key"
        )

    monkeypatch.setattr(embeddings, "embed_texts", embed_fail)
    degraded = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time structure",
            document_ids=[document_id],
            mode="auto",
        )
    )
    assert degraded.used == "chunk_fts"
    assert degraded.degraded is True
    assert degraded.fallback_reason == "embedding_config_missing"
    assert degraded.items
    assert calls == ["embed"]

    # embedding 成功、rerank 失败 → chunk_hybrid_rrf
    def embed_ok(texts, **kwargs):
        calls.append("embed")
        return [[1.0, 0.0] for _ in texts]

    def rerank_fail(query, docs, **kwargs):
        calls.append("rerank")
        raise embeddings.ProviderCallError("rerank_timeout", "timeout")

    monkeypatch.setattr(embeddings, "embed_texts", embed_ok)
    monkeypatch.setattr(embeddings, "rerank", rerank_fail)
    rrf = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time structure",
            document_ids=[document_id],
            mode="auto",
        )
    )
    assert rrf.used == "chunk_hybrid_rrf"
    assert rrf.degraded is True
    assert rrf.fallback_reason == "rerank_timeout"
    assert rrf.items

    # 全链路成功 → chunk_hybrid_rerank
    def rerank_ok(query, docs, **kwargs):
        calls.append("rerank")
        return [float(len(docs) - index) for index in range(len(docs))]

    monkeypatch.setattr(embeddings, "rerank", rerank_ok)
    hybrid = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time structure",
            document_ids=[document_id],
            mode="auto",
        )
    )
    assert hybrid.used == "chunk_hybrid_rerank"
    assert hybrid.degraded is False
    assert hybrid.items
    assert hybrid.items[0].scores.get("rerank") is not None

    # 回退：显式切回 legacy 或关闭开关 → 旧链路，不调 chunks
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "legacy")
    legacy = get_retrieval_service()
    assert legacy.name == "legacy"
    assert isinstance(legacy.backend, LegacyRetrievalService)

    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    assert configured_backend() == "legacy"
    assert get_retrieval_service().name == "legacy"


def test_chunks_fts_no_hit_honest_and_archived_excluded(monkeypatch) -> None:
    with SessionLocal() as db:
        document_id = _seed(db)
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    service = get_retrieval_service()
    empty = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="zzzznotfoundterm",
            document_ids=[document_id],
            mode="fts",
        )
    )
    assert empty.items == []
    assert empty.error is None
    assert empty.used == "chunk_fts"

    with SessionLocal() as db:
        doc = db.scalar(
            select(models.Document).where(
                models.Document.document_id == document_id
            )
        )
        doc.archived_at = models.utc_now()
        db.commit()
    archived = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time structure",
            document_ids=[document_id],
            mode="fts",
        )
    )
    assert archived.items == []


def test_citation_check_with_chunks_retrieval_result(monkeypatch) -> None:
    from app.decouple import citation_check

    with SessionLocal() as db:
        document_id = _seed(db)
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    service = get_retrieval_service()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="Table E.5 中 1.771 是多少？",
            document_ids=[document_id],
            mode="fts",
        )
    )
    assert result.items
    table_hit = next(
        hit for hit in result.items if hit.chunk_type == "table"
    )
    source_id = table_hit.legacy_block_id or table_hit.chunk_key
    matched = citation_check.check_table_citations_from_hits(
        "Table E.5 中 1.771 是多少？",
        "1.771。",
        result.items,
        source_ids=[source_id],
    )
    assert matched.status == citation_check.TABLE_MATCH
    assert matched.verification["matched_body_tables"] == ["E.5"]

    mismatch = citation_check.check_table_citations_from_hits(
        "Table 1 中是多少？",
        "1.771。",
        result.items,
        source_ids=[source_id],
    )
    assert mismatch.status == citation_check.TABLE_MISMATCH
    assert mismatch.source_ids == []
    assert mismatch.answer.startswith("【引用校验未通过】")
