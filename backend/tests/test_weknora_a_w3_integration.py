"""A-W3 集成冒烟：13 条 W3 路由已挂进主 app、默认开关关闭、未迁移/开关门控顺序正确。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.config import settings
from app.db import SessionLocal
from app.deps import get_current_user
from app.main import app
from app.models import Document

_W3_ENDPOINTS = [
    ("GET", "/api/chunks"),
    ("GET", "/api/chunks/{chunk_key}"),
    ("GET", "/api/chunks/{chunk_key}/revisions"),
    ("PATCH", "/api/chunks/{chunk_key}"),
    ("POST", "/api/chunks/{chunk_key}/rollback"),
    ("POST", "/api/chunks/{chunk_key}/lock"),
    ("POST", "/api/chunks/{chunk_key}/archive"),
    ("POST", "/api/chunks/{chunk_key}/restore"),
    ("POST", "/api/vision/ingest-jobs"),
    ("GET", "/api/vision/ingest-jobs"),
    ("GET", "/api/vision/ingest-jobs/{job_id}"),
    ("POST", "/api/vision/ingest-jobs/{job_id}/cancel"),
    ("GET", "/api/decouple/status"),
]


def _make_document() -> int:
    with SessionLocal() as session:
        doc = Document(user_id=TEST_USER_ID, filename="a.pdf")
        session.add(doc)
        session.commit()
        return doc.document_id


def test_w3_routes_mounted_in_main_app() -> None:
    paths = app.openapi()["paths"]
    missing = []
    for method, path in _W3_ENDPOINTS:
        if method.lower() not in paths.get(path, {}):
            missing.append((method, path))
    assert not missing, f"主 app 缺少 W3 路由: {missing}"


def test_decouple_status_mounted_and_readonly() -> None:
    client = TestClient(app)
    resp = client.get("/api/decouple/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["contract_version"] == "weknora-v2.0"
    assert body["enabled"] is False
    assert body["retrieval_backend_effective"] == "legacy"


def test_default_switches_off_and_gating() -> None:
    assert settings.docwise_weknora_v2_enabled is False
    assert settings.docwise_weknora_vision_worker_enabled is False
    doc_id = _make_document()
    client = TestClient(app)

    resp = client.get(f"/api/chunks?document_id={doc_id}")
    assert resp.status_code == 409
    assert resp.json()["error_code"] == "feature_disabled"

    resp = client.post(
        "/api/vision/ingest-jobs",
        json={"document_id": doc_id, "regions": [{"page": 1}]},
    )
    assert resp.status_code == 409
    assert resp.json()["error_code"] == "vision_disabled"

    # GET 列表不受开关门控（关闭后仍可读）
    resp = client.get("/api/vision/ingest-jobs")
    assert resp.status_code == 200
    assert resp.json()["items"] == []


def test_w3_routes_require_auth() -> None:
    app.dependency_overrides.pop(get_current_user, None)
    client = TestClient(app)
    assert client.get("/api/chunks").status_code == 401
    assert client.post("/api/vision/ingest-jobs", json={}).status_code == 401
