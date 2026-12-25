"""W2-B1：chunks 混合检索（FTS5 + Dense + RRF + Rerank）单测。

全部 mock 外部模型（不真实发外网、不真实 sleep）；覆盖：
- 开关/模式语义（fts / auto / hybrid；开关关闭如实 chunk_fts 不调模型）；
- 成功路径 used=chunk_hybrid_rerank、stages、scores/ranks、表块重排前缀；
- RRF k=60 与平局 `(document_id, chunk_key)` 升序；
- embedding / rerank 失败矩阵（错误码 / 无 Key / 异常 / HTTP 层）；
- 无命中诚实空结果；表号优先/过滤；作用域（user/document_ids/filters/chunk_levels）；
- 内部异常不抛栈；DualRetrievalService 的 dual_compare 对比指标。
"""

from __future__ import annotations

import logging

import httpx
import pytest
from sqlalchemy import select

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.contracts import (
    IndexOptions,
    ParseArtifact,
    ParsePage,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
    Table,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.indexer import Indexer
from app.decouple.retrieval_backend import (
    ChunksRetrievalService,
    DualRetrievalService,
    rrf_fuse,
)
from app.services import embeddings
from app.services.embeddings import ProviderCallError

USER_ID = 1
OTHER_USER_ID = 2
FAKE_KEY = "sk-fake-test-key-not-real-w2b1"


@pytest.fixture(autouse=True)
def _clean_embedding_state(monkeypatch):
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()
    embeddings.reset_usage_stats()
    monkeypatch.delenv(embeddings.CACHE_DIR_ENV, raising=False)
    monkeypatch.delenv(embeddings.CACHE_MAX_ENV, raising=False)
    yield
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()


def _enable_hybrid(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, json_error: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("not json")
        return self._payload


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


def _pages() -> list[dict]:
    return [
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
                    "Table 1: Alpha values.",
                    "caption",
                    bbox=[72.0, 200.0, 400.0, 212.0],
                ),
                _block(
                    "p0_b4",
                    "Alpha Beta Gamma 1.0 2.0 3.0",
                    "table",
                    bbox=[72.0, 220.0, 400.0, 280.0],
                ),
                _block(
                    "p0_b5",
                    "Table E.5: Neutral PAH flux ratios.",
                    "caption",
                    bbox=[72.0, 300.0, 400.0, 312.0],
                ),
                _block(
                    "p0_b6",
                    "Size Ionization 3.3/6.2 small low 1.771 0.374",
                    "table",
                    bbox=[72.0, 320.0, 400.0, 380.0],
                ),
            ],
        }
    ]


def _tables(document_id: int, artifact_id: int) -> list[Table]:
    return [
        Table(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            table_key=f"tbl:{document_id}:1",
            page=1,
            table_number="1",
            header_rows=[["Alpha", "Beta", "Gamma"]],
            rows=[["1.0", "2.0", "3.0"]],
            raw_text="Alpha Beta Gamma 1.0 2.0 3.0",
            n_rows=1,
            n_cols=3,
            source_channel="text-layer",
        ),
        Table(
            document_id=document_id,
            parse_artifact_id=artifact_id,
            table_key=f"tbl:{document_id}:E.5",
            page=1,
            table_number="E.5",
            header_rows=[["Size", "Ionization", "3.3/6.2"]],
            rows=[["small", "low", "1.771"]],
            raw_text="Size Ionization 3.3/6.2 small low 1.771 0.374",
            n_rows=1,
            n_cols=3,
            source_channel="text-layer",
        ),
    ]


