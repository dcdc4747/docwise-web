"""MCP 只读策略：工具白名单、服务端身份注入、上下文构造。

安全边界：
1. 能经 MCP 暴露的工具**只能**来自写死的 `READONLY_SAFE_TOOLS`（只读清单）；
   环境变量 `DOCWISE_STAGE1_MCP_ALLOWED_TOOLS` 只能在这份清单内**收窄**，不能扩容。
2. 写工具（`memory_write`、`format` 等）不在清单里，写进环境变量也会被忽略。
3. `user_id` 与 `scope` 只从服务端配置/环境读取，绝不从工具参数接收。
"""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..agent.contracts import ToolContext, ToolSpec

#: 默认只读白名单（契约 §6.1）
DEFAULT_ALLOWED_TOOLS: tuple[str, ...] = ("search_library", "read_blocks")

#: 安全边界：只读工具 → 所在 pack 模块。新增工具必须经 A 批准后写进这里。
READONLY_SAFE_TOOLS: dict[str, str] = {
    "search_library": "app.agent.packs.library",
    "read_blocks": "app.agent.packs.library",
}

#: 允许从服务端配置带进 scope 的键（只读上下文，白名单）
_SCOPE_KEYS = ("task_id", "draft_id")

ENV_ALLOWED_TOOLS = "DOCWISE_STAGE1_MCP_ALLOWED_TOOLS"
ENV_USER_ID = "DOCWISE_STAGE1_MCP_USER_ID"
ENV_SCOPE = "DOCWISE_STAGE1_MCP_SCOPE"
ENV_SCENE_ID = "DOCWISE_STAGE1_MCP_SCENE_ID"

DEFAULT_SCENE_ID = "read_ask"


def normalize_allowed_tools(names: Sequence[str] | None) -> tuple[str, ...]:
    """把候选工具名收口到只读安全清单：去重、保序、过滤非法项。

    过滤后为空 → 回退默认白名单（仍只读，不会变成"全开"）。
    """
    kept: list[str] = []
    for raw in names or ():
        name = str(raw or "").strip()
        if not name or name in kept:
            continue
        if name in READONLY_SAFE_TOOLS:
            kept.append(name)
    if not kept:
        return DEFAULT_ALLOWED_TOOLS
    return tuple(kept)


def parse_allowed_tools(raw: str | None = None) -> tuple[str, ...]:
    """解析白名单：优先用入参，其次环境变量 `DOCWISE_STAGE1_MCP_ALLOWED_TOOLS`。"""
    if raw is None:
        raw = os.environ.get(ENV_ALLOWED_TOOLS, "")
    parts = [part.strip() for part in str(raw or "").split(",")]
    return normalize_allowed_tools([p for p in parts if p])


def load_specs(allowed: Sequence[str] | None = None) -> dict[str, ToolSpec]:
    """按白名单加载只读 ToolSpec（只 import 需要的 pack 模块，不扫全量 registry）。"""
    names = normalize_allowed_tools(allowed)
    specs: dict[str, ToolSpec] = {}
    for name in names:
        module_name = READONLY_SAFE_TOOLS.get(name)
        if module_name is None:
            continue
        module = importlib.import_module(module_name)
        pack = getattr(module, "PACK", None)
        for spec in getattr(pack, "tools", ()) or ():
            if spec.name == name:
                specs[name] = spec
                break
    missing = [name for name in names if name not in specs]
    if missing:
        raise RuntimeError(f"只读白名单里的工具未找到：{', '.join(missing)}")
    return specs


def _clean_scope(scope: Mapping[str, Any] | None) -> dict[str, Any]:
    """只保留白名单键，避免把任意配置带进工具上下文。"""
    out: dict[str, Any] = {}
    for key in _SCOPE_KEYS:
        value = (scope or {}).get(key)
        if value is None or value == "":
            continue
        if key == "task_id":
            try:
                out[key] = int(value)
            except (TypeError, ValueError):
                continue
        else:
            out[key] = str(value)
    return out


@dataclass(frozen=True)
class McpIdentity:
    """服务端注入的调用身份（不是客户端/模型能改的）。"""

    user_id: int
    scene_id: str = DEFAULT_SCENE_ID
    scope: dict[str, Any] = field(default_factory=dict)

    def scope_for_session(self, session_id: str) -> dict[str, Any]:
        scope = dict(self.scope)
        scope["session_id"] = str(session_id)
        return scope

    def build_context(self, db: Any, session_id: str) -> ToolContext:
        return ToolContext(
            db=db,
            user_id=int(self.user_id),
            scene_id=self.scene_id,
            scope=self.scope_for_session(session_id),
        )


def identity_from_env(environ: Mapping[str, str] | None = None) -> McpIdentity:
    """从服务端环境读身份：`DOCWISE_STAGE1_MCP_USER_ID` 必填（正整数）。"""
    env = os.environ if environ is None else environ
    raw_uid = str(env.get(ENV_USER_ID) or "").strip()
    if not raw_uid:
        raise ValueError(
            f"未配置 {ENV_USER_ID}：MCP 服务端必须显式绑定用户身份，不能从工具参数接收"
        )
    try:
        user_id = int(raw_uid)
    except ValueError as exc:
        raise ValueError(f"{ENV_USER_ID} 必须是正整数") from exc
    if user_id <= 0:
        raise ValueError(f"{ENV_USER_ID} 必须是正整数")

    raw_scope = str(env.get(ENV_SCOPE) or "").strip()
    scope: dict[str, Any] = {}
    if raw_scope:
        try:
            parsed = json.loads(raw_scope)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{ENV_SCOPE} 必须是合法 JSON 对象") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"{ENV_SCOPE} 必须是合法 JSON 对象")
        scope = _clean_scope(parsed)

    scene_id = str(env.get(ENV_SCENE_ID) or "").strip() or DEFAULT_SCENE_ID
    return McpIdentity(user_id=user_id, scene_id=scene_id, scope=scope)
