"""外部连接器（D2）：Zotero 只读连接器。

- `zotero.py`：`ZoteroConnector`（真实只读：本机 local API 或 Web API
  只读 Key）+ 状态/数据模型。
- `zotero_mock.py`：显式 mock 适配器（`provider="mock"`，合成数据，绝不冒充真实库）。
"""

from __future__ import annotations

from .zotero import (
    ConnectorStatus,
    ImportPreview,
    ImportResult,
    ZoteroConnector,
    ZoteroItem,
    ZoteroPage,
    create_connector,
    reset_import_memory,
)
from .zotero_mock import MockZoteroConnector

__all__ = [
    "ConnectorStatus",
    "ImportPreview",
    "ImportResult",
    "MockZoteroConnector",
    "ZoteroConnector",
    "ZoteroItem",
    "ZoteroPage",
    "create_connector",
    "reset_import_memory",
]
