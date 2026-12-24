"""MCP 策略 / 审计 / 截断 / 超时 / 异常隔离 / stdio 协议纯净测试。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from helpers import TEST_USER_ID

from app.agent.contracts import ToolResult
from app.db import SessionLocal, ensure_fts
from app.engine import BlockState
from app.mcp import audit, policy
from app.mcp.adapter import McpAdapter, serialize_result
from app.mcp.policy import (
    DEFAULT_ALLOWED_TOOLS,
    McpIdentity,
    identity_from_env,
    normalize_allowed_tools,
    parse_allowed_tools,
)
from app.models import Task, TaskBlock

BACKEND_DIR = Path(__file__).resolve().parents[1]
RUN_SERVER = BACKEND_DIR / "scripts" / "run_mcp_server.py"


@pytest.fixture(autouse=True)
def _fts_ready(_reset_db):
    """真实 search_blocks 依赖 FTS5 虚表；测试库建表后补建一次。"""
    ensure_fts()
    yield


def _adapter(**kwargs) -> McpAdapter:
    kwargs.setdefault("identity", McpIdentity(user_id=TEST_USER_ID))
    kwargs.setdefault("db_session_factory", SessionLocal)
    return McpAdapter(**kwargs)


def _call(adapter: McpAdapter, name: str, args: dict):
    return asyncio.run(adapter.call_tool(name, args))


def _seed() -> int:
    with SessionLocal() as session:
        task = Task(user_id=TEST_USER_ID, filename="audit.pdf", status="completed")
        session.add(task)
        session.flush()
        session.add(
            TaskBlock(
                task_id=task.id,
                block_id="p0_b1",
                text="Chiral dynamics paragraph.",
                status=BlockState.SUCCESS,
                translated="手性动力学段落。",
            )
        )
        session.commit()
        return task.id


# ---- 白名单策略 ----


def test_parse_allowed_tools_defaults_and_narrows(monkeypatch) -> None:
    monkeypatch.delenv(policy.ENV_ALLOWED_TOOLS, raising=False)
    assert parse_allowed_tools(None) == DEFAULT_ALLOWED_TOOLS
    assert parse_allowed_tools("search_library") == ("search_library",)
    assert parse_allowed_tools("search_library, search_library") == ("search_library",)
    # 写工具/未知工具不能扩容；全是非法项时回退默认只读白名单
    assert parse_allowed_tools("memory_write,format") == DEFAULT_ALLOWED_TOOLS
    assert normalize_allowed_tools(["read_blocks", "format"]) == ("read_blocks",)


def test_parse_allowed_tools_reads_env(monkeypatch) -> None:
    monkeypatch.setenv(policy.ENV_ALLOWED_TOOLS, "read_blocks")
    assert parse_allowed_tools(None) == ("read_blocks",)
    monkeypatch.setenv(policy.ENV_ALLOWED_TOOLS, "memory_write")
    assert parse_allowed_tools(None) == DEFAULT_ALLOWED_TOOLS


def test_identity_from_env_requires_user_id() -> None:
    with pytest.raises(ValueError, match="DOCWISE_STAGE1_MCP_USER_ID"):
        identity_from_env({})
    with pytest.raises(ValueError, match="正整数"):
        identity_from_env({policy.ENV_USER_ID: "abc"})
    with pytest.raises(ValueError, match="正整数"):
        identity_from_env({policy.ENV_USER_ID: "0"})


def test_identity_from_env_filters_scope_keys() -> None:
    identity = identity_from_env(
        {
            policy.ENV_USER_ID: "7",
            policy.ENV_SCOPE: '{"task_id": 28, "draft_id": "d1", "admin": true}',
        }
    )
    assert identity.user_id == 7
    assert identity.scope == {"task_id": 28, "draft_id": "d1"}
    with pytest.raises(ValueError, match="JSON"):
        identity_from_env({policy.ENV_USER_ID: "7", policy.ENV_SCOPE: "[1,2]"})


# ---- 审计日志：记元信息，不记参数值 ----


def test_audit_logs_metadata_without_argument_values(caplog) -> None:
    secret_query = "绝密检索词_SECRET_QUERY_123"
    adapter = _adapter(session_id="audit-sess")
    with caplog.at_level(logging.INFO, logger=audit.LOGGER_NAME):
        res = _call(adapter, "search_library", {"query": secret_query})
    assert res.is_error is False
    records = [r for r in caplog.records if r.name == audit.LOGGER_NAME]
    assert len(records) == 1
    message = records[0].getMessage()
    assert "mcp_call" in message
    assert "audit-sess" in message
    assert "tool=search_library" in message
    assert "arg_keys=query" in message
    assert "ok=True" in message
    assert secret_query not in message
    assert secret_query not in caplog.text


def test_audit_logs_error_code_for_rejections(caplog) -> None:
    adapter = _adapter(session_id="audit-err")
    with caplog.at_level(logging.INFO, logger=audit.LOGGER_NAME):
        _call(adapter, "search_library", {"query": "x", "bogus": "value_not_logged"})
        _call(adapter, "no_such_tool", {})
    messages = [r.getMessage() for r in caplog.records if r.name == audit.LOGGER_NAME]
    assert any("error_code=validation_error" in m for m in messages)
    assert any("error_code=unknown_tool" in m for m in messages)
    assert "value_not_logged" not in caplog.text


def test_audit_log_call_returns_record() -> None:
    logger = logging.getLogger("test.mcp.audit.sink")
    record = audit.log_call(
        session_id="s",
        user_id=3,
        tool="read_blocks",
        ok=True,
        ms=1.234,
        arg_keys=["task_id", "block_ids"],
        truncated=True,
        result_chars=99,
        logger=logger,
    )
    assert record["event"] == "mcp_call"
    assert record["arg_keys"] == ["block_ids", "task_id"]
    assert record["truncated"] is True
    assert record["result_chars"] == 99
    assert record["ms"] == 1.23


# ---- 结构化截断 ----


def test_serialize_result_not_truncated_when_small() -> None:
    text, truncated = serialize_result(ToolResult(data=[{"a": 1}], note="n"), 4000)
    assert truncated is False
    payload = json.loads(text)
    assert payload == {
        "data": [{"a": 1}],
        "note": "n",
        "summary": "",
        "truncated": False,
    }


def test_serialize_result_truncates_list_structurally() -> None:
    data = [{"block_id": f"p0_b{i}", "text": "字" * 120} for i in range(30)]
    result = ToolResult(data=data, note="n", summary="s")
    text, truncated = serialize_result(result, 500)
    assert truncated is True
    assert len(text) <= 500
    payload = json.loads(text)  # 必须是合法 JSON，不能从中间切断
    assert payload["truncated"] is True
    assert isinstance(payload["data"], list)
    assert 0 < len(payload["data"]) < len(data)
    assert "保留前" in payload["note"]


def test_serialize_result_shrinks_oversized_strings() -> None:
    text, truncated = serialize_result(
        ToolResult(data={"text": "字" * 5000}, note="n", summary="s"), 400
    )
    assert truncated is True
    assert len(text) <= 400
    payload = json.loads(text)
    assert payload["truncated"] is True
    assert payload["data"]["text"].endswith("…")


def test_adapter_structured_truncation_keeps_json_valid() -> None:
    adapter = _adapter(max_result_chars=320)
    spec = adapter.specs["search_library"]
    adapter.specs["search_library"] = replace(
        spec,
        handler=lambda ctx, args: ToolResult(
            data=[{"block_id": f"b{i}", "text": "内容" * 100} for i in range(20)],
            note="",
        ),
    )
    res = _call(adapter, "search_library", {"query": "x"})
    assert res.is_error is False
    text = res.content[0].text
    assert len(text) <= 320
    payload = json.loads(text)
    assert payload["truncated"] is True


# ---- 超时 / 异常隔离 ----


def test_handler_timeout_returns_readable_error() -> None:
    adapter = _adapter(timeout_ms=30)
    spec = adapter.specs["search_library"]

    def slow(ctx, args):
        time.sleep(0.4)
        return ToolResult(data=[], note="too late")

    adapter.specs["search_library"] = replace(spec, handler=slow)
    res = _call(adapter, "search_library", {"query": "x"})
    assert res.is_error is True
    text = res.content[0].text
    assert "超时" in text
    assert "秒" in text


def test_handler_exception_is_isolated_and_not_leaked() -> None:
    adapter = _adapter()
    spec = adapter.specs["search_library"]

    def boom(ctx, args):
        raise RuntimeError(
            "SELECT * FROM users WHERE key='sk-secret' at C:\\Users\\bob"
        )

    adapter.specs["search_library"] = replace(spec, handler=boom)
    res = _call(adapter, "search_library", {"query": "x"})
    assert res.is_error is True
    text = res.content[0].text
    assert "工具执行失败" in text
    for leaked in ("SELECT", "sk-secret", "Users", "RuntimeError", "Traceback"):
        assert leaked not in text


# ---- stdio 协议纯净 + 真实客户端端到端 ----


def _stdio_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env.pop(policy.ENV_ALLOWED_TOOLS, None)
    env.update(
        {
            "DOCWISE_STAGE1_MCP": "true",
            policy.ENV_USER_ID: str(TEST_USER_ID),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    if extra:
        env.update(extra)
    return env


def test_server_script_refuses_to_start_when_disabled() -> None:
    env = os.environ.copy()
    env["DOCWISE_STAGE1_MCP"] = "false"
    proc = subprocess.run(
        [sys.executable, str(RUN_SERVER)],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(BACKEND_DIR),
        timeout=60,
    )
    assert proc.returncode == 2
    assert "未启用" in proc.stderr
    assert proc.stdout == ""


def test_stdio_client_lists_and_calls_tools_with_pure_stdout() -> None:
    """用官方 MCP stdio 客户端连真实子进程：能 initialize/list_tools/call_tool，
    说明 stdout 没有被日志污染；未知参数被拒绝、正常调用返回合法 JSON。"""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    task_id = _seed()
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(RUN_SERVER)],
        env=_stdio_env(),
        cwd=str(BACKEND_DIR),
    )

    async def scenario():
        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listed = await session.list_tools()
                names = [tool.name for tool in listed.tools]
                schemas = {tool.name: tool.input_schema for tool in listed.tools}

                bad = await session.call_tool(
                    "search_library", {"query": "手性", "bogus": 1}
                )
                good = await session.call_tool(
                    "search_library", {"query": "手性", "task_id": task_id}
                )
                return names, schemas, bad, good

    names, schemas, bad, good = asyncio.run(scenario())
    assert names == list(DEFAULT_ALLOWED_TOOLS)
    assert schemas["search_library"]["additionalProperties"] is False
    assert bad.is_error is True
    assert "Additional properties" in bad.content[0].text
    assert good.is_error is False
    payload = json.loads(good.content[0].text)
    assert payload["data"][0]["block_id"] == "p0_b1"
    assert payload["truncated"] is False
