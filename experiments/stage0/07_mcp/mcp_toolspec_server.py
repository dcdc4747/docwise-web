"""阶段0 · 0.7 PoC：把现有只读 ToolSpec 包装成 MCP 工具（不接生产、不改 runtime）。

只用两个真实存在的只读 ToolSpec：
- library.search_library
- library.read_blocks
（来自 backend/app/agent/packs/library.py，直接 import 该模块，不走 registry 全量扫描，
 避免 PoC 环境为了扫其它 pack 额外装 fastapi/httpx 等依赖。）

两种传输/适配对照：
- mode=mcpserver（默认）：官方 mcp 2.x 的 MCPServer（原 FastMCP）公开 API `add_tool`，
  由动态生成的带类型签名函数反推 inputSchema。
- mode=lowlevel：MCP Python SDK 低层 Server 的 on_list_tools/on_call_tool 回调，
  直接把 ToolSpec.parameters 原样作为 MCP Tool.input_schema（1:1，无推导损耗）。

数据安全：
- 只读使用 `DOCWISE_POC_DB` 指向的**数据库副本**（由 run_mcp_poc.py 用 SQLite backup
  从只读连接复制到系统临时目录）；绝不写生产库。
- 用户身份由服务端进程配置（DOCWISE_POC_USER_ID，默认 1）提供，**不接受模型/客户端传 user_id**；
  真实生产接入时必须从已认证会话取用户，不能照搬这里的默认值。
- 工具白名单写死为下面两个只读 ToolSpec；不暴露任何写工具。
"""

from __future__ import annotations

import asyncio
import json
import keyword
import os
import sys
from pathlib import Path
from typing import Annotated, Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
BACKEND = REPO_ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

# ⚠️ 必须在 import app.* 之前设置 DATABASE_URL：app.config.settings 在 import 时固化
_db_path = os.environ.get("DOCWISE_POC_DB")
if not _db_path:
    raise SystemExit("DOCWISE_POC_DB 未设置：PoC 只允许在数据库副本上运行")
os.environ["DATABASE_URL"] = "sqlite:///" + Path(_db_path).as_posix()

from pydantic import Field  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.server.lowlevel import Server as LowLevelServer  # noqa: E402
from mcp.server.stdio import stdio_server  # noqa: E402
import mcp.types as mcp_types  # noqa: E402

from app.agent.contracts import ToolContext, ToolResult, ToolSpec  # noqa: E402
from app.agent.packs.library import PACK as LIBRARY_PACK  # noqa: E402
from app.db import SessionLocal  # noqa: E402

SCENE_ID = "read_ask"
USER_ID = int(os.environ.get("DOCWISE_POC_USER_ID", "1"))
SCOPE: dict[str, Any] = json.loads(os.environ.get("DOCWISE_POC_SCOPE", '{"task_id": 28}'))

# 只暴露白名单里的只读工具；加工具必须在这里显式列名
ALLOWED_READONLY_TOOLS = ("search_library", "read_blocks")
SPECS: dict[str, ToolSpec] = {
    spec.name: spec for spec in LIBRARY_PACK.tools if spec.name in ALLOWED_READONLY_TOOLS
}
if tuple(SPECS) != ALLOWED_READONLY_TOOLS:
    raise SystemExit(f"白名单工具不匹配：{list(SPECS)}")

_PY_TYPES = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list",
    "object": "dict",
}

READ_ONLY_ANNOTATIONS = mcp_types.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def serialize_result(spec: ToolSpec, result: ToolResult) -> str:
    """ToolResult -> MCP 文本结果（JSON 字符串）。

    对齐 runtime._to_tool 的截断口径：超过 spec.max_result_chars 就截断并明说。
    （生产适配还需讨论：是保留 note/summary 分开字段，还是照旧只回 data。）
    """
    payload = {"data": result.data, "note": result.note, "summary": result.summary}
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) > spec.max_result_chars:
        text = text[: spec.max_result_chars] + "……（结果已截断）"
    return text


def invoke_spec(spec: ToolSpec, arguments: dict[str, Any]) -> str:
    """调用真实 ToolSpec.handler（同步）并返回文本；异常转成 MCP ToolError。"""
    try:
        with SessionLocal() as db:
            ctx = ToolContext(
                db=db,
                user_id=USER_ID,
                scene_id=SCENE_ID,
                scope=dict(SCOPE),
            )
            result = spec.handler(ctx, dict(arguments))
        if not isinstance(result, ToolResult):
            raise TypeError(f"handler 返回了 {type(result)!r}，不是 ToolResult")
        return serialize_result(spec, result)
    except ToolError:
        raise
    except Exception as exc:  # noqa: BLE001 —— 对齐 runtime：任何工具异常不炸整轮
        raise ToolError(f"{spec.name} 执行失败：{type(exc).__name__}: {exc}") from exc


def _field_kwargs(prop: dict[str, Any]) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if "description" in prop:
        kwargs["description"] = prop["description"]
    if "minimum" in prop:
        kwargs["ge"] = prop["minimum"]
    if "maximum" in prop:
        kwargs["le"] = prop["maximum"]
    if "minLength" in prop:
        kwargs["min_length"] = prop["minLength"]
    if "maxLength" in prop:
        kwargs["max_length"] = prop["maxLength"]
    if "pattern" in prop:
        kwargs["pattern"] = prop["pattern"]
    return kwargs


