"""独立视觉补读 worker：`VisionIngestWorker`（契约 §8.2 / §15.7，C-W3-1）。

职责：轮询 `vision_ingest_jobs` 中可领取任务，按 region 调用
`vision_ingest.ingest_vision_region` 并把结果写回任务（固定 `zhipu / glm-4v-flash`）。

关键约束（冻结契约）：
- 两个开关 `docwise_weknora_v2_enabled` 与 `docwise_weknora_vision_worker_enabled`
  任一为 false 时不领取、不报错、不退出（`poll_forever` 休眠等待）；
- 领取用条件 UPDATE 原子抢占（`queued` → `running`，`attempts+1`，`started_at`，
  `lease_until=now+lease_seconds`），只在 `attempts < max_attempts` 时允许；
- 过期租约：`running` 且租约过期且 `attempts >= max_attempts(3)` → 置
  `failed / error_code="worker_abandoned"`；未到上限可被重新领取；
- 取消竞态：领取后、每个 region 前、落库前（`before_persist` 回调）、终结前都检查
  当前状态；已取消 → 停止后续、**不写 result、不改状态**；终态不可被覆盖；
- 终结必须条件 UPDATE（`status='running'` 且租约有效），影响 0 行则放弃覆盖；
- 部分成功 → `partial`；全部成功（含 0 草稿）→ `succeeded`；全失败 → `failed`；
  超预算 → `failed / budget_exceeded` 且不继续；
- 不打印 Key、不写日志敏感信息、不碰共享文件 / 翻译线 OCR / `engine/**`。
"""

from __future__ import annotations

import re
import threading
import time
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select, update

from .. import models
from ..config import settings
from ..timeutil import utc_now
from . import chunk_store
from .vision_ingest import ingest_vision_region

FIXED_PROVIDER = "zhipu"
FIXED_MODEL = "glm-4v-flash"
ALLOWED_REGION_KINDS = ("auto", "figure", "table", "formula", "text")
MAX_REGIONS = 20
TERMINAL_STATUSES = ("succeeded", "partial", "failed", "cancelled")

_QUESTIONS = {
    "table": "请识别该区域的表格结构与文字（保留表头、行列与数字），并给出必要说明。",
    "figure": "请描述该区域的图像/图表内容，并转录其中可见文字。",
    "formula": "请识别该区域的公式，输出 LaTeX 与必要说明。",
}
_DEFAULT_QUESTION = "请识别该区域可见的文字与结构内容。"

_ERROR_CODE_BY_STATUS = {
    "disabled": "vision_disabled",
    "budget_exceeded": "budget_exceeded",
    "timeout": "provider_timeout",
    "rate_limited": "rate_limited",
    "invalid_request": "invalid_request",
    "no_region": "invalid_request",
    "invalid_response": "parse_failed",
    "error": "parse_failed",
    "unavailable": "provider_unavailable",
}
_ERROR_MESSAGES = {
    "vision_disabled": "视觉补读未开启（开关关闭）",
    "invalid_request": "视觉任务参数不合法",
    "artifact_missing": "目标文档或解析产物缺失",
    "provider_unavailable": "视觉服务不可用",
    "provider_timeout": "视觉服务超时",
    "rate_limited": "视觉服务限流",
    "parse_failed": "视觉结果解析失败",
    "budget_exceeded": "视觉预算超限，已停止后续区域",
    "worker_abandoned": "任务在租约过期后达到最大重试次数，已放弃",
}


def _error_code_for_status(status: str) -> str:
    return _ERROR_CODE_BY_STATUS.get(status, "provider_unavailable")


def _question_for_kind(kind: str) -> str:
    return _QUESTIONS.get(kind, _DEFAULT_QUESTION)


_CRED_RE = re.compile(
    r"(?i)(authorization|api[_-]?key|apikey|bearer)\s*[:=]?\s*"
    r"(?:bearer\s+)?\S+"
)


