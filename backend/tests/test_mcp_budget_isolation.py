"""MCP ReadBudget 并发/会话隔离测试（契约 §6.1 / §6.2）。

阶段0 发现：进程内 `ReadBudget` 按 `(user_id, kind, task_id, draft_id)` 缓存 10 分钟，
长驻 MCP 进程服务多个会话时会把上一会话读过的段算进下一会话的预算（跨调用串扰）。
修复：`scope["session_id"]` 参与缓存键；每个 MCP 适配器（会话）有独立 session_id。
本文件盯：
1. 同一会话内重复读仍被拦（预算语义没丢）；
2. 不同会话读同一段互不影响；
3. 两个会话**并发**调用互不串扰；
4. 跨用户不可达（user 2 读不到 user 1 的块）；
5. 旧路径（不带 session_id）保持原口径，默认行为向后兼容。
"""

from __future__ import annotations

import asyncio
import json

from helpers import TEST_USER_ID

from app.agent.contracts import ToolContext
from app.agent.packs._budget import (
    budget_for,
    reset_all,
    reset_session,
)
from app.db import SessionLocal
from app.engine import BlockState
from app.mcp.adapter import McpAdapter
from app.mcp.policy import McpIdentity
from app.models import Task, TaskBlock

USER_A = TEST_USER_ID
USER_B = TEST_USER_ID + 100


def _seed_task(user_id: int = USER_A) -> int:
    with SessionLocal() as session:
        task = Task(user_id=user_id, filename="budget.pdf", status="completed")
        session.add(task)
        session.flush()
        for idx in (1, 2):
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=f"p0_b{idx}",
                    text=f"Paragraph {idx} about chiral dynamics.",
                    status=BlockState.SUCCESS,
                    translated=f"第 {idx} 段，关于手性动力学。",
                )
            )
        session.commit()
        return task.id


def _adapter(user_id: int = USER_A, session_id: str | None = None) -> McpAdapter:
    return McpAdapter(
        identity=McpIdentity(user_id=user_id),
        session_id=session_id,
        db_session_factory=SessionLocal,
    )


def _call(adapter: McpAdapter, name: str, args: dict):
    return asyncio.run(adapter.call_tool(name, args))


def _payload(res) -> dict:
    assert res.is_error is False, res.content[0].text
    return json.loads(res.content[0].text)


def _clean() -> None:
    reset_all()


def test_same_session_second_read_is_still_blocked() -> None:
    _clean()
    task_id = _seed_task()
    adapter = _adapter(session_id="sess-same")
    args = {"task_id": task_id, "block_ids": ["p0_b1", "p0_b2"]}

    first = _payload(_call(adapter, "read_blocks", args))
    assert len(first["data"]) == 2

    second = _payload(_call(adapter, "read_blocks", args))
    assert second["data"] == []
    assert "已经读过" in second["note"]


def test_different_sessions_do_not_share_budget() -> None:
    _clean()
    task_id = _seed_task()
    args = {"task_id": task_id, "block_ids": ["p0_b1", "p0_b2"]}
    sess_a = _adapter(session_id="sess-a")
    sess_b = _adapter(session_id="sess-b")

    first = _payload(_call(sess_a, "read_blocks", args))
    assert len(first["data"]) == 2

    # 会话 B 是全新会话：同样读这两段不应被会话 A 的预算拦住
    other = _payload(_call(sess_b, "read_blocks", args))
    assert len(other["data"]) == 2
    assert [row["block_id"] for row in other["data"]] == ["p0_b1", "p0_b2"]


def test_concurrent_sessions_are_isolated() -> None:
    _clean()
    task_id = _seed_task()
    args = {"task_id": task_id, "block_ids": ["p0_b1", "p0_b2"]}
    adapters = [_adapter(session_id=f"concurrent-{i}") for i in range(4)]

    async def run_all():
        return await asyncio.gather(
            *(adapter.call_tool("read_blocks", args) for adapter in adapters)
        )

    results = asyncio.run(run_all())
    for res in results:
        payload = _payload(res)
        assert len(payload["data"]) == 2, "并发会话之间预算发生了串扰"


def test_cross_user_cannot_read_other_users_blocks() -> None:
    _clean()
    task_id = _seed_task(USER_A)
    other = _adapter(user_id=USER_B, session_id="sess-other-user")
    res = _call(other, "read_blocks", {"task_id": task_id, "block_ids": ["p0_b1"]})
    assert res.is_error is False
    payload = json.loads(res.content[0].text)
    assert payload["data"] == []
    assert "不是你的文献" in payload["note"]


def test_reset_session_only_clears_that_session() -> None:
    _clean()
    task_id = _seed_task()
    args = {"task_id": task_id, "block_ids": ["p0_b1"]}
    sess_a = _adapter(session_id="reset-a")
    sess_b = _adapter(session_id="reset-b")

    assert len(_payload(_call(sess_a, "read_blocks", args))["data"]) == 1
    assert len(_payload(_call(sess_b, "read_blocks", args))["data"]) == 1

    reset_session("reset-a")

    # A 的预算被清掉 → 重新可读；B 不受影响（仍记得读过）
    assert len(_payload(_call(sess_a, "read_blocks", args))["data"]) == 1
    b_again = _payload(_call(sess_b, "read_blocks", args))
    assert b_again["data"] == []


def test_legacy_budget_key_is_unchanged_without_session_id() -> None:
    """不带 session_id 的旧路径保持原口径：同一 (user, kind, task) 共享预算。"""
    _clean()
    ctx1 = ToolContext(
        db=None, user_id=USER_A, scene_id="read_ask", scope={"task_id": 7}
    )
    ctx2 = ToolContext(
        db=None, user_id=USER_A, scene_id="read_ask", scope={"task_id": 7}
    )
    assert budget_for(ctx1, "read_blocks") is budget_for(ctx2, "read_blocks")

    with_session = ToolContext(
        db=None,
        user_id=USER_A,
        scene_id="read_ask",
        scope={"task_id": 7, "session_id": "s1"},
    )
    with_other = ToolContext(
        db=None,
        user_id=USER_A,
        scene_id="read_ask",
        scope={"task_id": 7, "session_id": "s2"},
    )
    assert budget_for(with_session, "read_blocks") is not budget_for(
        with_other, "read_blocks"
    )
    assert budget_for(with_session, "read_blocks") is not budget_for(
        ctx1, "read_blocks"
    )


def test_session_id_is_injected_by_adapter_not_by_arguments() -> None:
    _clean()
    adapter = _adapter(session_id="injected")
    assert adapter.session_id == "injected"
    ctx = adapter.identity.build_context(db=None, session_id=adapter.session_id)
    assert ctx.scope["session_id"] == "injected"
    assert ctx.user_id == USER_A
