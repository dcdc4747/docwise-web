"""MCP 工具 schema 契约测试（契约 §6.1 / §6.2）。

盯三件事：
1. `list_tools` 的 `inputSchema` 与 `ToolSpec.parameters` **逐字段相等（0 diff）**，
   `additionalProperties: false` 不丢；
2. 只读白名单内的工具都在，写工具（memory_write / format 等）永不出现；
3. 开关默认 false（`is_enabled()` 读 `settings.docwise_stage1_mcp`）。
"""

from __future__ import annotations

import asyncio
from dataclasses import replace

from helpers import TEST_USER_ID

from app.agent.contracts import ToolResult
from app.config import settings
from app.mcp.adapter import McpAdapter, is_enabled
from app.mcp.policy import (
    DEFAULT_ALLOWED_TOOLS,
    READONLY_SAFE_TOOLS,
    McpIdentity,
    load_specs,
)


def _adapter(**kwargs) -> McpAdapter:
    return McpAdapter(identity=McpIdentity(user_id=TEST_USER_ID), **kwargs)


def test_input_schema_is_exact_copy_of_toolspec_parameters() -> None:
    adapter = _adapter()
    listed = adapter.list_tools_result()
    names = [tool.name for tool in listed.tools]
    assert names == list(DEFAULT_ALLOWED_TOOLS)

    specs = load_specs(DEFAULT_ALLOWED_TOOLS)
    for tool in listed.tools:
        original = specs[tool.name].parameters
        assert tool.input_schema == original, f"{tool.name} schema 与 ToolSpec 不一致"
        assert tool.input_schema["additionalProperties"] is False
        assert tool.description == specs[tool.name].description


def test_schema_diff_is_zero_against_source_toolspec() -> None:
    """显式逐字段核对（防止以后有人换成 MCPServer 自动推导）。"""
    adapter = _adapter()
    by_name = {tool.name: tool for tool in adapter.list_tools_result().tools}
    for name in DEFAULT_ALLOWED_TOOLS:
        mcp_schema = by_name[name].input_schema
        original = adapter.specs[name].parameters
        assert mcp_schema["type"] == original["type"]
        assert mcp_schema["properties"] == original["properties"]
        assert mcp_schema["required"] == original["required"]
        assert mcp_schema["additionalProperties"] == original["additionalProperties"]
        assert set(mcp_schema) == set(original)


def test_annotations_mark_tools_read_only() -> None:
    adapter = _adapter()
    for tool in adapter.list_tools_result().tools:
        ann = tool.annotations
        assert ann is not None
        assert ann.read_only_hint is True
        assert ann.destructive_hint is False
        assert ann.open_world_hint is False


def test_write_tools_are_never_exposed() -> None:
    # 即使把写工具塞进环境变量/白名单参数，也只能被过滤掉，不能扩容
    adapter = _adapter(allowed_tools=["search_library", "memory_write", "format"])
    names = [tool.name for tool in adapter.list_tools_result().tools]
    assert names == ["search_library"]
    assert "memory_write" not in READONLY_SAFE_TOOLS
    assert "format" not in READONLY_SAFE_TOOLS

    only_write = _adapter(allowed_tools=["memory_write", "format"])
    names2 = [tool.name for tool in only_write.list_tools_result().tools]
    assert "memory_write" not in names2
    assert "format" not in names2
    assert names2 == list(DEFAULT_ALLOWED_TOOLS)


def test_unknown_tool_name_returns_error() -> None:
    adapter = _adapter()
    res = asyncio.run(adapter.call_tool("memory_write", {"content": "x"}))
    assert res.is_error is True
    text = res.content[0].text
    assert "未知工具" in text
    assert "memory_write" in text


def test_is_enabled_follows_stage1_switch(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_mcp", False)
    assert is_enabled() is False
    monkeypatch.setattr(settings, "docwise_stage1_mcp", True)
    assert is_enabled() is True


def test_spec_max_result_chars_is_respected_by_default() -> None:
    adapter = _adapter()
    spec = adapter.specs["search_library"]
    assert spec.max_result_chars > 0
    # 替换 handler 制造超长结果，验证默认上限生效且输出仍是合法 JSON
    big = replace(
        spec,
        handler=lambda ctx, args: ToolResult(
            data=[{"block_id": f"p0_b{i}", "text": "字" * 200} for i in range(50)],
            note="",
        ),
    )
    adapter.specs["search_library"] = big
    res = asyncio.run(adapter.call_tool("search_library", {"query": "测试"}))
    assert res.is_error is False
    text = res.content[0].text
    assert len(text) <= spec.max_result_chars
    import json

    payload = json.loads(text)
    assert payload["truncated"] is True
