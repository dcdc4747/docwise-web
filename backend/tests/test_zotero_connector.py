"""Zotero 连接器契约测试（D2，契约 §7）。

覆盖：
- 无授权/未配置/关闭时的明确状态
  （disabled / not_configured / unauthorized / unavailable）；
- 真实 provider（注入 httpx.MockTransport，只发 GET、只读）与 mock 严格区分；
- 元数据解析、分页、检索、预览、显式导入与去重（DOI + item_key）；
- 凭据不泄漏到错误文本/响应；mock 不计真实成功率；
- 路由 N47–N49 形状与登录要求（路由注册由 A 在 main.py 做，这里用测试 app 挂载）。
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID

from app.connectors import zotero as zotero_mod
from app.connectors.zotero import (
    ZoteroConnector,
    create_connector,
    reset_import_memory,
)
from app.connectors.zotero_mock import MOCK_LIBRARY_ID, MockZoteroConnector
from app.deps import get_current_user
from app.models import User
from app.routers import connectors as connectors_router

SAMPLE_ITEMS = [
    {
        "key": "ITEM001",
        "data": {
            "key": "ITEM001",
            "itemType": "journalArticle",
            "title": "Chiral dynamics in molecular rotation",
            "creators": [
                {"firstName": "Ada", "lastName": "Lovelace"},
                {"name": "Research Group"},
            ],
            "date": "2024",
            "DOI": "10.1000/ABC.001",
            "url": "https://example.org/a",
            "publicationTitle": "Journal of Tests",
            "abstractNote": "An abstract.",
            "tags": [{"tag": "physics"}],
            "collections": ["COL01"],
            "dateAdded": "2024-01-01T00:00:00Z",
            "dateModified": "2024-01-02T00:00:00Z",
        },
    },
    {
        "key": "ITEM002",
        "data": {
            "key": "ITEM002",
            "itemType": "conferencePaper",
            "title": "Second paper without DOI",
            "creators": [{"firstName": "Grace", "lastName": "Hopper"}],
            "date": "2023",
            "collections": ["COL01"],
        },
    },
    {
        "key": "ATT001",
        "data": {"key": "ATT001", "itemType": "attachment", "title": "full.pdf"},
    },
]


def _settings(**overrides):
    base = dict(
        docwise_stage1_zotero=True,
        docwise_stage1_zotero_mode="local_api",
        zotero_local=True,
        zotero_api_key=None,
        zotero_library_id=None,
        zotero_library_type="user",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class _Recorder:
    """记录请求并返回预设响应；断言只发 GET。"""

    def __init__(self, responder):
        self.requests: list[httpx.Request] = []
        self._responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._responder(request)


def _ok_responder(request: httpx.Request) -> httpx.Response:
    if request.url.params.get("limit") == "1":
        return httpx.Response(200, json=SAMPLE_ITEMS[:1])
    return httpx.Response(200, json=SAMPLE_ITEMS)


@pytest.fixture(autouse=True)
def _clean_memory():
    reset_import_memory()
    yield
    reset_import_memory()


# ---- 状态枚举 ----


def test_disabled_by_default_and_never_contacts_network() -> None:
    recorder = _Recorder(_ok_responder)
    connector = ZoteroConnector(
        settings_obj=_settings(docwise_stage1_zotero=False),
        transport=httpx.MockTransport(recorder),
    )
    st = connector.status()
    assert st.state == "disabled"
    assert st.provider == "real"
    assert st.configured is False
    assert connector.list_items().state == "disabled"
    assert connector.preview_import().state == "disabled"
    assert connector.import_items(item_keys=["ITEM001"]).state == "disabled"
    assert recorder.requests == []


def test_local_api_without_zotero_local_is_not_configured() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(zotero_local=False),
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
    )
    st = connector.status()
    assert st.state == "not_configured"
    assert st.provider == "real"
    assert st.configured is False
    assert "ZOTERO_LOCAL" in (st.last_error or "")


def test_web_api_without_credentials_is_not_configured() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(docwise_stage1_zotero_mode="web_api"),
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
    )
    st = connector.status()
    assert st.state == "not_configured"
    assert st.configured is False
    assert "ZOTERO_API_KEY" in (st.last_error or "")


def test_invalid_mode_is_unavailable() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(docwise_stage1_zotero_mode="carrier-pigeon"),
    )
    assert connector.status().state == "unavailable"


# ---- 真实 provider（MockTransport 模拟网络，只读 GET） ----


def test_real_local_api_ok_lists_metadata_and_only_uses_get() -> None:
    recorder = _Recorder(_ok_responder)
    connector = ZoteroConnector(
        settings_obj=_settings(),
        transport=httpx.MockTransport(recorder),
        timeout=1.0,
    )
    st = connector.status()
    assert st.state == "ok"
    assert st.provider == "real"
    assert st.mode == "local_api"
    assert st.library_id is None

    page = connector.list_items(limit=10)
    assert page.state == "ok"
    assert page.provider == "real"
    keys = [item.key for item in page.items]
    assert keys == ["ITEM001", "ITEM002"]  # 附件被过滤
    first = page.items[0].to_dict()
    assert first["title"] == "Chiral dynamics in molecular rotation"
    assert first["doi"] == "10.1000/ABC.001"
    assert first["creators"][0] == {"firstName": "Ada", "lastName": "Lovelace"}
    assert first["creators"][1] == {"name": "Research Group"}
    assert first["dedupe_key"] == "doi:10.1000/abc.001"
    assert first["source"]["provider"] == "real"
    assert first["source"]["mode"] == "local_api"
    assert first["source"]["item_key"] == "ITEM001"
    assert first["source"]["retrieved_at"]
    assert page.items[1].to_dict()["dedupe_key"] == "zotero:ITEM002"

    assert all(req.method == "GET" for req in recorder.requests)
    assert all("Authorization" not in req.headers for req in recorder.requests)
    assert all(
        str(req.url).startswith("http://127.0.0.1:23119/api/")
        for req in recorder.requests
    )


def test_real_web_api_sends_bearer_but_never_leaks_key_in_errors() -> None:
    secret = "zotero-secret-key-123456"
    recorder = _Recorder(_ok_responder)
    connector = ZoteroConnector(
        settings_obj=_settings(
            docwise_stage1_zotero_mode="web_api",
            zotero_local=False,
            zotero_api_key=secret,
            zotero_library_id="42",
        ),
        transport=httpx.MockTransport(recorder),
        timeout=1.0,
    )
    st = connector.status()
    assert st.state == "ok"
    assert st.provider == "real"
    assert st.library_id == "42"
    auth_headers = [req.headers.get("Authorization") for req in recorder.requests]
    assert auth_headers and all(h == f"Bearer {secret}" for h in auth_headers)
    assert all(req.method == "GET" for req in recorder.requests)
    assert secret not in str(st.to_dict())

    # 401 → unauthorized，且错误文本不含 key
    unauthorized = _Recorder(lambda request: httpx.Response(401, json={"error": "no"}))
    bad = ZoteroConnector(
        settings_obj=_settings(
            docwise_stage1_zotero_mode="web_api",
            zotero_local=False,
            zotero_api_key=secret,
            zotero_library_id="42",
        ),
        transport=httpx.MockTransport(unauthorized),
    )
    st_bad = bad.status()
    assert st_bad.state == "unauthorized"
    assert st_bad.last_error and "401" in st_bad.last_error
    assert secret not in str(st_bad.to_dict())


@pytest.mark.parametrize(
    "responder, expected",
    [
        (
            lambda req: (_ for _ in ()).throw(httpx.ConnectError("refused")),
            "unavailable",
        ),
        (
            lambda req: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")),
            "unavailable",
        ),
        (lambda req: httpx.Response(429, json={"error": "rate"}), "unavailable"),
        (lambda req: httpx.Response(500, text="boom"), "unavailable"),
        (lambda req: httpx.Response(200, text="not json"), "unavailable"),
    ],
)
def test_real_failure_modes_map_to_unavailable(responder, expected) -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(),
        transport=httpx.MockTransport(responder),
        timeout=0.5,
    )
    st = connector.status()
    assert st.state == expected
    assert st.last_error
    page = connector.list_items()
    assert page.state == expected
    assert page.items == []


def test_real_list_items_bad_json_shape_is_unavailable() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(),
        transport=httpx.MockTransport(
            _Recorder(lambda req: httpx.Response(200, json={"not": "a list"}))
        ),
    )
    # 探测只看状态码 → ok；列表解析发现结构不对 → unavailable
    page = connector.list_items()
    assert page.state == "unavailable"
    assert "结构" in (page.last_error or "")


def test_real_preview_and_import_dedupe_without_persisting() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(),
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
        user_id=TEST_USER_ID,
    )
    preview = connector.preview_import(collection_key="COL01", limit=10)
    assert preview.state == "ok"
    assert preview.provider == "real"
    assert preview.total == 2
    assert preview.duplicates == []
    assert preview.warnings == []
    assert [item["key"] for item in preview.items] == ["ITEM001", "ITEM002"]

    result = connector.import_items(item_keys=["ITEM001", "ITEM002", "MISSING"])
    assert result.state == "ok"
    assert result.provider == "real"
    assert result.persisted is False
    assert "不落库" in result.message
    assert "MISSING" in result.message
    assert [item["key"] for item in result.accepted] == ["ITEM001", "ITEM002"]
    assert result.skipped_duplicates == []

    again = connector.import_items(item_keys=["ITEM001"])
    assert again.accepted == []
    assert again.skipped_duplicates == ["doi:10.1000/abc.001"]

    preview2 = connector.preview_import(collection_key="COL01")
    assert preview2.duplicates == ["doi:10.1000/abc.001", "zotero:ITEM002"]


def test_import_dedupe_is_per_user() -> None:
    settings_obj = _settings()
    user_a = ZoteroConnector(
        settings_obj=settings_obj,
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
        user_id=1,
    )
    user_b = ZoteroConnector(
        settings_obj=settings_obj,
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
        user_id=2,
    )
    assert len(user_a.import_items(item_keys=["ITEM001"]).accepted) == 1
    assert len(user_b.import_items(item_keys=["ITEM001"]).accepted) == 1
    assert user_a.import_items(item_keys=["ITEM001"]).accepted == []


def test_import_without_connection_does_not_fake_success() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(zotero_local=False),
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
    )
    result = connector.import_items(item_keys=["ITEM001"])
    assert result.state == "not_configured"
    assert result.accepted == []
    assert result.persisted is False
    assert "未连接真实 Zotero 库" in result.message


def test_search_metadata_filters_locally() -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(),
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
    )
    found = connector.search_metadata("grace")
    assert found.state == "ok"
    assert [item.key for item in found.items] == ["ITEM002"]
    by_doi = connector.search_metadata("10.1000/abc.001")
    assert [item.key for item in by_doi.items] == ["ITEM001"]


# ---- Mock 适配器：严格区分 ----


def test_mock_connector_is_explicitly_marked_and_never_real() -> None:
    mock = MockZoteroConnector(settings_obj=_settings(), user_id=TEST_USER_ID)
    st = mock.status()
    assert st.state == "mock"
    assert st.provider == "mock"
    assert st.configured is True
    assert st.library_id == MOCK_LIBRARY_ID

    page = mock.list_items()
    assert page.provider == "mock"
    assert page.state == "mock"
    assert page.items
    for item in page.items:
        data = item.to_dict()
        assert data["source"]["provider"] == "mock"
        assert data["source"]["mock"] is True
        assert data["source"]["library_id"] == MOCK_LIBRARY_ID

    preview = mock.preview_import()
    assert preview.provider == "mock"
    assert preview.state == "mock"
    assert preview.total == 2
    assert any("Mock" in warning for warning in preview.warnings)

    result = mock.import_items(item_keys=["MOCKITEM01"])
    assert result.provider == "mock"
    assert result.state == "mock"
    assert result.persisted is False
    assert len(result.accepted) == 1
    assert result.accepted[0]["source"]["provider"] == "mock"


def test_mock_connector_respects_disabled_switch() -> None:
    mock = MockZoteroConnector(
        settings_obj=_settings(docwise_stage1_zotero=False), user_id=1
    )
    st = mock.status()
    assert st.state == "disabled"
    assert st.provider == "mock"
    assert mock.list_items().items == []
    assert mock.import_items(item_keys=["MOCKITEM01"]).accepted == []


def test_create_connector_uses_mock_only_when_explicit(monkeypatch) -> None:
    monkeypatch.delenv(zotero_mod.ENV_MOCK, raising=False)
    real = create_connector(settings_obj=_settings())
    assert isinstance(real, ZoteroConnector)
    assert real.provider == "real"

    mocked = create_connector(settings_obj=_settings(), mock=True)
    assert isinstance(mocked, MockZoteroConnector)
    assert mocked.provider == "mock"

    monkeypatch.setenv(zotero_mod.ENV_MOCK, "true")
    via_env = create_connector(settings_obj=_settings())
    assert isinstance(via_env, MockZoteroConnector)


# ---- 路由 N47–N49（测试 app 挂载；正式注册由 A 做） ----


def _router_client(connector, monkeypatch) -> TestClient:
    app = FastAPI()
    app.include_router(connectors_router.router)
    fake_user = User(
        id=TEST_USER_ID,
        username="tester",
        display_name="测试用户",
        password_hash="x",
        role="user",
    )
    app.dependency_overrides[get_current_user] = lambda: fake_user
    monkeypatch.setattr(
        connectors_router, "create_connector", lambda **kwargs: connector
    )
    return TestClient(app)


def test_router_status_preview_import_shapes(monkeypatch) -> None:
    connector = ZoteroConnector(
        settings_obj=_settings(),
        transport=httpx.MockTransport(_Recorder(_ok_responder)),
        user_id=TEST_USER_ID,
    )
    client = _router_client(connector, monkeypatch)
    st = client.get("/api/connectors/zotero/status")
    assert st.status_code == 200
    assert st.json()["state"] == "ok"
    assert st.json()["provider"] == "real"

    preview = client.post(
        "/api/connectors/zotero/preview", json={"collection_key": "COL01", "limit": 10}
    )
    assert preview.status_code == 200
    body = preview.json()
    assert body["state"] == "ok"
    assert body["total"] == 2
    assert [item["key"] for item in body["items"]] == ["ITEM001", "ITEM002"]

    imported = client.post(
        "/api/connectors/zotero/import", json={"item_keys": ["ITEM001"]}
    )
    assert imported.status_code == 200
    assert imported.json()["persisted"] is False
    assert [item["key"] for item in imported.json()["accepted"]] == ["ITEM001"]


def test_router_requires_login() -> None:
    app = FastAPI()
    app.include_router(connectors_router.router)
    client = TestClient(app)
    resp = client.get("/api/connectors/zotero/status")
    assert resp.status_code == 401
