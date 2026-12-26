"""W4.7 A 组单测：提示词/输出字段、证据分级与仲裁、补召回编排、trace 追加字段
（全离线 mock，DeepSeek 0 调用）。"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app import llm
from app.config import settings
from app.db import SessionLocal
from app.decouple import answer_validation, qa_trace, query_analysis
from app.decouple.context_packer import (
    ContextPacker,
    duplicate_candidate_count,
    missing_explicit_refs,
)
from app.decouple.contracts import RetrievalHit, RetrievalResult
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock


def _provider_reply(content: str):
    return SimpleNamespace(content=content, model="deepseek-flash")


def _hit(
    *,
    sid: str,
    text: str,
    chunk_type: str = "paragraph",
    page: int = 1,
    chunk_key: str | None = None,
):
    return RetrievalHit(
        chunk_key=chunk_key or f"chk2:1:g2:{chunk_type}:{page}:1:abcd",
        document_id=1,
        text=text,
        legacy_block_id=sid,
        evidence_key=f"ev:1:{sid}",
        page=page,
        chunk_type=chunk_type,
        chunk_level="paragraph",
        generation="g2",
    )


def _make_task(blocks: list[dict]) -> int:
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="w47.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
        )
        session.add(task)
        session.flush()
        for idx, item in enumerate(blocks, start=1):
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=item.get("block_id", f"b{idx}"),
                    text=item.get("text", "orig"),
                    translated=item.get("translated", "证据文本"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def test_w47_prompt_guidance_limits_and_new_fields(monkeypatch) -> None:
    calls: list[dict] = []

    def fake_chat(messages, **kwargs):
        calls.append({"messages": messages, **kwargs})
        return _provider_reply(
            '{"answer": "直接答案", "source_block_ids": ["b1"], '
            '"claims": [{"text": "数值为 42", "source_block_ids": ["b1"]}], '
            '"supporting_excerpt": "value 42", '
            '"unresolved_parts": ["第二问缺失"], '
            '"question_parts": [{"part": "第一问", "status": "answered", '
            '"source_block_ids": ["b1"]}, {"part": "第二问", "status": "unresolved"}], '
            '"insufficient_evidence": false}'
        )

    monkeypatch.setattr(llm, "provider_chat", fake_chat)
    result = llm.answer_question([("b1", "value 42")], "问题", return_meta=True)
    assert result["json_status"] == "ok"
    assert result["supporting_excerpt"] == "value 42"
    assert result["unresolved_parts"] == ["第二问缺失"]
    assert result["question_parts"][0]["status"] == "answered"
    assert result["question_parts"][1]["source_block_ids"] == []
    assert calls[0]["max_tokens"] == 2400
    assert calls[0]["temperature"] == 0.2
    assert calls[0]["json_mode"] is True
    prompt = calls[0]["messages"][0]["content"]
    for needle in (
        "逐项找证据",
        "强证据直接答",
        "弱证据有限归纳",
        "部分回答优先",
        "只有所有核心要点",
        "保留已答来源",
        "拒答前自检",
        "英文原词保留",
        "不得只给中文译名",
        "supporting_excerpt",
        "unresolved_parts",
        "question_parts",
        "600 字",
        "最多 8 条",
        "180 字",
        "2000 字",
    ):
        assert needle in prompt


def test_w47_parse_new_fields_lenient_and_defaults(monkeypatch) -> None:
    replies = [
        '{"answer": "答案", "source_block_ids": ["b1"], '
        '"unresolved_parts": [{"text": "缺 A"}, "缺 B"], '
        '"question_parts": ["子问题1", {"text": "子问题2", "status": "partial"}]}',
        '{"answer": "旧格式", "source_block_ids": ["b1"]}',
    ]
    idx = {"n": 0}

    def fake_chat(messages, **kwargs):
        value = replies[min(idx["n"], len(replies) - 1)]
        idx["n"] += 1
        return _provider_reply(value)

    monkeypatch.setattr(llm, "provider_chat", fake_chat)
    first = llm.answer_question([("b1", "原文")], "问题", return_meta=True)
    assert first["unresolved_parts"] == ["缺 A", "缺 B"]
    assert first["question_parts"][0] == {
        "part": "子问题1",
        "status": "unresolved",
        "source_block_ids": [],
    }
    assert first["question_parts"][1]["status"] == "partial"
    second = llm.answer_question([("b1", "原文")], "问题", return_meta=True)
    assert second["supporting_excerpt"] == ""
    assert second["unresolved_parts"] == []
    assert second["question_parts"] == []


def test_w47_validation_insufficient_no_veto_and_keeps_sources() -> None:
    ctx = {"b1": "实验精度达到 99%，提升 21.35 dB。"}
    out = answer_validation.validate_answer(
        question="精度和提升多少？",
        answer="精度达到 99%，提升 21.35 dB。",
        source_ids=[],
        context_sources=ctx,
        raw_claims=[
            {"text": "精度达到 99%", "source_block_ids": ["b1"]},
            {"text": "提升 21.35 dB", "source_block_ids": ["b1"]},
        ],
        insufficient_evidence=True,
    )
    assert out["answer_status"] == "partial"
    assert out["source_ids"] == ["b1"]
    assert all(c["evidence_level"] == "strong" for c in out["claims"])
    assert out["evidence_level"] == "strong"
    assert out["inference_only"] is False


def test_w47_validation_weak_only_is_inference_partial() -> None:
    ctx = {"b1": "模型结构采用 Transformer 编码器。"}
    out = answer_validation.validate_answer(
        question="方法效果如何？",
        answer="该方法显著提升了模型性能。",
        source_ids=["b1"],
        context_sources=ctx,
        raw_claims=[
            {"text": "该方法显著提升了模型性能", "source_block_ids": ["b1"]}
        ],
    )
    claim = out["claims"][0]
    assert claim["support"] == "weak"
    assert claim["evidence_level"] == "weak"
    assert claim["reason"] == "term_overlap_only"
    assert out["answer_status"] == "partial"
    assert out["inference_only"] is True
    assert out["evidence_level"] == "weak"


def test_w47_validation_no_valid_support_is_insufficient() -> None:
    ctx = {"b1": "模型结构采用 Transformer 编码器。"}
    out = answer_validation.validate_answer(
        question="实验用了什么数据集？",
        answer="实验使用了 ImageNet 数据集。",
        source_ids=["b1"],
        context_sources=ctx,
        raw_claims=[{"text": "实验使用 ImageNet 数据集", "source_block_ids": ["b1"]}],
    )
    assert out["claims"][0]["evidence_level"] == "none"
    assert out["answer_status"] == "insufficient_evidence"
    assert out["evidence_level"] == "none"


def test_w47_validation_answered_backfills_sources_and_strong_rule() -> None:
    ctx = {"b1": "AIGC 指生成式人工智能。"}
    out = answer_validation.validate_answer(
        question="AIGC 是什么？",
        answer="AIGC 指生成式人工智能。",
        source_ids=[],
        context_sources=ctx,
        raw_claims=[{"text": "AIGC 指生成式人工智能", "source_block_ids": ["b1"]}],
        supporting_excerpt="AIGC 指生成式人工智能",
        unresolved_parts=[],
        question_parts=[
            {"part": "AIGC 是什么", "status": "answered", "source_block_ids": ["b1"]}
        ],
    )
    assert out["answer_status"] == "answered"
    assert out["source_ids"] == ["b1"]
    assert out["claims"][0]["evidence_level"] == "strong"
    assert out["supporting_excerpt"] == "AIGC 指生成式人工智能"
    assert out["question_parts"][0]["status"] == "answered"


def test_w47_refs_missing_and_duplicate_helpers() -> None:
    qa = query_analysis.analyze_query("Table 1 和图 2 以及公式(3) 的数值")
    missing = missing_explicit_refs(qa, ["Table 1: value 42"])
    assert "figure:2" in missing and "formula:3" in missing
    assert "table:1" not in missing
    hits = [
        _hit(sid="a", text="重复文本"),
        _hit(sid="b", text="重复文本"),
        _hit(sid="c", text="重复文本"),
        _hit(sid="d", text="独有文本"),
    ]
    assert duplicate_candidate_count(hits) == 2


def test_w47_ask_supplementary_recall_missing_ref_and_trace(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 1)
    task_id = _make_task([{"block_id": "b1", "translated": "普通段落"}])
    first_result = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        items=[_hit(sid="b1", text="普通段落，没有表格标记")],
        generation="g2",
    )
    second_result = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        items=[_hit(sid="t1", text="Table 1: value 42", chunk_type="table_row")],
        generation="g2",
    )
    results = [first_result, second_result]
    calls: list[str] = []

    class FakeService:
        def retrieve(self, query):
            calls.append(query.query)
            return results[min(len(calls) - 1, len(results) - 1)]

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: FakeService(),
    )
    seen_items: list = []

    def fake_answer(items, question, **kwargs):
        seen_items.append(list(items))
        return {
            "answer": "Table 1 的值为 42。",
            "source_block_ids": ["t1"],
            "claims": [{"text": "Table 1: value 42", "source_block_ids": ["t1"]}],
            "supporting_excerpt": "Table 1: value 42",
            "unresolved_parts": [],
            "question_parts": [
                {
                    "part": "Table 1 数值",
                    "status": "answered",
                    "source_block_ids": ["t1"],
                }
            ],
            "insufficient_evidence": False,
            "json_status": "ok",
            "repair_attempts": 0,
            "request_count": 1,
            "raw_output": '{"answer":"Table 1 的值为 42。"}',
            "json_mode": True,
            "error_code": None,
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        resp = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "Table 1 中的数值是多少？", "debug": True},
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(calls) == 2  # 主召回 + 一次受限补召回（不递归）
    assert any("t1" == sid for sid, _ in seen_items[0])
    supp = data["qa_trace"]["supplementary_recall"]
    assert supp["attempted"] is True
    assert supp["trigger"] == "missing_explicit_refs"
    assert supp["outcome"] == "added"
    assert supp["after"]["added_source_ids"] == ["t1"]
    assert data["supplementary_recall"]["outcome"] == "added"
    assert data["context_roles"]
    assert data["context_role_summary"]["direct"] >= 1
    assert data["valid_claim_ids"] == ["c1"]
    assert data["claims_available"] is True
    assert data["citation_check"]["dropped"] == []
    trace = data["qa_trace"]
    assert trace["answer"]["supporting_excerpt"] == "Table 1: value 42"
    assert trace["answer"]["question_parts"][0]["status"] == "answered"
    assert trace["answer"]["evidence_level"] == "strong"
    assert trace["answer"]["refusal_reason"] == "none"
    assert trace["model"]["http_posts"] == 1
    assert "tokens" in trace["model"]
    assert trace["model"]["raw_output"]
    assert data["supporting_excerpt"] == "Table 1: value 42"
    assert data["evidence_level"] == "strong"


def test_w47_ask_supplementary_recall_duplicate_crowding(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 1)
    task_id = _make_task([{"block_id": "b1", "translated": "证据"}])
    dup = "In today's environment, the library must ..."
    first_result = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        items=[
            _hit(sid="p1", text=dup, page=1),
            _hit(sid="p2", text=dup, page=2),
            _hit(sid="p3", text=dup, page=3),
            _hit(sid="p4", text="其他内容", page=4),
        ],
        generation="g2",
    )
    second_result = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        items=[_hit(sid="p5", text="新增证据", page=5)],
        generation="g2",
    )
    results = [first_result, second_result]
    calls: list[str] = []

    class FakeService:
        def retrieve(self, query):
            calls.append(query.query)
            return results[min(len(calls) - 1, len(results) - 1)]

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: FakeService(),
    )
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **k: {
            "answer": "答案",
            "source_block_ids": ["p5"],
            "claims": [{"text": "新增证据", "source_block_ids": ["p5"]}],
            "insufficient_evidence": False,
            "json_status": "ok",
            "repair_attempts": 0,
            "request_count": 1,
            "raw_output": '{"answer":"答案"}',
            "json_mode": True,
            "error_code": None,
        },
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "问题", "debug": True}
        )
    assert resp.status_code == 200, resp.text
    assert len(calls) == 2
    supp = resp.json()["qa_trace"]["supplementary_recall"]
    assert supp["attempted"] is True
    assert supp["trigger"] == "duplicate_crowding"
    assert supp["outcome"] == "added"
    assert supp["after"]["added_source_ids"] == ["p5"]


def test_w47_trace_build_with_new_fields() -> None:
    qa = query_analysis.analyze_query("问题")
    pack = ContextPacker().pack(
        question="问题", hits=[_hit(sid="b1", text="证据")], query_analysis=qa
    )
    trace = qa_trace.build_trace(
        task_id=1,
        question="问题",
        mode="hybrid",
        query_analysis=qa,
        retrieval={},
        context_pack=pack.to_dict(),
        context_text=pack.labeled_context(),
        source_ids=pack.source_ids,
        model_meta={
            "answer_model": "deepseek-flash",
            "request_count": 1,
            "http_posts": 1,
            "tokens": {
                "prompt_tokens": 10,
                "completion_tokens": 5,
                "total_tokens": 15,
                "available": True,
            },
            "raw_output": "{}",
        },
        answer="答",
        answer_status="partial",
        claims=[],
        citation_check={"status": "partial"},
        latency_ms=5,
        evidence_level="weak",
        inference_only=True,
        supporting_excerpt="证据",
        unresolved_parts=["未答部分"],
        question_parts=[{"part": "问", "status": "partial"}],
        supplementary_recall={
            "attempted": True,
            "trigger": "missing_explicit_refs",
            "outcome": "no_change",
        },
        refusal_reason="none",
        valid_claim_ids=["c1"],
        unresolved=[
            {"kind": "subquestion", "value": "未答部分", "reason": "model_unresolved"}
        ],
        context_roles=[{"source_id": "b1", "role": "direct"}],
    )
    assert trace["model"]["http_posts"] == 1
    assert trace["model"]["tokens"]["total_tokens"] == 15
    assert trace["answer"]["evidence_level"] == "weak"
    assert trace["answer"]["inference_only"] is True
    assert trace["answer"]["unresolved_parts"] == ["未答部分"]
    assert trace["answer"]["refusal_reason"] == "none"
    assert trace["answer"]["valid_claim_ids"] == ["c1"]
    assert trace["supplementary_recall"]["attempted"] is True
    assert trace["context_roles"][0]["role"] == "direct"


def test_w47_refusal_reason_and_dropped_details() -> None:
    ctx = {"b1": "实验精度达到 99%，提升 21.35 dB。"}
    out = answer_validation.validate_answer(
        question="精度和提升多少？",
        answer="精度达到 99%，提升 21.35 dB。",
        source_ids=["b1", "b404"],
        context_sources=ctx,
        raw_claims=[
            {"text": "精度达到 99%", "source_block_ids": ["b1", "b405"]},
            {"text": "提升 21.35 dB", "source_block_ids": ["b1"]},
        ],
    )
    assert out["refusal_reason"] == "none"
    assert out["valid_claim_ids"] == ["c1", "c2"]
    dropped = out["citation_check"]["dropped"]
    assert {"source_id": "b404", "reason": "not_in_context", "from": "top"} in dropped
    assert {
        "source_id": "b405",
        "reason": "not_in_context",
        "from": "claim:c1",
    } in dropped

    refused = answer_validation.validate_answer(
        question="问题",
        answer="原文没有相关信息。",
        source_ids=[],
        context_sources=ctx,
        raw_claims=[],
        insufficient_evidence=True,
    )
    assert refused["answer_status"] == "insufficient_evidence"
    assert refused["refusal_reason"] == "model_insufficient"
    assert refused["valid_claim_ids"] == []

    unsupported = answer_validation.validate_answer(
        question="问题",
        answer="ImageNet 数据集用于评测。",
        source_ids=["b1"],
        context_sources={"b1": "alpha beta gamma delta"},
        raw_claims=[
            {"text": "ImageNet 数据集用于评测", "source_block_ids": ["b1"]}
        ],
    )
    assert unsupported["answer_status"] == "insufficient_evidence"
    assert unsupported["refusal_reason"] == "claims_unsupported"

    mismatch = answer_validation.apply_table_verification(
        {
            "answer_status": "answered",
            "refusal_reason": "none",
            "citation_check": {
                "status": "supported",
                "claims": [{"support": "supported"}],
            },
        },
        {"status": "table_mismatch"},
    )
    assert mismatch["refusal_reason"] == "table_mismatch"


def test_w47_agent_diagnostics_projection() -> None:
    answered = answer_validation.build_agent_diagnostics(
        answer="库里有两篇",
        sources=["p0_b3"],
        dropped_sources=["p9_b99"],
        question="Table 1 的数值？",
        usage={"requests": 2},
        collected={"chunks": []},
    )
    assert answered["answer_status"] == "answered"
    assert answered["refusal_reason"] == "none"
    assert answered["claims"] == []
    assert answered["claims_available"] is False
    assert answered["valid_claim_ids"] == []
    assert answered["citation_check"]["status"] == "no_claim"
    assert answered["citation_check"]["dropped"] == [
        {"source_id": "p9_b99", "reason": "not_in_context", "from": "top"}
    ]
    assert answered["json_status"] == "ok"
    assert answered["request_count"] == 2
    assert answered["qa_trace_id"] is None
    assert answered["evidence_level"] is None
    assert answered["context_roles"] is None
    assert answered["supplementary_recall"]["outcome"] == "skipped"
    assert answered["unresolved"] == [
        {"kind": "table", "value": "1", "reason": "ref_not_in_context"}
    ]

    refused = answer_validation.build_agent_diagnostics(
        answer="库里没找到",
        sources=[],
        dropped_sources=[],
        question="问题",
        usage={"requests": 1},
        collected={"chunks": [SimpleNamespace(text="一些块")]},
    )
    assert refused["answer_status"] == "insufficient_evidence"
    assert refused["refusal_reason"] == "model_insufficient"

    no_hit = answer_validation.build_agent_diagnostics(
        answer="库里没找到",
        sources=[],
        dropped_sources=[],
        question="问题",
        usage={"requests": 1},
        collected={"chunks": []},
    )
    assert no_hit["refusal_reason"] == "no_hit"

    empty = answer_validation.build_agent_diagnostics(
        answer="  ",
        sources=[],
        dropped_sources=[],
        usage={"requests": 0},
    )
    assert empty["answer_status"] == "error"
    assert empty["refusal_reason"] == "structured_error"


def test_w47_agent_router_exposes_diagnostics(monkeypatch) -> None:
    from app.agent import runtime

    diag = answer_validation.build_agent_diagnostics(
        answer="答",
        sources=["p0_b3"],
        dropped_sources=[],
        question="问题",
        usage={"requests": 1},
    )

    async def fake_run_scene(scene, question, *, user_id, scope, cfg, model=None):
        del scene, question, user_id, scope, cfg, model
        return {
            "answer": "答",
            "sources": ["p0_b3"],
            "dropped_sources": [],
            "revisions": [],
            "ops": [],
            "claim_without_write": False,
            "draft_changed": False,
            "steps": [],
            "usage": {"requests": 1, "tool_calls": 0},
            **diag,
        }

    monkeypatch.setattr(runtime, "run_scene", fake_run_scene)
    monkeypatch.setattr(settings, "deepseek_api_key", "sk-test")
    with TestClient(app) as client:
        resp = client.post(
            "/api/agent/chat", json={"scene": "read_ask", "question": "问题"}
        )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["answer_status"] == "answered"
    assert data["refusal_reason"] == "none"
    assert data["claims_available"] is False
    assert data["valid_claim_ids"] == []
    assert data["supplementary_recall"]["outcome"] == "skipped"
    assert data["context_roles"] is None
