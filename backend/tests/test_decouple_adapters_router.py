"""W1-D1：decouple 状态路由测试（只读、未挂载 main.py）。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import settings
from app.routers.decouple import router


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_decouple_status_defaults_legacy(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "legacy")
    resp = _client().get("/api/decouple/status")
    assert resp.status_code == 200
    data = resp.json()
    assert data["contract_version"] == "decoupling-v1.1"
    assert data["enabled"] is False
    assert data["retrieval_backend_configured"] == "legacy"
    assert data["retrieval_backend_effective"] == "legacy"
    assert data["schema_versions"]["translation"] == "translation.v1"


def test_decouple_status_reflects_enabled_backend(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "chunks")
    data = _client().get("/api/decouple/status").json()
    assert data["enabled"] is True
    assert data["retrieval_backend_configured"] == "chunks"
    assert data["retrieval_backend_effective"] == "chunks"

    monkeypatch.setattr(settings, "docwise_decouple_retrieval_backend", "bogus")
    data2 = _client().get("/api/decouple/status").json()
    assert data2["retrieval_backend_configured"] == "legacy"
    assert data2["retrieval_backend_effective"] == "legacy"