def _seed_indexed(
    db,
    *,
    user_id: int = USER_ID,
    task_id: int = 50,
    filename: str = "paper.pdf",
    pages: list[dict] | None = None,
    tables: list[Table] | None = None,
    include_e5: bool = True,
):
    page_list = pages if pages is not None else _pages()
    task = models.Task(
        id=task_id,
        user_id=user_id,
        filename=filename,
        status="completed",
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=task_id,
        user_id=user_id,
        filename=filename,
        source_path="D:/fake/paper.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    artifact_row = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=page_list,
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
        pages=[ParsePage(**page) for page in page_list],
    )
    table_list = (
        tables
        if tables is not None
        else [
            table
            for table in _tables(doc.document_id, artifact_row.parse_artifact_id)
            if include_e5 or table.table_number == "1"
        ]
    )
    build = EvidenceBuilder().build(artifact, table_list)
    chunk_store.persist_evidence(
        db,
        document_id=doc.document_id,
        parse_artifact_id=artifact_row.parse_artifact_id,
        result=build,
    )
    document = chunk_store.document_to_contract(doc)
    report = Indexer(db=db).index(
        document, artifact, build.evidence, build.tables, IndexOptions()
    )
    db.commit()
    return doc.document_id, artifact_row.parse_artifact_id, report


# ---- 确定性 fake embed / rerank ----


def _vector_for(text: str) -> list[float]:
    if text == "chiral time":
        return [1.0, 0.0, 0.0]
    if "Chiral molecules" in text:
        return [1.0, 0.0, 0.0]
    if "Alpha" in text:
        return [0.8, 0.6, 0.0]
    if "Neutral PAH" in text or "Size Ionization" in text:
        return [0.6, 0.8, 0.0]
    if "Introduction" in text:
        return [0.5, 0.0, 0.5]
    return [0.0, 1.0, 0.0]


def _fake_embed(calls: list | None = None):
    def fake_embed(texts, **kwargs):
        if calls is not None:
            calls.append(list(texts))
        return [_vector_for(text) for text in texts]

    return fake_embed


def _fake_rerank(calls: list | None = None):
    def fake_rerank(query, docs, **kwargs):
        if calls is not None:
            calls.append((query, list(docs)))
        scores = []
        for doc in docs:
            if "Chiral molecules" in doc:
                scores.append(0.95)
            elif "Alpha" in doc:
                scores.append(0.7)
            elif "Neutral PAH" in doc or "Size Ionization" in doc:
                scores.append(0.6)
            elif "Introduction" in doc:
                scores.append(0.5)
            else:
                scores.append(0.4)
        return scores

    return fake_rerank


# ---------------------------------------------------------------------------
# 开关 / 模式语义
# ---------------------------------------------------------------------------


def test_switch_off_auto_and_hybrid_use_chunk_fts_without_external_calls(
    monkeypatch,
) -> None:
    with SessionLocal() as db:
        _seed_indexed(db)

    def forbid(*args, **kwargs):
        raise AssertionError("开关关闭时不应调用外部模型")

    monkeypatch.setattr(embeddings, "embed_texts", forbid)
    monkeypatch.setattr(embeddings, "rerank", forbid)
    service = ChunksRetrievalService()
    for mode in ("auto", "hybrid"):
        result = service.retrieve(
            RetrievalQuery(user_id=USER_ID, query="chiral time", mode=mode)
        )
        assert result.requested == mode
        assert result.used == "chunk_fts"
        assert result.degraded is False
        assert result.fallback_reason is None
        assert result.error is None
        assert [stage["name"] for stage in result.stages] == ["fts"]
        assert result.items
        assert all(set(hit.scores) == {"fts"} for hit in result.items)


def test_requested_fts_never_calls_models_even_when_switch_on(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)

    def forbid(*args, **kwargs):
        raise AssertionError("mode=fts 不应调用外部模型")

    monkeypatch.setattr(embeddings, "embed_texts", forbid)
    monkeypatch.setattr(embeddings, "rerank", forbid)
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="fts")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is False
    assert [stage["name"] for stage in result.stages] == ["fts"]
    assert result.items


# ---------------------------------------------------------------------------
# 成功路径
# ---------------------------------------------------------------------------