def _sanitize_message(message: str | None, *, limit: int = 400) -> str | None:
    """错误摘要脱敏：去换行、截断、抹掉疑似凭证串。"""
    if not message:
        return None
    text = " ".join(str(message).split())
    text = _CRED_RE.sub("[redacted]", text)
    return text[:limit]


def _normalize_region(
    region: Any, index: int
) -> tuple[dict[str, Any] | None, str | None]:
    if not isinstance(region, dict):
        return None, f"第 {index + 1} 个区域不是对象"
    try:
        page = int(region.get("page"))
    except (TypeError, ValueError):
        return None, f"第 {index + 1} 个区域缺少合法页码"
    if page < 1:
        return None, f"第 {index + 1} 个区域页码必须从 1 起"
    raw_bbox = region.get("bbox")
    bbox: list[float] | None = None
    if raw_bbox is not None:
        if not isinstance(raw_bbox, (list, tuple)) or len(raw_bbox) != 4:
            return None, f"第 {index + 1} 个区域 bbox 需要 4 个坐标"
        try:
            x0, y0, x1, y1 = (float(v) for v in raw_bbox)
        except (TypeError, ValueError):
            return None, f"第 {index + 1} 个区域 bbox 坐标必须是数字"
        if x1 <= x0 or y1 <= y0:
            return None, f"第 {index + 1} 个区域 bbox 范围无效"
        bbox = [x0, y0, x1, y1]
    kind = str(region.get("kind") or "auto").strip().lower() or "auto"
    if kind not in ALLOWED_REGION_KINDS:
        return None, f"第 {index + 1} 个区域 kind 不合法：{kind}"
    return {"page": page, "bbox": bbox, "kind": kind}, None


def _whole_page_bbox(artifact: Any, page: int) -> list[float] | None:
    """无 bbox 的 region 视为整页：从解析产物页面尺寸推整页 bbox，推不出返回 None。"""
    for page_obj in getattr(artifact, "pages", None) or []:
        try:
            pno = int(getattr(page_obj, "page", 0) or 0)
        except (TypeError, ValueError):
            continue
        if pno != page:
            continue
        try:
            width = float(getattr(page_obj, "width", 0) or 0)
            height = float(getattr(page_obj, "height", 0) or 0)
        except (TypeError, ValueError):
            return None
        if width > 0 and height > 0:
            return [0.0, 0.0, width, height]
    return None


