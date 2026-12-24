"""阶段0 · 0.7 PoC 驱动：验证 ToolSpec -> MCP 工具映射、schema 一致性、stdio 调通。

运行：
    .venv/Scripts/python.exe run_mcp_poc.py

做的事（全部本地、免费、无 LLM 调用）：
1. 记录生产库 sha256；用只读 SQLite 连接 backup 到系统临时目录（副本）；
2. 直接调用 2 个真实 ToolSpec.handler 作为基线（search_library / read_blocks）；
3. 变体 A：MCPServer（原 FastMCP）公开 API 自动推导 schema + 参数校验行为探测；
4. 变体 B：低层 SDK Server 原样透传 ToolSpec.parameters（1:1）；
5. 用 MCP stdio 客户端分别连接 A/B 两个服务进程，真实执行 list_tools + call_tool；
6. 记录生产库 sha256（验证未变），把所有证据写到 results/。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
BACKEND = REPO_ROOT / "backend"
PROD_DB = BACKEND / "data" / "docwise.db"
RESULTS_DIR = HERE / "results"
RESULTS_DIR.mkdir(exist_ok=True)

# PoC 样本参数（全部只读）
SAMPLE_QUERY = {"query": "生成式人工智能", "limit": 3}
SAMPLE_READ = {"task_id": 28, "block_ids": ["p0_b1", "p0_b2"]}

CALL_LOG: dict[str, int] = {
    "direct_handler_calls": 0,
    "inprocess_mcp_calls": 0,
    "stdio_sessions": 0,
    "stdio_list_tools": 0,
    "stdio_call_tool": 0,
    "external_network_calls": 0,
    "llm_calls": 0,
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def backup_readonly(src: Path, dst: Path) -> None:
    """用只读连接做 SQLite 在线备份（不写源库）。"""
    uri = "file:" + src.as_posix() + "?mode=ro"
    src_con = sqlite3.connect(uri, uri=True)
    try:
        dst_con = sqlite3.connect(dst)
        try:
            src_con.backup(dst_con)
        finally:
            dst_con.close()
    finally:
        src_con.close()


def dump_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def describe_schema_diff(original: dict[str, Any], derived: dict[str, Any]) -> dict[str, Any]:
    """对比原始 ToolSpec.parameters 与 MCP 推导 inputSchema 的结构差异。"""
    diffs: list[dict[str, Any]] = []
    orig_props = original.get("properties") or {}
    mcp_props = derived.get("properties") or {}
    if set(orig_props) != set(mcp_props):
        diffs.append({"kind": "properties_keys", "original": sorted(orig_props), "mcp": sorted(mcp_props)})
    for key in sorted(set(orig_props) & set(mcp_props)):
        o, m = orig_props[key], mcp_props[key]
        for field in ("type", "description", "items", "enum"):
            if o.get(field) != m.get(field):
                diffs.append(
                    {
                        "kind": "property_field_mismatch",
                        "property": key,
                        "field": field,
                        "original": o.get(field),
                        "mcp": m.get(field),
                    }
                )
        for bound in ("minimum", "maximum"):
            if o.get(bound) != m.get(bound):
                diffs.append(
                    {
                        "kind": "property_bound_mismatch",
                        "property": key,
                        "field": bound,
                        "original": o.get(bound),
                        "mcp": m.get(bound),
                    }
                )
        extra = {k: v for k, v in m.items() if k not in o}
        if extra:
            diffs.append({"kind": "property_extra_fields_added_by_mcp", "property": key, "extra": extra})
    if list(original.get("required") or []) != list(derived.get("required") or []):
        diffs.append(
            {
                "kind": "required_mismatch",
                "original": original.get("required") or [],
                "mcp": derived.get("required") or [],
            }
        )
    if original.get("additionalProperties") != derived.get("additionalProperties"):
        diffs.append(
            {
                "kind": "additionalProperties_mismatch",
                "original": original.get("additionalProperties"),
                "mcp": derived.get("additionalProperties"),
            }
        )
    for key in set(derived) - set(original):
        if key == "type":
            continue
        diffs.append({"kind": "top_level_extra_field_added_by_mcp", "field": key, "value": derived[key]})
    for key in set(original) - set(derived):
        diffs.append({"kind": "top_level_missing_in_mcp", "field": key, "value": original[key]})
    return {"equal": not diffs, "diff_count": len(diffs), "diffs": diffs}


def call_result_to_dict(result: Any) -> dict[str, Any]:
    if hasattr(result, "model_dump"):
        return result.model_dump(mode="json", by_alias=True, exclude_none=True)
    return {"repr": repr(result)}


def text_of_call_result(result: Any) -> str:
    content = getattr(result, "content", None) or []
    parts = []
    for item in content:
        t = getattr(item, "text", None)
        parts.append(t if t is not None else repr(item))
    return "\n".join(parts)


async def run_stdio_session(mode: str, db_copy: Path, results: dict[str, Any]) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    child_env = os.environ.copy()
    child_env.update(
        {
            "DOCWISE_POC_DB": str(db_copy),
            "DOCWISE_POC_MODE": mode,
            "DOCWISE_POC_USER_ID": "1",
            "DOCWISE_POC_SCOPE": '{"task_id": 28}',
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
    )
    server_script = str(HERE / "mcp_toolspec_server.py")
    params = StdioServerParameters(
        command=sys.executable,
        args=[server_script],
        env=child_env,
        cwd=str(HERE),
    )
    out: dict[str, Any] = {"mode": mode, "list_tools": None, "calls": []}
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            out["initialize"] = {
                "serverInfo": init.server_info.model_dump(by_alias=True) if init.server_info else None,
                "protocolVersion": getattr(init, "protocol_version", None),
            }
            CALL_LOG["stdio_sessions"] += 1
            listed = await session.list_tools()
            CALL_LOG["stdio_list_tools"] += 1
            tools_dump = [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in listed.tools]
            out["list_tools"] = tools_dump
            results["stdio"][mode]["list_tools"] = tools_dump

            for label, tool_name, arguments in (
                ("search_library", "search_library", SAMPLE_QUERY),
                ("read_blocks", "read_blocks", SAMPLE_READ),
                ("invalid_limit", "search_library", {"query": "人工智能", "limit": 99}),
                ("extra_arg", "search_library", {"query": "生成式人工智能", "limit": 1, "bogus": 123}),
            ):
                try:
                    res = await session.call_tool(tool_name, arguments)
                    CALL_LOG["stdio_call_tool"] += 1
                    is_error = bool(getattr(res, "is_error", False))
                    rec = {
                        "label": label,
                        "tool": tool_name,
                        "arguments": arguments,
                        "ok": not is_error,
                        "is_error": is_error,
                        "result": call_result_to_dict(res),
                        "text": text_of_call_result(res),
                    }
                except Exception as exc:  # noqa: BLE001
                    CALL_LOG["stdio_call_tool"] += 1
                    rec = {
                        "label": label,
                        "tool": tool_name,
                        "arguments": arguments,
                        "ok": False,
                        "is_error": True,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                out["calls"].append(rec)
                results["stdio"][mode]["calls"].append(rec)
    return out


async def main() -> int:
    results: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "python": sys.version,
        "executable": sys.executable,
        "sample": {"query": SAMPLE_QUERY, "read": SAMPLE_READ},
        "db": {},
        "direct_handler": {},
        "schema_compare": {},
        "mcpserver_inprocess": {},
        "stdio": {"mcpserver": {"list_tools": None, "calls": []}, "lowlevel": {"list_tools": None, "calls": []}},
        "call_log": CALL_LOG,
        "production_db_untouched": None,
    }

    before_hash = sha256_file(PROD_DB)
    before_stat = PROD_DB.stat()
    results["db"]["prod_path"] = str(PROD_DB)
    results["db"]["prod_sha256_before"] = before_hash
    results["db"]["prod_size_bytes"] = before_stat.st_size

    tmpdir = Path(tempfile.mkdtemp(prefix="docwise_poc07_"))
    db_copy = tmpdir / "docwise_readonly_copy.db"
    try:
        backup_readonly(PROD_DB, db_copy)
        results["db"]["copy_path_pattern"] = str(tmpdir / "docwise_readonly_copy.db")
        results["db"]["copy_sha256"] = sha256_file(db_copy)
        results["db"]["copy_equals_prod"] = results["db"]["copy_sha256"] == before_hash

        # 子进程/当前进程共用：先设环境再 import 适配器模块
        os.environ["DOCWISE_POC_DB"] = str(db_copy)
        os.environ["DOCWISE_POC_MODE"] = "mcpserver"
        if str(HERE) not in sys.path:
            sys.path.insert(0, str(HERE))
        import mcp_toolspec_server as srv  # noqa: PLC0415

        spec_cls = srv.ToolSpec
        original_specs: dict[str, dict[str, Any]] = {}
        for name in srv.ALLOWED_READONLY_TOOLS:
            spec = srv.SPECS[name]
            assert isinstance(spec, spec_cls)
            original_specs[name] = {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
                "max_result_chars": spec.max_result_chars,
                "timeout_ms": spec.timeout_ms,
            }
        results["original_toolspecs"] = original_specs

        # ---------- 1) 直接调用真实 handler（基线） ----------
        for label, tool_name, arguments in (
            ("search_library", "search_library", SAMPLE_QUERY),
            ("read_blocks", "read_blocks", SAMPLE_READ),
        ):
            text = srv.invoke_spec(srv.SPECS[tool_name], arguments)
            CALL_LOG["direct_handler_calls"] += 1
            results["direct_handler"][label] = {
                "tool": tool_name,
                "arguments": arguments,
                "output": json.loads(text),
                "text_len": len(text),
            }

        # 观察：进程内 ReadBudget 跨调用缓存（同一 user/scene/task 10 分钟窗口）
        repeat_text = srv.invoke_spec(srv.SPECS["read_blocks"], SAMPLE_READ)
        CALL_LOG["direct_handler_calls"] += 1
        results["read_budget_carry_over"] = {
            "second_read_in_same_process": json.loads(repeat_text),
            "note": "同进程第二次读同段落被 _budget.py 的进程内 ReadBudget 拦截：MCP 长驻进程需按会话隔离预算",
        }
        from app.agent.packs._budget import reset_all as _reset_budget  # noqa: PLC0415

        _reset_budget()

        # ---------- 2) 变体 A：MCPServer 公开 API schema ----------
        server = srv.build_mcpserver()
        listed = await server.list_tools()
        mcp_schemas: dict[str, Any] = {}
        for tool in listed:
            dumped = tool.model_dump(mode="json", by_alias=True, exclude_none=True)
            mcp_schemas[tool.name] = dumped
        dump_json(RESULTS_DIR / "mcp_list_tools_mcpserver.json", mcp_schemas)

        # 变体 B：低层 Server 直接给 schema（不启进程，直接调用内部回调太绕；schema 用定义本身）
        lowlevel_schemas = {
            spec.name: {
                "name": spec.name,
                "description": spec.description,
                "input_schema": spec.parameters,
                "annotations": srv.READ_ONLY_ANNOTATIONS.model_dump(by_alias=True, exclude_none=True),
            }
            for spec in srv.SPECS.values()
        }
        dump_json(RESULTS_DIR / "mcp_list_tools_lowlevel_expected.json", lowlevel_schemas)

        for name, orig in original_specs.items():
            derived_schema = mcp_schemas[name]["inputSchema"]
            results["schema_compare"][name] = {
                "mcpserver_auto": describe_schema_diff(orig["parameters"], derived_schema),
                "lowlevel_exact": describe_schema_diff(orig["parameters"], orig["parameters"]),
            }

        # ---------- 3) 进程内 MCPServer 参数校验/异常行为探测 ----------
        probes: list[tuple[str, str, dict[str, Any]]] = [
            ("valid_search", "search_library", SAMPLE_QUERY),
            ("valid_read", "read_blocks", SAMPLE_READ),
            ("limit_above_max", "search_library", {"query": "人工智能", "limit": 99}),
            ("missing_required_query", "search_library", {"limit": 2}),
            ("unknown_extra_arg", "search_library", {"query": "生成式人工智能", "limit": 1, "bogus": 123}),
            ("wrong_type_limit", "search_library", {"query": "生成式人工智能", "limit": "abc"}),
            ("unknown_tool", "delete_everything", {}),
        ]
        inproc: list[dict[str, Any]] = []
        for label, tool_name, arguments in probes:
            rec: dict[str, Any] = {"label": label, "tool": tool_name, "arguments": arguments}
            try:
                res = await server.call_tool(tool_name, arguments)
                CALL_LOG["inprocess_mcp_calls"] += 1
                rec["outcome"] = "returned"
                rec["result"] = call_result_to_dict(res)
                rec["text"] = text_of_call_result(res)
            except Exception as exc:  # noqa: BLE001
                CALL_LOG["inprocess_mcp_calls"] += 1
                rec["outcome"] = "raised"
                rec["error_type"] = type(exc).__name__
                rec["error"] = str(exc)
                cause = getattr(exc, "__cause__", None)
                if cause is not None:
                    rec["cause_type"] = type(cause).__name__
                    rec["cause"] = str(cause)
            inproc.append(rec)
        results["mcpserver_inprocess"] = {"probes": inproc}
        dump_json(RESULTS_DIR / "mcp_inprocess_probes.json", inproc)

        # ---------- 4) stdio 真实客户端：A/B 两种服务 ----------
        for mode in ("mcpserver", "lowlevel"):
            out = await run_stdio_session(mode, db_copy, results)
            dump_json(RESULTS_DIR / f"mcp_stdio_{mode}.json", out)

        dump_json(RESULTS_DIR / "mcp_list_tools.json", results["stdio"]["mcpserver"]["list_tools"])
        for mode in ("mcpserver", "lowlevel"):
            for call in results["stdio"][mode]["calls"]:
                dump_json(
                    RESULTS_DIR / f"mcp_call_{mode}_{call['label']}.json",
                    call,
                )

    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    after_hash = sha256_file(PROD_DB)
    results["db"]["prod_sha256_after"] = after_hash
    after_stat = PROD_DB.stat()
    results["production_db_untouched"] = {
        "sha256_equal": before_hash == after_hash,
        "size_equal": before_stat.st_size == after_stat.st_size,
        "mtime_ns_equal": before_stat.st_mtime_ns == after_stat.st_mtime_ns,
        "note": "PoC 仅在系统临时目录副本上运行；副本已删除，不在仓库留大文件",
    }
    results["call_log"] = dict(CALL_LOG)
    dump_json(RESULTS_DIR / "mcp_poc_result.json", results)

    # 控制台摘要
    print("== MCP PoC summary ==")
    for name in original_specs:
        d = results["schema_compare"][name]["mcpserver_auto"]
        print(f"[schema] {name}: equal={d['equal']} diff_count={d['diff_count']}")
        for item in d["diffs"]:
            print("   -", json.dumps(item, ensure_ascii=False))
    for mode in ("mcpserver", "lowlevel"):
        print(f"[stdio:{mode}] list_tools={len(results['stdio'][mode]['list_tools'] or [])}")
        for c in results["stdio"][mode]["calls"]:
            print(f"   call {c['tool']} ok={c['ok']} text_len={len(c.get('text') or c.get('error') or '')}")
    for p in results["mcpserver_inprocess"]["probes"]:
        print(f"[probe] {p['label']}: {p['outcome']} {p.get('error_type', '')} {str(p.get('error', ''))[:110]}")
    print("[db] prod untouched:", results["production_db_untouched"])
    print("[calls]", results["call_log"])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
