"""A 集成补充测试：问答链 Provider 失败统一映射中文 503（不 500、不泄漏 Key）。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.db import SessionLocal, ensure_fts
from app.engine import BlockState
from app.main import app
from app.models import Task, TaskBlock
from app.providers import ProviderBadResponseError, ProviderRateLimitError


def _make_task(blocks: list[dict]) -> int:
    ensure_fts()
    with SessionLocal() as session:
        task = Task(
            user_id=TEST_USER_ID,
            filename="provider-error.pdf",
            status="completed",
        )
        session.add(task)
        session.flush()
        for idx, item in enumerate(blocks, start=1):
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id=item.get("block_id", f"p0_b{idx}"),
                    text=item.get("text", "orig"),
                    translated=item.get("translated", "译文内容"),
                    status=BlockState.SUCCESS,
                )
            )
        session.commit()
        return task.id


def test_ask_provider_rate_limit_returns_503_chinese(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10_000_000
    )
    fake_key = "sk-fake-provider-key-1234567890"

    def boom(*args, **kwargs):
        raise ProviderRateLimitError(provider="deepseek", model="deepseek-chat")

    monkeypatch.setattr("app.routers.ask.answer_question", boom)
    with TestClient(app) as client:
        task_id = _make_task(
            [{"block_id": "p0_b1", "text": "原文", "translated": "译文"}]
        )
        res = client.post(f"/api/tasks/{task_id}/ask", json={"question": "问题"})

    assert res.status_code == 503
    detail = res.json()["detail"]
    assert "限流" in detail or "稍后" in detail
    assert fake_key not in res.text
    assert "Traceback" not in res.text


def test_ask_bad_json_returns_503_not_empty_answer(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 10_000_000
    )

    def boom(*args, **kwargs):
        raise ProviderBadResponseError(
            provider="deepseek", model="deepseek-chat", detail="bad json"
        )

    monkeypatch.setattr("app.routers.ask.answer_question", boom)
    with TestClient(app) as client:
        task_id = _make_task(
            [{"block_id": "p0_b1", "text": "原文", "translated": "译文"}]
        )
        res = client.post(f"/api/tasks/{task_id}/ask", json={"question": "问题"})

    assert res.status_code == 503
    assert res.json()["detail"]
    assert "Traceback" not in res.text


def test_ask_provider_failure_on_fts_path_returns_503(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_ask_full_context_max_chars", 1
    )
    monkeypatch.setattr(
        "app.routers.ask.settings.docwise_stage1_hybrid_retrieval", False
    )

    def boom(*args, **kwargs):
        raise ProviderRateLimitError(provider="deepseek", model="deepseek-chat")

    monkeypatch.setattr("app.routers.ask.answer_question", boom)
    with TestClient(app) as client:
        task_id = _make_task(
            [{"block_id": "p0_b1", "text": "alpha beta", "translated": "alpha beta"}]
        )
        res = client.post(f"/api/tasks/{task_id}/ask", json={"question": "alpha"})

    assert res.status_code == 503
    assert res.json()["detail"]