class VisionIngestWorker:
    """视觉补读任务 worker（单任务领取、租约、取消竞态、终态保护）。"""

    def __init__(
        self,
        session_factory: Any = None,
        *,
        poll_interval: float = 2.0,
        lease_seconds: int = 120,
    ) -> None:
        if session_factory is None:
            from ..db import SessionLocal as _SessionLocal

            session_factory = _SessionLocal
        self._session_factory = session_factory
        self.poll_interval = max(0.01, float(poll_interval))
        self.lease_seconds = max(1, int(lease_seconds))

    # ------------------------------------------------------------------
    # 开关 / 轮询
    # ------------------------------------------------------------------

    def _switches_enabled(self) -> bool:
        return bool(
            getattr(settings, "docwise_weknora_v2_enabled", False)
        ) and bool(
            getattr(settings, "docwise_weknora_vision_worker_enabled", False)
        )

    def poll_forever(self, stop_event: threading.Event | None = None) -> None:
        """轮询循环：开关任一关闭时只休眠不领取；不退出、不报错。"""
        while not (stop_event is not None and stop_event.is_set()):
            processed: int | None = None
            try:
                if self._switches_enabled():
                    processed = self.run_once()
            except Exception:  # noqa: BLE001 - 轮询线程不得因单次异常退出
                processed = None
            if processed is None:
                if stop_event is not None:
                    if stop_event.wait(self.poll_interval):
                        break
                else:
                    time.sleep(self.poll_interval)

    # ------------------------------------------------------------------
    # 领取 / 租约
    # ------------------------------------------------------------------

    def _job_status(self, db: Any, job_id: int) -> str | None:
        return db.scalar(
            select(models.VisionIngestJob.status).where(
                models.VisionIngestJob.job_id == job_id
            )
        )

    def _is_running(self, db: Any, job_id: int) -> bool:
        return self._job_status(db, job_id) == "running"

    def _reap_abandoned(self, db: Any, now: Any) -> int:
        max_attempts = func.coalesce(models.VisionIngestJob.max_attempts, 3)
        stmt = (
            update(models.VisionIngestJob)
            .where(
                models.VisionIngestJob.status == "running",
                models.VisionIngestJob.lease_until.is_not(None),
                models.VisionIngestJob.lease_until < now,
                models.VisionIngestJob.attempts >= max_attempts,
            )
            .values(
                status="failed",
                error_code="worker_abandoned",
                error_message=_ERROR_MESSAGES["worker_abandoned"],
                finished_at=now,
                lease_until=None,
            )
            .execution_options(synchronize_session=False)
        )
        res = db.execute(stmt)
        db.commit()
        return int(res.rowcount or 0)

    def _claim_next(self, db: Any, now: Any) -> int | None:
        lease_until = now + timedelta(seconds=self.lease_seconds)
        max_attempts = func.coalesce(models.VisionIngestJob.max_attempts, 3)
        claimable = or_(
            models.VisionIngestJob.status == "queued",
            and_(
                models.VisionIngestJob.status == "running",
                models.VisionIngestJob.lease_until.is_not(None),
                models.VisionIngestJob.lease_until < now,
            ),
        )
        try:
            candidate_ids = list(
                db.scalars(
                    select(models.VisionIngestJob.job_id)
                    .where(
                        claimable,
                        models.VisionIngestJob.attempts < max_attempts,
                    )
                    .order_by(
                        models.VisionIngestJob.created_at.asc(),
                        models.VisionIngestJob.job_id.asc(),
                    )
                    .limit(20)
                ).all()
            )
            db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
            return None
        for job_id in candidate_ids:
            stmt = (
                update(models.VisionIngestJob)
                .where(
                    models.VisionIngestJob.job_id == int(job_id),
                    models.VisionIngestJob.attempts < max_attempts,
                    or_(
                        models.VisionIngestJob.status == "queued",
                        and_(
                            models.VisionIngestJob.status == "running",
                            models.VisionIngestJob.lease_until.is_not(None),
                            models.VisionIngestJob.lease_until < now,
                        ),
                    ),
                )
                .values(
                    status="running",
                    attempts=models.VisionIngestJob.attempts + 1,
                    started_at=now,
                    lease_until=lease_until,
                    error_code=None,
                    error_message=None,
                )
                .execution_options(synchronize_session=False)
            )
            try:
                res = db.execute(stmt)
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
                continue
            if int(res.rowcount or 0) == 1:
                return int(job_id)
        return None

    def _renew_lease(self, db: Any, job_id: int) -> bool:
        now = utc_now()
        stmt = (
            update(models.VisionIngestJob)
            .where(
                models.VisionIngestJob.job_id == job_id,
                models.VisionIngestJob.status == "running",
                models.VisionIngestJob.lease_until.is_not(None),
                models.VisionIngestJob.lease_until >= now,
            )
            .values(
                lease_until=now + timedelta(seconds=self.lease_seconds)
            )
            .execution_options(synchronize_session=False)
        )
        res = db.execute(stmt)
        db.commit()
        return int(res.rowcount or 0) == 1

    def _finalize(
        self,
        db: Any,
        job_id: int,
        *,
        status: str,
        result: dict[str, Any] | None,
        error_code: str | None,
        error_message: str | None,
    ) -> bool:
        now = utc_now()
        stmt = (
            update(models.VisionIngestJob)
            .where(
                models.VisionIngestJob.job_id == job_id,
                models.VisionIngestJob.status == "running",
                models.VisionIngestJob.lease_until.is_not(None),
                models.VisionIngestJob.lease_until >= now,
            )
            .values(
                status=status,
                result=result,
                error_code=error_code,
                error_message=_sanitize_message(error_message),
                finished_at=now,
                lease_until=None,
            )
            .execution_options(synchronize_session=False)
        )
        res = db.execute(stmt)
        db.commit()
        return int(res.rowcount or 0) == 1

    # ------------------------------------------------------------------
    # run_once / process_job
    # ------------------------------------------------------------------

    def run_once(self) -> int | None:
        """处理至多 1 个可领取任务；无任务或开关关闭返回 None。"""
        if not self._switches_enabled():
            return None
        job_id: int | None = None
        with self._session_factory() as db:
            try:
                self._reap_abandoned(db, utc_now())
            except Exception:  # noqa: BLE001 - 回收失败不阻断领取
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
            try:
                job_id = self._claim_next(db, utc_now())
            except Exception:  # noqa: BLE001
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                job_id = None
        if job_id is None:
            return None
        self.process_job(job_id)
        return int(job_id)

    def _summary(
        self,
        job_id: int,
        *,
        processed: bool,
        written: bool,
        status: str,
        error_code: str | None = None,
        result: dict[str, Any] | None = None,
        warnings: list[str] | None = None,
        regions_total: int = 0,
        regions_succeeded: int = 0,
        regions_failed: int = 0,
        aborted: str | None = None,
    ) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "job_id": int(job_id),
            "processed": bool(processed),
            "written": bool(written),
            "status": status,
            "error_code": error_code,
            "regions_total": int(regions_total),
            "regions_succeeded": int(regions_succeeded),
            "regions_failed": int(regions_failed),
            "result": result,
            "warnings": list(warnings or []),
        }
        if aborted:
            summary["aborted"] = aborted
        return summary

    def process_job(self, job_id: int) -> dict[str, Any]:
        """处理单个已 claim（`running`）任务，返回结果摘要（不向外抛异常）。"""
        jid = int(job_id)
        with self._session_factory() as db:
            try:
                return self._process_claimed(db, jid)
            except Exception as exc:  # noqa: BLE001 - 异常收敛，任务留给租约回收重试
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                return self._summary(
                    jid,
                    processed=True,
                    written=False,
                    status="error",
                    error_code="parse_failed",
                    warnings=[f"视觉任务处理异常：{type(exc).__name__}"],
                )

    def _fail_claimed(
        self,
        db: Any,
        job_id: int,
        *,
        code: str,
        detail: str | None = None,
    ) -> dict[str, Any]:
        message = detail or _ERROR_MESSAGES.get(code, "视觉任务失败")
        written = self._finalize(
            db,
            job_id,
            status="failed",
            result=None,
            error_code=code,
            error_message=message,
        )
        current = self._job_status(db, job_id)
        return self._summary(
            job_id,
            processed=True,
            written=written,
            status="failed" if written else (current or "unknown"),
            error_code=code if written else None,
            warnings=[] if written else ["终态写入被拒绝（任务已取消或租约失效）"],
        )

    def _process_claimed(self, db: Any, job_id: int) -> dict[str, Any]:
        job = db.get(models.VisionIngestJob, job_id)
        if job is None:
            return self._summary(
                job_id, processed=False, written=False, status="missing"
            )
        current = self._job_status(db, job_id)
        if current != "running":
            return self._summary(
                job_id,
                processed=False,
                written=False,
                status=current or "unknown",
            )
        doc_id = int(job.document_id)
        user_id = int(job.user_id)
        target_pid = job.parse_artifact_id
        regions_raw = job.regions
        provider = str(job.provider or "").strip()
        model_name = str(job.model or "").strip()

        # 参数 / 固定模型校验（不合法不调模型）
        if provider != FIXED_PROVIDER or model_name != FIXED_MODEL:
            return self._fail_claimed(
                db,
                job_id,
                code="invalid_request",
                detail="provider/model 固定为 zhipu / glm-4v-flash",
            )
        if not isinstance(regions_raw, list) or not regions_raw:
            return self._fail_claimed(
                db, job_id, code="invalid_request", detail="regions 不能为空"
            )
        if len(regions_raw) > MAX_REGIONS:
            return self._fail_claimed(
                db,
                job_id,
                code="invalid_request",
                detail=f"regions 最多 {MAX_REGIONS} 项",
            )
        regions: list[dict[str, Any]] = []
        for idx, region in enumerate(regions_raw):
            normalized, err = _normalize_region(region, idx)
            if err or normalized is None:
                return self._fail_claimed(
                    db, job_id, code="invalid_request", detail=err
                )
            regions.append(normalized)

        # 文档 / 解析产物
        doc = db.get(models.Document, doc_id)
        if (
            doc is None
            or doc.deleted_at is not None
            or str(doc.status or "") == "deleted"
        ):
            return self._fail_claimed(
                db, job_id, code="invalid_request", detail="目标文档不存在或已删除"
            )
        if int(doc.user_id) != user_id:
            return self._fail_claimed(
                db,
                job_id,
                code="invalid_request",
                detail="任务所有者与文档所有者不一致",
            )
        source_path = str(doc.source_path or "") or None

        if target_pid is not None:
            row = db.get(models.ParseArtifact, int(target_pid))
            if row is None or int(row.document_id) != doc_id:
                return self._fail_claimed(
                    db,
                    job_id,
                    code="artifact_missing",
                    detail="指定解析产物不存在或不属于该文档",
                )
        else:
            row = db.scalar(
                select(models.ParseArtifact)
                .where(
                    models.ParseArtifact.document_id == doc_id,
                    models.ParseArtifact.is_current.is_(True),
                )
                .order_by(
                    models.ParseArtifact.version.desc(),
                    models.ParseArtifact.parse_artifact_id.desc(),
                )
                .limit(1)
            )
            if row is None:
                return self._fail_claimed(
                    db,
                    job_id,
                    code="artifact_missing",
                    detail="文档没有可用解析产物",
                )
        try:
            artifact = chunk_store.artifact_to_contract(row)
        except Exception as exc:  # noqa: BLE001
            return self._fail_claimed(
                db,
                job_id,
                code="artifact_missing",
                detail=f"解析产物无法还原：{type(exc).__name__}",
            )
        parse_artifact_id = int(
            getattr(artifact, "parse_artifact_id", None) or row.parse_artifact_id
        )

        successes: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        warnings: list[str] = []
        aborted: str | None = None
        fatal_code: str | None = None

        for idx, region in enumerate(regions):
            if not self._is_running(db, job_id):
                aborted = "cancelled"
                break
            if not self._renew_lease(db, job_id):
                aborted = "lease_lost"
                break
            page = int(region["page"])
            bbox = region["bbox"]
            if bbox is None:
                bbox = _whole_page_bbox(artifact, page)
            kind = str(region["kind"])

            def _before_persist() -> bool:
                return self._is_running(db, job_id)

            try:
                res = ingest_vision_region(
                    db,
                    document_id=doc_id,
                    parse_artifact_id=parse_artifact_id,
                    source_path=source_path,
                    page=page,
                    bbox=bbox,
                    question=_question_for_kind(kind),
                    reason=f"vision_ingest_job:{job_id}:region:{idx}",
                    user_id=user_id,
                    ordinal=idx,
                    artifact=artifact,
                    commit=True,
                    before_persist=_before_persist,
                )
            except Exception as exc:  # noqa: BLE001 - 单区域异常收敛为失败
                try:
                    db.rollback()
                except Exception:  # noqa: BLE001
                    pass
                res = {
                    "ok": False,
                    "status": "error",
                    "warnings": [
                        f"视觉补读调用异常：{type(exc).__name__}"
                    ],
                }
            if not isinstance(res, dict):
                res = {
                    "ok": False,
                    "status": "unavailable",
                    "warnings": ["视觉补读未返回有效结果"],
                }
            if res.get("ok"):
                entry = {
                    "region_index": idx,
                    "page": page,
                    "evidence_key": res.get("evidence_key"),
                    "evidence_status": res.get("evidence_status"),
                    "table_key": res.get("table_key"),
                    "table_number": res.get("table_number"),
                }
                successes.append(entry)
                if not entry["evidence_key"] and not entry["table_key"]:
                    warnings.append(
                        f"第 {idx + 1} 个区域（第 {page} 页）视觉补读成功但未产出草稿"
                    )
                continue
            status_raw = str(res.get("status") or "unavailable")
            if status_raw == "cancelled" or not self._is_running(db, job_id):
                aborted = "cancelled"
                break
            code = _error_code_for_status(status_raw)
            failures.append(
                {
                    "region_index": idx,
                    "page": page,
                    "status": status_raw,
                    "error_code": code,
                }
            )
            for item in res.get("warnings") or []:
                text = _sanitize_message(str(item), limit=300) or ""
                if text:
                    warnings.append(text)
            if code in ("budget_exceeded", "vision_disabled"):
                fatal_code = code
                break

        total = len(regions)
        succ = len(successes)
        fail = len(failures)
        if aborted is not None:
            current = self._job_status(db, job_id)
            return self._summary(
                job_id,
                processed=True,
                written=False,
                status=current or "unknown",
                warnings=warnings,
                regions_total=total,
                regions_succeeded=succ,
                regions_failed=fail,
                aborted=aborted,
            )

        if fatal_code == "budget_exceeded":
            final_status = "failed"
            final_code: str | None = "budget_exceeded"
        elif fail == 0 and succ == total:
            final_status = "succeeded"
            final_code = None
        elif succ > 0:
            final_status = "partial"
            final_code = fatal_code or failures[0]["error_code"]
        else:
            final_status = "failed"
            final_code = fatal_code or (
                failures[0]["error_code"] if failures else "parse_failed"
            )

        evidence_keys: list[str] = []
        table_keys: list[str] = []
        for item in successes:
            ev_key = item.get("evidence_key")
            if ev_key and ev_key not in evidence_keys:
                evidence_keys.append(ev_key)
            table_key = item.get("table_key")
            if table_key and table_key not in table_keys:
                table_keys.append(table_key)
        result_payload = {
            "drafts": successes,
            "evidence_keys": evidence_keys,
            "table_keys": table_keys,
            "warnings": list(warnings),
            "degraded": bool(fail) or final_code is not None,
            "regions_total": total,
            "regions_succeeded": succ,
            "regions_failed": fail,
            "failure_codes": [item["error_code"] for item in failures],
        }
        if final_status == "succeeded":
            error_message = None
        else:
            message = f"视觉补读 {succ}/{total} 个区域成功，{fail} 个失败"
            if final_code:
                message += f"（{final_code}）"
            error_message = message

        # 终结前检查取消 / 租约
        if not self._is_running(db, job_id):
            current = self._job_status(db, job_id)
            return self._summary(
                job_id,
                processed=True,
                written=False,
                status=current or "unknown",
                warnings=warnings,
                regions_total=total,
                regions_succeeded=succ,
                regions_failed=fail,
                aborted="cancelled",
            )
        if not self._renew_lease(db, job_id):
            current = self._job_status(db, job_id)
            return self._summary(
                job_id,
                processed=True,
                written=False,
                status=current or "unknown",
                warnings=warnings,
                regions_total=total,
                regions_succeeded=succ,
                regions_failed=fail,
                aborted="lease_lost",
            )
        written = self._finalize(
            db,
            job_id,
            status=final_status,
            result=result_payload,
            error_code=final_code,
            error_message=error_message,
        )
        if not written:
            current = self._job_status(db, job_id)
            return self._summary(
                job_id,
                processed=True,
                written=False,
                status=current or "unknown",
                warnings=warnings + ["终态写入被拒绝（任务已取消或租约失效）"],
                regions_total=total,
                regions_succeeded=succ,
                regions_failed=fail,
                aborted="finalize_rejected",
            )
        return self._summary(
            job_id,
            processed=True,
            written=True,
            status=final_status,
            error_code=final_code,
            result=result_payload,
            warnings=warnings,
            regions_total=total,
            regions_succeeded=succ,
            regions_failed=fail,
        )


__all__ = ["VisionIngestWorker"]
