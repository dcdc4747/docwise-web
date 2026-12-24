"""W2-B1-fix：译文只读视图进入 chunks 检索文本（嵌入/重排/FTS）测试。

全部 mock 外部模型（不真实发外网/不真实 sleep）：
- 译文进入 embed/rerank 文本，但 `RetrievalChunk.text`/`hit.text` 保持原文；
- 仅译文命中（中文 query 命中 TranslationBinding.translated_text 而原文不含）时
  `fts` 与 `hybrid` 都能召回；
- 无译文时嵌入/重排文本与旧行为一致；
- FTS 分词口径与 `services.search.task_query_tokens/task_short_cjk_terms` 对齐；
- 多 evidence_keys 按顺序拼接去重、最新 binding 优先。
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import chunk_store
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
    _embed_text,
    _query_tokens,
    _rerank_text,
    _short_cjk_terms,
)
from app.services import embeddings
from app.services.search import task_query_tokens, task_short_cjk_terms

USER_ID = 1
TASK_ID = 50


def _enable_hybrid(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)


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
                    "Second paragraph about experimental setup.",
                    "body",
                ),
                _block(
                    "p0_b4",
                    "Table 1: Results.",
                    "caption",
                    bbox=[72.0, 300.0, 400.0, 312.0],
                ),
                _block(
                    "p0_b5",
                    "Method Acc Time A 0.9 3s",
                    "table",
                    bbox=[72.0, 320.0, 400.0, 380.0],
                ),
            ],
        }
    ]


def _seed_indexed(db) -> tuple[int, int, str]:
    task = models.Task(
        id=TASK_ID,
        user_id=USER_ID,
        filename="paper.pdf",
        status="completed",
    )
    db.add(task)
    db.flush()
    doc = models.Document(
        legacy_task_id=TASK_ID,
        user_id=USER_ID,
        filename="paper.pdf",
        source_path="D:/fake/paper.pdf",
        status="active",
    )
    db.add(doc)
    db.flush()
    page_list = _pages()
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
    tables = [
        Table(
            document_id=doc.document_id,
            parse_artifact_id=artifact_row.parse_artifact_id,
            table_key=f"tbl:{doc.document_id}:1",
            page=1,
            table_number="1",
            header_rows=[["Method", "Acc", "Time"]],
            rows=[["A", "0.9", "3s"]],
            raw_text="Method Acc Time A 0.9 3s",
            n_rows=1,
            n_cols=3,
            source_channel="text-layer",
        )
    ]
    build = EvidenceBuilder().build(artifact, tables)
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


def _add_translations(
    db, document_id: int, translations: dict[str, str]
) -> models.TranslationArtifact:
    job = models.TranslationJob(
        document_id=document_id,
        legacy_task_id=TASK_ID,
        status="completed",
    )
    db.add(job)
    db.flush()
    artifact = models.TranslationArtifact(
        translation_job_id=job.translation_job_id,
        document_id=document_id,
    )
    db.add(artifact)
    db.flush()
    for evidence_key, text in translations.items():
        db.add(
            models.TranslationBinding(
                translation_artifact_id=artifact.translation_artifact_id,
                evidence_key=evidence_key,
                translated_text=text,
                status="ok",
            )
        )
    db.flush()
    return artifact


def _fake_embed(calls: list | None = None):
    def fake_embed(texts, **kwargs):
        if calls is not None:
            calls.append(list(texts))
        return [[1.0, 0.0, 0.0] for _ in texts]

    return fake_embed


def _fake_rerank(calls: list | None = None):
    def fake_rerank(query, docs, **kwargs):
        if calls is not None:
            calls.append((query, list(docs)))
        return [1.0 for _ in docs]

    return fake_rerank


def test_translation_enters_embed_and_rerank_but_hit_text_stays_original(
    monkeypatch,
) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        doc_id, _, _ = _seed_indexed(db)
        _add_translations(
            db,
            doc_id,
            {
                f"ev:{doc_id}:p0_b2": "手性分子在时间结构中旋转（中文译文）",
                f"ev:{doc_id}:p0_b5": "表格译文：方法精度时间",
            },
        )
        db.commit()

    embed_calls: list = []
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank(rerank_calls))
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_hybrid_rerank"
    assert result.degraded is False
    assert embed_calls and rerank_calls

    embed_inputs = embed_calls[0]
    para_embed = next(
        text for text in embed_inputs if "Chiral molecules rotate" in text
    )
    assert para_embed == (
        "1 Introduction\n"
        "Chiral molecules rotate in a chiral time structure.\n"
        "手性分子在时间结构中旋转（中文译文）"
    )
    table_embed = next(
        text for text in embed_inputs if "Method Acc Time A 0.9 3s" in text
    )
    assert "Method | Acc | Time" in table_embed
    assert "表格译文：方法精度时间" in table_embed

    query_arg, docs = rerank_calls[0]
    assert query_arg == "chiral time"
    assert any(
        "Chiral molecules rotate" in doc
        and "手性分子在时间结构中旋转（中文译文）" in doc
        for doc in docs
    )
    table_docs = [doc for doc in docs if doc.startswith("[Table 1 表体]")]
    assert table_docs
    assert any("表格译文：方法精度时间" in doc for doc in table_docs)
    assert all(len(doc) <= 1200 for doc in docs)

    # hit.text 仍为原文（不含译文只读视图）
    para_hit = next(
        item for item in result.items if item.legacy_block_id == "p0_b2"
    )
    assert para_hit.text == "Chiral molecules rotate in a chiral time structure."
    assert "手性分子" not in para_hit.text
    table_hit = next(
        item for item in result.items if item.chunk_type == "table"
    )
    assert "表格译文" not in table_hit.text
    assert "Method | Acc | Time" in table_hit.text


def test_only_translation_match_recalled_in_fts_and_hybrid(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        doc_id, _, _ = _seed_indexed(db)
        _add_translations(
            db,
            doc_id,
            {f"ev:{doc_id}:p0_b2": "手性时间结构在分子旋转中体现"},
        )
        db.commit()

    service = ChunksRetrievalService()
    query = "手性时间结构"
    fts = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query=query, mode="fts")
    )
    assert fts.used == "chunk_fts"
    assert fts.degraded is False
    assert fts.error is None
    hit = next(
        item for item in fts.items if item.legacy_block_id == "p0_b2"
    )
    assert hit.text == "Chiral molecules rotate in a chiral time structure."
    assert "手性" not in hit.text
    # 译文命中给匹配计数分（不伪造 bm25）
    assert hit.scores.get("fts", 0.0) > 0.0
    assert hit.ranks.get("fts") is not None

    # 其他用户不可见（译文召回同样按作用域收口）
    other = service.retrieve(
        RetrievalQuery(user_id=2, query=query, mode="fts")
    )
    assert other.items == []

    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank())
    hybrid = service.retrieve(
        RetrievalQuery(user_id=USER_ID, query=query, mode="auto")
    )
    assert hybrid.used == "chunk_hybrid_rerank"
    assert hybrid.degraded is False
    hybrid_hit = next(
        item for item in hybrid.items if item.legacy_block_id == "p0_b2"
    )
    assert hybrid_hit.text == "Chiral molecules rotate in a chiral time structure."
    assert "手性" not in hybrid_hit.text


def test_short_cjk_query_without_trigram_tokens_falls_back_to_like() -> None:
    with SessionLocal() as db:
        doc_id, _, _ = _seed_indexed(db)
        _add_translations(
            db, doc_id, {f"ev:{doc_id}:p0_b2": "手性时间结构"}
        )
        db.commit()
    assert _query_tokens("手性") == []
    fts = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="手性", mode="fts")
    )
    hit = next(
        item for item in fts.items if item.legacy_block_id == "p0_b2"
    )
    assert hit.text == "Chiral molecules rotate in a chiral time structure."
    assert hit.scores.get("fts", 0.0) > 0.0


def test_migrated_caption_without_table_number_derives_effective_number() -> None:
    with SessionLocal() as db:
        doc_id, _, _ = _seed_indexed(db)
        caption = db.scalar(
            select(models.RetrievalChunk).where(
                models.RetrievalChunk.document_id == doc_id,
                models.RetrievalChunk.chunk_type == "caption",
            )
        )
        assert caption is not None
        # 模拟旧迁移：表题块表号/表键为空，仅保留表题文本
        caption.table_number = None
        caption.table_key = None
        db.commit()
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(
            user_id=USER_ID, query="Table 1 Results", mode="fts", top_k=12
        )
    )
    hit = next(item for item in result.items if item.chunk_type == "caption")
    assert hit.legacy_block_id == "p0_b4"
    assert hit.table_number == "1"
    assert "table_caption" in hit.flags
    assert all(item.table_number in (None, "1") for item in result.items)


def test_without_translation_embed_and_rerank_texts_unchanged(monkeypatch) -> None:
    _enable_hybrid(monkeypatch)
    with SessionLocal() as db:
        _seed_indexed(db)
    embed_calls: list = []
    rerank_calls: list = []
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed(embed_calls))
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank(rerank_calls))
    result = ChunksRetrievalService().retrieve(
        RetrievalQuery(user_id=USER_ID, query="chiral time", mode="auto")
    )
    assert result.used == "chunk_hybrid_rerank"
    para_embed = next(
        text for text in embed_calls[0] if "Chiral molecules rotate" in text
    )
    assert para_embed == (
        "1 Introduction\nChiral molecules rotate in a chiral time structure."
    )
    docs = rerank_calls[0][1]
    assert "Chiral molecules rotate in a chiral time structure." in docs
    assert all("手性" not in doc for doc in docs)
    table_docs = [doc for doc in docs if doc.startswith("[Table 1 表体]")]
    assert table_docs
    assert table_docs[0].endswith("Method Acc Time A 0.9 3s")
    assert "Method | Acc | Time" in table_docs[0]


def test_fts_tokenization_aligned_with_legacy_search() -> None:
    question = "手性分子的旋转与扩散"
    assert _query_tokens(question) == task_query_tokens(question)
    assert _short_cjk_terms(question) == task_short_cjk_terms(question)
    short_terms = _short_cjk_terms(question)
    assert "手性" in short_terms and "旋转" in short_terms
    assert "扩散" in short_terms

    chunk = SimpleNamespace(
        text="Original body",
        heading_path=["H1"],
        chunk_type="paragraph",
        table_number=None,
        header_context=None,
    )
    assert _embed_text(chunk, "译文内容") == "H1\nOriginal body\n译文内容"
    assert _rerank_text(chunk, "译文内容") == "Original body\n译文内容"
    assert len(_rerank_text(chunk, "甲" * 2000)) == 1200

    table_chunk = SimpleNamespace(
        text="H1 | H2\n1 | 2",
        heading_path=[],
        chunk_type="table",
        table_number="1",
        header_context="H1 | H2",
    )
    rerank = _rerank_text(table_chunk, "表格译文")
    assert rerank.startswith("[Table 1 表体]")
    assert "H1 | H2" in rerank
    assert "表格译文" in rerank


def test_load_chunk_translations_orders_keys_and_prefers_latest_binding() -> None:
    with SessionLocal() as db:
        task = models.Task(
            id=60,
            user_id=USER_ID,
            filename="t.pdf",
            status="completed",
        )
        db.add(task)
        db.flush()
        doc = models.Document(
            legacy_task_id=60,
            user_id=USER_ID,
            filename="t.pdf",
            source_path="D:/fake/t.pdf",
            status="active",
        )
        db.add(doc)
        db.flush()
        job = models.TranslationJob(
            document_id=doc.document_id,
            legacy_task_id=60,
            status="completed",
        )
        db.add(job)
        db.flush()
        art1 = models.TranslationArtifact(
            translation_job_id=job.translation_job_id,
            document_id=doc.document_id,
        )
        art2 = models.TranslationArtifact(
            translation_job_id=job.translation_job_id,
            document_id=doc.document_id,
        )
        db.add_all([art1, art2])
        db.flush()
        db.add_all(
            [
                models.TranslationBinding(
                    translation_artifact_id=art1.translation_artifact_id,
                    evidence_key="k1",
                    translated_text="旧译文1",
                    status="ok",
                ),
                models.TranslationBinding(
                    translation_artifact_id=art2.translation_artifact_id,
                    evidence_key="k1",
                    translated_text="新译文1",
                    status="ok",
                ),
                models.TranslationBinding(
                    translation_artifact_id=art1.translation_artifact_id,
                    evidence_key="k2",
                    translated_text="译文2",
                    status="ok",
                ),
                models.TranslationBinding(
                    translation_artifact_id=art1.translation_artifact_id,
                    evidence_key="k3",
                    translated_text="新译文1",
                    status="ok",
                ),
                models.TranslationBinding(
                    translation_artifact_id=art1.translation_artifact_id,
                    evidence_key="k4",
                    translated_text="失败状态译文",
                    status="failed",
                ),
            ]
        )
        db.commit()
        chunk = SimpleNamespace(
            chunk_id=101,
            evidence_key="k2",
            evidence_keys=["k1", "k2", "k3", "k4"],
        )
        translations = ChunksRetrievalService()._load_chunk_translations(
            db, [chunk]
        )
        assert translations == {101: "新译文1\n译文2"}
