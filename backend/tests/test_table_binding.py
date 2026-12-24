"""阶段1 串表修复测试：表题/表体绑定、检索表号筛选、引用表号校验。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.db import SessionLocal, ensure_fts
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock
from app.services import embeddings
from app.services.evidence_coverage import (
    bind_existing_backfill_blocks,
    compute_page_table_bindings,
    unbind_backfill_tables,
)
from app.services.retrieval import retrieve

CAP_E5 = "Table E.5: Neutral PAH flux ratios for log 3.00."
CAP_E6 = "Table E.6: Neutral PAH flux ratios for log 4.00."
BODY_E5 = (
    "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17 "
    "small low 1.771 0.374 4.314 0.310 3.952 "
    "standard low 1.193 0.337 4.503 0.296 3.152"
)
BODY_E6 = (
    "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17 "
    "small low 1.560 0.360 4.537 0.352 4.626 "
    "standard low 1.072 0.326 4.612 0.336 3.843"
)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()
    embeddings.reset_usage_stats()
    monkeypatch.delenv(embeddings.CACHE_DIR_ENV, raising=False)
    monkeypatch.delenv(embeddings.CACHE_MAX_ENV, raising=False)
    yield
    embeddings.clear_embedding_cache()
    embeddings.reset_circuit_breakers()


def _layout(y0: float, y1: float, **extra) -> dict:
    return {"y0": y0, "y1": y1, "page_h": 842.0, **extra}


def _table_layout(table_id: str, y0: float, y1: float) -> dict:
    return _layout(
        y0,
        y1,
        source="text-layer-backfill",
        page=22,
        table_id=table_id,
        table_label=f"Table {table_id}",
        table_caption=f"Table {table_id}: Neutral PAH flux ratios",
        table_header="Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17",
    )


def _make_task(
    blocks: list[dict], *, tmp_path=None, original_path: str | None = None
) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="paper.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source="text-layer",
            original_path=original_path,
        )
        session.add(task)
        session.flush()
        for item in blocks:
            session.add(
                TaskBlock(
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


# ---- 1. 表题/表体绑定 ----


def test_compute_page_table_bindings_pairs_body_to_caption() -> None:
    items = [
        {"text": CAP_E5, "layout": _layout(53.6, 63.6)},
        {"text": BODY_E5, "layout": _layout(79.6, 188.7)},
        {"text": CAP_E6, "layout": _layout(199.7, 209.6)},
        {"text": BODY_E6, "layout": _layout(225.7, 334.7)},
        {"text": "普通正文段落，没有任何表格数字。", "layout": _layout(700.0, 720.0)},
    ]
    bindings = compute_page_table_bindings(items, [("p21_b152", CAP_E5)])
    assert bindings[1]["table_id"] == "E.5"
    assert bindings[1]["table_caption_block_id"] == "p21_b152"
    assert bindings[1]["table_label"] == "Table E.5"
    assert bindings[1]["table_header"].startswith("Size Ionization")
    assert bindings[3]["table_id"] == "E.6"
    assert 4 not in bindings  # 普通正文不绑定
    assert 0 not in bindings  # 表题自身不是表体


def test_bind_existing_backfill_blocks_idempotent_and_unbind(tmp_path) -> None:
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5, "layout": _layout(53.6, 63.6)},
            {"block_id": "p21_b153", "text": CAP_E6, "layout": _layout(199.7, 209.6)},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": _layout(79.6, 188.7, source="text-layer-backfill", page=22),
            },
            {
                "block_id": "p21_b9002",
                "text": BODY_E6,
                "layout": _layout(225.7, 334.7, source="text-layer-backfill", page=22),
            },
        ],
        original_path=str(pdf),
    )
    source_items = [
        {"page_index": 21, "text": CAP_E5, "layout": _layout(53.6, 63.6)},
        {"page_index": 21, "text": BODY_E5, "layout": _layout(79.6, 188.7)},
        {"page_index": 21, "text": CAP_E6, "layout": _layout(199.7, 209.6)},
        {"page_index": 21, "text": BODY_E6, "layout": _layout(225.7, 334.7)},
    ]

    def fake_extractor(path):
        return source_items

    with SessionLocal() as db:
        first = bind_existing_backfill_blocks(task_id, db=db, extractor=fake_extractor)
        assert first["bound"] == 2
        assert first["unchanged"] == 0
        assert first["no_binding"] == 0

    with SessionLocal() as db:
        rows = {
            b.block_id: b
            for b in db.query(TaskBlock).filter(TaskBlock.task_id == task_id).all()
        }
        assert rows["p21_b9001"].layout["table_id"] == "E.5"
        assert rows["p21_b9001"].layout["table_caption_block_id"] == "p21_b152"
        assert rows["p21_b9002"].layout["table_id"] == "E.6"
        assert rows["p21_b9001"].layout["source"] == "text-layer-backfill"
        assert rows["p21_b9001"].translated is None
        assert rows["p21_b152"].layout.get("table_id") is None  # 不改已有表题块

    with SessionLocal() as db:
        second = bind_existing_backfill_blocks(task_id, db=db, extractor=fake_extractor)
        assert second["bound"] == 0
        assert second["unchanged"] == 2

    with SessionLocal() as db:
        assert unbind_backfill_tables(db, task_id=task_id) == 2
    with SessionLocal() as db:
        row = db.query(TaskBlock).filter_by(task_id=task_id, block_id="p21_b9001").one()
        assert "table_id" not in row.layout
        assert row.layout["source"] == "text-layer-backfill"


# ---- 2. 检索按问题表号筛选 ----


def test_retrieve_filters_other_table_bodies_when_query_names_table(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_retrieval", True
    )
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5},
            {"block_id": "p21_b153", "text": CAP_E6},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": _table_layout("E.5", 79.6, 188.7),
            },
            {
                "block_id": "p21_b9002",
                "text": BODY_E6,
                "layout": _table_layout("E.6", 225.7, 334.7),
            },
            {"block_id": "p21_b3", "text": "普通正文，讨论中性多环芳烃。"},
        ]
    )
    rerank_docs: list[str] = []

    def fake_embed(texts, **kwargs):
        out = []
        for text in texts:
            if "Table E.5" in text:
                out.append([0.9, 0.435])
            elif "1.560" in text:  # E.6 表体故意给更高相似度
                out.append([1.0, 0.0])
            elif "1.771" in text:
                out.append([0.8, 0.6])
            else:
                out.append([0.2, 0.98])
        return out

    def fake_rerank(query, docs, **kwargs):
        rerank_docs.extend(docs)
        return [
            0.99 if "1.560" in doc else (0.95 if "1.771" in doc else 0.4)
            for doc in docs
        ]

    monkeypatch.setattr(embeddings, "embed_texts", fake_embed)
    monkeypatch.setattr(embeddings, "rerank", fake_rerank)

    query = (
        "Table E.5: Neutral PAH flux ratios for log U = 3.00. 中，"
        "Size = standard、Ionization = low 行的 3.3/6.2 与 7.7/8.6 两个比值分别是多少？"
    )
    with SessionLocal() as db:
        result = retrieve(db, user_id=TEST_USER_ID, task_id=task_id, query=query)

    ids = [item.block_id for item in result.items]
    assert result.used == "hybrid_rerank"
    assert "p21_b9001" in ids  # 目标表体保留
    assert "p21_b152" in ids  # 目标表题保留
    assert "p21_b9002" not in ids  # 其他表体被过滤（即使重排分更高）
    assert "p21_b153" not in ids  # 其他表题被过滤
    assert any("[Table E.5 表体]" in doc for doc in rerank_docs)
    # 目标表体在上下文最前（caption/body 优先）
    assert set(ids[:2]) == {"p21_b152", "p21_b9001"}


def test_retrieve_without_table_in_query_keeps_normal_behavior(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.services.retrieval.settings.docwise_stage1_hybrid_retrieval", True
    )
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": _table_layout("E.5", 79.6, 188.7),
            },
            {
                "block_id": "p21_b9002",
                "text": BODY_E6,
                "layout": _table_layout("E.6", 225.7, 334.7),
            },
        ]
    )
    monkeypatch.setattr(
        embeddings, "embed_texts", lambda texts, **k: [[1.0, 0.0] for _ in texts]
    )
    monkeypatch.setattr(embeddings, "rerank", lambda q, docs, **k: [0.5 for _ in docs])
    with SessionLocal() as db:
        result = retrieve(
            db, user_id=TEST_USER_ID, task_id=task_id, query="多环芳烃的比值"
        )
    assert result.used == "hybrid_rerank"
    assert len(result.items) >= 1


# ---- 3. 答案后引用表号校验 ----


def _ask_client():
    return TestClient(app)


def test_ask_table_mismatch_refuses_and_marks(monkeypatch) -> None:
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": _table_layout("E.5", 79.6, 188.7),
            },
            {
                "block_id": "p21_b9002",
                "text": BODY_E6,
                "layout": _table_layout("E.6", 225.7, 334.7),
            },
        ]
    )
    captured: list = []

    def fake_answer(items, question, **kwargs):
        captured.append(list(items))
        return {
            "answer": "比值为 1.528 和 3.562。",
            "source_block_ids": ["p21_b152", "p21_b9002"],
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with _ask_client() as client:
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "Table E.5 中 standard low 行的两个比值是多少？"},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["verification"]["status"] == "table_mismatch"
    assert body["verification"]["requested_tables"] == ["E.5"]
    assert body["verification"]["cited_tables"] == ["E.5", "E.6"]
    assert body["source_block_ids"] == []
    assert "引用校验未通过" in body["answer"]
    assert "1.528" not in body["answer"]
    # 上下文里表体有表号/表头标注
    joined = "\n".join(text for _, text in captured[0])
    assert "【Table E.5 表体】" in joined
    assert "表头:" in joined


def test_ask_table_match_passes_and_unverified_annotates(monkeypatch) -> None:
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": _table_layout("E.5", 79.6, 188.7),
            },
        ]
    )

    def fake_match(items, question, **kwargs):
        return {
            "answer": "比值为 1.193 和 4.503。",
            "source_block_ids": ["p21_b152", "p21_b9001"],
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_match)
    with _ask_client() as client:
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "Table E.5 中 standard low 行的两个比值是多少？"},
        )
    body = res.json()
    assert body["verification"]["status"] == "table_match"
    assert body["answer"] == "比值为 1.193 和 4.503。"
    assert body["source_block_ids"] == ["p21_b152", "p21_b9001"]

    def fake_caption_only(items, question, **kwargs):
        return {"answer": "见 Table E.5。", "source_block_ids": ["p21_b152"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_caption_only)
    with _ask_client() as client:
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "Table E.5 讲了什么？"},
        )
    body = res.json()
    assert body["verification"]["status"] == "table_unverified"
    assert "表格归属未核验" in body["answer"]