def test_hybrid_rerank_full_path_scores_ranks_and_stages(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    embed_calls: list = []
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank(rerank_calls))

    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )

    assert result.requested == "auto"
    assert result.used == "chunk_hybrid_rerank"
    assert result.degraded is False
    assert result.fallback_reason is None
    assert result.error is None
    assert [stage["name"] for stage in result.stages] == [
        "fts",
        "dense",
        "rrf",
        "rerank",
    ]
    assert all(stage["ok"] for stage in result.stages)
    stages = {stage["name"]: stage for stage in result.stages}
    assert stages["fts"]["n_out"] == 1
    assert stages["dense"]["n_in"] == 8
    assert stages["dense"]["n_out"] == 8
    assert stages["rrf"]["n_in"] == 8
    assert stages["rerank"]["n_in"] == 8
    assert stages["rerank"]["n_out"] == 8

    # 嵌入输入：query 在最前，作用域内所有块（含标题面包屑前缀）
    assert embed_calls and embed_calls[0][0] == "chiral time"
    assert len(embed_calls[0]) == 1 + 8
    assert any("Chiral molecules" in text for text in embed_calls[0])

    # 重排顺序：Chiral(0.95) > Alpha(0.7) > Neutral/Size(0.6) > Intro(0.5)
    assert result.items
    first = result.items[0]
    assert first.text == "Chiral molecules rotate in a chiral time structure."
    assert first.chunk_type == "paragraph"
    assert set(first.scores) == {"fts", "dense", "rrf", "rerank"}
    assert first.ranks["fts"] == 1
    assert first.ranks["dense"] == 1
    assert first.ranks["rrf"] == 1
    assert first.ranks["rerank"] == 1
    assert first.scores["dense"] == pytest.approx(1.0)
    assert first.scores["rrf"] == pytest.approx(1 / 61 + 1 / 61)
    assert first.scores["rerank"] == pytest.approx(0.95)

    # 其余块没有 fts 分（只有 dense/rrf/rerank）
    others = result.items[1:]
    assert others
    assert all("fts" not in hit.scores for hit in others)
    assert all("fts" not in hit.ranks for hit in others)
    assert all({"dense", "rrf", "rerank"} <= set(hit.scores) for hit in others)
    assert all({"dense", "rrf", "rerank"} <= set(hit.ranks) for hit in others)
    # rerank 名次连续 1..n
    assert [hit.ranks["rerank"] for hit in result.items] == list(
        range(1, len(result.items) + 1)
    )

    # 表块重排文本带 `[Table X 表体]` 前缀；所有文档 ≤1200
    assert rerank_calls
    query_arg, docs = rerank_calls[0]
    assert query_arg == "chiral time"
    assert len(docs) == 8
    assert all(len(doc) <= 1200 for doc in docs)
    table_docs = [doc for doc in docs if doc.startswith("[Table 1 表体]")]
    assert table_docs
    table_e5_docs = [doc for doc in docs if doc.startswith("[Table E.5 表体]")]
    assert table_e5_docs


def test_hybrid_mode_uses_same_path_as_auto(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank())
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="hybrid")
    )
    assert result.requested == "hybrid"
    assert result.used == "chunk_hybrid_rerank"
    assert result.degraded is False
    assert [stage["name"] for stage in result.stages] == [
        "fts",
        "dense",
        "rrf",
        "rerank",
    ]


def test_rrf_fuse_k60_formula() -> None:
    scores = rrf_fuse([[1, 2], [2, 3]], k=60)
    assert scores[1] == pytest.approx(1 / 61)
    assert scores[2] == pytest.approx(1 / 62 + 1 / 61)
    assert scores[3] == pytest.approx(1 / 62)


