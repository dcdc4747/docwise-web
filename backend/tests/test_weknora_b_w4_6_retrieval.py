"""W4.6-B：R1 图表引用补充召回 + header_context 贯通测试。"""

from __future__ import annotations

import pytest
from test_weknora_b_helpers import (
    USER_ID,
    add_v2_artifact,
    block,
    build_gen,
    seed_document,
    v2_table_draft,
)

from app.config import settings
from app.db import SessionLocal
from app.decouple.contracts import RetrievalQuery
from app.decouple.retrieval_backend import (
    ChunksRetrievalService,
    _embed_text,
    _extract_reference_refs,
    _reference_match_strength,
)
from app.services import embeddings


@pytest.fixture
def v2_on(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    embeddings.clear_embedding_cache()
    yield monkeypatch
    embeddings.clear_embedding_cache()


def _doc_with_blocks(monkeypatch, blocks, *, task_id: int):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    with SessionLocal() as db:
        doc = seed_document(db, task_id=task_id)
        add_v2_artifact(db, doc, blocks, version=1)
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    return doc_id


def _caption_doc(monkeypatch, task_id: int, caption_text: str):
    filler = "Filler body paragraph with enough words to remain its own chunk. " * 4
    return _doc_with_blocks(
        monkeypatch,
        [
            block("cap1", caption_text, "caption", table_key="tbl:9:2"),
            block(
                "body1",
                "As shown in Table 2, the values are 1.2 and 3.4. " + filler,
                "body",
            ),
            block("other", filler, "body"),
        ],
        task_id=task_id,
    )


def _chunk_id_by_text(service, doc_id: int, needle: str) -> int:
    for c in service.list_chunks(
        user_id=USER_ID, document_id=doc_id, limit=200
    ).items:
        if needle in c.text:
            return int(c.chunk_id)
    raise AssertionError(f"chunk not found: {needle}")


def test_reference_supplement_matches_caption_not_body_or_other_doc(v2_on) -> None:
    cap_text = (
        "Table 2. Ablation study of the Stage II conditional diffusion model. "
        "We report average metrics for albedo, roughness and metallic attributes."
    )
    doc_a = _caption_doc(v2_on, 140, cap_text)
    doc_b = _caption_doc(
        v2_on, 141, "Table 2. Other document caption with the same number."
    )
    service = ChunksRetrievalService()
    query = RetrievalQuery(
        user_id=USER_ID,
        document_ids=[doc_a],
        query="Table 2 中 Ours 的 PSNR 是多少？",
        mode="auto",
    )
    with SessionLocal() as db:
        ids = service._reference_supplement_ids(
            db, query, {doc_a}, existing_ids=[]
        )
    cap_id = _chunk_id_by_text(service, doc_a, "Ablation study")
    body_id = _chunk_id_by_text(service, doc_a, "As shown in Table 2")
    other_doc_cap_id = _chunk_id_by_text(service, doc_b, "Other document caption")
    assert cap_id in ids
    assert body_id not in ids  # 正文提及编号非题注，不误召
    assert other_doc_cap_id not in ids  # 跨文档同编号不误召


def test_reference_supplement_zero_when_no_reference_and_chinese_variants(
    v2_on,
) -> None:
    doc_id = _doc_with_blocks(
        v2_on,
        [
            block("cap1", "图 1：系统总体架构示意图与模块说明。", "caption"),
            block("cap2", "表 1. 各方法在测试集上的指标对比结果。", "caption"),
            block("body", "普通正文段落内容，没有图表引用编号。", "body"),
        ],
        task_id=142,
    )
    service = ChunksRetrievalService()
    with SessionLocal() as db:
        none_ids = service._reference_supplement_ids(
            db,
            RetrievalQuery(
                user_id=USER_ID,
                document_ids=[doc_id],
                query="这篇文章主要讲了什么？",
                mode="auto",
            ),
            {doc_id},
        )
        fig_ids = service._reference_supplement_ids(
            db,
            RetrievalQuery(
                user_id=USER_ID,
                document_ids=[doc_id],
                query="图 1 展示了哪些模块？",
                mode="auto",
            ),
            {doc_id},
        )
        table_ids = service._reference_supplement_ids(
            db,
            RetrievalQuery(
                user_id=USER_ID,
                document_ids=[doc_id],
                query="表1 中指标是多少？",
                mode="auto",
            ),
            {doc_id},
        )
    assert none_ids == []
    assert _chunk_id_by_text(service, doc_id, "系统总体架构") in fig_ids
    assert _chunk_id_by_text(service, doc_id, "各方法在测试集") in table_ids
    assert _extract_reference_refs("Fig. 3 and Table A.1") == (
        {"a.1"},
        {"3"},
    )


def test_reference_match_rejects_body_mention_and_matches_table_body() -> None:
    from types import SimpleNamespace

    body = SimpleNamespace(
        chunk_type="paragraph",
        table_key=None,
        table_number=None,
        text="See Table 2 for the detailed ablation results of our method.",
    )
    table = SimpleNamespace(
        chunk_type="table",
        table_key="tbl:4:2",
        table_number="2",
        text="| A | B |\n| --- | --- |\n| 1 | 2 |",
    )
    assert _reference_match_strength(body, {"2"}, set()) is None
    assert _reference_match_strength(table, {"2"}, set()) == 0
    assert _reference_match_strength(table, {"3"}, set()) is None


def test_header_context_enters_embed_text_and_hit(v2_on) -> None:
    from types import SimpleNamespace

    chunk = SimpleNamespace(
        text="alpha beta gamma delta",
        heading_path=["Methods"],
        header_context="Col A | Col B",
        chunk_type="table_row",
        table_key="tbl:7:1",
        table_number="1",
    )
    embedded = _embed_text(chunk)
    assert "表头: Col A | Col B" in embedded
    assert "Methods" in embedded and "alpha beta gamma delta" in embedded
    # text 已含表头时不重复加前缀
    chunk2 = SimpleNamespace(
        text="Col A | Col B\nalpha beta gamma delta",
        heading_path=[],
        header_context="Col A | Col B",
        chunk_type="table_row",
        table_key="tbl:7:1",
        table_number="1",
    )
    assert _embed_text(chunk2).count("Col A | Col B") == 1

    # 检索命中透传 header_context（B 独占代码内动态属性，待 A 冻结共享字段）
    with SessionLocal() as db:
        doc = seed_document(db, task_id=143)
        table_md = "| Method | Value |\n| --- | --- |\n| alpha | beta |"
        add_v2_artifact(
            db,
            doc,
            [block("tb1", table_md, "table", table_key="tbl:143:1")],
            tables=[
                v2_table_draft(
                    143,
                    suffix="1",
                    header_rows=[["Method", "Value"]],
                    rows=[["alpha", "beta"]],
                )
            ],
            version=1,
        )
        db.commit()
        doc_id = doc.document_id
    with SessionLocal() as db:
        build_gen(db, doc_id)
    service = ChunksRetrievalService()
    result = service.retrieve(
        RetrievalQuery(
            user_id=USER_ID,
            document_ids=[doc_id],
            query="alpha",
            mode="fts",
        )
    )
    assert result.items
    table_hit = next(
        (h for h in result.items if h.chunk_type == "table"), None
    )
    assert table_hit is not None
    assert getattr(table_hit, "header_context", None)
    assert "Method" in table_hit.header_context
