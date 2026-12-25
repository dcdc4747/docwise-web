"""WeKnora v2 视觉补读任务 API（D-W3-1，契约 §8.3 / §15.7）。

4 个端点（prefix `/api/vision`）：

- `POST /api/vision/ingest-jobs`（提交任务；202 新建 / 幂等重复 200 原 job）
- `GET  /api/vision/ingest-jobs`（本人任务列表，游标分页）
- `GET  /api/vision/ingest-jobs/{job_id}`（任务详情）
- `POST /api/vision/ingest-jobs/{job_id}/cancel`（取消 queued/running）

口径（契约 §15.7）：
- 仅所有者；非本人与不存在一律 404（`document_not_found` / `job_not_found`），
  不暴露存在性；
- 检查顺序固定（POST）：认证 401 → 文档 404 → 开关 `vision_disabled` 409 →
  表缺失 `not_migrated` 409 → 载荷校验 422 → 建任务 / 幂等返回原 job；
- `GET` / `cancel` **不受开关门控**（关闭后仍可查询/取消，便于清理）；
- `docwise_weknora_vision_worker_enabled` 只控 worker 是否轮询，不影响 API 受理；
- provider / model 写死 `zhipu` / `glm-4v-flash`，不接收客户端指定；
- 业务错误体 `{"detail": "<中文人话>", "error_code": "<code>"}`（§15.6.3）。

⚠️ 路由挂载（`main.py`）与 `api.json` / `docs/contracts/api.md` 更新由 A 完成；
本文件只读写 `vision_ingest_jobs`（不启动 worker、不调视觉模型）。
"""

from __future__ import annotations

import base64
import json
import math
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..decouple.contracts import SCHEMA_VERSIONS, VISION_JOB_STATUSES
from ..deps import get_current_user, get_db
from ..models import User
from ..timeutil import iso_utc, utc_now

router = APIRouter(prefix="/api/vision", tags=["vision-jobs"])

TERMINAL_STATUSES = ("succeeded", "partial", "failed", "cancelled")
ALLOWED_KINDS = ("auto", "figure", "table", "formula", "text")
PROVIDER = "zhipu"
MODEL = "glm-4v-flash"
MAX_REGIONS = 20

_CODE_DETAILS: dict[str, str] = {
    "document_not_found": "文档不存在或无权访问",
    "job_not_found": "视觉任务不存在或无权访问",
    "job_terminal": "任务已结束，不能再取消",
    "vision_disabled": "WeKnora v2 视觉补读功能未开启",
    "not_migrated": "数据库尚未迁移 WeKnora v2 表结构，请先执行迁移脚本",
    "invalid_request": "请求参数不合法",
}


def _error(status_code: int, detail: str, error_code: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail, "error_code": error_code},
    )


def _error_for_code(status_code: int, error_code: str) -> JSONResponse:
    detail = _CODE_DETAILS.get(error_code) or _CODE_DETAILS["invalid_request"]
    return _error(status_code, detail, error_code)


def _v2_enabled() -> bool:
    return bool(getattr(settings, "docwise_weknora_v2_enabled", False))


def _jobs_table_ready(db: Session) -> bool:
    try:
        bind = db.get_bind()
        if bind is None:
            return False
        return "vision_ingest_jobs" in set(sa_inspect(bind).get_table_names())
    except Exception:  # noqa: BLE001 - 探测失败按未迁移处理
        return False


def _owned_document(db: Session, user_id: int, document_id: int) -> Any:
    """返回 Document；不存在/非本人/归档/删除 → None；表缺失 → "missing"。"""
    try:
        return db.scalar(
            select(models.Document).where(
                models.Document.document_id == int(document_id),
                models.Document.user_id == int(user_id),
                models.Document.status == "active",
                models.Document.archived_at.is_(None),
                models.Document.deleted_at.is_(None),
            )
        )
    except OperationalError:
        return "missing"


