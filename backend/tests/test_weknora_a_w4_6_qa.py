"""W4.6 A 组单测：QueryAnalysis / ContextPacker / 结构化答案与引用支持 / QA Trace /
llm JSON mode+修复≤1 / /ask 集成（全离线 mock，无 DeepSeek 调用）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app import llm
from app.config import settings
from app.db import SessionLocal
from app.decouple import answer_validation, qa_trace, query_analysis
from app.decouple.context_packer import (
    ContextPacker,
    DictRelationResolver,
    truncate_at_sentence,
)
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock


def _hit(
    *,
    sid: str,
    text: str,
    page: int | None = 1,
    chunk_type: str = "paragraph",
    chunk_level: str = "paragraph",
    parent_text: str | None = None,
    parent_chunk_key: str | None = None,
    table_key: str | None = None,
    protected_kinds: list[str] | None = None,
):
    return SimpleNamespace(
        legacy_block_id=sid,
        chunk_key=f"chk2:1:g2:{chunk_type}:{page or 1}:1:abcd",
        text=text,
        markdown=None,
        page=page,
        chunk_type=chunk_type,
        chunk_level=chunk_level,
        parent_text=parent_text,
        parent_chunk_key=parent_chunk_key,
        table_key=table_key,
        protected_kinds=list(protected_kinds or []),
    )


# ---- QueryAnalysis ----


def test_analyze_query_is_deterministic_and_extracts_refs() -> None:
    q = "请对比 Table E.5 与 图1 的数值，并给出 21.35 dB 的来源，见上式"
    first = query_analysis.analyze_query(q, focus_block_ids=["b1"])
    second = query_analysis.analyze_query(q, focus_block_ids=["b1"])
    assert first == second
    assert set(first) == {
        "normalized",
        "language",
        "intent",
        "table_refs",
        "figure_refs",
        "formula_refs",
        "numbers",
        "units",
        "terms",
        "focus_block_ids",
        "is_continuation",
    }
    assert first["table_refs"] == ["E.5"]
    assert first["figure_refs"] == ["1"]
    assert first["intent"] == "table"
    assert "21.35" in first["numbers"]
    assert "db" in first["units"]
    assert first["is_continuation"] is True
    assert first["focus_block_ids"] == ["b1"]
    assert first["language"] == "mixed"


def test_analyze_query_intents() -> None:
    assert query_analysis.analyze_query("图1展示什么")["intent"] == "figure"
    assert query_analysis.analyze_query("公式(3)的含义")["intent"] == "formula"
    assert query_analysis.analyze_query("AIGC 是什么")["intent"] == "definition"
    assert query_analysis.analyze_query("实验结果如何对比")["intent"] == "compare"


# ---- ContextPacker ----


def test_packer_direct_priority_and_dedup() -> None:
    qa = query_analysis.analyze_query("问题")
    hits = [
        _hit(sid="b1", text="第一段证据"),
        _hit(sid="b2", text="第一段证据"),  # 文本重复
        _hit(sid="b1", text="重复来源"),
    ]
    pack = ContextPacker().pack(
        question="问题", hits=hits, query_analysis=qa, budget_chars=1000
    )
    assert [b.source_id for b in pack.blocks] == ["b1"]
    assert pack.blocks[0].role == "direct"
    assert pack.stats["n_dedup"] == 2
    reasons = [item["reason"] for item in pack.excluded]
    assert "duplicate_text" in reasons and "duplicate_source" in reasons
    assert pack.stats["used_chars"] <= 1000


def test_packer_focus_first() -> None:
    qa = query_analysis.analyze_query("这一段说什么", focus_block_ids=["f1"])
    hits = [_hit(sid="b1", text="普通证据"), _hit(sid="f1", text="锚点证据")]
    pack = ContextPacker().pack(
        question="这一段说什么",
        hits=hits,
        query_analysis=qa,
        focus_block_ids=["f1"],
        focus_texts={"f1": "锚点证据"},
        budget_chars=1000,
    )
    assert pack.blocks[0].role == "focus"
    assert pack.blocks[0].source_id == "f1"
    assert [b.role for b in pack.blocks].count("focus") == 1


def test_packer_parent_delta_not_duplicating_child() -> None:
    qa = query_analysis.analyze_query("问题")
    hit = _hit(
        sid="c1",
        text="child text",
        chunk_level="child",
        parent_text="prefix child text suffix",
        parent_chunk_key="pkey1",
    )
    pack = ContextPacker().pack(
        question="问题", hits=[hit], query_analysis=qa, budget_chars=1000
    )
    by_role = {b.role: b for b in pack.blocks}
    assert by_role["direct"].text == "child text"
    assert by_role["parent"].source_id == "pkey1"
    assert by_role["parent"].text == "prefix\nsuffix"
    assert by_role["parent"].reasons == ["parent_delta"]
    assert "parent_covered_by_child" not in [e["reason"] for e in pack.excluded]

    covered = _hit(
        sid="c2",
        text="only child",
        chunk_level="child",
        parent_text="only child",
        parent_chunk_key="pkey2",
    )
    pack2 = ContextPacker().pack(
        question="问题", hits=[covered], query_analysis=qa, budget_chars=1000
    )
    assert "parent_covered_by_child" in [e["reason"] for e in pack2.excluded]


def test_packer_relations_and_limits() -> None:
    qa = query_analysis.analyze_query("图1 的表格 Table 1 数据？")
    resolver = DictRelationResolver(
        table_captions={
            "tbl:1:A": [
                {
                    "source_id": "cap1",
                    "text": "表题：A 表",
                    "relation": "table_caption",
                }
            ]
        },
        figure_captions={
            3: [
                {
                    "source_id": "figcap1",
                    "text": "图1 图注",
                    "relation": "figure_caption",
                }
            ]
        },
        formulas={3: [{"source_id": "f1", "text": "E = mc^2", "relation": "formula"}]},
        neighbors={
            "b1": [
                {"source_id": "nb1", "text": "相邻段", "relation": "neighbor"}
            ]
        },
    )
    hit = _hit(
        sid="b1",
        text="表格数据行",
        page=3,
        chunk_type="table_row",
        table_key="tbl:1:A",
        protected_kinds=["formula"],
    )
    pack = ContextPacker().pack(
        question="图1 的表格 Table 1 数据？",
        hits=[hit],
        query_analysis=qa,
        relation_resolver=resolver,
        budget_chars=2000,
        max_relations=2,
    )
    relations = [b for b in pack.blocks if b.role == "relation"]
    assert len(relations) == 2
    assert relations[0].relation in {
        "table_caption",
        "table_header",
        "figure_caption",
        "formula",
    }
    assert "relation_limit" in [e["reason"] for e in pack.excluded]


def test_packer_continuation_neighbor_and_unknown_source() -> None:
    qa = query_analysis.analyze_query("上式是什么意思")
    resolver = DictRelationResolver(
        neighbors={
            "b1": [
                {
                    "source_id": "nb1",
                    "text": "上一段",
                    "relation": "neighbor",
                }
            ]
        }
    )
    pack = ContextPacker().pack(
        question="上式是什么意思",
        hits=[_hit(sid="b1", text="当前段")],
        query_analysis=qa,
        relation_resolver=resolver,
        known_source_ids={"b1"},
        budget_chars=1000,
    )
    assert [b.source_id for b in pack.blocks] == ["b1"]
    assert "unknown_source" in [e["reason"] for e in pack.excluded]


def test_packer_budget_truncation_and_exclusion() -> None:
    qa = query_analysis.analyze_query("问题")
    long_text = "第一句话。第二句话。" * 20
    hits = [
        _hit(sid="b1", text=long_text),
        _hit(sid="b2", text="另一段证据"),
        _hit(sid="b3", text="第三段证据"),
    ]
    pack = ContextPacker().pack(
        question="问题",
        hits=hits,
        query_analysis=qa,
        budget_chars=6,
        max_item_chars=6,
    )
    assert pack.stats["used_chars"] <= 6
    assert pack.blocks[0].truncated is True
    assert "budget_truncate" in pack.blocks[0].reasons
    assert pack.blocks[0].text.endswith("。")
    assert "budget_exhausted" in [e["reason"] for e in pack.excluded]
    kept, truncated = truncate_at_sentence("abc。def", 4)
    assert truncated is True and kept == "abc。"


# ---- answer_validation ----


def test_answer_validation_support_and_status() -> None:
    ctx = {"b1": "实验精度达到 99%，提升 21.35 dB。", "b2": "结论部分。"}
    result = answer_validation.validate_answer(
        question="精度和提升多少？",
        answer="精度达到 99%，提升 21.35 dB。",
        source_ids=["b1", "b999"],
        context_sources=ctx,
        raw_claims=[
            {"text": "精度达到 99%", "source_block_ids": ["b1"]},
            {"text": "提升 21.35 dB", "source_block_ids": ["b1"]},
            {"text": "提升 30 dB", "source_block_ids": ["b1"]},
            {"text": "结论部分", "source_block_ids": ["b999"]},
        ],
    )
    assert result["dropped_source_ids"] == ["b999"]
    claims = result["claims"]
    assert claims[0]["support"] == "supported"
    assert claims[1]["support"] == "supported"
    assert claims[2]["support"] == "weak"
    assert claims[2]["reason"] == "number_not_in_source"
    assert claims[3]["support"] == "unsupported"
    assert result["answer_status"] == "partial"
    assert result["citation_check"]["status"] == "unsupported"


def test_answer_validation_answered_and_insufficient() -> None:
    ctx = {"b1": "AIGC 指生成式人工智能。"}
    answered = answer_validation.validate_answer(
        question="AIGC 是什么？",
        answer="AIGC 指生成式人工智能。",
        source_ids=["b1"],
        context_sources=ctx,
        raw_claims=[{"text": "AIGC 指生成式人工智能", "source_block_ids": ["b1"]}],
    )
    assert answered["answer_status"] == "answered"
    assert answered["citation_check"]["status"] == "supported"

    refused = answer_validation.validate_answer(
        question="X 是什么？",
        answer="原文没有相关信息。",
        source_ids=[],
        context_sources=ctx,
        raw_claims=[],
        insufficient_evidence=True,
    )
    assert refused["answer_status"] == "insufficient_evidence"

    failed = answer_validation.validate_answer(
        question="问题",
        answer="",
        source_ids=[],
        context_sources=ctx,
        json_status="failed",
    )
    assert failed["answer_status"] == "error"


def test_apply_table_verification_mismatch() -> None:
    structured = {
        "answer_status": "answered",
        "citation_check": {"status": "supported", "claims": [{"support": "supported"}]},
    }
    out = answer_validation.apply_table_verification(
        structured, {"status": "table_mismatch"}
    )
    assert out["answer_status"] == "partial"
    assert out["citation_check"]["status"] == "unsupported"
    assert out["citation_check"]["claims"][0]["support"] == "unsupported"


# ---- QA Trace ----


def test_build_trace_complete_and_record(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DOCWISE_QA_TRACE_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "docwise_qa_trace_enabled", True)
    qa = query_analysis.analyze_query("问题")
    pack = ContextPacker().pack(
        question="问题",
        hits=[_hit(sid="b1", text="证据")],
        query_analysis=qa,
        budget_chars=100,
    )
    trace = qa_trace.build_trace(
        task_id=1,
        question="问题",
        mode="hybrid",
        query_analysis=qa,
        retrieval={"used": "chunk_hybrid_rerank", "candidates": [{"rank": 1}]},
        context_pack=pack.to_dict(),
        context_text=pack.labeled_context(),
        source_ids=pack.source_ids,
        model_meta={
            "answer_model": "deepseek-flash",
            "json_mode": True,
            "repair_attempts": 0,
            "request_count": 1,
            "json_status": "ok",
            "raw_output": '{"answer":"答","source_block_ids":["b1"]}',
        },
        answer="答",
        answer_status="answered",
        claims=[],
        citation_check={"status": "no_claim"},
        latency_ms=12,
    )
    for key in (
        "trace_id",
        "timestamp",
        "task_id",
        "question",
        "mode",
        "query_analysis",
        "retrieval",
        "context_pack",
        "source_ids",
        "model",
        "answer",
        "citation_check",
        "latency_ms",
    ):
        assert key in trace
    assert trace["context_pack"]["context_sha256"]
    path = qa_trace.record_trace(trace)
    assert path is not None
    lines = list(tmp_path.glob("*.jsonl"))
    assert lines and json.loads(lines[0].read_text(encoding="utf-8").splitlines()[0])[
        "trace_id"
    ] == trace["trace_id"]
    fields = qa_trace.trace_response_fields(trace, debug=True)
    assert fields["qa_trace_id"] == trace["trace_id"]
    assert fields["qa_trace"]["question"] == "问题"


# ---- llm JSON mode + repair ≤1 ----


def _provider_reply(content: str):
    return SimpleNamespace(content=content, model="deepseek-flash")


def test_llm_answer_json_mode_ok(monkeypatch) -> None:
    captured: list[dict] = []

    def fake_chat(messages, **kwargs):
        captured.append(kwargs)
        return _provider_reply(
            '{"answer": "答案", "source_block_ids": ["b1"], '
            '"claims": [{"text": "答案", "source_block_ids": ["b1"]}]}'
        )

    monkeypatch.setattr(llm, "provider_chat", fake_chat)
    result = llm.answer_question([("b1", "原文")], "问题", return_meta=True)
    assert result["json_status"] == "ok"
    assert result["request_count"] == 1
    assert result["claims"] == [{"text": "答案", "source_block_ids": ["b1"]}]
    assert captured[0]["json_mode"] is True


def test_llm_answer_repair_once_and_failed(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", True)
    replies = ["坏 JSON", '{"answer": "修好", "source_block_ids": ["b1"]}']

    calls: list[int] = []

    def fake_chat_counted(messages, **kwargs):
        idx = len(calls)
        calls.append(idx)
        return _provider_reply(replies[min(idx, len(replies) - 1)])

    monkeypatch.setattr(llm, "provider_chat", fake_chat_counted)
    ok = llm.answer_question([("b1", "原文")], "问题", return_meta=True)
    assert ok["json_status"] == "repaired"
    assert ok["request_count"] == 2
    assert ok["repair_attempts"] == 1
    assert len(calls) == 2

    calls.clear()
    monkeypatch.setattr(
        llm, "provider_chat", lambda m, **k: _provider_reply("还是坏 JSON")
    )
    failed = llm.answer_question([("b1", "原文")], "问题", return_meta=True)
    assert failed["json_status"] == "failed"
    assert failed["answer_status"] == "error"
    assert failed["request_count"] == 2
    assert failed["source_block_ids"] == []
    assert "格式异常" in failed["answer"]


# ---- /ask 集成 ----


def _make_task(blocks: list[dict]) -> int:
    with SessionLocal() as session:
        task = Task(user_id=TEST_USER_ID, filename="a.pdf", status="completed")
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


def test_ask_structured_fields_and_debug_trace(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10_000_000)

    def fake_answer(items, question, **kwargs):
        return {
            "answer": "精度达到 99%。",
            "source_block_ids": ["b1", "b999"],
            "claims": [{"text": "精度达到 99%", "source_block_ids": ["b1"]}],
            "insufficient_evidence": False,
            "json_status": "ok",
            "repair_attempts": 0,
            "request_count": 1,
            "raw_output": '{"answer":"精度达到 99%。"}',
            "json_mode": True,
            "error_code": None,
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _make_task([{"block_id": "b1", "translated": "精度达到 99%。"}])
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "精度多少？", "debug": True},
        )
    assert res.status_code == 200
    data = res.json()
    assert data["answer_status"] == "answered"
    assert data["json_status"] == "ok"
    assert data["request_count"] == 1
    assert data["source_block_ids"] == ["b1"]
    assert data["claims"][0]["support"] == "supported"
    assert data["citation_check"]["status"] == "supported"
    assert data["qa_trace_id"]
    trace = data["qa_trace"]
    assert trace["query_analysis"]["intent"] == "numeric"
    assert trace["context_pack"]["stats"]["used_chars"] <= 12000
    assert trace["model"]["request_count"] == 1
    assert trace["context_pack"]["context_text"]


def test_ask_no_hit_structured(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 1)
    with TestClient(app) as client:
        task_id = _make_task([{"block_id": "b1", "translated": "alpha beta"}])
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "zzzz-no-match"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["answer_status"] == "no_hit"
    assert data["request_count"] == 0


def test_contracts_optional_fields_and_header_context() -> None:
    from app.decouple.contracts import RetrievalHit, StructureNode

    node = StructureNode(
        node_id="n1",
        block_id="b1",
        caption_of_node_id="n0",
        column=1,
    )
    assert node.block_id == "b1"
    assert node.caption_of_node_id == "n0"
    assert node.column == 1

    hit = RetrievalHit(
        chunk_key="chk2:1:g2:table_row:1:1:abcd",
        document_id=1,
        text="alpha | 1",
        header_context="Name | Value",
        caption="表题",
        caption_of_node_id="n0",
        evidence_keys=["ev:1:b1"],
        node_ids=["n1"],
    )
    assert hit.header_context == "Name | Value"
    assert hit.evidence_keys == ["ev:1:b1"]
    assert hit.node_ids == ["n1"]

    qa = query_analysis.analyze_query("表里的值？")
    table_hit = _hit(sid="t1", text="alpha | 1", chunk_type="table_row")
    table_hit.header_context = "Name | Value"
    pack = ContextPacker().pack(
        question="表里的值？", hits=[table_hit], query_analysis=qa, budget_chars=500
    )
    assert pack.blocks[0].text == "Name | Value\nalpha | 1"


def test_db_relation_resolver_fallbacks() -> None:
    from app.decouple.context_packer import DbRelationResolver
    from app.models import EvidenceItem, ParseArtifact, ParsedTable

    nodes = [
        {
            "node_id": "n1",
            "node_type": "paragraph",
            "block_id": "p1_b1",
            "text": "第一段",
            "page": 1,
            "heading_path": [],
        },
        {
            "node_id": "n2",
            "node_type": "paragraph",
            "block_id": "docx_p1_b2",
            "text": "第二段",
            "page": 1,
            "heading_path": [],
        },
        {
            "node_id": "n3",
            "node_type": "caption",
            "block_id": "p1_cap1",
            "text": "图1 示意图",
            "page": 1,
            "caption_of_node_id": None,
        },
        {
            "node_id": "n4",
            "node_type": "caption",
            "block_id": "p1_cap2",
            "text": "图2 另一张图",
            "page": 1,
            "caption_of_node_id": None,
        },
    ]
    with SessionLocal() as db:
        art = ParseArtifact(
            document_id=1,
            version=1,
            is_current=True,
            structure={"nodes": nodes},
        )
        db.add(art)
        db.flush()
        db.add(
            EvidenceItem(
                document_id=1,
                parse_artifact_id=art.parse_artifact_id,
                evidence_key="ev:1:docx_p1_b2",
                legacy_block_id="p1_b2",
                block_id="docx_p1_b2",
                text="第二段",
            )
        )
        db.add(
            ParsedTable(
                document_id=1,
                parse_artifact_id=art.parse_artifact_id,
                table_key="tbl:1:E.5",
                table_number="E.5",
                caption="Table E.5: sample caption",
                caption_block_id="p1_cap2",
                page=1,
            )
        )
        db.commit()
        resolver = DbRelationResolver(db, 1)

        fig = resolver.figure_caption(
            _hit(sid="x", text="问题页", page=1),
            query_analysis.analyze_query("图2 是什么"),
        )
        assert [item["source_id"] for item in fig] == ["p1_cap2"]

        fig_unknown = resolver.figure_caption(
            _hit(sid="x", text="问题页", page=1),
            query_analysis.analyze_query("图9 是什么"),
        )
        assert fig_unknown == []

        cap = resolver.table_caption("tbl:1:E.5", _hit(sid="t", text="t", page=1))
        assert cap and cap[0]["text"] == "Table E.5: sample caption"

        # 新解析 block_id 经 Evidence legacy_block_id 映射
        neighbor = resolver.neighbor(
            _hit(sid="p1_b1", text="第二段", page=1, chunk_level="paragraph"),
            query_analysis.analyze_query("上式是什么意思"),
        )
        assert [item["source_id"] for item in neighbor] == ["p1_b2"]

        # legacy_block_id 为空时经 evidence_key 回退定位
        neighbor2 = resolver.neighbor(
            SimpleNamespace(
                legacy_block_id=None,
                node_id=None,
                evidence_key="ev:1:docx_p1_b2",
                page=1,
            ),
            query_analysis.analyze_query("上式是什么意思"),
        )
        assert [item["source_id"] for item in neighbor2] == ["p1_b1"]


def test_packer_stats_role_counts() -> None:
    qa = query_analysis.analyze_query("上式是什么意思", focus_block_ids=["f1"])
    resolver = DictRelationResolver(
        table_captions={},
        neighbors={
            "b1": [{"source_id": "nb1", "text": "相邻段", "relation": "neighbor"}]
        },
    )
    hit = _hit(
        sid="b1",
        text="child",
        chunk_level="child",
        parent_text="prefix child suffix",
        parent_chunk_key="pkey1",
    )
    pack = ContextPacker().pack(
        question="上式是什么意思",
        hits=[hit],
        query_analysis=qa,
        relation_resolver=resolver,
        focus_block_ids=["f1"],
        focus_texts={"f1": "锚点"},
        known_source_ids={"f1", "b1", "pkey1", "nb1"},
        budget_chars=1000,
    )
    stats = pack.stats
    assert stats["n_focus"] == 1
    assert stats["n_direct"] == 1
    assert stats["n_parent"] == 1
    assert stats["n_neighbor"] == 1
    assert stats["n_blocks"] == 4


def test_llm_answer_prompt_limits_repair_compression_and_truncation(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", True)
    calls: list[dict] = []

    def fake_chat(messages, **kwargs):
        calls.append({"messages": messages, **kwargs})
        if len(calls) == 1:
            # 长输出被 max_tokens 截断的形态：claims 未闭合
            return _provider_reply(
                '{"answer": "' + "长" * 300 + '", "source_block_ids": ["b1"], '
                '"claims": [{"text": "' + "长" * 200
            )
        return _provider_reply(
            '{"answer": "压缩后的答案", "source_block_ids": ["b1"], '
            '"claims": [{"text": "要点", "source_block_ids": ["b1"]}]}'
        )

    monkeypatch.setattr(llm, "provider_chat", fake_chat)
    result = llm.answer_question([("b1", "原文")], "问题", return_meta=True)
    assert result["json_status"] == "repaired"
    assert result["request_count"] == 2
    assert result["repair_attempts"] == 1
    assert result["claims"] == [{"text": "要点", "source_block_ids": ["b1"]}]
    first = calls[0]
    assert first["max_tokens"] == 2400
    assert first["json_mode"] is True
    system_prompt = first["messages"][0]["content"]
    assert "600 字" in system_prompt
    assert "最多 8 条" in system_prompt
    assert "2000 字" in system_prompt
    repair_prompt = calls[1]["messages"][-1]["content"]
    assert "压缩" in repair_prompt
    assert "4 条" in repair_prompt
