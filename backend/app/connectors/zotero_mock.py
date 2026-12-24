"""Zotero 显式 Mock 适配器（D2）。

⚠️ 只用于离线契约测试与演示：`provider="mock"`、`state="mock"`、数据全部是合成样本
（每条带 `_mock: true`），**不得计入真实 Zotero 接入成功率，也不得冒充真实连接**。
无授权/未配置时真实连接器的状态是 `not_configured` / `unauthorized`，不会落到这里；
只有显式 `mock=True` 或环境变量 `DOCWISE_STAGE1_ZOTERO_MOCK=true` 才会启用本适配器。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .zotero import (
    _IMPORT_MEMORY,
    MAX_LIMIT,
    ConnectorStatus,
    ImportPreview,
    ImportResult,
    ZoteroItem,
    ZoteroPage,
    dedupe_key_for,
)

MOCK_LIBRARY_ID = "mock-library-0001"

# 合成样本（非真实用户数据）：两条文献 + 附件元信息 + 集合
_MOCK_ITEMS: list[dict[str, Any]] = [
    {
        "key": "MOCKITEM01",
        "itemType": "journalArticle",
        "title": "合成样本：手性时间结构与分子旋转（Mock 数据）",
        "creators": [
            {"firstName": "San", "lastName": "Zhang"},
            {"firstName": "Si", "lastName": "Li"},
        ],
        "date": "2024",
        "DOI": "10.0000/mock.0001",
        "url": "https://example.invalid/mock/0001",
        "publicationTitle": "Mock Journal of Synthetic Samples",
        "abstractNote": "这是离线契约测试用的合成摘要，不代表任何真实文献。",
        "tags": [{"tag": "mock"}, {"tag": "synthetic"}],
        "collections": ["MOCKCOL01"],
        "dateAdded": "2024-01-01T00:00:00Z",
        "dateModified": "2024-01-02T00:00:00Z",
        "attachments": [
            {
                "key": "MOCKATT01",
                "title": "合成附件（仅元信息）",
                "contentType": "application/pdf",
                "linkMode": "imported_file",
            }
        ],
        "_mock": True,
    },
    {
        "key": "MOCKITEM02",
        "itemType": "conferencePaper",
        "title": "合成样本：无 DOI 的会议论文（Mock 数据）",
        "creators": [{"name": "合成作者组"}],
        "date": "2023",
        "url": "https://example.invalid/mock/0002",
        "publicationTitle": "Mock Conference",
        "tags": [{"tag": "mock"}],
        "collections": ["MOCKCOL01"],
        "dateAdded": "2023-06-01T00:00:00Z",
        "dateModified": "2023-06-02T00:00:00Z",
        "_mock": True,
    },
]

_MOCK_COLLECTIONS: list[dict[str, Any]] = [
    {"key": "MOCKCOL01", "name": "合成集合（Mock）", "numItems": 2}
]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class MockZoteroConnector:
    """显式 mock：同样的只读接口，但所有输出都带 `provider="mock"`。"""

    provider = "mock"

    def __init__(self, *, settings_obj: Any | None = None, user_id: int | None = None):
        self._settings = settings_obj
        self._user_id = int(user_id) if user_id is not None else 0

    @property
    def mode(self) -> str:
        if self._settings is None:
            return "local_api"
        return str(
            getattr(self._settings, "docwise_stage1_zotero_mode", "local_api")
            or "local_api"
        )

    @property
    def enabled(self) -> bool:
        if self._settings is None:
            return True
        return bool(getattr(self._settings, "docwise_stage1_zotero", False))

    def status(self) -> ConnectorStatus:
        if not self.enabled:
            return ConnectorStatus(
                state="disabled",
                provider="mock",
                mode=self.mode,
                configured=False,
                library_id=None,
                last_error=None,
            )
        return ConnectorStatus(
            state="mock",
            provider="mock",
            mode=self.mode,
            configured=True,
            library_id=MOCK_LIBRARY_ID,
            last_error=None,
        )

    def _items(self) -> list[ZoteroItem]:
        retrieved_at = _now_iso()
        items: list[ZoteroItem] = []
        for raw in _MOCK_ITEMS:
            item = ZoteroItem(
                key=raw["key"],
                item_type=raw["itemType"],
                title=raw["title"],
                creators=list(raw.get("creators") or []),
                date=raw.get("date"),
                doi=raw.get("DOI"),
                url=raw.get("url"),
                publication_title=raw.get("publicationTitle"),
                abstract_note=raw.get("abstractNote"),
                tags=[str(t["tag"]) for t in (raw.get("tags") or [])],
                collections=list(raw.get("collections") or []),
                date_added=raw.get("dateAdded"),
                date_modified=raw.get("dateModified"),
                attachments=[
                    {
                        "key": str(att.get("key") or ""),
                        "title": str(att.get("title") or ""),
                        "content_type": att.get("contentType"),
                        "link_mode": att.get("linkMode"),
                    }
                    for att in (raw.get("attachments") or [])
                ],
                source={
                    "provider": "mock",
                    "mode": "mock",
                    "library_id": MOCK_LIBRARY_ID,
                    "item_key": raw["key"],
                    "retrieved_at": retrieved_at,
                    "mock": True,
                },
            )
            items.append(item)
        return items

    def list_items(
        self, *, limit: int = 100, cursor: str | None = None
    ) -> ZoteroPage:
        st = self.status()
        if st.state != "mock":
            return ZoteroPage(provider="mock", state=st.state, last_error=st.last_error)
        start = 0
        if cursor:
            try:
                start = max(0, int(cursor))
            except (TypeError, ValueError):
                start = 0
        want = max(1, min(int(limit), MAX_LIMIT))
        items = self._items()
        page = items[start : start + want]
        next_cursor = str(start + want) if start + want < len(items) else None
        return ZoteroPage(
            items=page,
            total=len(page),
            cursor=next_cursor,
            provider="mock",
            state="mock",
        )

    def list_collections(self) -> list[dict[str, Any]]:
        """集合元信息（mock 返回合成集合）。"""
        if self.status().state != "mock":
            return []
        return [dict(entry) for entry in _MOCK_COLLECTIONS]

    def search_metadata(self, query: str, *, limit: int = 50) -> ZoteroPage:
        keyword = str(query or "").strip().lower()
        page = self.list_items(limit=MAX_LIMIT)
        if page.state != "mock":
            return page
        if not keyword:
            return page
        matched = []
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
            provider="mock",
            state="mock",
        )

    def preview_import(
        self, *, collection_key: str | None = None, limit: int = 50
    ) -> ImportPreview:
        st = self.status()
        if st.state != "mock":
            return ImportPreview(
                state=st.state,
                provider="mock",
                mode=self.mode,
                collection_key=collection_key,
                warnings=["Mock 连接器未启用"],
                last_error=st.last_error,
            )
        page = self.list_items(limit=min(max(1, int(limit)), MAX_LIMIT))
        selected = [
            item
            for item in page.items
            if collection_key is None or collection_key in item.collections
        ]
        items = [item.to_dict() for item in selected]
        duplicates = [
            item["dedupe_key"]
            for item in items
            if (self._user_id, item["dedupe_key"]) in _IMPORT_MEMORY
        ]
        return ImportPreview(
            state="mock",
            provider="mock",
            mode=self.mode,
            collection_key=collection_key,
            total=len(items),
            items=items,
            duplicates=duplicates,
            warnings=["当前为 Mock 合成数据，不代表真实 Zotero 库"],
        )

    def import_items(self, *, item_keys: list[str]) -> ImportResult:
        st = self.status()
        keys = [str(key).strip() for key in (item_keys or []) if str(key).strip()]
        if not keys:
            return ImportResult(
                state="invalid_request", provider="mock", message="item_keys 不能为空"
            )
        if st.state != "mock":
            return ImportResult(
                state=st.state,
                provider="mock",
                message="Mock 连接器未启用：未导入任何条目",
                last_error=st.last_error,
            )
        by_key = {item.key: item for item in self._items()}
        accepted: list[dict[str, Any]] = []
        skipped: list[str] = []
        missing: list[str] = []
        for key in keys:
            item = by_key.get(key)
            if item is None:
                missing.append(key)
                continue
            dedupe_key = dedupe_key_for({"doi": item.doi, "key": item.key})
            mem_key = (self._user_id, dedupe_key)
            if mem_key in _IMPORT_MEMORY:
                skipped.append(dedupe_key)
                continue
            _IMPORT_MEMORY[mem_key] = _now_iso()
            accepted.append(item.to_dict())
        message = "阶段1不落库：仅返回 Mock 已校验导入结果（persisted=false）"
        if missing:
            message += f"；未找到条目：{', '.join(missing[:5])}"
        return ImportResult(
            state="mock",
            provider="mock",
            accepted=accepted,
            skipped_duplicates=skipped,
            persisted=False,
            message=message,
        )