def test_rrf_k_from_settings_and_tie_break_document_chunk_key(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_rrf_k", 10)
    with SessionLocal() as db:
        doc1, _, _ = _seed_indexed(db, task_id=50, filename="a.pdf")
        _seed_indexed(db, task_id=51, filename="b.pdf")

    # 所有块同向量、同 rerank 分 → 只能靠 `(document_id, chunk_key)` 升序
    def flat_embed(texts, **kwargs):
        return [[1.0, 0.0] for _ in texts]

    def flat_rerank(query, docs, **kwargs):
        return [0.5 for _ in docs]

    monkeypatch.setattr(embeddings, "embed_texts", flat_embed)
    monkeypatch.setattr(embeddings, "rerank", flat_rerank)

    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto", top_k=20)
    )
    assert result.used == "chunk_hybrid_rerank"
    keys = [(hit.document_id, hit.chunk_key) for hit in result.items]
    assert keys == sorted(keys)
    assert len({doc_id for doc_id, _ in keys}) == 2

    # FTS 命中块在两个列表里都排前列：rrf = 1/(k+fts_rank) + 1/(k+dense_rank)
    chiral = next(
        hit
        for hit in result.items
        if hit.document_id == doc1
        and hit.text == "Chiral molecules rotate in a chiral time structure."
    )
    assert chiral.ranks["fts"] == 1
    assert chiral.scores["rrf"] == pytest.approx(
        1 / (10 + chiral.ranks["fts"]) + 1 / (10 + chiral.ranks["dense"])
    )
    assert chiral.ranks["rrf"] == 1


# ---------------------------------------------------------------------------
# 降级矩阵：embedding 失败 → chunk_fts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "embedding_config_missing",
        "embedding_rate_limited",
        "embedding_timeout",
        "embedding_unavailable",
    ],
)
def test_embedding_provider_failure_degrades_to_chunk_fts(
    monkeypatch, code: str
) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)

    def failing_embed(texts, **kwargs):
        raise ProviderCallError(code, f"mock {code}")

    def forbid_rerank(*args, **kwargs):
        raise AssertionError("embedding 失败后不应调用 rerank")

    monkeypatch.setattr(embeddings, "embed_texts", failing_embed)
    monkeypatch.setattr(embeddings, "rerank", forbid_rerank)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == code
    assert result.error == code
    assert [stage["name"] for stage in result.stages] == ["fts", "dense"]
    assert result.stages[0]["ok"] is True
    assert result.stages[1]["ok"] is False
    assert result.stages[1]["n_out"] == 0
    assert result.items
    for hit in result.items:
        assert set(hit.scores) == {"fts"}
        assert set(hit.ranks) == {"fts"}


def test_embedding_generic_exception_degrades_to_chunk_fts(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)

    def broken_embed(texts, **kwargs):
        raise RuntimeError("unexpected embed failure")

    monkeypatch.setattr(embeddings, "embed_texts", broken_embed)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == "embedding_unavailable"
    assert result.error == "embedding_unavailable"
    assert result.items
    assert all(set(hit.scores) == {"fts"} for hit in result.items)


