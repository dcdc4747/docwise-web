"""MCP 未知参数拒绝测试（契约 §6.2）。

阶段0 发现：自动推导 schema 的 `MCPServer` 会丢 `additionalProperties: false`，
未知参数被静默接受。生产适配层必须用 `ToolSpec.parameters` 原样校验，
未知参数 / 缺必填 / 越界 / 类型错 / 冒充 user_id 一律明确拒绝（isError=true）。
"""

from __future__ import annotations

import asyncio
import json

import pytest
from helpers import TEST_USER_ID

from app.db import SessionLocal, ensure_fts
from app.engine import BlockState
from app.mcp.adapter import McpAdapter
from app.mcp.policy import McpIdentity
from app.models import Task, TaskBlock


@pytest.fixture(autouse=True)
def _fts_ready(_reset_db):
    """真实 search_blocks 依赖 FTS5 虚表；测试库建表后补建一次。"""
    ensure_fts()
    yield


def _adapter() -> McpAdapter:
    return McpAdapter(
        identity=McpIdentity(user_id=TEST_USER_ID),
        db_session_factory=SessionLocal,
    )


def _call(adapter: McpAdapter, name: str, args: dict):
    return asyncio.run(adapter.call_tool(name, args))


def _text(res) -> str:
    return res.content[0].text


def test_unknown_argument_is_rejected_not_silently_accepted() -> None:
    adapter = _adapter()
    res = _call(adapter, "search_library", {"query": "方法", "bogus": 123})
    assert res.is_error is True
    text = _text(res)
    assert "参数校验失败" in text
    assert "Additional properties are not allowed" in text
    assert "bogus" in text


def test_unknown_argument_on_read_blocks_is_rejected() -> None:
    adapter = _adapter()
    res = _call(adapter, "read_blocks", {"task_id": 1, "block_ids": ["p0_b1"], "x": 1})
    assert res.is_error is True
    assert "Additional properties" in _text(res)


def test_missing_required_field_is_rejected() -> None:
    adapter = _adapter()
    res = _call(adapter, "search_library", {})
    assert res.is_error is True
    assert "query" in _text(res)


def test_out_of_range_and_wrong_type_are_rejected() -> None:
    adapter = _adapter()
    too_big = _call(adapter, "search_library", {"query": "方法", "limit": 99})
    assert too_big.is_error is True
    assert "maximum" in _text(too_big)

    wrong_type = _call(adapter, "search_library", {"query": "方法", "limit": "abc"})
    assert wrong_type.is_error is True
    assert "参数校验失败" in _text(wrong_type)

    wrong_ids = _call(adapter, "read_blocks", {"task_id": 1, "block_ids": "p0_b1"})
    assert wrong_ids.is_error is True
    assert "参数校验失败" in _text(wrong_ids)


def test_user_id_in_arguments_is_rejected() -> None:
    adapter = _adapter()
    res = _call(adapter, "search_library", {"query": "方法", "user_id": 2})
    assert res.is_error is True
    assert "user_id" in _text(res)
    assert "服务端注入" in _text(res)


def test_valid_call_returns_structured_json() -> None:
    with SessionLocal() as session:
        task = Task(user_id=TEST_USER_ID, filename="mcp.pdf", status="completed")
        session.add(task)
        session.flush()
        session.add(
            TaskBlock(
                task_id=task.id,
                block_id="p0_b1",
                text="The method uses a convolutional network.",
                status=BlockState.SUCCESS,
                translated="该方法使用卷积网络。",
            )
        )
        session.commit()
        task_id = task.id

    adapter = _adapter()
    res = _call(adapter, "search_library", {"query": "卷积网络", "task_id": task_id})
    assert res.is_error is False
    payload = json.loads(_text(res))
    assert set(payload) == {"data", "note", "summary", "truncated"}
    assert payload["truncated"] is False
    assert len(payload["data"]) == 1
    assert payload["data"][0]["block_id"] == "p0_b1"


def test_unexpected_arguments_do_not_reach_handler() -> None:
    """校验失败时 handler 一次都不该被调用。"""
    adapter = _adapter()
    calls: list = []
    spec = adapter.specs["search_library"]

    def boom(ctx, args):
        calls.append(args)
        raise AssertionError("handler 不应被调用")

    from dataclasses import replace

    adapter.specs["search_library"] = replace(spec, handler=boom)
    res = _call(adapter, "search_library", {"query": "x", "extra": True})
    assert res.is_error is True
    assert calls == []
