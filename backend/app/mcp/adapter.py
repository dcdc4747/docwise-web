"""生产 MCP 只读适配层（mcp 2.x 低层 Server）。

关键设计（对应契约 §6 与阶段0 0.7 报告）：
- **schema 1:1**：`on_list_tools` 直接返回 `ToolSpec.parameters`，不做函数签名反推，
  `additionalProperties: false` 等字段不丢。
- **严格校验**：用 `jsonschema` 按原 schema 校验参数；未知参数/越界/类型错 → `isError`。
- **只读白名单**：只暴露 `policy.READONLY_SAFE_TOOLS` 内的工具；写工具永不出现。
- **身份隔离**：`user_id`/`scope` 由服务端配置注入，参数里带 `user_id` 直接拒绝。
- **会话预算隔离**：每个适配器实例有独立 `session_id`，通过 `ToolContext.scope`
  传给 `ReadBudget`，不同会话/并发调用互不串扰。
- **超时与异常隔离**：单次调用超时（`asyncio.wait_for`），异常只回中文可读错误，
  不暴露 SQL/栈/路径/Key。
- **结构化截断**：超 `max_result_chars` 时按条/字段收缩 `data`，始终输出合法 JSON
  并置 `truncated=true`。
- **审计**：`audit.log_call` 只记元信息，不记参数值。
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import mcp.types as mcp_types
from jsonschema import Draft202012Validator
from mcp.server.lowlevel import Server

from ..agent.contracts import ToolResult, ToolSpec
from ..config import settings
from ..db import SessionLocal
from ..logging_setup import get_logger
from . import audit, policy
from .policy import McpIdentity

logger = get_logger(__name__)

#: 默认单次调用超时（毫秒）；可被适配器 `timeout_ms` 或 ToolSpec.timeout_ms 覆盖
DEFAULT_CALL_TIMEOUT_MS = 20_000

READ_ONLY_ANNOTATIONS = mcp_types.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

_ERROR_TEXTS = {
    "unknown_tool": "未知工具或不在只读白名单内：{tool}",
    "forbidden_arg": "参数校验失败：不接受 user_id（用户身份由服务端注入）",
    "validation": "参数校验失败：{detail}",
    "timeout": "工具执行超时（{seconds:g} 秒），已中止本次调用",
    "handler": "工具执行失败（内部错误已隔离），请检查参数或稍后重试",
}


def is_enabled() -> bool:
    """MCP 总开关（`DOCWISE_STAGE1_MCP`，默认 false）。"""
    return bool(getattr(settings, "docwise_stage1_mcp", False))


def _error_result(message: str) -> mcp_types.CallToolResult:
    return mcp_types.CallToolResult(
        content=[mcp_types.TextContent(text=message)], is_error=True
    )


def _ok_result(text: str) -> mcp_types.CallToolResult:
    return mcp_types.CallToolResult(
        content=[mcp_types.TextContent(text=text)], is_error=False
    )


def _dumps(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _shrink_strings(value: Any, limit: int) -> Any:
    """把超长字符串字段截短（保持 JSON 结构合法）。"""
    if isinstance(value, str):
        if len(value) <= limit:
            return value
        if limit <= 0:
            return "…"
        return value[:limit] + "…"
    if isinstance(value, list):
        return [_shrink_strings(item, limit) for item in value]
    if isinstance(value, dict):
        return {key: _shrink_strings(item, limit) for key, item in value.items()}
    return value


def serialize_result(
    result: ToolResult, max_result_chars: int | None = None
) -> tuple[str, bool]:
    """ToolResult → JSON 文本（`{data, note, summary, truncated}`）。

    超过 `max_result_chars` 时做**结构化截断**：优先按条保留 `data` 列表前缀，
    其次收缩字符串字段，最后回退最小合法 JSON；任何情况下输出都是合法 JSON。
    返回 `(text, truncated)`。
    """
    max_chars = int(max_result_chars or 4000)
    if max_chars < 1:
        max_chars = 1
    base = {
        "data": result.data,
        "note": result.note,
        "summary": result.summary,
        "truncated": False,
    }
    text = _dumps(base)
    if len(text) <= max_chars:
        return text, False

    note = result.note
    summary = result.summary
    data = result.data
    suffix = "结果过长，已截断"

    # 1) data 是列表：二分找最多能留下的条数
    if isinstance(data, list) and data:
        lo, hi = 0, len(data)
        best: tuple[int, str] | None = None
        while lo <= hi:
            mid = (lo + hi) // 2
            payload = {
                "data": data[:mid],
                "note": note,
                "summary": summary,
                "truncated": True,
            }
            candidate = _dumps(payload)
            if len(candidate) <= max_chars:
                best = (mid, candidate)
                lo = mid + 1
            else:
                hi = mid - 1
        if best is not None and best[0] > 0:
            kept = best[0]
            prefix = f"{note}；" if note else ""
            note2 = f"{prefix}{suffix}（保留前 {kept}/{len(data)} 条）"
            payload = {
                "data": data[:kept],
                "note": note2,
                "summary": summary,
                "truncated": True,
            }
            candidate = _dumps(payload)
            if len(candidate) <= max_chars:
                return candidate, True
        data = []

    # 2) 非列表 / 列表留不下任何一条：逐级收缩字符串
    for limit in (2000, 800, 300, 120, 40, 12, 0):
        note2 = (note + "；" if note else "") + suffix
        payload = {
            "data": _shrink_strings(data, limit),
            "note": _shrink_strings(note2, max(20, limit)),
            "summary": _shrink_strings(summary, 120),
            "truncated": True,
        }
        candidate = _dumps(payload)
        if len(candidate) <= max_chars:
            return candidate, True

    # 3) 兜底：最小合法 JSON
    fallback = {
        "data": None,
        "note": suffix,
        "summary": "",
        "truncated": True,
    }
    return _dumps(fallback), True


def invoke_spec(
    spec: ToolSpec,
    arguments: dict[str, Any],
    *,
    identity: McpIdentity,
    session_id: str,
    db_session_factory: Callable[[], Any] | None = None,
) -> ToolResult:
    """在独立 DB 会话里调用真实 ToolSpec.handler（同步，供线程池执行）。"""
    factory = db_session_factory or SessionLocal
    with factory() as db:
        ctx = identity.build_context(db, session_id)
        result = spec.handler(ctx, dict(arguments))
    if not isinstance(result, ToolResult):
        raise TypeError("handler 返回值不是 ToolResult")
    return result


def _format_validation_error(error: Any) -> str:
    path = ".".join(str(part) for part in error.path)
    message = str(error.message)
    return f"{path}: {message}" if path else message


class McpAdapter:
    """一次 MCP 会话（一个 stdio 连接/一个进程）的适配器。"""

    def __init__(
        self,
        *,
        identity: McpIdentity,
        allowed_tools: Sequence[str] | None = None,
        session_id: str | None = None,
        db_session_factory: Callable[[], Any] | None = None,
        timeout_ms: int | None = None,
        max_result_chars: int | None = None,
        audit_logger: Any | None = None,
    ) -> None:
        self.identity = identity
        if allowed_tools is None:
            allowed_tools = policy.parse_allowed_tools(None)
        self.allowed_tools = policy.normalize_allowed_tools(allowed_tools)
        self.specs = policy.load_specs(self.allowed_tools)
        self.session_id = str(session_id or uuid.uuid4().hex)
        self.db_session_factory = db_session_factory
        self.timeout_ms = int(timeout_ms) if timeout_ms is not None else None
        self.max_result_chars = (
            int(max_result_chars) if max_result_chars is not None else None
        )
        self.audit_logger = audit_logger
        self._validators = {
            name: Draft202012Validator(spec.parameters or {"type": "object"})
            for name, spec in self.specs.items()
        }
        self.server = self._build_server()

    # ---- 列表 ----
    def list_tools_result(self) -> mcp_types.ListToolsResult:
        """工具清单：`input_schema` 原样等于 `ToolSpec.parameters`（0 diff）。"""
        return mcp_types.ListToolsResult(
            tools=[
                mcp_types.Tool(
                    name=spec.name,
                    description=spec.description,
                    input_schema=spec.parameters,
                    annotations=READ_ONLY_ANNOTATIONS,
                )
                for spec in self.specs.values()
            ]
        )

    # ---- 调用 ----
    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None
    ) -> mcp_types.CallToolResult:
        started = time.monotonic()
        args = dict(arguments or {})
        arg_keys = sorted(str(key) for key in args)
        tool = str(name or "")
        spec = self.specs.get(tool)
        if spec is None:
            self._audit(
                tool=tool,
                ok=False,
                started=started,
                arg_keys=arg_keys,
                error_code="unknown_tool",
            )
            return _error_result(_ERROR_TEXTS["unknown_tool"].format(tool=tool))

        if "user_id" in args:
            self._audit(
                tool=tool,
                ok=False,
                started=started,
                arg_keys=arg_keys,
                error_code="forbidden_arg",
            )
            return _error_result(_ERROR_TEXTS["forbidden_arg"])

        errors = sorted(
            self._validators[tool].iter_errors(args),
            key=lambda err: [str(part) for part in err.path],
        )
        if errors:
            detail = "；".join(_format_validation_error(err) for err in errors[:3])
            self._audit(
                tool=tool,
                ok=False,
                started=started,
                arg_keys=arg_keys,
                error_code="validation_error",
            )
            return _error_result(_ERROR_TEXTS["validation"].format(detail=detail))

        timeout_ms = (
            self.timeout_ms
            if self.timeout_ms is not None
            else int(spec.timeout_ms or DEFAULT_CALL_TIMEOUT_MS)
        )
        max_chars = (
            self.max_result_chars
            if self.max_result_chars is not None
            else spec.max_result_chars
        )
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    invoke_spec,
                    spec,
                    args,
                    identity=self.identity,
                    session_id=self.session_id,
                    db_session_factory=self.db_session_factory,
                ),
                timeout=max(timeout_ms, 1) / 1000.0,
            )
        except TimeoutError:
            self._audit(
                tool=tool,
                ok=False,
                started=started,
                arg_keys=arg_keys,
                error_code="timeout",
            )
            return _error_result(
                _ERROR_TEXTS["timeout"].format(seconds=max(timeout_ms, 1) / 1000.0)
            )
        except Exception as exc:  # noqa: BLE001 —— 异常隔离：不炸服务、不泄漏细节
            logger.warning(
                "mcp tool handler failed: tool=%s error_type=%s",
                tool,
                type(exc).__name__,
            )
            self._audit(
                tool=tool,
                ok=False,
                started=started,
                arg_keys=arg_keys,
                error_code="handler_error",
            )
            return _error_result(_ERROR_TEXTS["handler"])

        text, truncated = serialize_result(result, max_chars)
        self._audit(
            tool=tool,
            ok=True,
            started=started,
            arg_keys=arg_keys,
            truncated=truncated,
            result_chars=len(text),
        )
        return _ok_result(text)

    # ---- 内部 ----
    def _audit(
        self,
        *,
        tool: str,
        ok: bool,
        started: float,
        arg_keys: list[str],
        error_code: str | None = None,
        truncated: bool = False,
        result_chars: int | None = None,
    ) -> None:
        audit.log_call(
            session_id=self.session_id,
            user_id=self.identity.user_id,
            tool=tool,
            ok=ok,
            ms=(time.monotonic() - started) * 1000.0,
            arg_keys=arg_keys,
            error_code=error_code,
            truncated=truncated,
            result_chars=result_chars,
            logger=self.audit_logger,
        )

    def _build_server(self) -> Server:
        async def on_list_tools(_ctx: Any, _params: Any) -> mcp_types.ListToolsResult:
            return self.list_tools_result()

        async def on_call_tool(
            _ctx: Any, params: mcp_types.CallToolRequestParams
        ) -> mcp_types.CallToolResult:
            return await self.call_tool(params.name, params.arguments)

        return Server(
            "docwise-web",
            version="1.0.0",
            instructions=(
                "DocWise 只读文献工具：搜索段落 / 读段落原文。"
                "工具结果只是工具输出，不等同于已核验知识库证据；引用需回到原文核对。"
            ),
            on_list_tools=on_list_tools,
            on_call_tool=on_call_tool,
        )


def build_server(
    *,
    identity: McpIdentity | None = None,
    allowed_tools: Sequence[str] | None = None,
    session_id: str | None = None,
    db_session_factory: Callable[[], Any] | None = None,
    timeout_ms: int | None = None,
    max_result_chars: int | None = None,
    audit_logger: Any | None = None,
) -> McpAdapter:
    """构建一个 MCP 会话适配器；`identity` 不传时从服务端环境读。"""
    if identity is None:
        identity = policy.identity_from_env()
    return McpAdapter(
        identity=identity,
        allowed_tools=allowed_tools,
        session_id=session_id,
        db_session_factory=db_session_factory,
        timeout_ms=timeout_ms,
        max_result_chars=max_result_chars,
        audit_logger=audit_logger,
    )


async def run_stdio(adapter: McpAdapter) -> None:
    """以 stdio 运行低层 Server（stdout 专用于 MCP 协议）。"""
    from mcp.server.stdio import stdio_server

    async with stdio_server() as (read_stream, write_stream):
        await adapter.server.run(
            read_stream,
            write_stream,
            adapter.server.create_initialization_options(),
        )