def test_embedding_missing_key_degrades_without_http(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", None)
    with SessionLocal() as db:
        _seed_indexed(db)

    def forbid_post(*args, **kwargs):
        raise AssertionError("无 Key 时不应发 HTTP 请求")

    monkeypatch.setattr(embeddings, "_http_post", forbid_post)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == "embedding_config_missing"
    assert result.error == "embedding_config_missing"
    assert result.items
    assert all(set(hit.scores) == {"fts"} for hit in result.items)


def test_embedding_http_rate_limited_degrades_without_real_sleep(
    monkeypatch, caplog
) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", FAKE_KEY)
    sleeps: list = []
    http_calls: list = []
    monkeypatch.setattr(embeddings, "_sleep", lambda delay: sleeps.append(delay))

    def fake_post(url, payload, timeout, api_key):
        http_calls.append(url)
        return FakeResponse(429)

    monkeypatch.setattr(embeddings, "_http_post", fake_post)
    with SessionLocal() as db:
        _seed_indexed(db)
    caplog.set_level(logging.WARNING)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == "embedding_rate_limited"
    assert result.error == "embedding_rate_limited"
    # 1 次 + 2 次重试；退避 0.5 / 1.0（mock，无真实 sleep）
    assert len(http_calls) == 1 + embeddings.MAX_RETRIES
    assert sleeps == [0.5, 1.0]
    assert embeddings.cache_size() == 0
    assert FAKE_KEY not in caplog.text
    assert FAKE_KEY not in str(result.error)
    assert FAKE_KEY not in str(result.fallback_reason)


# ---------------------------------------------------------------------------
# 降级矩阵：rerank 失败 → chunk_hybrid_rrf
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        "rerank_config_missing",
        "rerank_rate_limited",
        "rerank_timeout",
        "rerank_unavailable",
    ],
)
def test_rerank_provider_failure_falls_back_to_rrf(
    monkeypatch, code: str
) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())

    def failing_rerank(query, docs, **kwargs):
        raise ProviderCallError(code, f"mock {code}")

    monkeypatch.setattr(embeddings, "rerank", failing_rerank)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_hybrid_rrf"
    assert result.degraded is True
    assert result.fallback_reason == code
    assert result.error == code
    assert [stage["name"] for stage in result.stages] == [
        "fts",
        "dense",
        "rrf",
        "rerank",
    ]
    assert result.stages[3]["ok"] is False
    assert result.stages[3]["n_in"] == len(result.items)
    assert result.items
    rrf_scores = [hit.scores["rrf"] for hit in result.items]
    assert rrf_scores == sorted(rrf_scores, reverse=True)
    for hit in result.items:
        assert "rerank" not in hit.scores
        assert "rerank" not in hit.ranks
        assert "rrf" in hit.scores
        assert "rrf" in hit.ranks
    # 首个 RRF 块是 FTS+Dense 双第 1
    assert result.items[0].text == (
        "Chiral molecules rotate in a chiral time structure."
    )


def test_rerank_generic_exception_falls_back_to_rrf(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())

    def broken_rerank(query, docs, **kwargs):
        raise RuntimeError("unexpected rerank failure")

    monkeypatch.setattr(embeddings, "rerank", broken_rerank)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_hybrid_rrf"
    assert result.degraded is True
    assert result.fallback_reason == "rerank_unavailable"
    assert result.error == "rerank_unavailable"
    assert result.stages[3]["ok"] is False


def test_rerank_missing_key_falls_back_without_http(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", None)
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())

    def forbid_post(*args, **kwargs):
        raise AssertionError("无 Key 时不应发 HTTP 请求")

    monkeypatch.setattr(embeddings, "_http_post", forbid_post)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_hybrid_rrf"
    assert result.degraded is True
    assert result.fallback_reason == "rerank_config_missing"
    assert result.error == "rerank_config_missing"


def test_rerank_http_timeout_falls_back_without_real_sleep(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(embeddings.settings, "siliconflow_api_key", FAKE_KEY)
    sleeps: list = []
    monkeypatch.setattr(embeddings, "_sleep", lambda delay: sleeps.append(delay))
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())

    def fake_post(url, payload, timeout, api_key):
        if url.endswith("/rerank"):
            raise httpx.ReadTimeout("timeout")
        raise AssertionError("embedding 已 mock，不应发 HTTP")

    monkeypatch.setattr(embeddings, "_http_post", fake_post)
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_hybrid_rrf"
    assert result.degraded is True
    assert result.fallback_reason == "rerank_timeout"
    assert sleeps == [0.5, 1.0]


# ---------------------------------------------------------------------------
# 无命中 / 作用域 / 表号 / 截断 / 内部异常
# ---------------------------------------------------------------------------


def test_hybrid_empty_scope_and_fts_no_hit_are_honest(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank())
    service = ChunksRetrievalService()

    # 其他用户无作用域块：不调模型、诚实空结果
    def forbid(*args, **kwargs):
        raise AssertionError("无作用域块时不应调用外部模型")

    monkeypatch.setattr(embeddings, "embed_texts", forbid)
    monkeypatch.setattr(embeddings, "rerank", forbid)
    empty = service.retrieve(
        RetrievalQuery(user_id=OTHER_USER_ID, query="chiral time", mode="auto")
    )
    assert empty.used == "chunk_hybrid_rerank"
    assert empty.degraded is False
    assert empty.error is None
    assert empty.items == []
    assert [stage["name"] for stage in empty.stages] == [
        "fts",
        "dense",
        "rrf",
        "rerank",
    ]
    assert all(stage["ok"] for stage in empty.stages)

    fts_empty = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="zzzznotfoundterm", mode="fts")
    )
    assert fts_empty.used == "chunk_fts"
    assert fts_empty.error is None
    assert fts_empty.items == []


