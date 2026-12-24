"""把「读段预算」接进两个重读高发工具（`read_blocks` / `read_section`）。

## 为什么需要一个薄封装

`ReadBudget` 是纯对象，但每次工具调用都会新建一个 `ToolContext`
（`scope` 还是拷贝），拿不到同一次对话的内存。所以这里按
`(用户, 场景, 文献/草稿)` 缓存一个预算对象，窗口 10 分钟——同一次对话里
连续读段共享预算，隔一段时间再问重新开始。
`scope` 里带 `session_id` 时（MCP 通道），改按 `(会话, 用户, 场景, 文献/草稿)`
隔离：不同会话/并发调用互不串扰；不带时保持原口径，默认行为向后兼容。

⚠️ 这是**进程内**状态，不进库、不跨进程。它只影响"这一轮还能不能再读"，
不影响任何数据正确性（读不到就如实说"这段读过了"）。
"""

from __future__ import annotations

import threading
import time

from ..read_budget import ReadBudget

#: 同一次对话窗口（秒）：超时视为新一轮，预算重置
WINDOW_SECONDS = 600

#: `ToolContext.scope` 里的会话标识键：带了它就按会话隔离预算（MCP 通道使用），
#: 不带它则沿用旧的 `(user, kind, task, draft)` 口径，默认行为不变。
SESSION_SCOPE_KEY = "session_id"

_CACHE: dict[tuple, tuple[float, ReadBudget]] = {}
# 并发调用（MCP 走线程池）可能同时读写缓存；加锁保证同一会话只建一个预算对象。
_LOCK = threading.Lock()


def _key_of(ctx, kind: str) -> tuple:
    scope = ctx.scope or {}
    user_id = int(getattr(ctx, "user_id", 0) or 0)
    task_id = str(scope.get("task_id") or "")
    draft_id = str(scope.get("draft_id") or "")
    session_id = str(scope.get(SESSION_SCOPE_KEY) or "")
    if session_id:
        # 带会话标识：预算按会话隔离，不同会话/并发调用互不串扰
        return ("session", session_id, user_id, str(kind), task_id, draft_id)
    return (user_id, str(kind), task_id, draft_id)


def budget_for(ctx, kind: str) -> ReadBudget:
    """取这次对话的预算对象（没有就新建；超窗就重置）。"""
    key = _key_of(ctx, kind)
    now = time.monotonic()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] < WINDOW_SECONDS:
            return hit[1]
        fresh = ReadBudget()
        _CACHE[key] = (now, fresh)
        return fresh


def reset_session(session_id: str) -> None:
    """会话结束时清掉该会话的预算（长驻进程避免缓存堆积；不影响其他会话）。"""
    sid = str(session_id or "")
    if not sid:
        return
    with _LOCK:
        stale = [
            key
            for key in _CACHE
            if key and key[0] == "session" and key[1] == sid
        ]
        for key in stale:
            _CACHE.pop(key, None)


def reset_all() -> None:
    """测试用：清掉所有预算（避免用例之间互相影响）。"""
    with _LOCK:
        _CACHE.clear()
