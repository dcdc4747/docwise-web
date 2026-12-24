"""MCP 生产只读适配层（mcp 2.x 低层 Server）。

对外入口：
- `is_enabled()`：开关 `DOCWISE_STAGE1_MCP`（默认 false）。
- `McpAdapter`：低层 Server 包装（schema 1:1 透传、严格参数校验、只读白名单、
  会话预算隔离、超时/异常隔离、结构化截断、审计）。
- `build_server(...)` / `run_stdio(...)`：构建与 stdio 运行。

边界（见 docs/stage1/stage1_contract.md §6）：
- 不改 `agent/contracts.py` / `registry.py` / `runtime.py` / 现有 routers；
- 只复用只读 `ToolSpec`，写工具永不暴露；
- `user_id` 只由服务端配置注入，工具参数不接受 `user_id`；
- MCP 工具结果只是工具输出，不等同于已核验知识库证据。
"""

from __future__ import annotations

from .adapter import (
    DEFAULT_CALL_TIMEOUT_MS,
    McpAdapter,
    build_server,
    invoke_spec,
    is_enabled,
    run_stdio,
    serialize_result,
)

__all__ = [
    "DEFAULT_CALL_TIMEOUT_MS",
    "McpAdapter",
    "build_server",
    "invoke_spec",
    "is_enabled",
    "run_stdio",
    "serialize_result",
]