def _annotation_source(prop: dict[str, Any]) -> str:
    raw_type = prop.get("type", "string")
    type_expr = _PY_TYPES.get(raw_type, "str")
    if raw_type == "array":
        item_type = (prop.get("items") or {}).get("type", "string")
        type_expr = f"list[{_PY_TYPES.get(item_type, 'str')}]"
    kwargs = _field_kwargs(prop)
    if kwargs:
        args = ", ".join(f"{k}={v!r}" for k, v in kwargs.items())
        return f"Annotated[{type_expr}, Field({args})]"
    return type_expr


def _check_ident(name: str, kind: str) -> None:
    if not name.isidentifier() or keyword.iskeyword(name):
        raise ValueError(f"{kind} 名 {name!r} 不是合法 Python 标识符，PoC 适配器暂不支持")


def build_mcp_wrapper(spec: ToolSpec):
    """ToolSpec.parameters(JSON Schema) -> 带类型注解的包装函数（供 MCPServer 推导 schema）。

    局限（见报告）：
    - `additionalProperties: false` 无法通过函数签名表达 -> 推导出的 schema 丢这条；
    - 可选参数会多出 `"default": null`；
    - 嵌套 object/array 的 items 约束/描述只保留了顶层类型。
    """
    _check_ident(spec.name, "tool")
    schema = spec.parameters or {}
    props: dict[str, Any] = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    params_src: list[str] = []
    call_parts: list[str] = []
    annotations: dict[str, Any] = {}
    for key, prop in props.items():
        _check_ident(key, "parameter")
        ann = _annotation_source(prop)
        annotations[key] = ann
        default_src = "" if key in required else " = None"
        params_src.append(f"{key}: {ann}{default_src}")
        call_parts.append(f"{key!r}: {key}")
    src = (
        f"def {spec.name}({', '.join(params_src)}) -> str:\n"
        f"    return _dispatch({spec.name!r}, {{{', '.join(call_parts)}}})\n"
    )
    namespace = {"Annotated": Annotated, "Field": Field, "_dispatch": _dispatch}
    exec(src, namespace)  # noqa: S102 —— 源码只来自仓库内 ToolSpec 常量，且已校验标识符
    fn = namespace[spec.name]
    fn.__doc__ = spec.description
    return fn


def _dispatch(name: str, args: dict[str, Any]) -> str:
    return invoke_spec(SPECS[name], args)


def build_mcpserver() -> MCPServer:
    """变体 A：MCPServer（mcp 2.x，原 FastMCP）公开 API。"""
    server = MCPServer(
        "docwise-readonly-poc",
        version="0.1.0-poc",
        instructions="阶段0 PoC：只读文献工具（搜索段落 / 读段落原文）。",
    )
    for spec in SPECS.values():
        fn = build_mcp_wrapper(spec)
        server.add_tool(
            fn,
            name=spec.name,
            description=spec.description,
            annotations=READ_ONLY_ANNOTATIONS,
            structured_output=False,
        )
    return server


def build_lowlevel_server() -> LowLevelServer:
    """变体 B：低层 SDK Server，inputSchema 直接等于 ToolSpec.parameters（1:1）。"""

    async def on_list_tools(_ctx: Any, _params: Any) -> mcp_types.ListToolsResult:
        return mcp_types.ListToolsResult(
            tools=[
                mcp_types.Tool(
                    name=spec.name,
                    description=spec.description,
                    input_schema=spec.parameters,
                    annotations=READ_ONLY_ANNOTATIONS,
                )
                for spec in SPECS.values()
            ]
        )

    async def on_call_tool(_ctx: Any, params: mcp_types.CallToolRequestParams) -> mcp_types.CallToolResult:
        spec = SPECS.get(params.name)
        if spec is None:
            return mcp_types.CallToolResult(
                content=[mcp_types.TextContent(text=f"未知工具（不在只读白名单）：{params.name}")],
                is_error=True,
            )
        arguments = dict(params.arguments or {})
        # 用 ToolSpec.parameters 本身做参数校验（jsonschema 是 mcp 的传递依赖）
        from jsonschema import Draft202012Validator

        validator = Draft202012Validator(spec.parameters)
        errors = sorted(validator.iter_errors(arguments), key=lambda e: list(e.path))
        if errors:
            msg = "；".join(e.message for e in errors[:3])
            return mcp_types.CallToolResult(
                content=[mcp_types.TextContent(text=f"参数校验失败：{msg}")],
                is_error=True,
            )
        try:
            text = await asyncio.to_thread(invoke_spec, spec, arguments)
        except Exception as exc:  # noqa: BLE001
            return mcp_types.CallToolResult(
                content=[mcp_types.TextContent(text=str(exc))],
                is_error=True,
            )
        return mcp_types.CallToolResult(content=[mcp_types.TextContent(text=text)], is_error=False)

    return LowLevelServer(
        "docwise-readonly-poc-exact-schema",
        version="0.1.0-poc",
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def _serve() -> None:
    mode = os.environ.get("DOCWISE_POC_MODE", "mcpserver")
    if mode == "mcpserver":
        server = build_mcpserver()
        await server.run_stdio_async()
    elif mode == "lowlevel":
        server = build_lowlevel_server()
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )
    else:
        raise SystemExit(f"未知 DOCWISE_POC_MODE：{mode}")


if __name__ == "__main__":
    asyncio.run(_serve())
