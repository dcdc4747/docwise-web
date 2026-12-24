"""阶段1 / C2 测试：受控视觉补读（契约 §4）。"""

from __future__ import annotations

import json
import struct

from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.db import SessionLocal
from app.deps import get_current_user
from app.models import Task, TaskBlock
from app.services import vision_read as vr
from app.services.vision_read import VisionRequest, read_region


def _png(width: int = 100, height: int = 100) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\x0dIHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x02\x00\x00\x00"
    )


def _make_task(
    tmp_path,
    *,
    text_source: str = "text-layer",
    texts=("Table 1: value 12.5",),
    layout=None,
    user_id: int = TEST_USER_ID,
):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    with SessionLocal() as db:
        task = Task(
            user_id=user_id,
            filename="doc.pdf",
            original_path=str(pdf),
            text_source=text_source,
        )
        db.add(task)
        db.commit()
        db.refresh(task)
        task_id = task.id
        for idx, text in enumerate(texts):
            db.add(
                TaskBlock(
                    task_id=task_id,
                    block_id=f"p0_b{idx}",
                    text=text,
                    layout=layout
                    or {"x0": 10.0, "y0": 20.0, "x1": 300.0, "y1": 400.0},
                )
            )
        db.commit()
    return task_id


def _setup(monkeypatch, tmp_path, *, content=None, transport=None, texts=None):
    vr._reset_runtime_state()
    monkeypatch.setenv("DOCWISE_STAGE1_VISION_READ", "true")
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    monkeypatch.setattr(vr, "_render_pdf_region", lambda *a, **k: _png())
    monkeypatch.setattr(vr, "_SLEEP", lambda _s: None)
    calls = []

    def fake_chat(payload, api_key, base_url):
        calls.append(payload)
        if transport is not None:
            return transport(payload)
        return {
            "content": json.dumps(
                content
                if content is not None
                else {"answer": "12.5", "numbers": ["12.5"]}
            ),
            "usage": {"total_tokens": 100},
        }

    monkeypatch.setattr(vr, "_http_chat", fake_chat)
    task_id = _make_task(
        tmp_path,
        texts=texts if texts is not None else ("Table 1: value 12.5",),
    )
    return task_id, calls


def _read(task_id, page=1, question="值是多少", bbox=None, block_ids=None):
    with SessionLocal() as db:
        return read_region(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            req=VisionRequest(
                page=page,
                question=question,
                bbox=bbox if bbox is not None else [10, 20, 300, 400],
                block_ids=block_ids or [],
            ),
        )


# ---------- 开关与参数校验 ----------


def test_switch_off_returns_disabled_without_calling(tmp_path, monkeypatch):
    vr._reset_runtime_state()
    monkeypatch.setenv("DOCWISE_STAGE1_VISION_READ", "false")
    monkeypatch.setattr(vr, "_render_pdf_region", lambda *a: _png())
    called = []
    monkeypatch.setattr(vr, "_http_chat", lambda *a: called.append(1))
    task_id = _make_task(tmp_path)
    result = _read(task_id)
    assert result["status"] == "disabled"
    assert result["text"] == ""
    assert result["source"] == "vision"
    assert result["evidence_status"] == "unverified"
    assert result["failure_state"] == "visual_unavailable"
    assert result["error"]
    assert called == []


def test_invalid_question_and_bad_bbox(tmp_path, monkeypatch):
    task_id, _ = _setup(monkeypatch, tmp_path)
    result = _read(task_id, question="   ")
    assert result["status"] == "invalid_request"
    result = _read(task_id, bbox=[10, 20, 5, 30])
    assert result["status"] == "invalid_request"


def test_task_not_owned_is_rejected(tmp_path, monkeypatch):
    task_id, _ = _setup(monkeypatch, tmp_path)
    with SessionLocal() as db:
        result = read_region(
            db,
            user_id=999,
            task_id=task_id,
            req=VisionRequest(
                page=1, question="q", bbox=[10, 20, 300, 400]
            ),
        )
    assert result["status"] == "invalid_request"
    assert "无权" in result["error"]


