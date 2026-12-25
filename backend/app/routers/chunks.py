"""WeKnora v2 块管理 API（D-W3-1，契约 §9 / §15.6 / §15.7 / §15.8）。

8 个端点（prefix `/api/chunks`）：

- `GET    /api/chunks`（列表，游标分页）
- `GET    /api/chunks/{chunk_key}`（详情）
- `GET    /api/chunks/{chunk_key}/revisions`（修订历史，倒序）
- `PATCH  /api/chunks/{chunk_key}`（编辑 → 新修订 + 重索引三态）
- `POST   /api/chunks/{chunk_key}/rollback`（回滚到更早修订）
- `POST   /api/chunks/{chunk_key}/lock`（锁定/解锁）
- `POST   /api/chunks/{chunk_key}/archive`（软归档）
- `POST   /api/chunks/{chunk_key}/restore`（恢复归档）

口径（契约 §15.6 / §15.7）：
- 仅文档所有者；非本人与不存在一律 404，不暴露存在性；
- 检查顺序固定：认证 401 → 文档/块 404 → 开关 409 `feature_disabled` →
  表/列缺失 409 `not_migrated` → 载荷校验 422 → 业务；
- 业务错误体 `{"detail": "<中文人话>", "error_code": "<code>"}`（§15.6.3）；
- 所有读写/修订/回滚都委托 `get_retrieval_service()` facade 的冻结管理方法
  （`ChunkAdminService`，契约 §15.6.1），路由不直接改 `retrieval_chunks` /
  `retrieval_chunk_revisions` / FTS。仅"块归属预检"用只读 SELECT 判断 404 隐藏。

⚠️ 路由挂载（`main.py`）与 `api.json` / `docs/contracts/api.md` 更新由 A 完成；
本文件不挂载、不改契约清单。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..decouple import retrieval_service
from ..decouple.chunk_edit import (
    ChunkNotEditableError,
    ChunkNotFoundError,
    RevisionNotFoundError,
    RollbackError,
)
from ..decouple.contracts import (
    ChunkAdminUnavailableError,
    ChunkGenerationNotFoundError,
    ChunkInvalidRequestError,
    ChunkMigrationRequiredError,
    ChunkRevisionConflictError,
    FeatureDisabledError,
)
from ..deps import get_current_user, get_db
from ..models import User

router = APIRouter(prefix="/api/chunks", tags=["chunks"])

_CODE_DETAILS: dict[str, str] = {
    "document_not_found": "文档不存在或无权访问",
    "chunk_not_found": "检索块不存在或无权访问",
    "revision_not_found": "目标修订不存在",
    "generation_not_found": "指定的切块代不存在或不属于该文档",
    "chunk_not_editable": "该块不可编辑或不可归档（表格块/受保护块/已归档）",
    "invalid_rollback": "只能回滚到更早的修订",
    "revision_conflict": "修订号已变化，请刷新后重试",
    "not_migrated": "数据库尚未迁移 WeKnora v2 表结构，请先执行迁移脚本",
    "feature_disabled": "WeKnora v2 功能未开启",
    "invalid_request": "请求参数不合法",
    "invalid_text": "块文本不能为空",
}

# 路由依赖的 v2 表/列（缺任一即 409 not_migrated；只读探测，不建表）
_CHUNK_TABLES = ("chunk_generations", "embedding_cache", "retrieval_chunks",
                 "retrieval_chunk_revisions", "documents")
_CHUNK_COLUMNS = {
    "documents": ("active_generation",),
    "retrieval_chunk_revisions": ("generation",),
    "retrieval_chunks": (
        "generation",
        "chunker_version",
        "logical_key",
        "node_ids",
        "protected_kinds",
        "table_row_start",
        "table_row_end",
        "carried_from_generation",
        "upstream_changed",
        "source_orphaned",
    ),
}


def get_retrieval_service():
    """facade 入口（薄封装：测试可替换本模块符号或 retrieval_service 里的同名函数）。"""
    return retrieval_service.get_retrieval_service()


def _resolve_service():
    """取可用管理能力的 facade；legacy 后端 → None（路由映射 409 not_migrated）。"""
    service = get_retrieval_service()
    if str(getattr(service, "name", "") or "") == "legacy":
        return None
    return service


# ---------------------------------------------------------------------------
# 通用工具：错误体 / 开关 / 迁移就绪 / 只读归属预检
# ---------------------------------------------------------------------------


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


def _chunks_schema_ready(db: Session) -> bool:
    """探测 v2 表/列是否就绪（只读 inspector；失败按未迁移处理）。"""
    try:
        bind = db.get_bind()
        if bind is None:
            return False
        inspector = sa_inspect(bind)
        tables = set(inspector.get_table_names())
        if not set(_CHUNK_TABLES) <= tables:
            return False
        for table, required in _CHUNK_COLUMNS.items():
            present = {col["name"] for col in inspector.get_columns(table)}
            if not set(required) <= present:
                return False
        return True
    except Exception:  # noqa: BLE001 - 探测失败按未迁移处理
        return False


def _owned_document(
    db: Session, user_id: int, document_id: int
) -> Any:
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


def _chunk_owned_state(
    db: Session, user_id: int, chunk_key: str
) -> bool | None:
    """只读归属预检：True=存在且属当前用户；False=不存在/非本人；None=无法探测。"""
    try:
        hit = db.scalar(
            select(models.RetrievalChunk.chunk_id)
            .join(
                models.Document,
                models.Document.document_id
                == models.RetrievalChunk.document_id,
            )
            .where(
                models.RetrievalChunk.chunk_key == chunk_key,
                models.Document.user_id == int(user_id),
                models.Document.status == "active",
                models.Document.archived_at.is_(None),
                models.Document.deleted_at.is_(None),
            )
            .limit(1)
        )
        return hit is not None
    except OperationalError:
        return None


def _gate_document(db: Session, user: User, document_id: int) -> JSONResponse | None:
    """文档维度前置检查：404 → 开关 409 → 迁移 409（固定顺序）。"""
    doc = _owned_document(db, user.id, document_id)
    if doc is None:
        return _error_for_code(404, "document_not_found")
    if not _v2_enabled():
        return _error_for_code(409, "feature_disabled")
    if not _chunks_schema_ready(db):
        return _error_for_code(409, "not_migrated")
    return None


def _gate_chunk(db: Session, user: User, chunk_key: str) -> JSONResponse | None:
    """块维度前置检查：404 → 开关 409 → 迁移 409（固定顺序）。"""
    owned = _chunk_owned_state(db, user.id, chunk_key)
    if owned is False:
        return _error_for_code(404, "chunk_not_found")
    if not _v2_enabled():
        return _error_for_code(409, "feature_disabled")
    if not _chunks_schema_ready(db):
        return _error_for_code(409, "not_migrated")
    return None


def _parse_int(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _json_error_code(exc: Exception) -> JSONResponse | None:
    """服务层异常 → HTTP（契约 §15.6 映射表）。未识别异常返回 None（交上层抛出）。"""
    if isinstance(exc, ChunkNotFoundError):
        code = str(getattr(exc, "error_code", "") or "chunk_not_found")
        if code not in ("chunk_not_found", "document_not_found"):
            code = "chunk_not_found"
        return _error_for_code(404, code)
    if isinstance(exc, RevisionNotFoundError):
        return _error_for_code(404, "revision_not_found")
    if isinstance(exc, ChunkGenerationNotFoundError):
        return _error_for_code(404, "generation_not_found")
    if isinstance(exc, ChunkNotEditableError):
        return _error_for_code(409, "chunk_not_editable")
    if isinstance(exc, RollbackError):
        return _error_for_code(409, "invalid_rollback")
    if isinstance(exc, ChunkRevisionConflictError):
        return _error_for_code(409, "revision_conflict")
    if isinstance(exc, (ChunkMigrationRequiredError, ChunkAdminUnavailableError)):
        return _error_for_code(409, "not_migrated")
    if isinstance(exc, FeatureDisabledError):
        return _error_for_code(409, "feature_disabled")
    if isinstance(exc, ChunkInvalidRequestError):
        code = str(getattr(exc, "error_code", "") or "invalid_request")
        if code not in ("invalid_request", "invalid_text"):
            code = "invalid_request"
        return _error_for_code(422, code)
    return None


def _handle_service_error(exc: Exception) -> JSONResponse:
    mapped = _json_error_code(exc)
    if mapped is not None:
        return mapped
    raise exc


def _as_dict(obj: Any) -> Any:
    if isinstance(obj, dict):
        return obj
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    return obj


def _index_state_of(chunk: Any) -> str:
    if isinstance(chunk, dict):
        return str(chunk.get("index_state") or "")
    return str(getattr(chunk, "index_state", "") or "")


def _reindex_payload(chunk: Any, reindex: bool) -> dict[str, Any]:
    """重索引三态（契约 §15.6.4）：false→skipped；true且 fresh→ready；否则 deferred。"""
    state = _index_state_of(chunk)
    if not reindex:
        return {
            "synced": True,
            "index_state": state or "stale",
            "embedding_status": "skipped",
        }
    if state == "fresh":
        return {
            "synced": True,
            "index_state": "fresh",
            "embedding_status": "ready",
        }
    return {
        "synced": True,
        "index_state": "stale",
        "embedding_status": "deferred",
    }


async def _read_json_object(request: Request) -> dict[str, Any] | None:
    try:
        raw = await request.body()
        if not raw:
            return None
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _parse_optional_generation(request: Request) -> str | None:
    raw = request.query_params.get("generation")
    if raw is None:
        return None
    value = str(raw).strip()
    return value or None


def _valid_int_param(value: Any, *, minimum: int = 1) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= minimum else None


# ---------------------------------------------------------------------------
# 1) GET /api/chunks —— 块列表（游标分页）
# ---------------------------------------------------------------------------


@router.get("")
def list_chunks(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    params = request.query_params
    document_id = _parse_int(params.get("document_id"))
    if document_id is None or document_id < 1:
        return _error(422, "缺少或非法的文档编号", "invalid_request")
    gate = _gate_document(db, user, document_id)
    if gate is not None:
        return gate

    generation = params.get("generation")
    generation = generation.strip() if isinstance(generation, str) else ""
    chunk_type = params.get("chunk_type") or None
    status = params.get("status") or None
    page = None
    page_raw = params.get("page")
    if page_raw not in (None, ""):
        page = _parse_int(page_raw)
        if page is None or page < 1:
            return _error(422, "页码必须是正整数", "invalid_request")
    limit = 50
    limit_raw = params.get("limit")
    if limit_raw not in (None, ""):
        parsed_limit = _parse_int(limit_raw)
        if parsed_limit is None or parsed_limit < 1 or parsed_limit > 200:
            return _error(422, "分页大小需在 1 到 200 之间", "invalid_request")
        limit = parsed_limit
    cursor = params.get("cursor")
    cursor = cursor.strip() if isinstance(cursor, str) and cursor.strip() else None

    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        result = service.list_chunks(
            user_id=user.id,
            document_id=document_id,
            generation=generation or None,
            chunk_type=chunk_type,
            status=status,
            page=page,
            limit=limit,
            cursor=cursor,
        )
    except Exception as exc:  # noqa: BLE001 - 统一按 §15.6 映射
        return _handle_service_error(exc)
    items = [_as_dict(item) for item in list(getattr(result, "items", []) or [])]
    return {
        "items": items,
        "next_cursor": getattr(result, "next_cursor", None),
        "generation": getattr(result, "generation", None),
    }


# ---------------------------------------------------------------------------
# 2) GET /api/chunks/{chunk_key} —— 块详情
# ---------------------------------------------------------------------------


@router.get("/{chunk_key}")
def get_chunk(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    generation = _parse_optional_generation(request)
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        chunk = service.get_chunk(
            user_id=user.id, chunk_key=chunk_key, generation=generation
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return _as_dict(chunk)


# ---------------------------------------------------------------------------
# 3) GET /api/chunks/{chunk_key}/revisions —— 修订历史
# ---------------------------------------------------------------------------


@router.get("/{chunk_key}/revisions")
def list_chunk_revisions(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    limit = 200
    limit_raw = request.query_params.get("limit")
    if limit_raw not in (None, ""):
        parsed_limit = _parse_int(limit_raw)
        if parsed_limit is None or parsed_limit < 1 or parsed_limit > 200:
            return _error(422, "分页大小需在 1 到 200 之间", "invalid_request")
        limit = parsed_limit
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        rows = service.list_chunk_revisions(
            user_id=user.id, chunk_key=chunk_key, limit=limit
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return {"items": [_as_dict(item) for item in list(rows or [])]}


# ---------------------------------------------------------------------------
# 4) PATCH /api/chunks/{chunk_key} —— 编辑块
# ---------------------------------------------------------------------------


@router.patch("/{chunk_key}")
async def patch_chunk(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    body = await _read_json_object(request)
    if body is None:
        return _error(422, "请求体必须是 JSON 对象", "invalid_request")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        return _error(422, _CODE_DETAILS["invalid_text"], "invalid_text")
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return _error(422, "备注必须是字符串", "invalid_request")
    expected_revision = body.get("expected_revision")
    if expected_revision is not None and _valid_int_param(expected_revision) is None:
        return _error(422, "期望修订号必须是正整数", "invalid_request")
    reindex_raw = body.get("reindex", True)
    if reindex_raw is None:
        reindex = True
    elif isinstance(reindex_raw, bool):
        reindex = reindex_raw
    else:
        return _error(422, "重索引开关必须是布尔值", "invalid_request")
    generation = _parse_optional_generation(request)
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        chunk = service.edit_chunk(
            user_id=user.id,
            chunk_key=chunk_key,
            text=text,
            note=note,
            expected_revision=expected_revision,
            reindex=reindex,
            generation=generation,
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return {
        "chunk": _as_dict(chunk),
        "reindex": _reindex_payload(chunk, reindex),
    }


# ---------------------------------------------------------------------------
# 5) POST /api/chunks/{chunk_key}/rollback —— 回滚到更早修订
# ---------------------------------------------------------------------------


@router.post("/{chunk_key}/rollback")
async def rollback_chunk(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    body = await _read_json_object(request)
    if body is None:
        return _error(422, "请求体必须是 JSON 对象", "invalid_request")
    revision = _valid_int_param(body.get("revision"))
    if revision is None:
        return _error(422, "目标修订号必须是正整数", "invalid_request")
    expected_revision = body.get("expected_revision")
    if expected_revision is not None and _valid_int_param(expected_revision) is None:
        return _error(422, "期望修订号必须是正整数", "invalid_request")
    generation = _parse_optional_generation(request)
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        chunk = service.rollback_chunk(
            user_id=user.id,
            chunk_key=chunk_key,
            revision=revision,
            expected_revision=expected_revision,
            reindex=True,
            generation=generation,
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return {
        "chunk": _as_dict(chunk),
        "reindex": _reindex_payload(chunk, True),
    }


# ---------------------------------------------------------------------------
# 6) POST /api/chunks/{chunk_key}/lock —— 锁定 / 解锁
# ---------------------------------------------------------------------------


@router.post("/{chunk_key}/lock")
async def lock_chunk(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    body = await _read_json_object(request)
    if body is None:
        return _error(422, "请求体必须是 JSON 对象", "invalid_request")
    locked = body.get("locked")
    if not isinstance(locked, bool):
        return _error(422, "锁定状态必须是布尔值", "invalid_request")
    generation = _parse_optional_generation(request)
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        chunk = service.set_chunk_locked(
            user_id=user.id,
            chunk_key=chunk_key,
            locked=locked,
            generation=generation,
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return _as_dict(chunk)


# ---------------------------------------------------------------------------
# 7) POST /api/chunks/{chunk_key}/archive —— 软归档
# ---------------------------------------------------------------------------


@router.post("/{chunk_key}/archive")
def archive_chunk(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    generation = _parse_optional_generation(request)
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        chunk = service.archive_chunk(
            user_id=user.id, chunk_key=chunk_key, generation=generation
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return _as_dict(chunk)


# ---------------------------------------------------------------------------
# 8) POST /api/chunks/{chunk_key}/restore —— 恢复归档
# ---------------------------------------------------------------------------


@router.post("/{chunk_key}/restore")
def restore_chunk(
    chunk_key: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    gate = _gate_chunk(db, user, chunk_key)
    if gate is not None:
        return gate
    generation = _parse_optional_generation(request)
    service = _resolve_service()
    if service is None:
        return _error_for_code(409, "not_migrated")
    try:
        chunk = service.restore_chunk(
            user_id=user.id, chunk_key=chunk_key, generation=generation
        )
    except Exception as exc:  # noqa: BLE001
        return _handle_service_error(exc)
    return _as_dict(chunk)


__all__ = ["router"]
