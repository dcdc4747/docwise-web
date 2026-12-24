"""W2-D1：/ask 兼容适配测试（只追加 evidence/chunks；legacy/dual/降级不 500）。"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.config import settings
from app.db import SessionLocal, engine, ensure_fts
from app.decouple.adapters import api_adapter
from app.decouple.contracts import (
    RetrievalHit,
    RetrievalResult,
    SourceLocator,
)
from app.decouple.retrieval_service import RetrievalServiceFacade
from app.engine import BlockState
from app.main import app
from app.models import (
    Document,
    ParseArtifact,
    RetrievalChunk,
    Task,
    TaskBlock,
)
from app.services import embeddings
from scripts import migrate_decouple_v1 as mig

CAP_E5 = "Table E.5: Neutral PAH flux ratios for log 3.00."
BODY_E5 = "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 small low 1.771 0.374 4.314"
BODY_E6 = "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 small low 1.560 0.360 4.537"
HEADER_E5 = "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6"


def _table_layout(table_id: str) -> dict:
    return {
        "source": "text-layer-backfill",
        "page": 1,
        "x0": 72.0,
        "y0": 80.0,
        "x1": 520.0,
        "y1": 180.0,
        "table_id": table_id,
        "table_label": f"Table {table_id}",
        "table_caption": f"Table {table_id}: cap",
        "table_header": HEADER_E5,
    }


def _make_task(blocks: list[dict], *, user_id: int = TEST_USER_ID) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=user_id,
            filename="ask.pdf",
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
                    text=item.get("text", "orig"),
                    translated=item.get("translated"),
                    layout=item.get("layout"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def _fake_embed_factory():
    def fake_embed(texts, **kwargs):
        out = []
        for text in texts:
            if "实验方法" in text:
                out.append([1.0, 0.0])
            elif "结论" in text:
                out.append([0.8, 0.6])
            else:
                out.append([0.0, 1.0])
        return out

    return fake_embed


def _fake_rerank_factory():
    def fake_rerank(query, docs, **kwargs):
        return [0.9 if "实验方法" in doc else 0.1 for doc in docs]

    return fake_rerank


def _enable_hybrid(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", True)


def _enable_decouple(monkeypatch, backend: str = "legacy") -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", backend)


def _small_context(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_ask_full_context_max_chars", 10)


# ---- api_adapter 纯映射 ----


def test_api_adapter_maps_legacy_fields_and_append_payload() -> None:
    hit = RetrievalHit(
        chunk_key="chk:5:table:1:1:abcd1234",
        document_id=5,
        text="Table body 1.771",
        legacy_task_id=7,
        evidence_key="ev:5:p0_b1",
        legacy_block_id="p0_b1",
        table_key="tbl:5:E.5",
        table_number="E.5",
        page=1,
        chunk_type="table",
        chunk_level="table",
        source_locator=SourceLocator(
            document_id=5, page=1, block_id="p0_b1", table_number="E.5"
        ),
        source_channel="text-layer-backfill",
        evidence_status="unverified",
        flags=["legacy", "table_body", "table_protected"],
        scores={"fts": -1.0},
        ranks={"fts": 1},
    )
    result = RetrievalResult(
        requested="auto",
        used="legacy_hybrid_rerank",
        degraded=False,
        stages=[{"name": "fts", "ok": True, "n_in": 0, "n_out": 1, "ms": 1.0}],
        items=[hit],
    )
    info = api_adapter.result_to_ask_retrieval(result)
    assert set(info) == {
        "requested",
        "used",
        "degraded",
        "fallback_reason",
        "stages",
        "error",
    }
    assert info["used"] == "hybrid_rerank"
    assert info["stages"] == result.stages
    assert api_adapter.ask_mode(result) == "hybrid"

    payload = api_adapter.ask_append_payload(result)
    assert set(payload) == {"evidence", "chunks"}
    evidence = payload["evidence"][0]
    assert evidence["block_id"] == "p0_b1"
    assert evidence["legacy_block_id"] == "p0_b1"
    assert evidence["evidence_key"] == "ev:5:p0_b1"
    assert evidence["source"] == "text-layer-backfill"
    assert evidence["table_number"] == "E.5"
    chunk = payload["chunks"][0]
    assert chunk["chunk_key"] == hit.chunk_key
    assert chunk["legacy_block_id"] == "p0_b1"
    assert chunk["legacy_task_id"] == 7
    assert chunk["text"] == "Table body 1.771"
    assert chunk["source_locator"]["block_id"] == "p0_b1"
    # 不追加内部原始分
    assert "scores" not in chunk and "ranks" not in chunk
    assert "scores" not in str(payload)
    assert api_adapter.table_verification_info(result) == {"p0_b1": ("E.5", True)}


def test_api_adapter_used_mapping_and_empty_payload() -> None:
    for used, expected, mode in [
        ("legacy_fts", "fts", "fts"),
        ("legacy_hybrid_rrf", "hybrid_rrf", "hybrid"),
        ("chunk_fts", "fts", "fts"),
        ("chunk_hybrid_rerank", "hybrid_rerank", "hybrid"),
        ("weird", "fts", "fts"),
    ]:
        result = RetrievalResult(requested="auto", used=used)
        assert api_adapter.legacy_used(used) == expected
        assert api_adapter.ask_mode(result) == mode
    empty = RetrievalResult(requested="auto", used="legacy_fts")
    assert api_adapter.ask_append_payload(empty) == {}
    assert api_adapter.table_verification_info(empty) == {}


def test_api_adapter_hits_to_items_prefers_translated_and_annotates() -> None:
    block = SimpleNamespace(
        translated="正文译文",
        text="orig",
        layout={
            "table_id": "E.5",
            "table_label": "Table E.5",
            "table_caption": "Table E.5: cap",
            "table_header": "h1 h2",
        },
    )
    legacy_hit = RetrievalHit(
        chunk_key="chk:5:table:1:1:abcd1234",
        document_id=5,
        text="ignored",
        legacy_block_id="p0_b1",
        chunk_type="table",
        table_number="E.5",
    )
    chunk_hit = RetrievalHit(
        chunk_key="chk:5:table:1:2:deadbeef",
        document_id=5,
        text="chunk text",
        chunk_type="table",
        table_number="E.9",
    )
    result = RetrievalResult(
        requested="auto", used="legacy_fts", items=[legacy_hit, chunk_hit]
    )
    items = api_adapter.hits_to_ask_items(
        result, block_by_id={"p0_b1": block}
    )
    assert items[0][0] == "p0_b1"
    assert "【Table E.5 表体】" in items[0][1]
    assert "表题: Table E.5: cap" in items[0][1]
    assert "表头: h1 h2" in items[0][1]
    assert items[0][1].endswith("正文译文")
    assert items[1] == (
        "chk:5:table:1:2:deadbeef",
        "【Table E.9 表体】\nchunk text",
    )


# ---- /ask 兼容路径 ----


def test_ask_decouple_disabled_keeps_legacy_response(monkeypatch) -> None:
    _small_context(monkeypatch)
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": "实验方法使用卷积神经网络。",
            "source_block_ids": ["p0_b1"],
        },
    )
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert set(data) == {"answer", "source_block_ids", "mode"}
    assert data["mode"] == "fts"
    assert data["source_block_ids"] == ["p0_b1"]


def test_ask_decouple_legacy_backend_fts_appends_evidence_chunks(monkeypatch) -> None:
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "legacy")
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    captured: list = []

    def fake_answer(items, question, **kwargs):
        captured.append(list(items))
        return {"answer": "答", "source_block_ids": ["p0_b1", "p9_b9"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert "retrieval" not in data  # 旧路径本来就不带 retrieval，语义不变
    assert data["source_block_ids"] == ["p0_b1"]
    # legacy 后端与旧路径等价：模型上下文仍是译文
    assert captured[0][0] == ("p0_b1", "实验方法使用卷积神经网络")
    assert data["evidence"][0]["block_id"] == "p0_b1"
    assert data["evidence"][0]["legacy_block_id"] == "p0_b1"
    assert data["evidence"][0]["evidence_key"] == f"ev:{task_id}:p0_b1"
    assert data["chunks"][0]["legacy_block_id"] == "p0_b1"
    assert data["chunks"][0]["chunk_key"].startswith(
        f"chk:{task_id}:paragraph:1:1:"
    )
    assert data["chunks"][0]["legacy_task_id"] == task_id


def test_ask_decouple_legacy_backend_hybrid_maps_old_fields(monkeypatch) -> None:
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "legacy")
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_top_n", 1)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory())
    captured: list = []

    def fake_answer(items, question, **kwargs):
        captured.append(list(items))
        return {"answer": "实验方法使用卷积神经网络。", "source_block_ids": ["p0_b1"]}

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络进行图像分类",
                },
                {
                    "block_id": "p0_b2",
                    "text": "orig",
                    "translated": "结论精度达到百分之九十九",
                },
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "hybrid"
    assert data["source_block_ids"] == ["p0_b1"]
    retrieval = data["retrieval"]
    assert set(retrieval) == {
        "requested",
        "used",
        "degraded",
        "fallback_reason",
        "stages",
        "error",
    }
    assert retrieval["used"] == "hybrid_rerank"
    assert retrieval["degraded"] is False
    assert [s["name"] for s in retrieval["stages"]] == [
        "fts",
        "dense",
        "rrf",
        "rerank",
    ]
    assert "scores" not in str(retrieval)
    assert captured[0][0] == ("p0_b1", "实验方法使用卷积神经网络进行图像分类")
    assert data["evidence"][0]["legacy_block_id"] == "p0_b1"
    assert data["chunks"][0]["legacy_block_id"] == "p0_b1"
    assert data["chunks"][0]["evidence_key"] == f"ev:{task_id}:p0_b1"


def _seed_chunks_doc() -> dict[str, int]:
    with SessionLocal() as session:
        doc = Document(
            user_id=TEST_USER_ID,
            filename="chunk-doc.pdf",
            source_path="D:/fake/chunk.pdf",
            status="active",
        )
        session.add(doc)
        session.flush()
        artifact = ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="structured",
            status="ok",
            page_count=1,
            pages=[],
            structure=None,
            warnings=[],
        )
        session.add(artifact)
        session.flush()
        chunk = RetrievalChunk(
            document_id=doc.document_id,
            parse_artifact_id=artifact.parse_artifact_id,
            chunk_key=f"chk:{doc.document_id}:table:1:1:abcd1234",
            chunk_type="table",
            chunk_level="table",
            evidence_key=f"ev:{doc.document_id}:p0_b1",
            evidence_keys=[f"ev:{doc.document_id}:p0_b1"],
            table_key=f"tbl:{doc.document_id}:E.5",
            table_number="E.5",
            ordinal=1,
            page=1,
            text=f"Table body 1.771 0.374 ({CAP_E5})",
            heading_path=[],
            header_context=HEADER_E5,
            table_protected=True,
            source_locator={"document_id": doc.document_id, "block_id": "p0_b1"},
            source_channel="text-layer",
            evidence_status="unverified",
            editable=False,
            locked=False,
            revision=1,
            content_hash="x",
            index_state="fresh",
            status="active",
        )
        session.add(chunk)
        session.commit()
        return {
            "document_id": doc.document_id,
            "chunk_key": chunk.chunk_key,
        }


def test_ask_decouple_chunks_backend_with_legacy_task_id(monkeypatch) -> None:
    """旧 task 与 Document 映射后，chunks 后端也能经 /ask 返回 evidence/chunks。"""
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "chunks")
    _enable_hybrid(monkeypatch)
    seeded = _seed_chunks_doc()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="chunk-doc.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
            text_source="text-layer",
        )
        session.add(task)
        session.flush()
        doc = session.get(Document, seeded["document_id"])
        doc.legacy_task_id = task.id
        session.add(
            TaskBlock(
                task_id=task.id,
                block_id="p0_b1",
                text="orig",
                translated="实验方法使用卷积神经网络进行图像分类",
                status=BlockState.SUCCESS,
            )
        )
        session.commit()
        task_id = task.id
    with engine.begin() as conn:
        mig.ensure_decouple_fts(conn)
    captured: list = []

    def fake_answer(items, question, **kwargs):
        captured.append(list(items))
        return {
            "answer": "比值为 1.771。",
            "source_block_ids": [seeded["chunk_key"]],
        }

    monkeypatch.setattr("app.routers.ask.answer_question", fake_answer)
    with TestClient(app) as client:
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "Table E.5 中 1.771 是多少？"},
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"  # chunk 后端 W1-B1 为 FTS-only → hybrid 降级
    assert data["retrieval"]["used"] == "fts"
    # chunks 后端 W1-B1 为 FTS-only：mode=auto 时如实返回 chunk_fts（不吹成 hybrid）
    assert data["retrieval"]["degraded"] is False
    assert data["retrieval"]["fallback_reason"] is None
    assert data["source_block_ids"] == [seeded["chunk_key"]]
    assert captured[0][0][0] == seeded["chunk_key"]
    assert "【Table E.5 表体】" in captured[0][0][1]
    evidence = data["evidence"][0]
    assert evidence["block_id"] == seeded["chunk_key"]
    assert evidence["legacy_block_id"] is None
    assert evidence["chunk_key"] == seeded["chunk_key"]
    assert evidence["table_number"] == "E.5"
    assert data["chunks"][0]["chunk_type"] == "table"
    # 表号校验未绕过：引用的是 E.5 表体 → table_match
    assert data["verification"]["status"] == "table_match"


def test_ask_decouple_dual_records_compare_stage(monkeypatch) -> None:
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "dual")
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_top_n", 1)
    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed_factory())
    monkeypatch.setattr(embeddings, "rerank", _fake_rerank_factory())
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": "实验方法使用卷积神经网络。",
            "source_block_ids": ["p0_b1"],
        },
    )
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络进行图像分类",
                },
                {
                    "block_id": "p0_b2",
                    "text": "orig",
                    "translated": "结论精度达到百分之九十九",
                },
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "hybrid"
    assert data["retrieval"]["used"] == "hybrid_rerank"
    names = [s["name"] for s in data["retrieval"]["stages"]]
    assert "dual_compare" in names
    compare = next(
        s for s in data["retrieval"]["stages"] if s["name"] == "dual_compare"
    )
    assert compare["ok"] is True
    assert compare["n_in"] >= 1
    assert data["evidence"][0]["legacy_block_id"] == "p0_b1"
    assert data["chunks"][0]["legacy_block_id"] == "p0_b1"


def test_ask_decouple_error_falls_back_without_500(monkeypatch) -> None:
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "legacy")
    _enable_hybrid(monkeypatch)
    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {"answer": "答", "source_block_ids": ["p0_b1"]},
    )
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert data["source_block_ids"] == ["p0_b1"]
    assert data["retrieval"]["degraded"] is True
    assert data["retrieval"]["fallback_reason"] == "decouple_retrieval_unavailable"
    assert "evidence" not in data and "chunks" not in data


def test_ask_decouple_degraded_empty_result_falls_back(monkeypatch) -> None:
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "legacy")
    _enable_hybrid(monkeypatch)

    class _DegradedService:
        def retrieve(self, query):
            return RetrievalResult(
                requested=query.mode,
                used="legacy_fts",
                degraded=True,
                fallback_reason="legacy_adapter_error",
                error="RuntimeError",
                items=[],
            )

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: _DegradedService(),
    )
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {"answer": "答", "source_block_ids": ["p0_b1"]},
    )
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    data = res.json()
    assert data["mode"] == "fts"
    assert data["retrieval"]["degraded"] is True
    assert data["retrieval"]["fallback_reason"] == "legacy_adapter_error"
    assert data["source_block_ids"] == ["p0_b1"]


def test_ask_decouple_table_verification_not_bypassed(monkeypatch) -> None:
    """解耦路径命中含 E.6 表体但问题问 E.5：引用校验仍拒绝，不因追加字段而绕过。"""
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "legacy")
    _enable_hybrid(monkeypatch)

    class _FakeBackend:
        def retrieve(self, query):
            return RetrievalResult(
                requested=query.mode,
                used="legacy_hybrid_rerank",
                items=[
                    RetrievalHit(
                        chunk_key="chk:5:table:1:1:aaaa1111",
                        document_id=5,
                        text=CAP_E5,
                        legacy_task_id=1,
                        legacy_block_id="p21_b152",
                        evidence_key="ev:5:p21_b152",
                        table_number="E.5",
                        chunk_type="caption",
                        chunk_level="paragraph",
                        source_channel="text-layer",
                        evidence_status="unverified",
                    ),
                    RetrievalHit(
                        chunk_key="chk:5:table:1:2:bbbb2222",
                        document_id=5,
                        text=BODY_E6,
                        legacy_task_id=1,
                        legacy_block_id="p21_b9002",
                        evidence_key="ev:5:p21_b9002",
                        table_key="tbl:5:E.6",
                        table_number="E.6",
                        chunk_type="table",
                        chunk_level="table",
                        source_channel="text-layer",
                        evidence_status="unverified",
                        flags=["legacy", "table_body", "table_protected"],
                    ),
                ],
            )

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: RetrievalServiceFacade(_FakeBackend(), name="legacy"),
    )
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {
            "answer": "比值为 1.528。",
            "source_block_ids": ["p21_b152", "p21_b9002"],
        },
    )
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {"block_id": "p21_b152", "text": CAP_E5},
                {
                    "block_id": "p21_b9001",
                    "text": BODY_E5,
                    "layout": _table_layout("E.5"),
                },
                {
                    "block_id": "p21_b9002",
                    "text": BODY_E6,
                    "layout": _table_layout("E.6"),
                },
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask",
            json={"question": "Table E.5 中 1.771 是多少？"},
        )
    assert res.status_code == 200
    data = res.json()
    assert data["verification"]["status"] == "table_mismatch"
    assert data["source_block_ids"] == []
    assert "引用校验未通过" in data["answer"]
    assert data["evidence"]  # 检索命中仍如实附带（不改变校验结论）


def test_ask_decouple_facade_chunks_uses_retrieval_service(monkeypatch) -> None:
    """直接验证 facade 选型在 ask 路径生效：chunks 后端被调用并追加字段。"""
    _small_context(monkeypatch)
    _enable_decouple(monkeypatch, "legacy")
    monkeypatch.setattr(settings, "docwise_stage1_hybrid_retrieval", False)
    calls: list = []

    class _FakeBackend:
        def retrieve(self, query):
            calls.append(query)
            return RetrievalResult(
                requested=query.mode,
                used="legacy_fts",
                items=[
                    RetrievalHit(
                        chunk_key="chk:9:paragraph:1:1:abcd1234",
                        document_id=9,
                        text="fake hit",
                        legacy_block_id="p0_b1",
                        legacy_task_id=1,
                        evidence_key="ev:9:p0_b1",
                    )
                ],
            )

    monkeypatch.setattr(
        "app.decouple.retrieval_service.get_retrieval_service",
        lambda: RetrievalServiceFacade(_FakeBackend(), name="legacy"),
    )
    monkeypatch.setattr(
        "app.routers.ask.answer_question",
        lambda items, q, **kwargs: {"answer": "答", "source_block_ids": ["p0_b1"]},
    )
    with TestClient(app) as client:
        task_id = _make_task(
            [
                {
                    "block_id": "p0_b1",
                    "text": "orig",
                    "translated": "实验方法使用卷积神经网络",
                }
            ]
        )
        res = client.post(
            f"/api/tasks/{task_id}/ask", json={"question": "实验方法是什么"}
        )
    assert res.status_code == 200
    assert calls and calls[0].document_ids == [task_id]
    assert calls[0].mode == "fts"
    assert res.json()["evidence"][0]["chunk_key"] == "chk:9:paragraph:1:1:abcd1234"
