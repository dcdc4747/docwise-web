"""连接器路由（D2，契约 §7.1 预留 N47–N49）。

⚠️ 路由注册由 A 在 `main.py` 完成并同步 `backend/.contract/api.json`；
本文件只定义 router，不改 `main.py`。端点：
- N47 `GET  /api/connectors/zotero/status`
- N48 `POST /api/connectors/zotero/preview`
- N49 `POST /api/connectors/zotero/import`

鉴权：需登录；Zotero 数据按用户隔离（进程内去重记忆按 `user_id` 分桶）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..connectors.zotero import create_connector
from ..deps import get_current_user
from ..models import User

router = APIRouter(prefix="/api/connectors", tags=["connectors"])


class PreviewRequest(BaseModel):
    collection_key: str | None = Field(default=None, max_length=64)
    limit: int = Field(default=50, ge=1, le=100)


class ImportRequest(BaseModel):
    item_keys: list[str] = Field(default_factory=list, max_length=100)


@router.get("/zotero/status")
def zotero_status(user: User = Depends(get_current_user)) -> dict:
    """Zotero 连接器状态：如实返回 disabled/not_configured/unauthorized/
    unavailable/mock/ok。"""
    return create_connector(user_id=user.id).status().to_dict()


@router.post("/zotero/preview")
def zotero_preview(
    body: PreviewRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """只读预览：返回可导入的文献元数据与去重提示（不写库）。"""
    connector = create_connector(user_id=user.id)
    return connector.preview_import(
        collection_key=body.collection_key, limit=body.limit
    ).to_dict()


@router.post("/zotero/import")
def zotero_import(
    body: ImportRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """显式导入：校验条目并去重；阶段1不落库（`persisted=false`）。"""
    connector = create_connector(user_id=user.id)
    return connector.import_items(item_keys=body.item_keys).to_dict()