def test_dense_respects_scope_document_ids_and_chunk_levels(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        doc1, _, _ = _seed_indexed(db, task_id=50, filename="a.pdf")
        _seed_indexed(db, task_id=51, filename="b.pdf")
    embed_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank())
    service = ChunksRetrievalService()

    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time",
            mode="auto",
            document_ids=[doc1],
        )
    )
    assert result.used == "chunk_hybrid_rerank"
    assert all(hit.document_id == doc1 for hit in result.items)
    # 只嵌入 doc1 的 8 个块（+ query）
    assert len(embed_calls[0]) == 1 + 8

    embed_calls.clear()
    # W2：候选向量持久缓存命中时不再重复嵌入；清空缓存后验证作用域收窄
    embeddings.clear_embedding_cache()
    from sqlalchemy import text as _sql_text

    with SessionLocal() as _db:
        _db.execute(_sql_text("DELETE FROM embedding_cache"))
        _db.commit()
    levels = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="chiral time",
            mode="auto",
            document_ids=[doc1],
            chunk_levels=["table"],
        )
    )
    assert levels.used == "chunk_hybrid_rerank"
    assert len(embed_calls[0]) == 1 + 2
    assert levels.items
    assert all(hit.chunk_level == "table" for hit in levels.items)


def test_table_number_priority_and_filtering_still_apply_in_hybrid(
    monkeypatch,
) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())

    # 故意让 rerank 把 E.5 排在最高，验证表号筛选/优先仍生效
    def e5_biased_rerank(query, docs, **kwargs):
        return [0.99 if "E.5" in doc else 0.1 for doc in docs]

    monkeypatch.setattr(embeddings, "rerank", e5_biased_rerank)
    service = ChunksRetrievalService()

    scoped = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query="Table 1 alpha values", mode="auto")
    )
    assert scoped.used == "chunk_hybrid_rerank"
    assert scoped.items
    assert scoped.items[0].chunk_type == "table"
    assert scoped.items[0].table_number == "1"
    assert all(hit.table_number in (None, "1") for hit in scoped.items)
    assert all(hit.table_number != "E.5" for hit in scoped.items)

    explicit = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            query="flux ratios",
            mode="auto",
            table_numbers=["E.5"],
        )
    )
    assert explicit.used == "chunk_hybrid_rerank"
    assert explicit.items
    assert explicit.items[0].table_number == "E.5"
    assert all(hit.table_number in (None, "E.5") for hit in explicit.items)


def test_rerank_docs_truncated_to_1200_and_table_prefix(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    long_text = "chiral " + "甲" * 1300
    pages = [
        {
            "page": 1,
            "blocks": [
                _block("p0_b1", "1 Introduction", "heading"),
                _block("p0_b2", long_text, "body"),
                _block(
                    "p0_b3",
                    "Table 1: Alpha values.",
                    "caption",
                    bbox=[72.0, 200.0, 400.0, 212.0],
                ),
                _block(
                    "p0_b4",
                    "Alpha Beta Gamma 1.0 2.0 3.0",
                    "table",
                    bbox=[72.0, 220.0, 400.0, 280.0],
                ),
            ],
        }
    ]
    with SessionLocal() as db:
        _seed_indexed(db, pages=pages, include_e5=False)

    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank(rerank_calls))
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral", mode="auto")
    )
    assert result.used == "chunk_hybrid_rerank"
    docs = rerank_calls[0][1]
    assert all(len(doc) <= 1200 for doc in docs)
    long_docs = [doc for doc in docs if doc.startswith("chiral ")]
    assert long_docs and len(long_docs[0]) == 1200
    table_docs = [doc for doc in docs if doc.startswith("[Table 1 表体]")]
    assert table_docs
    assert "Alpha | Beta | Gamma" in table_docs[0]


