"""W3-D1：/api/agent/chat* 可选追加字段（retrieval/evidence/chunks）测试。"""

from __future__ import annotations

import asyncio
import json

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.agent import runtime
from app.agent.scenes.read_ask import SCENE as READ_SCENE
from app.config import settings
from app.db import SessionLocal, ensure_fts
from app.decouple.adapters import agent_adapter
from app.main import app
from app.models import Task, TaskBlock

client = TestClient(app)


def _seed_task() -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="chem_arXiv.pdf",
            status="completed",
            source_lang="en",
            target_lang="zh",
        )
        session.add(task)
        session.flush()
        session.add(
            TaskBlock(
                task_id=task.id,
                block_id="p0_b3",
                text="the chiral measures are conserved",
                translated="手性度量是守恒的",
            )
        )
        session.commit()
        return task.id


def _cfg() -> runtime.LLMConfig:
    return runtime.LLMConfig(
        base_url="http://127.0.0.1:1/v1", api_key="x", model="m"
    )


def _script():
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import AgentInfo

    def script(messages, info: AgentInfo):
        del info
        tool_calls = [
            part
            for message in messages
            for part in message.parts
            if isinstance(part, ToolCallPart)
        ]
        if not tool_calls:
            return ModelResponse(
                parts=[ToolCallPart("search_library", {"query": "手性", "limit": 2})]
            )
        return ModelResponse(
            parts=[
                TextPart(
                    '{"answer":"库里有两篇讲手性的文献。",'
                    '"source_block_ids":["p0_b3","p9_b99"]}'
                )
            ]
        )

    return script


def _run(task_id: int):
    from pydantic_ai.models.function import FunctionModel

    return asyncio.run(
        runtime.run_scene(
            READ_SCENE,
            "我库里有哪些讲手性的文献？",
            user_id=TEST_USER_ID,
            scope={"task_id": task_id},
            cfg=_cfg(),
            model=FunctionModel(_script()),
        )
    )


def test_agent_chat_disabled_keeps_old_payload(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    task_id = _seed_task()
    result = _run(task_id)
    assert result["sources"] == ["p0_b3"]
    assert "p9_b99" in result["dropped_sources"]
    assert "retrieval" not in result
    assert "evidence" not in result
    assert "chunks" not in result


def test_agent_chat_enabled_appends_optional_fields(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "legacy")
    task_id = _seed_task()
    result = _run(task_id)
    assert result["sources"] == ["p0_b3"]
    retrieval = result["retrieval"]
    assert set(retrieval) == {
        "requested",
        "used",
        "degraded",
        "fallback_reason",
        "stages",
        "error",
    }
    assert retrieval["used"] == "fts"
    assert retrieval["degraded"] is False
    assert result["evidence"]
    row = result["evidence"][0]
    assert row["block_id"] == "p0_b3"
    assert row["legacy_block_id"] == "p0_b3"
    assert row["evidence_key"] == f"ev:{task_id}:p0_b3"
    chunk = result["chunks"][0]
    assert chunk["legacy_block_id"] == "p0_b3"
    assert chunk["chunk_key"].startswith(f"chk:{task_id}:paragraph:1:1:")
    assert "scores" not in chunk


def test_agent_chat_router_appends_optional_fields(monkeypatch) -> None:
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
            "usage": {"requests": 1, "tool_calls": 1},
            "retrieval": {
                "requested": "auto",
                "used": "fts",
                "degraded": False,
                "fallback_reason": None,
                "stages": [],
                "error": None,
            },
            "evidence": [{"block_id": "p0_b3", "legacy_block_id": "p0_b3"}],
            "chunks": [{"chunk_key": "chk:1:paragraph:1:1:abcd1234"}],
        }

    monkeypatch.setattr(runtime, "run_scene", fake_run_scene)
    monkeypatch.setattr(settings, "deepseek_api_key", "sk-test")
    resp = client.post(
        "/api/agent/chat", json={"scene": "read_ask", "question": "库里有什么"}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["answer"] == "答"
    assert data["sources"] == ["p0_b3"]
    assert data["retrieval"]["used"] == "fts"
    assert data["evidence"][0]["legacy_block_id"] == "p0_b3"
    assert data["chunks"][0]["chunk_key"].startswith("chk:1:")


def test_agent_chat_stream_router_appends_optional_fields(monkeypatch) -> None:
    async def fake_stream(scene, question, *, user_id, scope, cfg, model=None):
        del scene, question, user_id, scope, cfg, model
        yield {"type": "start", "scene": "read_ask", "model": "m"}
        yield {
            "type": "final",
            "answer": "答",
            "sources": ["p0_b3"],
            "dropped_sources": [],
            "steps": [],
            "usage": {"requests": 1, "tool_calls": 1},
            "retrieval": {
                "requested": "auto",
                "used": "fts",
                "degraded": False,
                "fallback_reason": None,
                "stages": [],
                "error": None,
            },
            "evidence": [{"block_id": "p0_b3", "legacy_block_id": "p0_b3"}],
            "chunks": [{"chunk_key": "chk:1:paragraph:1:1:abcd1234"}],
        }

    monkeypatch.setattr(runtime, "stream_scene", fake_stream)
    monkeypatch.setattr(settings, "deepseek_api_key", "sk-test")
    resp = client.post(
        "/api/agent/chat/stream",
        json={"scene": "read_ask", "question": "库里有什么"},
    )
    assert resp.status_code == 200, resp.text
    frames = [
        json.loads(line[len("data: ") :])
        for line in resp.text.splitlines()
        if line.startswith("data: ")
    ]
    final = frames[-1]
    assert final["type"] == "final"
    assert final["sources"] == ["p0_b3"]
    assert final["evidence"][0]["legacy_block_id"] == "p0_b3"
    assert final["chunks"][0]["chunk_key"].startswith("chk:1:")


def test_decouple_payload_collects_results_and_chunks(monkeypatch) -> None:
    """收集器把真实检索结果与块视图合并成可选字段（无结果时不伪造 retrieval）。"""
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    task_id = _seed_task()
    with agent_adapter.collect_retrieval_results() as bucket:
        hits = agent_adapter.search_library(
            user_id=TEST_USER_ID, query="手性", limit=2
        )
        blocks = agent_adapter.document_blocks(
            user_id=TEST_USER_ID, task_id=task_id
        )
    assert hits and blocks
    payload = runtime._decouple_payload(bucket)
    assert payload["retrieval"]["used"] == "fts"
    assert payload["evidence"]
    assert payload["chunks"]
    keys = [row["chunk_key"] for row in payload["chunks"]]
    assert len(keys) == len(set(keys))  # 去重
    assert runtime._decouple_payload({"results": [], "chunks": []}) == {}

    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    assert runtime._decouple_payload(bucket) == {}