def _load_owned_job(
    db: Session, user_id: int, job_id: int
) -> models.VisionIngestJob | None:
    try:
        return db.scalar(
            select(models.VisionIngestJob).where(
                models.VisionIngestJob.job_id == int(job_id),
                models.VisionIngestJob.user_id == int(user_id),
            )
        )
    except OperationalError:
        return None


async def _read_json_object(request: Request) -> dict[str, Any] | None:
    try:
        raw = await request.body()
        if not raw:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _parse_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _is_positive_int(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, int) and value >= 1


def _job_to_dict(job: models.VisionIngestJob) -> dict[str, Any]:
    return {
        "job_id": job.job_id,
        "document_id": job.document_id,
        "user_id": job.user_id,
        "parse_artifact_id": job.parse_artifact_id,
        "schema_version": job.schema_version
        or SCHEMA_VERSIONS["vision_ingest_job"],
        "idempotency_key": job.idempotency_key,
        "status": job.status,
        "regions": list(job.regions or []),
        "provider": job.provider,
        "model": job.model,
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "error_code": job.error_code,
        "error_message": job.error_message,
        "result": job.result,
        "lease_until": iso_utc(job.lease_until),
        "created_at": iso_utc(job.created_at),
        "started_at": iso_utc(job.started_at),
        "finished_at": iso_utc(job.finished_at),
    }


def _encode_job_cursor(job_id: int) -> str:
    raw = f"job:{int(job_id)}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_job_cursor(cursor: str) -> int | None:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 - 任意非法游标都按 422
        return None
    if not decoded.startswith("job:"):
        return None
    tail = decoded[4:]
    if not tail.isdigit():
        return None
    value = int(tail)
    return value if value >= 1 else None


def _resolve_artifact(
    db: Session, document_id: int, raw_artifact_id: Any
) -> tuple[int | None, bool, int | None]:
    """解析目标解析产物与页数：返回 (parse_artifact_id, ok, page_count)。

    - 未传：取当前 `is_current=true` 的最新版本（无产物时 page_count=None，不编造）；
    - 显式传入：必须存在且属于该文档，否则 ok=False（→422 invalid_request）。
    """
    try:
        if raw_artifact_id is not None:
            if not _is_positive_int(raw_artifact_id):
                return None, False, None
            artifact = db.scalar(
                select(models.ParseArtifact).where(
                    models.ParseArtifact.parse_artifact_id
                    == int(raw_artifact_id),
                    models.ParseArtifact.document_id == int(document_id),
                )
            )
            if artifact is None:
                return None, False, None
            page_count = (
                int(artifact.page_count)
                if isinstance(artifact.page_count, int)
                and artifact.page_count >= 1
                else None
            )
            return int(artifact.parse_artifact_id), True, page_count
        artifact = db.scalar(
            select(models.ParseArtifact)
            .where(
                models.ParseArtifact.document_id == int(document_id),
                models.ParseArtifact.is_current.is_(True),
            )
            .order_by(models.ParseArtifact.version.desc())
        )
        if artifact is None:
            return None, True, None
        page_count = (
            int(artifact.page_count)
            if isinstance(artifact.page_count, int)
            and artifact.page_count >= 1
            else None
        )
        return None, True, page_count
    except OperationalError:
        # 解析产物表不可查：显式指定的 artifact 无法核对 → 拒绝；否则不设上界
        return None, raw_artifact_id is None, None


