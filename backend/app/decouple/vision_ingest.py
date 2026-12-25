"""W4-C1：视觉补读 → 草稿落库编排入口（C 组）。

编排 C 的 `parsers.read_vision_drafts`（`parsers/evidence_draft.py`）与 B 的
`chunk_store.persist_vision_drafts`（**只调用，不改 B 文件**）：

- 成功：视觉草稿/表格落 `evidence_items` / `tables`（`source_channel="vision"`、
  保留草稿 `evidence_status`、视觉表封顶 `visual_only`/`conflict`、视觉自动键
  `tbl:{doc}:p{page}:v{seq}` 的 `table_number=NULL`、父表头继承、按
  `(document_id, evidence_key)` 幂等），**不写 `task_blocks`**、不依赖翻译；
- 失败/不可用（开关关闭 / 无 Key / 预算超限 / 超时 / 空结果 / 解析产物缺失 /
  落库异常）：如实返回 `degraded=True` + `failure_state="visual_unavailable"`，
  不落库、不伪造证据、不抛 500；
- 不新增/修改路由、worker、默认开关、`config.py`、`contracts.py`、
  `services/vision_read.py`、`parsers/**`、B 模块；测试全部 mock 视觉 transport。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..services import vision_read as vr
from . import chunk_store
from .contracts import ParseArtifact, Table
from .parsers.evidence_draft import VisionDraftResult, read_vision_drafts

_FAILURE_STATE = "visual_unavailable"


def _result(
    *,
    ok: bool,
    degraded: bool,
    status: str,
    document_id: int,
    parse_artifact_id: int,
    failure_state: str | None = None,
    warnings: list[str] | None = None,
    evidence_key: str | None = None,
    evidence_status: str | None = None,
    table_key: str | None = None,
    table_number: str | None = None,
    vision: dict[str, Any] | None = None,
    persisted: dict[str, int] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "degraded": bool(degraded),
        "failure_state": failure_state,
        "status": status,
        "document_id": int(document_id),
        "parse_artifact_id": int(parse_artifact_id),
        "evidence_key": evidence_key,
        "evidence_status": evidence_status,
        "table_key": table_key,
        "table_number": table_number,
        "vision": vision,
        "persisted": persisted,
        "warnings": list(warnings or []),
        "error": error,
    }


def _degraded(
    *,
    status: str,
    document_id: int,
    parse_artifact_id: int,
    warnings: list[str],
    vision: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    return _result(
        ok=False,
        degraded=True,
        failure_state=_FAILURE_STATE,
        status=status,
        document_id=document_id,
        parse_artifact_id=parse_artifact_id,
        warnings=warnings,
        vision=vision,
        error=error,
    )


def _load_artifact(
    db: Session,
    *,
    document_id: int,
    parse_artifact_id: int,
    artifact: ParseArtifact | None,
) -> tuple[ParseArtifact | None, str | None]:
    if artifact is not None:
        if int(artifact.document_id) != int(document_id):
            return None, "解析产物不属于该文档"
        return artifact, None
    row = db.get(models.ParseArtifact, parse_artifact_id)
    if row is None or int(row.document_id) != int(document_id):
        return None, "解析产物不存在或不属于该文档"
    try:
        return chunk_store.artifact_to_contract(row), None
    except Exception as exc:  # noqa: BLE001 - 还原失败如实降级，不抛 500
        return None, f"解析产物无法还原：{type(exc).__name__}: {exc}"


def _reuse_existing_table_header(
    db: Session,
    table: Table,
    *,
    document_id: int,
    parse_artifact_id: int,
) -> None:
    """对既有表格区域补读：视觉未给出表头时沿用该表已持久化的表头（不编造）。"""
    if table.header_rows or table.parent_table_key:
        return
    existing = db.scalar(
        select(models.ParsedTable).where(
            models.ParsedTable.document_id == document_id,
            models.ParsedTable.parse_artifact_id == parse_artifact_id,
            models.ParsedTable.table_key == table.table_key,
        )
    )
    if existing is None or not existing.header_rows:
        return
    inherited = [
        [str(c or "") for c in row]
        for row in existing.header_rows
        if isinstance(row, (list, tuple))
    ]
    if not inherited:
        return
    table.header_rows = inherited
    widths = [len(r) for r in table.rows] + [len(r) for r in table.header_rows]
    table.n_cols = max(widths) if widths else table.n_cols


def ingest_vision_region(
    db: Session,
    *,
    document_id: int,
    parse_artifact_id: int,
    source_path: str | None,
    page: int,
    bbox: list[float] | None,
    question: str,
    reason: str | None = None,
    user_id: int | None = None,
    ordinal: int = 0,
    block_id: str | None = None,
    table_key: str | None = None,
    table_number: str | None = None,
    table_label: str | None = None,
    heading_path: list[str] | None = None,
    parent_table_key: str | None = None,
    artifact: ParseArtifact | None = None,
    commit: bool = True,
    before_persist: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """视觉补读单区域 → 草稿落库（幂等）；失败如实降级不落库、不抛 500。

    参数：
    - `document_id` / `parse_artifact_id`：必须匹配（解析产物缺失或不属于该文档 →
      降级不落库）；`user_id` 给出时校验文档归属；`source_path` 为空时回退
      `documents.source_path`；
    - `page`（1 起）/ `bbox` / `question` / `reason` 透传视觉补读；
    - `ordinal` / `block_id` / `table_key` / `table_number` / `table_label` /
      `heading_path` 透传草稿构造（已有表格区域补读请传既有 `table_key` /
      `table_number`）；
    - `parent_table_key`：视觉表作为某根表的续表/分区时传入，落库时沿父表继承
      根表表头（`persist_vision_drafts` → `resolve_header_rows`，取不到保持 `[]`）；
    - `artifact`：可选直接传入 `ParseArtifact`（免查库）；`commit=False` 时只 flush
      不提交，由调用方决定事务；
    - `before_persist`：可选回调（W3 视觉 worker 取消检查用）；在视觉补读完成、
      落库前调用，返回 False（或抛异常）→ 不落库、返回 `status="cancelled"` 的降级结果
      （不写草稿、不伪造证据）。
    """
    doc_id = int(document_id)
    pid = int(parse_artifact_id)

    # 1) 开关：关闭时不读产物、不渲染、不调模型、不落库
    if not vr.switch_enabled():
        return _degraded(
            status="disabled",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=[
                "视觉补读未开启（DOCWISE_STAGE1_VISION_READ=false）；"
                "未落库、未调用模型"
            ],
        )

    # 2) 文档校验（存在 / 归属 / 未删除）
    doc = db.get(models.Document, doc_id)
    if doc is None:
        return _degraded(
            status="invalid_request",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=["文档不存在；未落库、未调用模型"],
        )
    if user_id is not None and int(doc.user_id) != int(user_id):
        return _degraded(
            status="invalid_request",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=["文档不存在或无权访问；未落库、未调用模型"],
        )
    if doc.deleted_at is not None or str(doc.status or "") == "deleted":
        return _degraded(
            status="invalid_request",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=["文档已删除；未落库、未调用模型"],
        )

    resolved_source = str(source_path or doc.source_path or "") or None

    # 3) 解析产物（文字层用于交叉核验；缺失/不匹配如实降级）
    loaded, artifact_error = _load_artifact(
        db, document_id=doc_id, parse_artifact_id=pid, artifact=artifact
    )
    if loaded is None:
        return _degraded(
            status="unavailable",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=[f"{artifact_error}；未落库、未调用模型"],
        )

    # 4) 视觉补读 → 草稿（走 C 的 read_vision_drafts；含开关/缓存/预算/守卫）
    out: VisionDraftResult = read_vision_drafts(
        loaded,
        source_path=resolved_source,
        page=page,
        bbox=bbox,
        question=question,
        reason=reason,
        parse_artifact_id=pid,
        ordinal=ordinal,
        block_id=block_id,
        table_key=table_key,
        table_number=table_number,
        table_label=table_label,
        heading_path=heading_path,
    )
    if out.degraded or (not out.drafts and out.table is None):
        return _degraded(
            status=out.status or "unavailable",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=list(
                out.warnings
                or ["视觉补读不可用；未落库、未生成证据（不伪造）"]
            ),
            vision=out.vision,
        )

    # 5) 视觉表边界适配（父表头继承 / 既有表头保留；不改 B 模块）
    table: Table | None = out.table
    if table is not None:
        if parent_table_key:
            table.parent_table_key = str(parent_table_key)
        _reuse_existing_table_header(
            db, table, document_id=doc_id, parse_artifact_id=pid
        )

    # 5.5) 落库前取消检查（W3 视觉 worker）：不允许时不落库、返回 cancelled 降级
    if before_persist is not None:
        try:
            allowed = bool(before_persist())
        except Exception:  # noqa: BLE001 - 检查失败按不可落库处理
            allowed = False
        if not allowed:
            return _degraded(
                status="cancelled",
                document_id=doc_id,
                parse_artifact_id=pid,
                warnings=["视觉补读任务已取消，落库前检查未通过；未落库（不伪造证据）"],
                vision=out.vision,
            )

    # 6) 落库（B 的幂等写入路径；失败回滚并降级，不抛 500）
    try:
        persisted = chunk_store.persist_vision_drafts(
            db,
            document_id=doc_id,
            parse_artifact_id=pid,
            drafts=out.drafts,
            table=table,
        )
        if commit:
            db.commit()
        else:
            db.flush()
    except Exception as exc:  # noqa: BLE001 - 落库异常如实降级，不抛 500
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return _degraded(
            status="error",
            document_id=doc_id,
            parse_artifact_id=pid,
            warnings=[
                "视觉草稿落库失败（已回滚，不伪造证据）："
                f"{type(exc).__name__}: {exc}"
            ],
            vision=out.vision,
            error=f"{type(exc).__name__}: {exc}",
        )

    draft = out.drafts[0] if out.drafts else None
    return _result(
        ok=True,
        degraded=False,
        status="ok",
        document_id=doc_id,
        parse_artifact_id=pid,
        warnings=list(out.warnings or []),
        evidence_key=draft.evidence_key if draft is not None else None,
        evidence_status=draft.evidence_status if draft is not None else None,
        table_key=(
            table.table_key
            if table is not None
            else (draft.table_key if draft is not None else None)
        ),
        table_number=(
            table.table_number
            if table is not None
            else (draft.table_number if draft is not None else None)
        ),
        vision=out.vision,
        persisted=persisted,
        error=None,
    )


__all__ = ["ingest_vision_region"]
