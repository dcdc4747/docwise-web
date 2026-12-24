"""受控视觉补读端点（阶段1 / C2，契约 §4 预留 N46）。

`POST /api/tasks/{task_id}/vision-read`：请求同 `VisionRequest`，响应同
`VisionResult`；需登录与任务归属（非本人 404）；`status=unavailable` 时返回 503
（响应体仍是 `VisionResult`）。

⚠️ 本路由文件由 C2 交付，**由 A 在 `main.py` 注册并更新 `api.json`**；
在 A 注册前它不会出现在应用路由里（契约闸仍为 86 个端点）。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from ..deps import get_current_user, get_db, load_owned_task
from ..models import User
from ..services.vision_read import VisionRequest, read_region

router = APIRouter(prefix="/api/tasks", tags=["vision"])


@router.post("/{task_id}/vision-read")
def vision_read_task(
    task_id: int,
    body: VisionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    load_owned_task(db, user, task_id)
    result = read_region(db, user_id=user.id, task_id=task_id, req=body)
    if result.get("status") == "unavailable":
        return JSONResponse(status_code=503, content=result)
    return result