def _validate_regions(
    raw_regions: Any, page_count: int | None
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if not isinstance(raw_regions, list) or not raw_regions:
        return None, "补读区域列表不能为空"
    if len(raw_regions) > MAX_REGIONS:
        return None, f"补读区域最多 {MAX_REGIONS} 个"
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(raw_regions, start=1):
        if not isinstance(item, dict):
            return None, f"第 {index} 个补读区域格式不正确"
        page = item.get("page")
        if not _is_positive_int(page):
            return None, f"第 {index} 个补读区域的页码不合法"
        if page_count is not None and page > page_count:
            return None, f"第 {index} 个补读区域的页码超出版面页数"
        bbox = item.get("bbox")
        if bbox is not None:
            if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
                return None, f"第 {index} 个补读区域的坐标框不合法"
            values: list[float] = []
            for raw in bbox:
                if isinstance(raw, bool) or not isinstance(raw, (int, float)):
                    return None, f"第 {index} 个补读区域的坐标框不合法"
                number = float(raw)
                if not math.isfinite(number):
                    return None, f"第 {index} 个补读区域的坐标框不合法"
                values.append(number)
            if not (
                0 <= values[0] < values[2] and 0 <= values[1] < values[3]
            ):
                return None, f"第 {index} 个补读区域的坐标框不合法"
            bbox = values
        kind = item.get("kind", "auto")
        if kind is None:
            kind = "auto"
        if not isinstance(kind, str) or kind not in ALLOWED_KINDS:
            return None, f"第 {index} 个补读区域的类型不合法"
        normalized.append({"page": page, "bbox": bbox, "kind": kind})
    return normalized, None


# ---------------------------------------------------------------------------
# 1) POST /api/vision/ingest-jobs —— 提交视觉补读任务
# ---------------------------------------------------------------------------


@router.post("/ingest-jobs")
async def create_ingest_job(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    body = await _read_json_object(request)
    if body is None:
        return _error(422, "请求体必须是 JSON 对象", "invalid_request")
    document_id = body.get("document_id")
    if not _is_positive_int(document_id):
        return _error(422, "缺少或非法的文档编号", "invalid_request")

    doc = _owned_document(db, user.id, document_id)
    if doc is None:
        return _error_for_code(404, "document_not_found")
    if not _v2_enabled():
        return _error_for_code(409, "vision_disabled")
    if not _jobs_table_ready(db):
        return _error_for_code(409, "not_migrated")

    raw_artifact_id = body.get("parse_artifact_id")
    artifact_id, artifact_ok, page_count = _resolve_artifact(
        db, document_id, raw_artifact_id
    )
    if not artifact_ok:
        return _error(422, "指定的解析产物不存在或不属于该文档", "invalid_request")

    regions, region_error = _validate_regions(body.get("regions"), page_count)
    if regions is None:
        return _error(422, region_error or "补读区域不合法", "invalid_request")

    idempotency_key = body.get("idempotency_key")
    if idempotency_key is not None:
        if (
            not isinstance(idempotency_key, str)
            or not idempotency_key.strip()
            or len(idempotency_key) > 128
        ):
            return _error(422, "幂等键不合法", "invalid_request")
        idempotency_key = idempotency_key.strip()

    if idempotency_key is not None:
        existing = db.scalar(
            select(models.VisionIngestJob).where(
                models.VisionIngestJob.document_id == document_id,
                models.VisionIngestJob.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return JSONResponse(status_code=200, content=_job_to_dict(existing))

    job = models.VisionIngestJob(
        document_id=document_id,
        user_id=user.id,
        parse_artifact_id=artifact_id,
        idempotency_key=idempotency_key,
        status="queued",
        regions=regions,
        provider=PROVIDER,
        model=MODEL,
        attempts=0,
        max_attempts=3,
        created_at=utc_now(),
    )
    try:
        db.add(job)
        db.commit()
        db.refresh(job)
    except IntegrityError:
        # 并发重复提交：回滚后返回既有 job（幂等），不重置状态
        db.rollback()
        if idempotency_key is not None:
            existing = db.scalar(
                select(models.VisionIngestJob).where(
                    models.VisionIngestJob.document_id == document_id,
                    models.VisionIngestJob.idempotency_key
                    == idempotency_key,
                )
            )
            if existing is not None:
                return JSONResponse(
                    status_code=200, content=_job_to_dict(existing)
                )
        raise
    return JSONResponse(status_code=202, content=_job_to_dict(job))


# ---------------------------------------------------------------------------
# 2) GET /api/vision/ingest-jobs —— 本人任务列表（不受开关门控）
# ---------------------------------------------------------------------------


@router.get("/ingest-jobs")
def list_ingest_jobs(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    params = request.query_params
    document_id = None
    document_raw = params.get("document_id")
    if document_raw not in (None, ""):
        document_id = _parse_int(document_raw)
        if document_id is None or document_id < 1:
            return _error(422, "文档编号不合法", "invalid_request")
    status = params.get("status") or None
    if status is not None and status not in VISION_JOB_STATUSES:
        return _error(422, "任务状态不合法", "invalid_request")
    limit = 20
    limit_raw = params.get("limit")
    if limit_raw not in (None, ""):
        parsed_limit = _parse_int(limit_raw)
        if parsed_limit is None or parsed_limit < 1 or parsed_limit > 100:
            return _error(422, "分页大小需在 1 到 100 之间", "invalid_request")
        limit = parsed_limit
    cursor_job_id = None
    cursor_raw = params.get("cursor")
    if cursor_raw not in (None, ""):
        cursor_job_id = _decode_job_cursor(str(cursor_raw))
        if cursor_job_id is None:
            return _error(422, "分页游标不合法", "invalid_request")

    if not _jobs_table_ready(db):
        return _error_for_code(409, "not_migrated")
    stmt = select(models.VisionIngestJob).where(
        models.VisionIngestJob.user_id == user.id
    )
    if document_id is not None:
        stmt = stmt.where(models.VisionIngestJob.document_id == document_id)
    if status is not None:
        stmt = stmt.where(models.VisionIngestJob.status == status)
    if cursor_job_id is not None:
        stmt = stmt.where(models.VisionIngestJob.job_id < cursor_job_id)
    rows = list(
        db.scalars(
            stmt.order_by(models.VisionIngestJob.job_id.desc()).limit(
                limit + 1
            )
        ).all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = (
        _encode_job_cursor(rows[-1].job_id) if has_more and rows else None
    )
    return {
        "items": [_job_to_dict(job) for job in rows],
        "next_cursor": next_cursor,
    }


# ---------------------------------------------------------------------------
# 3) GET /api/vision/ingest-jobs/{job_id} —— 任务详情（不受开关门控）
# ---------------------------------------------------------------------------


@router.get("/ingest-jobs/{job_id}")
def get_ingest_job(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _load_owned_job(db, user.id, job_id)
    if job is None:
        return _error_for_code(404, "job_not_found")
    return _job_to_dict(job)


# ---------------------------------------------------------------------------
# 4) POST /api/vision/ingest-jobs/{job_id}/cancel —— 取消（不受开关门控）
# ---------------------------------------------------------------------------


@router.post("/ingest-jobs/{job_id}/cancel")
def cancel_ingest_job(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = _load_owned_job(db, user.id, job_id)
    if job is None:
        return _error_for_code(404, "job_not_found")
    if job.status in TERMINAL_STATUSES:
        return _error_for_code(409, "job_terminal")
    try:
        result = db.execute(
            update(models.VisionIngestJob)
            .where(
                models.VisionIngestJob.job_id == job.job_id,
                models.VisionIngestJob.user_id == user.id,
                models.VisionIngestJob.status.in_(("queued", "running")),
            )
            .values(
                status="cancelled", finished_at=utc_now(), lease_until=None
            )
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.expire_all()
    refreshed = _load_owned_job(db, user.id, job.job_id)
    if refreshed is None:
        return _error_for_code(404, "job_not_found")
    if result.rowcount == 0:
        # 并发终结（worker 先完成 / 重复取消）：终态不可覆盖
        return _error_for_code(409, "job_terminal")
    return _job_to_dict(refreshed)


__all__ = ["router"]
