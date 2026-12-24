"""MCP 调用审计：只记元信息，**绝不记参数值 / 结果原文 / 密钥**。

记录字段：`session_id`、`user_id`、`tool`、`ok`、`ms`、`arg_keys`（只记键名）、
`error_code`、`truncated`、`result_chars`。参数值（可能是用户问题/文献片段）不入日志。
"""

from __future__ import annotations

import logging
from typing import Any

from ..logging_setup import get_logger

LOGGER_NAME = "app.mcp.audit"
_MAX_ARG_KEYS = 20

# 审计日志走独立 logger；由调用方/入口挂到 stderr，避免污染 stdio 的 stdout。
_logger = get_logger(LOGGER_NAME)


def log_call(
    *,
    session_id: str,
    user_id: int,
    tool: str,
    ok: bool,
    ms: float,
    arg_keys: list[str] | None = None,
    error_code: str | None = None,
    truncated: bool = False,
    result_chars: int | None = None,
    logger: logging.Logger | None = None,
) -> dict[str, Any]:
    """记一条 MCP 调用审计；返回结构化记录（便于测试断言）。"""
    keys = sorted({str(k) for k in (arg_keys or [])})[:_MAX_ARG_KEYS]
    record: dict[str, Any] = {
        "event": "mcp_call",
        "session_id": str(session_id),
        "user_id": int(user_id),
        "tool": str(tool),
        "ok": bool(ok),
        "ms": round(float(ms), 2),
        "arg_keys": keys,
        "error_code": error_code or "",
        "truncated": bool(truncated),
    }
    if result_chars is not None:
        record["result_chars"] = int(result_chars)
    (logger or _logger).info(
        "mcp_call session=%s user=%s tool=%s ok=%s ms=%.2f arg_keys=%s "
        "error_code=%s truncated=%s",
        record["session_id"],
        record["user_id"],
        record["tool"],
        record["ok"],
        record["ms"],
        ",".join(keys) or "-",
        record["error_code"] or "-",
        record["truncated"],
    )
    return record
