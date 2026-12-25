"""W3-D1：`/api/vision/ingest-jobs` 4 端点测试（契约 §8.3 / §15.7）。

- 自建 FastAPI app 只挂 `routers.vision_jobs.router`（不改 main.py / api.json）；
- 临时库由 conftest 提供；**不调真实视觉模型**（路由不触发任何外部请求）；
- 覆盖 POST（202/200 幂等）/GET 详情/GET 列表/cancel 与开关、迁移、404、422 优先级。
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID, TEST_USERNAME
from sqlalchemy import text

from app import models
from app.config import settings
from app.db import SessionLocal
from app.deps import get_current_user
from app.models import User
from app.routers import vision_jobs as vision_jobs_router
from app.timeutil import utc_now

OTHER_USER_ID = 2
JOB_FIELDS = {
    "job_id",
    "document_id",
    "user_id",
    "parse_artifact_id",
    "schema_version",
    "idempotency_key",
    "status",
    "regions",
    "provider",
    "model",
    "attempts",
    "max_attempts",
    "error_code",
    "error_message",
    "result",
    "lease_until",
    "created_at",
    "started_at",
    "finished_at",
}


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(vision_jobs_router.router)
    fake_user = User(
        id=TEST_USER_ID,
        username=TEST_USERNAME,
        display_name="测试用户",
        password_hash="x",
        role="user",
        is_active=True,
    )
    app.dependency_overrides[get_current_user] = lambda: fake_user
    return TestClient(app)


def _seed_doc(
    *,
    user_id: int = TEST_USER_ID,
    page_count: int = 3,
    status: str = "active",
    archived: bool = False,
    deleted: bool = False,
) -> dict:
    with SessionLocal() as db:
        doc = models.Document(
            user_id=user_id,
            filename="w3-vision.pdf",
            mime="application/pdf",
            source_lang="en",
            target_lang="zh",
            status=status,
        )
        if archived:
            doc.archived_at = utc_now()
        if deleted:
            doc.deleted_at = utc_now()
        db.add(doc)
        db.flush()
        art = models.ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="text-layer",
            status="ok",
            page_count=page_count,
            pages=[],
        )
        db.add(art)
        db.commit()
        return {
            "document_id": doc.document_id,
            "artifact_id": art.parse_artifact_id,
        }


def _insert_job(
    document_id: int,
    *,
    user_id: int = TEST_USER_ID,
    status: str = "queued",
    lease_until=None,
    attempts: int = 0,
    idempotency_key: str | None = None,
    error_code: str | None = None,
    result: dict | None = None,
) -> int:
    with SessionLocal() as db:
        job = models.VisionIngestJob(
            document_id=document_id,
            user_id=user_id,
            idempotency_key=idempotency_key,
            status=status,
            regions=[{"page": 1, "bbox": None, "kind": "auto"}],
            provider="zhipu",
            model="glm-4v-flash",
            attempts=attempts,
            max_attempts=3,
            error_code=error_code,
            result=result,
            lease_until=lease_until,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job.job_id


def _enable(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)


def _assert_error(resp, status: int, code: str) -> dict:
    assert resp.status_code == status, resp.text
    data = resp.json()
    assert set(data.keys()) >= {"detail", "error_code"}
    assert data["error_code"] == code
    assert isinstance(data["detail"], str) and data["detail"]
    assert "Traceback" not in data["detail"]
    assert any("\u4e00" <= ch <= "\u9fff" for ch in data["detail"])
    return data


def _valid_payload(document_id: int, **extra) -> dict:
    payload = {"document_id": document_id, "regions": [{"page": 1}]}
    payload.update(extra)
    return payload


def _job_row(job_id: int) -> models.VisionIngestJob | None:
    with SessionLocal() as db:
        return db.get(models.VisionIngestJob, job_id)


# ---------------------------------------------------------------------------
# 认证
# ---------------------------------------------------------------------------


def test_unauthorized_returns_401() -> None:
    app = FastAPI()
    app.include_router(vision_jobs_router.router)
    client = TestClient(app)
    resp = client.post("/api/vision/ingest-jobs", json={"document_id": 1})
    assert resp.status_code == 401
    resp = client.get("/api/vision/ingest-jobs")
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# POST 创建 / 幂等
# ---------------------------------------------------------------------------


def test_create_ingest_job_202_and_shape(monkeypatch, client) -> None:
    _enable(monkeypatch)
    doc = _seed_doc()
    resp = client.post(
        "/api/vision/ingest-jobs", json=_valid_payload(doc["document_id"])
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert set(body.keys()) == JOB_FIELDS
    assert isinstance(body["job_id"], int) and body["job_id"] >= 1
    assert body["document_id"] == doc["document_id"]
    assert body["user_id"] == TEST_USER_ID
    assert body["parse_artifact_id"] is None
    assert body["schema_version"] == "vision_ingest_job.v2"
    assert body["idempotency_key"] is None
    assert body["status"] == "queued"
    assert body["regions"] == [{"page": 1, "bbox": None, "kind": "auto"}]
    assert body["provider"] == "zhipu"
    assert body["model"] == "glm-4v-flash"
    assert body["attempts"] == 0
    assert body["max_attempts"] == 3
    assert body["error_code"] is None and body["error_message"] is None
    assert body["result"] is None
    assert body["lease_until"] is None
    assert body["started_at"] is None and body["finished_at"] is None
    assert isinstance(body["created_at"], str) and body["created_at"].endswith(
        "+00:00"
    )

    row = _job_row(body["job_id"])
    assert row is not None
    assert row.user_id == TEST_USER_ID
    assert row.status == "queued"
    assert row.provider == "zhipu" and row.model == "glm-4v-flash"


def test_create_with_explicit_artifact_and_normalized_regions(
    monkeypatch, client
) -> None:
    _enable(monkeypatch)
    doc = _seed_doc()
    payload = {
        "document_id": doc["document_id"],
        "parse_artifact_id": doc["artifact_id"],
        "regions": [
            {"page": 2, "bbox": [72, 80, 520, 180], "kind": "table"},
            {"page": 3},
        ],
        "idempotency_key": "  key-1  ",
    }
    resp = client.post("/api/vision/ingest-jobs", json=payload)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["parse_artifact_id"] == doc["artifact_id"]
    assert body["idempotency_key"] == "key-1"
    assert body["regions"] == [
        {"page": 2, "bbox": [72.0, 80.0, 520.0, 180.0], "kind": "table"},
        {"page": 3, "bbox": None, "kind": "auto"},
    ]


def test_create_accepts_20_regions_and_boundary_bbox(
    monkeypatch, client
) -> None:
    _enable(monkeypatch)
    doc = _seed_doc(page_count=3)
    regions = [{"page": 1, "bbox": [0, 0, 1, 1], "kind": "formula"}
               for _ in range(20)]
    resp = client.post(
        "/api/vision/ingest-jobs",
        json={"document_id": doc["document_id"], "regions": regions},
    )
    assert resp.status_code == 202, resp.text
    assert len(resp.json()["regions"]) == 20


def test_post_idempotency_returns_original_job_200(monkeypatch, client) -> None:
    _enable(monkeypatch)
    doc1 = _seed_doc()
    doc2 = _seed_doc()
    payload = _valid_payload(doc1["document_id"], idempotency_key="same-key")

    first = client.post("/api/vision/ingest-jobs", json=payload)
    assert first.status_code == 202
    job_id = first.json()["job_id"]

    second = client.post("/api/vision/ingest-jobs", json=payload)
    assert second.status_code == 200
    assert second.json()["job_id"] == job_id
    with SessionLocal() as db:
        assert (
            db.query(models.VisionIngestJob)
            .filter_by(document_id=doc1["document_id"])
            .count()
            == 1
        )

    # 已推进的状态不被重复提交重置
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job_id)
        job.status = "succeeded"
        job.finished_at = utc_now()
        db.commit()
    again = client.post("/api/vision/ingest-jobs", json=payload)
    assert again.status_code == 200
    assert again.json()["job_id"] == job_id
    assert again.json()["status"] == "succeeded"

    # 同 key 不同文档：互不影响
    other = client.post(
        "/api/vision/ingest-jobs",
        json=_valid_payload(doc2["document_id"], idempotency_key="same-key"),
    )
    assert other.status_code == 202
    assert other.json()["job_id"] != job_id

    # 无 idempotency_key：每次都是新 job
    a = client.post(
        "/api/vision/ingest-jobs", json=_valid_payload(doc1["document_id"])
    )
    b = client.post(
        "/api/vision/ingest-jobs", json=_valid_payload(doc1["document_id"])
    )
    assert a.status_code == 202 and b.status_code == 202
    assert a.json()["job_id"] != b.json()["job_id"]


# ---------------------------------------------------------------------------
# POST 校验 422
# ---------------------------------------------------------------------------


def test_post_validation_errors(monkeypatch, client) -> None:
    _enable(monkeypatch)
    doc = _seed_doc(page_count=3)
    other_doc = _seed_doc(user_id=OTHER_USER_ID)
    did = doc["document_id"]

    bad_payloads: list[dict] = [
        {"regions": [{"page": 1}]},
        {"document_id": "1", "regions": [{"page": 1}]},
        {"document_id": 0, "regions": [{"page": 1}]},
        {"document_id": True, "regions": [{"page": 1}]},
        {"document_id": did},
        {"document_id": did, "regions": []},
        {"document_id": did, "regions": "x"},
        {"document_id": did, "regions": ["x"]},
        {
            "document_id": did,
            "regions": [{"page": 1} for _ in range(21)],
        },
        {"document_id": did, "regions": [{}]},
        {"document_id": did, "regions": [{"page": 0}]},
        {"document_id": did, "regions": [{"page": -1}]},
        {"document_id": did, "regions": [{"page": "1"}]},
        {"document_id": did, "regions": [{"page": True}]},
        {"document_id": did, "regions": [{"page": 4}]},
        {
            "document_id": did,
            "regions": [{"page": 1, "bbox": [0, 0, 10]}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "bbox": [10, 10, 5, 20]}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "bbox": [0, 0, 0, 5]}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "bbox": [-1, 0, 5, 5]}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "bbox": ["a", 0, 5, 5]}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "bbox": [0, 0, 5, True]}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "kind": "unknown"}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1, "kind": 123}],
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "parse_artifact_id": 0,
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "parse_artifact_id": "1",
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "parse_artifact_id": 99999,
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "parse_artifact_id": other_doc["artifact_id"],
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "idempotency_key": "k" * 129,
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "idempotency_key": "   ",
        },
        {
            "document_id": did,
            "regions": [{"page": 1}],
            "idempotency_key": 123,
        },
    ]
    for payload in bad_payloads:
        resp = client.post("/api/vision/ingest-jobs", json=payload)
        _assert_error(resp, 422, "invalid_request")

    resp = client.post(
        "/api/vision/ingest-jobs",
        content=json.dumps([1, 2, 3]),
        headers={"content-type": "application/json"},
    )
    _assert_error(resp, 422, "invalid_request")
    resp = client.post(
        "/api/vision/ingest-jobs",
        content=b"{broken",
        headers={"content-type": "application/json"},
    )
    _assert_error(resp, 422, "invalid_request")


# ---------------------------------------------------------------------------
# POST 404 / 开关 / 迁移顺序
# ---------------------------------------------------------------------------


def test_post_404_hides_document_ownership(monkeypatch, client) -> None:
    _enable(monkeypatch)
    other = _seed_doc(user_id=OTHER_USER_ID)
    archived = _seed_doc(archived=True)
    deleted = _seed_doc(deleted=True)
    archived_status = _seed_doc(status="archived")
    for doc_id in (
        other["document_id"],
        archived["document_id"],
        deleted["document_id"],
        archived_status["document_id"],
        99999,
    ):
        resp = client.post(
            "/api/vision/ingest-jobs", json=_valid_payload(doc_id)
        )
        _assert_error(resp, 404, "document_not_found")


def test_post_switch_off_and_404_precedence(monkeypatch, client) -> None:
    doc = _seed_doc()
    other = _seed_doc(user_id=OTHER_USER_ID)
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)

    resp = client.post(
        "/api/vision/ingest-jobs", json=_valid_payload(doc["document_id"])
    )
    _assert_error(resp, 409, "vision_disabled")
    # 开关先于载荷校验：非法 regions 仍应先报 409 vision_disabled
    resp = client.post(
        "/api/vision/ingest-jobs",
        json={"document_id": doc["document_id"], "regions": []},
    )
    _assert_error(resp, 409, "vision_disabled")
    # 404 先于开关
    resp = client.post(
        "/api/vision/ingest-jobs", json=_valid_payload(other["document_id"])
    )
    _assert_error(resp, 404, "document_not_found")
    with SessionLocal() as db:
        assert db.query(models.VisionIngestJob).count() == 0


def test_post_not_migrated_precedence(monkeypatch, client) -> None:
    _enable(monkeypatch)
    doc = _seed_doc()
    with SessionLocal() as db:
        db.execute(text("DROP TABLE vision_ingest_jobs"))
        db.commit()
    resp = client.post(
        "/api/vision/ingest-jobs", json=_valid_payload(doc["document_id"])
    )
    _assert_error(resp, 409, "not_migrated")
    # 迁移优先级高于载荷校验
    resp = client.post(
        "/api/vision/ingest-jobs",
        json={"document_id": doc["document_id"], "regions": []},
    )
    _assert_error(resp, 409, "not_migrated")
    # 列表：未迁移 409；单 job GET/cancel：404（不 500）
    _assert_error(client.get("/api/vision/ingest-jobs"), 409, "not_migrated")
    _assert_error(
        client.get("/api/vision/ingest-jobs/1"), 404, "job_not_found"
    )
    _assert_error(
        client.post("/api/vision/ingest-jobs/1/cancel"),
        404,
        "job_not_found",
    )


# ---------------------------------------------------------------------------
# GET 详情 / 列表（不受开关门控）
# ---------------------------------------------------------------------------


def test_get_job_detail_ownership_and_switch_independent(
    monkeypatch, client
) -> None:
    _enable(monkeypatch)
    doc = _seed_doc()
    job_id = _insert_job(doc["document_id"], idempotency_key="k1")
    other_job_id = _insert_job(
        _seed_doc(user_id=OTHER_USER_ID)["document_id"], user_id=OTHER_USER_ID
    )

    resp = client.get(f"/api/vision/ingest-jobs/{job_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == JOB_FIELDS
    assert body["job_id"] == job_id
    assert body["idempotency_key"] == "k1"
    assert body["status"] == "queued"

    # 关闭开关后仍可读
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    resp = client.get(f"/api/vision/ingest-jobs/{job_id}")
    assert resp.status_code == 200

    _assert_error(
        client.get(f"/api/vision/ingest-jobs/{other_job_id}"),
        404,
        "job_not_found",
    )
    _assert_error(
        client.get("/api/vision/ingest-jobs/99999"), 404, "job_not_found"
    )


def test_list_jobs_filters_pagination_and_switch_independent(
    monkeypatch, client
) -> None:
    _enable(monkeypatch)
    doc1 = _seed_doc()
    doc2 = _seed_doc()
    other_doc = _seed_doc(user_id=OTHER_USER_ID)
    ids = [
        _insert_job(doc1["document_id"], status="queued"),
        _insert_job(doc1["document_id"], status="running"),
        _insert_job(doc1["document_id"], status="succeeded"),
        _insert_job(doc2["document_id"], status="queued"),
    ]
    _insert_job(other_doc["document_id"], user_id=OTHER_USER_ID)

    resp = client.get("/api/vision/ingest-jobs")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"items", "next_cursor"}
    assert [item["job_id"] for item in body["items"]] == sorted(
        ids, reverse=True
    )
    assert body["next_cursor"] is None
    assert all(item["user_id"] == TEST_USER_ID for item in body["items"])

    filtered_doc = client.get(
        "/api/vision/ingest-jobs", params={"document_id": doc1["document_id"]}
    ).json()
    assert [item["job_id"] for item in filtered_doc["items"]] == sorted(
        ids[:3], reverse=True
    )
    filtered_status = client.get(
        "/api/vision/ingest-jobs", params={"status": "queued"}
    ).json()
    assert [item["job_id"] for item in filtered_status["items"]] == sorted(
        [ids[0], ids[3]], reverse=True
    )

    page1 = client.get("/api/vision/ingest-jobs", params={"limit": 2}).json()
    assert len(page1["items"]) == 2 and page1["next_cursor"]
    page2 = client.get(
        "/api/vision/ingest-jobs",
        params={"limit": 2, "cursor": page1["next_cursor"]},
    ).json()
    assert len(page2["items"]) == 2 and page2["next_cursor"] is None
    seen = [i["job_id"] for i in page1["items"] + page2["items"]]
    assert sorted(seen) == sorted(ids) and len(set(seen)) == len(seen)

    # 关闭开关后仍可列出
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    resp = client.get("/api/vision/ingest-jobs")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 4

    # 参数校验 422
    for params in (
        {"document_id": "abc"},
        {"document_id": 0},
        {"status": "bogus"},
        {"limit": 0},
        {"limit": 101},
        {"limit": "x"},
        {"cursor": "!!!not-a-cursor"},
        {"cursor": "bm90LWEtam9i"},
    ):
        _assert_error(
            client.get("/api/vision/ingest-jobs", params=params),
            422,
            "invalid_request",
        )


# ---------------------------------------------------------------------------
# cancel
# ---------------------------------------------------------------------------


def test_cancel_queued_and_running(monkeypatch, client) -> None:
    _enable(monkeypatch)
    doc = _seed_doc()
    queued_id = _insert_job(doc["document_id"], status="queued")
    running_id = _insert_job(
        doc["document_id"],
        status="running",
        attempts=1,
        lease_until=utc_now() + timedelta(seconds=120),
    )

    resp = client.post(f"/api/vision/ingest-jobs/{queued_id}/cancel")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["job_id"] == queued_id
    assert body["status"] == "cancelled"
    assert body["finished_at"] is not None
    assert body["lease_until"] is None
    row = _job_row(queued_id)
    assert row.status == "cancelled" and row.lease_until is None

    # 关闭开关后仍可取消
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    resp = client.post(f"/api/vision/ingest-jobs/{running_id}/cancel")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "cancelled"
    assert body["lease_until"] is None
    assert body["finished_at"] is not None

    # 再次取消已是终态 → 409 job_terminal
    _assert_error(
        client.post(f"/api/vision/ingest-jobs/{queued_id}/cancel"),
        409,
        "job_terminal",
    )


def test_cancel_terminal_states_return_409(monkeypatch, client) -> None:
    _enable(monkeypatch)
    doc = _seed_doc()
    for status in ("succeeded", "partial", "failed", "cancelled"):
        job_id = _insert_job(
            doc["document_id"],
            status=status,
            error_code="provider_timeout" if status == "failed" else None,
            result={"warnings": []} if status == "partial" else None,
        )
        resp = client.post(f"/api/vision/ingest-jobs/{job_id}/cancel")
        _assert_error(resp, 409, "job_terminal")
        assert _job_row(job_id).status == status


def test_cancel_ownership_and_missing(monkeypatch, client) -> None:
    _enable(monkeypatch)
    other_doc = _seed_doc(user_id=OTHER_USER_ID)
    other_job = _insert_job(
        other_doc["document_id"], user_id=OTHER_USER_ID, status="queued"
    )
    _assert_error(
        client.post(f"/api/vision/ingest-jobs/{other_job}/cancel"),
        404,
        "job_not_found",
    )
    _assert_error(
        client.post("/api/vision/ingest-jobs/99999/cancel"),
        404,
        "job_not_found",
    )
    assert _job_row(other_job).status == "queued"
