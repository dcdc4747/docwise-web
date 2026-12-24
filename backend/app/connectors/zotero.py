"""Zotero 只读连接器（D2，契约 §7）。

状态枚举：`disabled | not_configured | unauthorized | unavailable | mock | ok`
- `provider` 只能是 `real` 或 `mock`；mock **显式**标 `provider="mock"`，
  不计真实成功率。
- 只读：只用 HTTP GET；不写 Zotero；不下载附件全文/笔记/批注；
  只取元数据 + 集合 + 附件元信息。
- 凭据：`ZOTERO_API_KEY` 只从 `settings.zotero_api_key` 读，
  不打印、不写日志、不进异常文本。
- 失败：未配置/未授权/未运行/超时/429/解析失败都返回明确状态与中文原因，不影响基础问答。
- 阶段1不落库（契约 §12）：`import_items` 返回校验后的导入结果（`persisted=false`），
  去重记忆只在进程内；落库留给后续经 A 批准的表/接口。
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx

from ..config import settings

LOCAL_BASE_URL = "http://127.0.0.1:23119/api"
WEB_BASE_URL = "https://api.zotero.org"
DEFAULT_TIMEOUT_SECONDS = 5.0
MAX_LIMIT = 100

#: 不是文献条目的类型：列表/预览默认过滤
_NON_BIBLIOGRAPHIC = {"attachment", "note", "annotation"}

#: 进程内已导入记忆：`(user_id, dedupe_key) -> 时间`（不落库；重启清空）
_IMPORT_MEMORY: dict[tuple[int, str], str] = {}

ENV_MOCK = "DOCWISE_STAGE1_ZOTERO_MOCK"

TransportFactory = Callable[[], httpx.BaseTransport] | httpx.BaseTransport | None


def reset_import_memory() -> None:
    """测试用：清掉进程内导入去重记忆。"""
    _IMPORT_MEMORY.clear()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def dedupe_key_for(item: Mapping[str, Any]) -> str:
    """去重键：优先 `doi:<小写 DOI>`，没有 DOI 用 `zotero:<item_key>`（契约 §7.1）。"""
    doi = str(item.get("doi") or "").strip().lower()
    if doi:
        return f"doi:{doi}"
    return f"zotero:{str(item.get('key') or '').strip()}"


@dataclass
class ConnectorStatus:
    state: str
    provider: str = "real"
    mode: str = "local_api"
    configured: bool = False
    library_id: str | None = None
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "provider": self.provider,
            "mode": self.mode,
            "configured": bool(self.configured),
            "library_id": self.library_id,
            "last_error": self.last_error,
        }


@dataclass
class ZoteroItem:
    key: str
    item_type: str
    title: str
    creators: list[dict[str, Any]] = field(default_factory=list)
    date: str | None = None
    doi: str | None = None
    url: str | None = None
    publication_title: str | None = None
    abstract_note: str | None = None
    tags: list[str] = field(default_factory=list)
    collections: list[str] = field(default_factory=list)
    date_added: str | None = None
    date_modified: str | None = None
    attachments: list[dict[str, Any]] = field(default_factory=list)
    source: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "item_type": self.item_type,
            "title": self.title,
            "creators": list(self.creators),
            "date": self.date,
            "doi": self.doi,
            "url": self.url,
            "publication_title": self.publication_title,
            "abstract_note": self.abstract_note,
            "tags": list(self.tags),
            "collections": list(self.collections),
            "date_added": self.date_added,
            "date_modified": self.date_modified,
            "attachments": list(self.attachments),
            "dedupe_key": dedupe_key_for({"doi": self.doi, "key": self.key}),
            "source": dict(self.source),
        }


@dataclass
class ZoteroPage:
    items: list[ZoteroItem] = field(default_factory=list)
    total: int = 0
    cursor: str | None = None
    provider: str = "real"
    state: str = "ok"
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "items": [item.to_dict() for item in self.items],
            "total": int(self.total),
            "cursor": self.cursor,
            "provider": self.provider,
            "state": self.state,
            "last_error": self.last_error,
        }


@dataclass
class ImportPreview:
    state: str
    provider: str
    mode: str
    collection_key: str | None = None
    total: int = 0
    items: list[dict[str, Any]] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "provider": self.provider,
            "mode": self.mode,
            "collection_key": self.collection_key,
            "total": int(self.total),
            "items": list(self.items),
            "duplicates": list(self.duplicates),
            "warnings": list(self.warnings),
            "last_error": self.last_error,
        }


@dataclass
class ImportResult:
    state: str
    provider: str
    accepted: list[dict[str, Any]] = field(default_factory=list)
    skipped_duplicates: list[str] = field(default_factory=list)
    persisted: bool = False
    message: str = ""
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "provider": self.provider,
            "accepted": list(self.accepted),
            "skipped_duplicates": list(self.skipped_duplicates),
            "persisted": bool(self.persisted),
            "message": self.message,
            "last_error": self.last_error,
        }


def _as_creator(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    name = str(raw.get("name") or "").strip()
    if name:
        return {"name": name}
    first = str(raw.get("firstName") or "").strip()
    last = str(raw.get("lastName") or "").strip()
    full = " ".join(part for part in (first, last) if part).strip()
    if not full:
        return None
    return {"firstName": first, "lastName": last}


def _parse_item(
    raw: Mapping[str, Any],
    *,
    provider: str,
    mode: str,
    library_id: str | None,
    retrieved_at: str,
) -> ZoteroItem:
    data = raw.get("data") if isinstance(raw.get("data"), Mapping) else raw
    creators = [
        creator
        for creator in (_as_creator(c) for c in (data.get("creators") or []))
        if creator
    ]
    tags = [
        str(tag.get("tag") if isinstance(tag, Mapping) else tag)
        for tag in (data.get("tags") or [])
        if tag
    ]
    collections = [str(key) for key in (data.get("collections") or []) if key]
    attachments = [
        {
            "key": str(att.get("key") or ""),
            "title": str(att.get("title") or ""),
            "content_type": att.get("contentType"),
            "link_mode": att.get("linkMode"),
        }
        for att in (data.get("attachments") or [])
        if isinstance(att, Mapping)
    ]
    return ZoteroItem(
        key=str(data.get("key") or raw.get("key") or ""),
        item_type=str(data.get("itemType") or "unknown"),
        title=str(data.get("title") or ""),
        creators=creators,
        date=(str(data["date"]) if data.get("date") else None),
        doi=(str(data["DOI"]) if data.get("DOI") else None),
        url=(str(data["url"]) if data.get("url") else None),
        publication_title=(
            str(data["publicationTitle"]) if data.get("publicationTitle") else None
        ),
        abstract_note=(
            str(data["abstractNote"]) if data.get("abstractNote") else None
        ),
        tags=tags,
        collections=collections,
        date_added=(str(data["dateAdded"]) if data.get("dateAdded") else None),
        date_modified=(
            str(data["dateModified"]) if data.get("dateModified") else None
        ),
        attachments=attachments,
        source={
            "provider": provider,
            "mode": mode,
            "library_id": library_id,
            "item_key": str(data.get("key") or raw.get("key") or ""),
            "retrieved_at": retrieved_at,
        },
    )


class ZoteroConnector:
    """真实只读 Zotero 连接器（本机 local API / Web API 只读 Key）。

    测试时可注入 `transport=httpx.MockTransport(...)` 模拟网络，不访问真实 Zotero。
    """

    provider = "real"

    def __init__(
        self,
        *,
        settings_obj: Any | None = None,
        transport: TransportFactory = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        user_id: int | None = None,
    ) -> None:
        self._settings = settings_obj or settings
        self._transport = transport
        self._timeout = float(timeout)
        self._user_id = int(user_id) if user_id is not None else 0

    # ---- 配置读取 ----
    @property
    def mode(self) -> str:
        raw = getattr(self._settings, "docwise_stage1_zotero_mode", "local_api")
        return str(raw or "")

    @property
    def enabled(self) -> bool:
        return bool(getattr(self._settings, "docwise_stage1_zotero", False))

    def _web_library_type(self) -> str:
        value = str(getattr(self._settings, "zotero_library_type", "user") or "user")
        return "groups" if value.strip().lower() in {"group", "groups"} else "users"

    def _web_library_id(self) -> str | None:
        raw = getattr(self._settings, "zotero_library_id", None)
        value = str(raw).strip() if raw else ""
        return value or None

    def _web_api_key(self) -> str | None:
        raw = getattr(self._settings, "zotero_api_key", None)
        value = str(raw).strip() if raw else ""
        return value or None

    def _base_url(self) -> str:
        if self.mode == "web_api":
            return WEB_BASE_URL
        return LOCAL_BASE_URL

    def _items_path(self) -> str:
        if self.mode == "web_api":
            kind = self._web_library_type()
            lib = self._web_library_id() or ""
            return f"/{kind}/{lib}/items"
        return "/users/0/items"

    def _client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {"timeout": self._timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        if self.mode == "local_api":
            # 本机接口不走代理（数据不出本机）
            kwargs["trust_env"] = False
        return httpx.Client(**kwargs)

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", "Zotero-API-Version": "3"}
        if self.mode == "web_api":
            key = self._web_api_key()
            if key:
                headers["Authorization"] = f"Bearer {key}"
        return headers

    # ---- 状态 ----
    def status(self) -> ConnectorStatus:
        mode = self.mode
        if not self.enabled:
            return ConnectorStatus(
                state="disabled",
                provider="real",
                mode=mode or "local_api",
                configured=False,
                library_id=self._web_library_id() if mode == "web_api" else None,
                last_error=None,
            )
        if mode not in {"local_api", "web_api"}:
            return ConnectorStatus(
                state="unavailable",
                provider="real",
                mode=mode,
                configured=False,
                last_error="未知的 Zotero 模式（只支持 local_api / web_api）",
            )
        if mode == "local_api":
            if not bool(getattr(self._settings, "zotero_local", False)):
                return ConnectorStatus(
                    state="not_configured",
                    provider="real",
                    mode=mode,
                    configured=False,
                    last_error=(
                        "未配置 Zotero 本地 API：需本机安装 Zotero 7+ 并开启本地 API，"
                        "同时设置 ZOTERO_LOCAL=true"
                    ),
                )
            return self._probe(
                ConnectorStatus(
                    state="unavailable",
                    provider="real",
                    mode=mode,
                    configured=True,
                    library_id=None,
                )
            )

        # web_api
        library_id = self._web_library_id()
        if not self._web_api_key() or not library_id:
            return ConnectorStatus(
                state="not_configured",
                provider="real",
                mode=mode,
                configured=False,
                library_id=library_id,
                last_error=(
                    "未配置 Zotero Web API 凭据"
                    "（需要只读 ZOTERO_API_KEY 与 ZOTERO_LIBRARY_ID）"
                ),
            )
        return self._probe(
            ConnectorStatus(
                state="unavailable",
                provider="real",
                mode=mode,
                configured=True,
                library_id=library_id,
            )
        )

    def _probe(self, base: ConnectorStatus) -> ConnectorStatus:
        """发一次只读探测（limit=1），按结果定状态；错误文本不含 Key/请求头。"""
        params = {"limit": 1, "format": "json"}
        try:
            with self._client() as client:
                resp = client.get(
                    self._base_url() + self._items_path(),
                    params=params,
                    headers=self._headers(),
                )
        except httpx.TimeoutException:
            base.state = "unavailable"
            base.last_error = "连接 Zotero 超时"
            return base
        except httpx.HTTPError:
            base.state = "unavailable"
            base.last_error = (
                "无法连接本机 Zotero 本地 API（未运行或未开启本地 API）"
                if base.mode == "local_api"
                else "无法连接 Zotero 服务"
            )
            return base
        if resp.status_code in (401, 403):
            base.state = "unauthorized"
            base.last_error = "Zotero 授权失败（401/403）：请检查只读 API Key 与库 ID"
            return base
        if resp.status_code == 429:
            base.state = "unavailable"
            base.last_error = "Zotero 接口限流（429），请稍后重试"
            return base
        if resp.status_code >= 400:
            base.state = "unavailable"
            base.last_error = f"Zotero 返回异常状态（HTTP {resp.status_code}）"
            return base
        try:
            payload = resp.json()
        except (ValueError, json.JSONDecodeError):
            base.state = "unavailable"
            base.last_error = "Zotero 返回内容不是合法 JSON"
            return base
        if not isinstance(payload, list):
            base.state = "unavailable"
            base.last_error = "Zotero 返回结构不符合预期"
            return base
        base.state = "ok"
        base.last_error = None
        return base

    # ---- 读取 ----
    def _fetch_items(
        self, *, limit: int, start: int
    ) -> tuple[list[ZoteroItem], ConnectorStatus]:
        st = self.status()
        if st.state != "ok":
            return [], st
        retrieved_at = _now_iso()
        params = {
            "limit": max(1, min(int(limit), MAX_LIMIT)),
            "start": max(0, int(start)),
            "format": "json",
        }
        try:
            with self._client() as client:
                resp = client.get(
                    self._base_url() + self._items_path(),
                    params=params,
                    headers=self._headers(),
                )
        except httpx.TimeoutException:
            st.state = "unavailable"
            st.last_error = "读取 Zotero 条目超时"
            return [], st
        except httpx.HTTPError:
            st.state = "unavailable"
            st.last_error = "无法连接 Zotero 服务"
            return [], st
        if resp.status_code in (401, 403):
            st.state = "unauthorized"
            st.last_error = "Zotero 授权失败（401/403）"
            return [], st
        if resp.status_code == 429:
            st.state = "unavailable"
            st.last_error = "Zotero 接口限流（429）"
            return [], st
        if resp.status_code >= 400:
            st.state = "unavailable"
            st.last_error = f"Zotero 返回异常状态（HTTP {resp.status_code}）"
            return [], st
        try:
            raw = resp.json()
        except (ValueError, json.JSONDecodeError):
            st.state = "unavailable"
            st.last_error = "Zotero 返回内容不是合法 JSON"
            return [], st
        if not isinstance(raw, list):
            st.state = "unavailable"
            st.last_error = "Zotero 返回结构不符合预期"
            return [], st
        items = [
            _parse_item(
                entry,
                provider="real",
                mode=st.mode,
                library_id=st.library_id,
                retrieved_at=retrieved_at,
            )
            for entry in raw
            if isinstance(entry, Mapping)
        ]
        return items, st

    def list_items(
        self, *, limit: int = 100, cursor: str | None = None
    ) -> ZoteroPage:
        """只读列条目（元数据）；`cursor` 为下一页起始偏移（字符串数字）。"""
        st = self.status()
        if st.state != "ok":
            return ZoteroPage(
                provider="real", state=st.state, last_error=st.last_error
            )
        start = 0
        if cursor:
            try:
                start = max(0, int(cursor))
            except (TypeError, ValueError):
                start = 0
        want = max(1, min(int(limit), MAX_LIMIT))
        items, st = self._fetch_items(limit=want + 1, start=start)
        if st.state != "ok":
            return ZoteroPage(
                provider="real", state=st.state, last_error=st.last_error
            )
        # 多取 1 条判断是否还有下一页；只返回文献条目（跳过附件/笔记/批注）
        regular = [item for item in items if item.item_type not in _NON_BIBLIOGRAPHIC]
        has_more = len(items) > want
        page_items = regular[:want]
        next_cursor = str(start + want) if has_more else None
        return ZoteroPage(
            items=page_items,
            total=len(page_items),
            cursor=next_cursor,
            provider="real",
            state="ok",
        )

    def search_metadata(self, query: str, *, limit: int = 50) -> ZoteroPage:
        """按题名/作者/DOI/标签做本地只读筛选（不写回、不访问外部搜索）。"""
        keyword = str(query or "").strip().lower()
        page = self.list_items(limit=MAX_LIMIT)
        if page.state != "ok":
            return page
        if not keyword:
            return page
        matched: list[ZoteroItem] = []
        for item in page.items:
            haystack = " ".join(
                [
                    item.title,
                    item.doi or "",
                    " ".join(
                        str(value)
                        for c in item.creators
                        for value in (
                            c.get("name"),
                            c.get("firstName"),
                            c.get("lastName"),
                        )
                        if value
                    ),
                    " ".join(item.tags),
                ]
            ).lower()
            if keyword in haystack:
                matched.append(item)
        matched = matched[: max(1, min(int(limit), MAX_LIMIT))]
        return ZoteroPage(
            items=matched,
            total=len(matched),
            cursor=None,
            provider="real",
            state="ok",
        )

    # ---- 导入（预览 → 显式确认；阶段1不落库） ----
    def _memory_key(self, dedupe_key: str) -> tuple[int, str]:
        return (self._user_id, dedupe_key)

    def preview_import(
        self, *, collection_key: str | None = None, limit: int = 50
    ) -> ImportPreview:
        page = self.list_items(limit=min(max(1, int(limit)), MAX_LIMIT))
        if page.state != "ok":
            return ImportPreview(
                state=page.state,
                provider="real",
                mode=self.mode,
                collection_key=collection_key,
                warnings=["未连接真实 Zotero 库：未返回任何条目"],
                last_error=page.last_error,
            )
        selected = [
            item
            for item in page.items
            if collection_key is None or collection_key in item.collections
        ]
        items = [item.to_dict() for item in selected]
        duplicates = [
            item["dedupe_key"]
            for item in items
            if self._memory_key(item["dedupe_key"]) in _IMPORT_MEMORY
        ]
        return ImportPreview(
            state="ok",
            provider="real",
            mode=self.mode,
            collection_key=collection_key,
            total=len(items),
            items=items,
            duplicates=duplicates,
            warnings=[],
        )

    def import_items(self, *, item_keys: list[str]) -> ImportResult:
        """显式导入：校验条目、去重并返回结果；**阶段1不落库**（`persisted=false`）。"""
        keys = [str(key).strip() for key in (item_keys or []) if str(key).strip()]
        if not keys:
            return ImportResult(
                state="invalid_request",
                provider="real",
                message="item_keys 不能为空",
            )
        page = self.list_items(limit=MAX_LIMIT)
        if page.state != "ok":
            return ImportResult(
                state=page.state,
                provider="real",
                message="未连接真实 Zotero 库：未导入任何条目",
                last_error=page.last_error,
            )
        by_key = {item.key: item for item in page.items}
        accepted: list[dict[str, Any]] = []
        skipped: list[str] = []
        missing: list[str] = []
        for key in keys:
            item = by_key.get(key)
            if item is None:
                missing.append(key)
                continue
            dedupe_key = dedupe_key_for({"doi": item.doi, "key": item.key})
            mem_key = self._memory_key(dedupe_key)
            if mem_key in _IMPORT_MEMORY:
                skipped.append(dedupe_key)
                continue
            _IMPORT_MEMORY[mem_key] = _now_iso()
            accepted.append(item.to_dict())
        message = "阶段1不落库：仅返回已校验导入结果（persisted=false）"
        if missing:
            message += f"；未找到条目：{', '.join(missing[:5])}"
        return ImportResult(
            state="ok",
            provider="real",
            accepted=accepted,
            skipped_duplicates=skipped,
            persisted=False,
            message=message,
        )


def _mock_requested(mock: bool | None) -> bool:
    if mock is not None:
        return bool(mock)
    raw = str(os.environ.get(ENV_MOCK, "")).strip().lower()
    return raw in {"1", "true", "yes", "on"}


def create_connector(
    *,
    settings_obj: Any | None = None,
    transport: TransportFactory = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    user_id: int | None = None,
    mock: bool | None = None,
) -> Any:
    """按配置创建连接器；mock 仅在显式要求时启用（`provider="mock"`）。"""
    if _mock_requested(mock):
        from .zotero_mock import MockZoteroConnector

        return MockZoteroConnector(
            settings_obj=settings_obj,
            user_id=user_id,
        )
    return ZoteroConnector(
        settings_obj=settings_obj,
        transport=transport,
        timeout=timeout,
        user_id=user_id,
    )
