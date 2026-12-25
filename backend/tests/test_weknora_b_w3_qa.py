"""B-W3-1：Q&A 适配器与 /ask 解耦分支 v2 接入（父块上下文 + 追加字段 + 旧路径不变）。"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.config import settings
from app.db import SessionLocal, ensure_fts
from app.decouple.adapters import api_adapter as api
from app.decouple.contracts import RetrievalHit, RetrievalResult
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock

OLD_KEYS = {"requested", "used", "degraded", "fallback_reason", "stages", "error"}
V2_KEYS = {"generation", "chunker_version", "embedding_cache", "context_expanded"}
CACHE_SIX = {
    "persisted": True,
    "query_embed_calls": 1,
    "candidate_total": 8,
    "cache_hits": 6,
    "cache_misses": 2,
    "embedded_texts": 2,
}


def _make_task(blocks: list[dict]) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="w3-ask.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source="text-layer",
        )
        session.add(task)
        session.flush()
        for idx, item in enumerate(blocks, start=1):
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=item.get("block_id", f"p0_b{idx}"),
                    text=item.get("text", "original text"),
                    translated=item.get("translated"),
                    layout=item.get("layout"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def _v2_hit(**overrides) -> RetrievalHit:
    data = dict(
        chunk_key="chk2:9:g2:paragraph:1:3:abcd1234",
        document_id=9,
        text="child hit text",
        legacy_task_id=None,
        evidence_key="ev:9:p0_b1",
        legacy_block_id="p0_b1",
        page=2,
        chunk_type="paragraph",
        chunk_level="paragraph",
        parent_chunk_key="chk2:9:g2:section:2:2:11112222",
        heading_path=["1 Intro"],
        generation="g2",
        chunker_version="weknora-chunker-2.0.0",
        logical_key="lk:9:paragraph:n:9:p2:3",
        node_id="n:9:p2:3",
        protected_kinds=["formula"],
        flags=["parent_expanded"],
        parent_text="child hit text plus parent context",
        parent_heading_path=["1 Intro"],
        parent_page=2,
        parent_truncated=False,
    )
    data.update(overrides)
    return RetrievalHit(**data)


def _v2_result(hits: list[RetrievalHit] | None = None) -> RetrievalResult:
    return RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        degraded=False,
        fallback_reason=None,
        stages=[
            {"name": "scope", "ok": True, "n_in": 1, "n_out": 8, "ms": 0.1},
            {"name": "fts", "ok": True, "n_in": 0, "n_out": 1, "ms": 0.1},
        ],
        items=hits if hits is not None else [_v2_hit()],
        error=None,
        generation="g2",
        chunker_version="weknora-chunker-2.0.0",
        embedding_cache=dict(CACHE_SIX),
        context_expanded=1,
    )


def test_result_to_ask_retrieval_legacy_keeps_exact_six_keys() -> None:
    legacy = RetrievalResult(
        requested="auto", used="legacy_hybrid_rerank",
        degraded=False, stages=[], items=[],
    )
    info = api.result_to_ask_retrieval(legacy)
    assert set(info) == OLD_KEYS
    assert info["used"] == "hybrid_rerank"
    # 默认值（无 v2 标记）也不追加，保持旧响应形状
    assert "generation" not in info
    assert "embedding_cache" not in info


def test_result_to_ask_retrieval_v2_appends_four_keys_and_keeps_old() -> None:
    result = _v2_result()
    info = api.result_to_ask_retrieval(result)
    assert set(info) == OLD_KEYS | V2_KEYS
    assert info["requested"] == "auto"
    assert info["used"] == "hybrid_rerank"
    assert info["degraded"] is False
    assert info["fallback_reason"] is None
    assert info["error"] is None
    assert [s["name"] for s in info["stages"]] == ["scope", "fts"]
    assert info["generation"] == "g2"
    assert info["chunker_version"] == "weknora-chunker-2.0.0"
    assert info["embedding_cache"] == CACHE_SIX
    assert info["context_expanded"] == 1
    # 返回的是副本，不共享原 dict
    info["embedding_cache"]["cache_hits"] = 0
    assert result.embedding_cache["cache_hits"] == 6


def test_result_v2_partial_meta_still_outputs_all_four_defaults() -> None:
    result = RetrievalResult(
        requested="auto",
        used="chunk_fts",
        generation="g1",
        chunker_version=None,
        embedding_cache={},
        context_expanded=0,
    )
    info = api.result_to_ask_retrieval(result)
    assert set(info) == OLD_KEYS | V2_KEYS
    assert info["generation"] == "g1"
    assert info["chunker_version"] is None
    assert info["embedding_cache"] == {}
    assert info["context_expanded"] == 0


def test_compose_hit_context_rule_variants() -> None:
    hit = _v2_hit(text="child", parent_text="parent child tail")
    assert api.compose_hit_context(hit) == "parent child tail"
    hit2 = _v2_hit(text="child", parent_text="parent only")
    assert api.compose_hit_context(hit2) == "child\nparent only"
    hit3 = _v2_hit(text="", parent_text="parent only")
    assert api.compose_hit_context(hit3) == "parent only"
    hit4 = _v2_hit(text="only child", parent_text=None)
    assert api.compose_hit_context(hit4) == "only child"
    # 空白规范化后包含（换行/多空白差异）
    hit5 = _v2_hit(
        text="alpha beta",
        parent_text="alpha\n   beta extra",
    )
    assert api.compose_hit_context(hit5) == "alpha\n   beta extra"


def test_hits_to_ask_items_uses_parent_context_and_keeps_source_id() -> None:
    containing = _v2_hit(
        chunk_key="chk2:9:g2:paragraph:1:3:aaaa0001",
        text="child hit text",
        parent_text="prefix child hit text suffix",
        legacy_block_id="p0_b1",
    )
    appended = _v2_hit(
        chunk_key="chk2:9:g2:table_row:1:9:aaaa0002",
        text="row text",
        parent_text="whole table text",
        legacy_block_id="p0_b2",
        chunk_type="table_row",
        table_number="2",
    )
    block = SimpleNamespace(translated="旧块译文不应覆盖", text="old", layout=None)
    result = RetrievalResult(
        requested="auto", used="chunk_hybrid_rerank",
        items=[containing, appended],
    )
    items = api.hits_to_ask_items(
        result, block_by_id={"p0_b1": block, "p0_b2": block}
    )
    assert [source for source, _ in items] == ["p0_b1", "p0_b2"]
    assert items[0][1] == "prefix child hit text suffix"
    assert items[1][1] == "row text\nwhole table text"


def test_hits_to_ask_items_legacy_without_parent_unchanged() -> None:
    block = SimpleNamespace(
        translated="正文译文",
        text="orig",
        layout={
            "table_id": "E.5",
            "table_label": "Table E.5",
            "table_caption": "cap",
            "table_header": "h1 h2",
        },
    )
    hit = RetrievalHit(
        chunk_key="chk:5:table:1:1:abcd1234",
        document_id=5,
        text="ignored",
        legacy_block_id="p0_b1",
        chunk_type="table",
        table_number="E.5",
    )
    items = api.hits_to_ask_items(
        RetrievalResult(requested="auto", used="legacy_fts", items=[hit]),
        block_by_id={"p0_b1": block},
    )
    assert items[0][0] == "p0_b1"
    assert "【Table E.5 表体】" in items[0][1]
    assert items[0][1].endswith("正文译文")


def test_append_payload_exposes_optional_v2_fields_only_when_present() -> None:
    hit = _v2_hit()
    payload = api.ask_append_payload(
        RetrievalResult(requested="auto", used="chunk_fts", items=[hit])
    )
    for row in (payload["evidence"][0], payload["chunks"][0]):
        assert row["generation"] == "g2"
        assert row["chunker_version"] == "weknora-chunker-2.0.0"
        assert row["parent_text"] == "child hit text plus parent context"
        assert row["protected_kinds"] == ["formula"]
        assert row["node_id"] == "n:9:p2:3"
    assert "scores" not in payload["chunks"][0]
    legacy_hit = RetrievalHit(
        chunk_key="chk:5:paragraph:1:1:abcd1234",
        document_id=5,
        text="legacy text",
        legacy_block_id="p0_b1",
    )
    legacy_payload = api.ask_append_payload(
        RetrievalResult(requested="auto", used="legacy_fts", items=[legacy_hit])
    )
    assert "generation" not in legacy_payload["chunks"][0]
    assert "parent_text" not in legacy_payload["chunks"][0]


def test_ask_decoupled_passes_parent_params_and_appends_v2_retrieval(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)
    task_id = _make_task([{"block_id": "p0_b1", "text": "original long text"}])
    hit = _v2_hit()
    fake_result = _v2_result([hit])
    captured_queries: list = []

    class FakeService:
        def retrieve(self, query):
            captured_queries.append(query)
            return fake_result

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: FakeService(),
    )
    seen_items: list = []

    def fake_answer(items, question, **kwargs):
        seen_items.append(list(items))
        return {"answer": "回答", "source_block_ids": ["p0_b1"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        resp = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "child hit text 是什么"},
        )
    assert resp.status_code == 200, resp.text
    assert captured_queries
    query = captured_queries[0]
    assert query.include_parent is True
    assert query.max_parent_chars == 4000
    # 上下文使用父块（parent_text 含 hit.text → 用 parent_text），出处 id 不变
    assert seen_items and seen_items[0][0] == (
        "p0_b1",
        "child hit text plus parent context",
    )
    data = resp.json()
    assert data["answer"] == "回答"
    assert data["mode"] == "hybrid"
    assert data["source_block_ids"] == ["p0_b1"]
    retrieval = data["retrieval"]
    assert set(retrieval) == OLD_KEYS | V2_KEYS
    assert retrieval["used"] == "hybrid_rerank"
    assert retrieval["generation"] == "g2"
    assert retrieval["chunker_version"] == "weknora-chunker-2.0.0"
    assert retrieval["embedding_cache"] == CACHE_SIX
    assert retrieval["context_expanded"] == 1
    assert data["chunks"][0]["parent_text"] == "child hit text plus parent context"


def test_ask_decoupled_parent_not_containing_concats_and_keeps_source(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)
    task_id = _make_task([{"block_id": "p0_b1", "text": "original long text"}])
    hit = _v2_hit(text="row body", parent_text="whole table body")
    result = RetrievalResult(
        requested="auto",
        used="chunk_fts",
        stages=[],
        items=[hit],
        generation="g1",
        chunker_version="weknora-chunker-2.0.0",
    )

    class FakeService:
        def retrieve(self, query):
            return result

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: FakeService(),
    )
    seen: list = []
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **k: (seen.append(list(items)) or {
            "answer": "ok", "source_block_ids": ["p0_b1"]
        }),
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "row body?"}
        )
    assert resp.status_code == 200, resp.text
    assert seen[0][0] == ("p0_b1", "row body\nwhole table body")
    # hybrid 关闭时 retrieval 字段保持旧行为（None/不出现）
    assert resp.json().get("retrieval") is None


def test_ask_full_context_path_does_not_call_retrieval_service(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(
        settings, "docwise_ask_full_context_max_chars", 300_000
    )
    task_id = _make_task([{"block_id": "p0_b1", "text": "short full context"}])

    def forbidden():
        raise AssertionError("全量上下文路径不应调用反解耦检索")

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service", forbidden
    )
    seen: list = []
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **k: (seen.append(list(items)) or {
            "answer": "full", "source_block_ids": ["p0_b1"]
        }),
    )
    with TestClient(app) as client:
        resp = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "任意问题"}
        )
    assert resp.status_code == 200, resp.text
    assert seen and seen[0]
    data = resp.json()
    assert data["mode"] == "full_context"
    assert "retrieval" not in data
    assert "chunks" not in data