def test_internal_exception_returns_honest_degraded_result(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)

    def boom(self, db, query):
        raise RuntimeError("boom-internal")

    monkeypatch.setattr(
        ChunksRetrievalService, "_load_scoped_chunks", boom
    )
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == "retrieval_error"
    assert result.items == []
    assert result.error and "boom-internal" in result.error
    assert FAKE_KEY not in str(result.error)


# ---------------------------------------------------------------------------
# DualRetrievalService 对比指标
# ---------------------------------------------------------------------------


def test_dual_compare_reports_metrics_and_keeps_legacy_semantics() -> None:
    with SessionLocal() as db:
        doc_id, _, _ = _seed_indexed(db)
        paragraph_key = db.scalar(
            select(models.RetrievalChunk.chunk_key).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.chunk_type == "paragraph",
            )
        )
        paragraph_block = db.scalar(
            select(models.EvidenceItem.legacy_block_id).where(
                models.EvidenceItem.document_id == doc_id,
                models.EvidenceItem.legacy_block_id == "p0_b2",
            )
        )

    class _FakeLegacy:
        def retrieve(self, query):
            return RetrievalResult(
                requested=query.mode,
                used="legacy_fts",
                degraded=False,
                items=[
                    RetrievalHit(
                        chunk_key=paragraph_key,
                        document_id=doc_id,
                        text="legacy hit",
                        legacy_block_id=paragraph_block,
                        scores={"fts": -1.0},
                        ranks={"fts": 1},
                    )
                ],
                stages=[
                    {"name": "fts", "ok": True, "n_in": 0, "n_out": 1, "ms": 0.0}
                ],
            )

    dual = DualRetrievalService(
        legacy=_FakeLegacy(), chunks=ChunksRetrievalService()
    )
    result = dual.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="fts")
    )
    # legacy 结果语义不变
    assert result.used == "legacy_fts"
    assert result.degraded is False
    assert len(result.items) == 1
    assert result.items[0].chunk_key == paragraph_key
    assert result.items[0].scores == {"fts": -1.0}
    compare = [s for s in result.stages if s["name"] == "dual_compare"]
    assert len(compare) == 1
    entry = compare[0]
    assert entry["ok"] is True
    assert entry["legacy_used"] == "legacy_fts"
    assert entry["chunks_used"] == "chunk_fts"
    assert entry["legacy_degraded"] is False
    assert entry["chunks_degraded"] is False
    assert entry["legacy_hits"] == 1
    assert entry["chunks_hits"] >= 1
    assert entry["overlap_key_count"] == 1
    assert entry["overlap_legacy_block_count"] == 1
    assert paragraph_key in entry["overlap_keys"]
    assert entry["n_in"] == 1
    assert entry["n_out"] == entry["chunks_hits"]


def test_dual_falls_back_to_chunks_when_legacy_raises() -> None:
    with SessionLocal() as db:
        _seed_indexed(db)

    class _BrokenLegacy:
        def retrieve(self, query):
            raise RuntimeError("legacy boom")

    dual = DualRetrievalService(
        legacy=_BrokenLegacy(), chunks=ChunksRetrievalService()
    )
    result = dual.retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="fts")
    )
    assert result.used == "chunk_fts"
    assert result.degraded is True
    assert result.fallback_reason == "legacy_adapter_failed"
    assert result.items
    compare = [s for s in result.stages if s["name"] == "dual_compare"]
    assert compare and compare[0]["ok"] is False
    assert compare[0]["legacy_used"] is None
    assert compare[0]["chunks_used"] == "chunk_fts"
    assert compare[0]["chunks_hits"] == len(result.items)
