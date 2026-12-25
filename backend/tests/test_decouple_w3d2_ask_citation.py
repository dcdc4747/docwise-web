"""W3-D2：`routers/ask.py` 接入冻结模块 `decouple.citation_check` 测试。

覆盖：`_ask_decoupled` 的 table_match / table_unverified / table_mismatch、
无表号不追加 verification、自动键不当表号、table_row 视为表体、既有 block_info
不被命中映射覆盖、旧 `/ask`（开关关闭 / `_ask_fts_legacy`）行为与字段不变。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.config import settings
from app.db import SessionLocal, ensure_fts
from app.decouple.contracts import RetrievalHit, RetrievalResult
from app.decouple.retrieval_service import RetrievalServiceFacade
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock
from app.routers import ask as ask_module

CAP_E5 = "Table E.5: Neutral PAH flux ratios for log 3.00."
BODY_E5 = "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 small low 1.771 0.374 4.314"
BODY_E6 = "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 small low 1.560 0.360 4.537"
QUESTION_E5 = "Table E.5 中 standard low 行的两个比值是多少？"
QUESTION_NO_TABLE = "这些结果说明了什么？"


def _make_task(blocks: list[dict]) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="ask.pdf",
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


def _base_blocks() -> list[dict]:
    return [
        {
            "block_id": "p0_b0",
            "text": "This paper discusses the measured flux ratios in detail.",
            "translated": "本文详细讨论了实测的比值数据。",
        }
    ]


def _hit(
    block_id: str,
    *,
    text: str = "retrieved hit text",
    chunk_type: str = "paragraph",
    table_number: str | None = None,
    table_key: str | None = None,
    flags: list[str] | None = None,
) -> RetrievalHit:
    return RetrievalHit(
        chunk_key=f"chk:9:{chunk_type}:1:1:{block_id}",
        document_id=9,
        text=text,
        legacy_task_id=1,
        legacy_block_id=block_id,
        evidence_key=f"ev:9:{block_id}",
        chunk_type=chunk_type,
        chunk_level="paragraph",
        page=1,
        table_number=table_number,
        table_key=table_key,
        source_channel="text-layer",
        evidence_status="unverified",
        flags=list(flags or []),
    )


class _FakeBackend:
    def __init__(self, hits: list[RetrievalHit]) -> None:
        self.hits = hits
        self.queries: list = []

    def retrieve(self, query):
        self.queries.append(query)
        return RetrievalResult(
            requested=query.mode, used="legacy_fts", items=list(self.hits)
        )


def _use_fake_retrieval(monkeypatch, hits: list[RetrievalHit]) -> _FakeBackend:
    backend = _FakeBackend(hits)
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "legacy")
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: RetrievalServiceFacade(backend, name="legacy"),
    )
    return backend


def _ask(monkeypatch, task_id: int, question: str, answer: str, sources: list[str]):
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": answer,
            "source_block_ids": list(sources),
        },
    )
    with TestClient(app) as client:
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": question}
        )
    assert res.status_code == 200, res.text
    return res.json()


def test_decoupled_table_match_keeps_answer_and_sources(monkeypatch) -> None:
    task_id = _make_task(_base_blocks())
    hits = [
        _hit("p0_b1", text=CAP_E5, chunk_type="caption"),
        _hit("p0_b2", text=BODY_E5, chunk_type="table", table_number="E.5"),
    ]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(
        monkeypatch, task_id, QUESTION_E5, "比值为 1.771 和 0.374。", ["p0_b2"]
    )
    assert data["mode"] == "fts"
    assert data["answer"] == "比值为 1.771 和 0.374。"
    assert data["source_block_ids"] == ["p0_b2"]
    assert data["verification"] == {
        "status": "table_match",
        "requested_tables": ["E.5"],
        "cited_tables": ["E.5"],
        "matched_body_tables": ["E.5"],
    }
    # 解耦开启时可选字段仍只追加、旧字段形状不变
    assert data["evidence"] and data["chunks"]
    assert "retrieval" not in data  # 混合开关关闭时旧路径本来就不带 retrieval


def test_decoupled_table_unverified_keeps_sources_and_appends_note(
    monkeypatch,
) -> None:
    task_id = _make_task(_base_blocks())
    hits = [
        # 表题块未带 table_number，由 citation_check 从表题文本解析 E.5（非表体）
        _hit("p0_b1", text=CAP_E5, chunk_type="caption"),
        _hit("p0_b2", text=BODY_E5, chunk_type="table", table_number="E.5"),
    ]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(monkeypatch, task_id, QUESTION_E5, "见 Table E.5。", ["p0_b1"])
    assert data["verification"] == {
        "status": "table_unverified",
        "requested_tables": ["E.5"],
        "cited_tables": ["E.5"],
        "matched_body_tables": [],
    }
    assert data["source_block_ids"] == ["p0_b1"]  # 保留 source_ids
    assert "见 Table E.5。" in data["answer"]
    assert "表格归属未核验" in data["answer"]


def test_decoupled_table_mismatch_replaces_answer_and_clears_sources(
    monkeypatch,
) -> None:
    task_id = _make_task(_base_blocks())
    hits = [
        _hit("p0_b1", text=CAP_E5, chunk_type="caption"),
        _hit("p0_b9", text=BODY_E6, chunk_type="table", table_number="E.6"),
    ]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(
        monkeypatch,
        task_id,
        QUESTION_E5,
        "比值为 1.560。",
        ["p0_b1", "p0_b9"],
    )
    assert data["verification"]["status"] == "table_mismatch"
    assert data["verification"]["requested_tables"] == ["E.5"]
    assert data["verification"]["cited_tables"] == ["E.5", "E.6"]
    assert data["source_block_ids"] == []
    assert "【引用校验未通过】" in data["answer"]
    assert "Table E.6" in data["answer"]
    assert "1.560" not in data["answer"]


def test_decoupled_no_table_question_omits_verification(monkeypatch) -> None:
    task_id = _make_task(_base_blocks())
    hits = [_hit("p0_b2", text=BODY_E5, chunk_type="table", table_number="E.5")]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(
        monkeypatch, task_id, QUESTION_NO_TABLE, "结果一致。", ["p0_b2"]
    )
    assert "verification" not in data
    assert data["answer"] == "结果一致。"
    assert data["source_block_ids"] == ["p0_b2"]


@pytest.mark.parametrize(
    "table_key",
    ["tbl:9:p2:3", "tbl:9:p2:v1"],
)
def test_decoupled_auto_table_keys_not_treated_as_table_numbers(
    monkeypatch, table_key: str
) -> None:
    """无表题自动键 / 视觉自动键不当表号：不会误判成串表（mismatch）。"""
    task_id = _make_task(_base_blocks())
    hits = [
        _hit(
            "p0_b2",
            text="auto key body 1.771",
            chunk_type="table",
            table_number=None,
            table_key=table_key,
        )
    ]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(
        monkeypatch, task_id, QUESTION_E5, "比值为 1.771。", ["p0_b2"]
    )
    assert data["verification"]["status"] == "table_unverified"
    assert data["verification"]["requested_tables"] == ["E.5"]
    assert data["verification"]["cited_tables"] == []
    assert data["source_block_ids"] == ["p0_b2"]
    assert "表格归属未核验" in data["answer"]


def test_decoupled_table_row_is_treated_as_body(monkeypatch) -> None:
    task_id = _make_task(_base_blocks())
    hits = [
        _hit(
            "p0_b3",
            text="small low 1.771 0.374 4.314",
            chunk_type="table_row",
            table_number="E.5",
            flags=["table_row"],
        )
    ]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(
        monkeypatch, task_id, QUESTION_E5, "比值为 1.771。", ["p0_b3"]
    )
    assert data["verification"]["status"] == "table_match"
    assert data["verification"]["matched_body_tables"] == ["E.5"]
    assert data["source_block_ids"] == ["p0_b3"]


def test_decoupled_existing_block_info_not_overwritten_by_hits(monkeypatch) -> None:
    """既有 block_info（旧块表号）优先于命中映射（命中映射不覆盖既有 block_info）。"""
    task_id = _make_task(
        _base_blocks()
        + [
            {
                "block_id": "p0_b2",
                "text": "orig table body",
                "translated": "表体译文",
                "layout": {
                    "table_id": "E.5",
                    "table_label": "Table E.5",
                    "table_header": "a b",
                },
            }
        ]
    )
    hits = [
        # 命中声称 E.9，但既有 block_info 说 p0_b2 属于 E.5 → 既有信息生效
        _hit("p0_b2", text=BODY_E5, chunk_type="table", table_number="E.9")
    ]
    _use_fake_retrieval(monkeypatch, hits)
    data = _ask(
        monkeypatch, task_id, QUESTION_E5, "比值为 1.771。", ["p0_b2"]
    )
    assert data["verification"]["status"] == "table_match"
    assert data["verification"]["cited_tables"] == ["E.5"]
    assert data["verification"]["matched_body_tables"] == ["E.5"]


def test_verify_table_citations_delegates_to_citation_check(monkeypatch) -> None:
    captured: dict = {}

    def fake(question, answer, source_ids, block_info):
        captured["args"] = (question, answer, list(source_ids), dict(block_info))
        return ({"status": "table_match"}, "答", ["b1"])

    monkeypatch.setattr(
        "app.routers.ask.citation_check.verify_table_citations", fake
    )
    result = ask_module._verify_table_citations(
        QUESTION_E5, "原答", ["b1"], {"b1": ("E.5", True)}
    )
    assert result == ({"status": "table_match"}, "答", ["b1"])
    assert captured["args"] == (
        QUESTION_E5,
        "原答",
        ["b1"],
        {"b1": ("E.5", True)},
    )


def test_old_ask_disabled_keeps_fields_and_verification(monkeypatch) -> None:
    """开关关闭走旧 `_ask_fts_legacy`：字段形状不变、校验照旧、不追加新字段。"""
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": {
                    "table_id": "E.5",
                    "table_label": "Table E.5",
                    "table_header": "Size Ionization",
                },
            },
        ]
    )
    data = _ask(
        monkeypatch,
        task_id,
        QUESTION_E5,
        "比值为 1.771。",
        ["p21_b152", "p21_b9001"],
    )
    assert set(data) == {"answer", "source_block_ids", "mode", "verification"}
    assert data["mode"] == "fts"
    assert data["answer"] == "比值为 1.771。"
    assert data["source_block_ids"] == ["p21_b152", "p21_b9001"]
    assert data["verification"]["status"] == "table_match"
    assert data["verification"]["matched_body_tables"] == ["E.5"]


def test_old_ask_disabled_mismatch_still_refuses(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    task_id = _make_task(
        [
            {"block_id": "p21_b152", "text": CAP_E5},
            {
                "block_id": "p21_b9001",
                "text": BODY_E5,
                "layout": {"table_id": "E.5", "table_header": "Size"},
            },
            {
                "block_id": "p21_b9002",
                "text": BODY_E6,
                "layout": {"table_id": "E.6", "table_header": "Size"},
            },
        ]
    )
    data = _ask(
        monkeypatch,
        task_id,
        QUESTION_E5,
        "比值为 1.528。",
        ["p21_b152", "p21_b9002"],
    )
    assert data["verification"]["status"] == "table_mismatch"
    assert data["source_block_ids"] == []
    assert "引用校验未通过" in data["answer"]
    assert "1.528" not in data["answer"]