def test_no_region_when_no_bbox_and_unusable_block_ids(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    with SessionLocal() as db:
        result = read_region(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            req=VisionRequest(page=1, question="q", block_ids=["p0_b9"]),
        )
    assert result["status"] == "no_region"
    assert result["text"] == ""
    assert calls == []


def test_bbox_resolved_from_block_ids_layout(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    with SessionLocal() as db:
        result = read_region(
            db,
            user_id=TEST_USER_ID,
            task_id=task_id,
            req=VisionRequest(page=1, question="q", block_ids=["p0_b0"]),
        )
    assert result["status"] == "ok"
    assert result["bbox"] == [10.0, 20.0, 300.0, 400.0]
    assert len(calls) == 1


# ---------- 正常路径与证据状态 ----------


def test_ok_cross_verified_result_shape(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    result = _read(task_id)
    assert result["status"] == "ok"
    assert result["page"] == 1
    assert result["bbox"] == [10, 20, 300, 400]
    assert result["text"] == "12.5"
    assert result["structured"] is None
    assert result["source"] == "vision"
    assert result["evidence_status"] == "verified_cross_modal"
    assert result["model"] == "glm-4v-flash"
    assert result["cached"] is False
    assert result["error"] is None
    assert result["checks"]["cross_verified"] is True
    assert result["checks"]["numbers"][0] == {
        "claim": "12.5",
        "in_text_layer": True,
        "status": "verified_cross_modal",
    }
    assert len(calls) == 1
    prompt = calls[0]["messages"][0]["content"][1]["text"]
    assert "值是多少" in prompt and "第 1 页" in prompt


def test_number_not_in_text_stays_visual_only(tmp_path, monkeypatch):
    task_id, _ = _setup(
        monkeypatch,
        tmp_path,
        content={"answer": "99.9", "numbers": ["99.9"]},
    )
    result = _read(task_id)
    assert result["status"] == "ok"
    assert result["evidence_status"] == "visual_only"
    assert result["checks"]["numbers"][0]["in_text_layer"] is False
    assert result["checks"]["numbers"][0]["status"] == "visual_only"


def test_ocr_task_never_upgraded_to_cross_modal(tmp_path, monkeypatch):
    vr._reset_runtime_state()
    monkeypatch.setenv("DOCWISE_STAGE1_VISION_READ", "true")
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    monkeypatch.setattr(vr, "_render_pdf_region", lambda *a: _png())
    monkeypatch.setattr(
        vr,
        "_http_chat",
        lambda *a: {
            "content": json.dumps({"answer": "12.5", "numbers": ["12.5"]}),
            "usage": {},
        },
    )
    task_id = _make_task(tmp_path, text_source="ocr")
    result = _read(task_id)
    assert result["status"] == "ok"
    assert result["evidence_status"] == "visual_only"
    assert result["checks"]["text_layer_available"] is False


def test_table_malformed_is_conflict_and_structured_kept(tmp_path, monkeypatch):
    content = {
        "answer": "12.5",
        "numbers": ["12.5"],
        "table": {"rows": [["a", "b"], ["12.5"]]},
    }
    task_id, _ = _setup(monkeypatch, tmp_path, content=content)
    result = _read(task_id)
    assert result["status"] == "ok"
    assert result["evidence_status"] == "conflict"
    assert result["structured"] == content["table"]
    assert any("ragged_rows" in c for c in result["checks"]["conflicts"])
    assert result["checks"]["table"]["trust"] == "suspect"


def test_clean_table_is_structured_but_visual_only_trust(tmp_path, monkeypatch):
    content = {
        "answer": "12.5",
        "numbers": ["12.5"],
        "table": {"rows": [["a", "b"], ["12.5", "34"]]},
    }
    task_id, _ = _setup(monkeypatch, tmp_path, content=content)
    result = _read(task_id)
    assert result["status"] == "ok"
    assert result["evidence_status"] == "verified_cross_modal"
    assert result["structured"] is not None
    assert result["checks"]["table"]["trust"] == "visual_only"


def test_empty_table_object_ignored(tmp_path, monkeypatch):
    content = {"answer": "12.5", "numbers": ["12.5"], "table": {"rows": [[]]}}
    task_id, _ = _setup(monkeypatch, tmp_path, content=content)
    result = _read(task_id)
    assert result["status"] == "ok"
    assert result["structured"] is None
    assert result["checks"]["table"] is None
    assert result["evidence_status"] == "verified_cross_modal"


# ---------- 失败态 ----------


def test_invalid_json_response(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(
        vr, "_http_chat", lambda *a: {"content": "not json", "usage": {}}
    )
    result = _read(task_id)
    assert result["status"] == "invalid_response"
    assert result["text"] == ""
    assert result["evidence_status"] == "unverified"
    assert result["failure_state"] == "visual_unavailable"
    assert result["error"]
    assert calls == []


def test_empty_answer_is_invalid_response(tmp_path, monkeypatch):
    task_id, _ = _setup(
        monkeypatch, tmp_path, content={"answer": "\u200b", "numbers": []}
    )
    result = _read(task_id)
    assert result["status"] == "invalid_response"
    assert result["text"] == ""


def test_rate_limited_retries_then_succeeds(tmp_path, monkeypatch):
    attempts = {"n": 0}

    def transport(payload):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise vr._VisionCallError(
                "限流", status="rate_limited", retryable=True
            )
        return {
            "content": json.dumps({"answer": "12.5", "numbers": ["12.5"]}),
            "usage": {},
        }

    task_id, _ = _setup(monkeypatch, tmp_path, transport=transport)
    result = _read(task_id)
    assert result["status"] == "ok"
    assert attempts["n"] == 2


def test_rate_limited_exhausted_returns_rate_limited(tmp_path, monkeypatch):
    def transport(payload):
        raise vr._VisionCallError("限流", status="rate_limited", retryable=True)

    task_id, _ = _setup(monkeypatch, tmp_path, transport=transport)
    result = _read(task_id)
    assert result["status"] == "rate_limited"
    assert result["text"] == ""
    assert result["failure_state"] == "visual_unavailable"


def test_timeout_returns_timeout(tmp_path, monkeypatch):
    def transport(payload):
        raise vr._VisionCallError("超时", status="timeout", retryable=True)

    task_id, _ = _setup(monkeypatch, tmp_path, transport=transport)
    result = _read(task_id)
    assert result["status"] == "timeout"
    assert result["evidence_status"] == "unverified"


def test_http_500_returns_unavailable(tmp_path, monkeypatch):
    def transport(payload):
        raise vr._VisionCallError("HTTP 500", status="unavailable")

    task_id, _ = _setup(monkeypatch, tmp_path, transport=transport)
    result = _read(task_id)
    assert result["status"] == "unavailable"


def test_missing_api_key_returns_unavailable(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
    monkeypatch.setattr(vr, "_api_key", lambda: None)
    result = _read(task_id)
    assert result["status"] == "unavailable"
    assert "密钥" in result["error"]
    assert calls == []


def test_render_failure_returns_unavailable(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)

    def broken(*_a, **_k):
        raise vr._RenderError("渲染环境不可用")

    monkeypatch.setattr(vr, "_render_pdf_region", broken)
    result = _read(task_id)
    assert result["status"] == "unavailable"
    assert "渲染" in result["error"]
    assert calls == []


# ---------- 预算与缓存 ----------


def test_cache_hit_does_not_call_model_again(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    first = _read(task_id)
    second = _read(task_id)
    assert first["cached"] is False
    assert second["cached"] is True
    assert second["status"] == "ok"
    assert second["evidence_status"] == first["evidence_status"]
    assert len(calls) == 1


def test_failure_is_not_cached_as_success(tmp_path, monkeypatch):
    state = {"n": 0}

    def transport(payload):
        state["n"] += 1
        if state["n"] == 1:
            raise vr._VisionCallError("超时", status="timeout", retryable=False)
        return {
            "content": json.dumps({"answer": "12.5", "numbers": ["12.5"]}),
            "usage": {},
        }

    task_id, _ = _setup(monkeypatch, tmp_path, transport=transport)
    first = _read(task_id)
    assert first["status"] == "timeout"
    second = _read(task_id)
    assert second["status"] == "ok"
    assert second["cached"] is False


def test_budget_exceeded_per_task(tmp_path, monkeypatch):
    task_id, calls = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(vr, "MAX_IMAGES_PER_TASK", 1)
    first = _read(task_id, bbox=[10, 20, 300, 400])
    assert first["status"] == "ok"
    second = _read(task_id, bbox=[11, 21, 301, 401])
    assert second["status"] == "budget_exceeded"
    assert second["failure_state"] == "visual_unavailable"
    assert len(calls) == 1


def test_budget_exceeded_per_day(tmp_path, monkeypatch):
    task_id, _ = _setup(monkeypatch, tmp_path)
    monkeypatch.setattr(vr, "MAX_IMAGES_PER_DAY", 1)
    assert _read(task_id, bbox=[10, 20, 300, 400])["status"] == "ok"
    assert _read(task_id, bbox=[11, 21, 301, 401])["status"] == "budget_exceeded"


# ---------- 路由（N52，A 注册后生效） ----------


def _router_client():
    from app.models import User
    from app.routers.vision import router as vision_router

    app = FastAPI()
    app.include_router(vision_router)
    fake_user = User(
        id=TEST_USER_ID, username="tester", password_hash="x", role="user"
    )
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return TestClient(app)


def test_router_disabled_and_ok_and_503(tmp_path, monkeypatch):
    task_id, _ = _setup(monkeypatch, tmp_path)
    client = _router_client()
    resp = client.post(
        f"/api/tasks/{task_id}/vision-read",
        json={"page": 1, "question": "值是多少", "bbox": [10, 20, 300, 400]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["source"] == "vision"

    monkeypatch.setattr(vr, "_api_key", lambda: None)
    resp = client.post(
        f"/api/tasks/{task_id}/vision-read",
        json={
            "page": 1,
            "question": "值是多少",
            "bbox": [11, 21, 301, 401],
        },
    )
    assert resp.status_code == 503
    assert resp.json()["status"] == "unavailable"


def test_router_404_for_non_owner(tmp_path, monkeypatch):
    _setup(monkeypatch, tmp_path)
    other_task = _make_task(tmp_path, user_id=999)
    client = _router_client()
    resp = client.post(
        f"/api/tasks/{other_task}/vision-read",
        json={"page": 1, "question": "q", "bbox": [10, 20, 300, 400]},
    )
    assert resp.status_code == 404


def test_router_disabled_returns_200_disabled(tmp_path, monkeypatch):
    vr._reset_runtime_state()
    monkeypatch.setenv("DOCWISE_STAGE1_VISION_READ", "false")
    task_id = _make_task(tmp_path)
    client = _router_client()
    resp = client.post(
        f"/api/tasks/{task_id}/vision-read",
        json={"page": 1, "question": "q", "bbox": [10, 20, 300, 400]},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "disabled"
