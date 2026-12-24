"""DocWise MCP 只读服务入口（stdio 本地单用户）。

启动前必须由服务端配置绑定身份（不是客户端传参）：
- `DOCWISE_STAGE1_MCP=true`            总开关（默认 false，关闭时拒绝启动，退出码 2）
- `DOCWISE_STAGE1_MCP_USER_ID=<正整数>` 必填：服务端注入的用户
- `DOCWISE_STAGE1_MCP_SCOPE={"task_id": 28}`  可选：只读上下文（白名单键）
- `DOCWISE_STAGE1_MCP_ALLOWED_TOOLS=search_library,read_blocks`  可选：只能收窄

⚠️ stdout 专用于 MCP JSON-RPC 协议；本脚本的日志与错误一律走 stderr。
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402
from app.mcp.adapter import McpAdapter, run_stdio  # noqa: E402
from app.mcp.policy import identity_from_env  # noqa: E402

_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"


def _stderr_logging() -> None:
    """只往 stderr 挂日志，确保 stdout 纯净（不调 setup_logging 以免污染 stdout）。"""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
    handler._docwise_mcp = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    if not any(getattr(h, "_docwise_mcp", False) for h in root.handlers):
        root.addHandler(handler)
    root.setLevel(logging.INFO)


def main() -> int:
    if not settings.docwise_stage1_mcp:
        print(
            "MCP 未启用：请设置 DOCWISE_STAGE1_MCP=true 后重试。",
            file=sys.stderr,
        )
        return 2
    _stderr_logging()
    try:
        identity = identity_from_env()
    except ValueError as exc:
        print(f"MCP 启动失败：{exc}", file=sys.stderr)
        return 2
    adapter = McpAdapter(identity=identity)
    try:
        asyncio.run(run_stdio(adapter))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
