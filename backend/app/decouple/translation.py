"""翻译边界（解耦契约 §8）：TranslationJob / TranslationArtifact / TranslationBinding。

职责与红线：
- **只写** ``translation_jobs`` / ``translation_artifacts`` / ``translation_bindings``
  三张表，以及本边界自己的产物文件目录；
- **绝不写** ``evidence_items`` / ``retrieval_chunks`` / ``tables`` /
  ``parse_artifacts``，也不触碰旧表 ``tasks`` / ``task_blocks``；
- 删除/失败翻译**不级联**任何文档/证据/检索块；
- 只包装 ``TranslateRequest`` / ``TranslationResult`` 与产物落盘（不改 ``engine/**``）。

契约见 ``docs/contracts/decoupling-v1.md`` §8，返回值使用 ``decouple.contracts``
中的纯数据类型（``TranslationJob`` / ``TranslationArtifact`` /
``TranslationBinding``）。
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models, storage
from ..db import SessionLocal
from ..engine.base import Tier, TranslateRequest
from ..timeutil import iso_utc, utc_now
from . import contracts

logger = logging.getLogger(__name__)

_JOB_STATUSES = ("pending", "in_progress", "completed", "failed", "cancelled")
_BINDING_STATUSES = ("ok", "missing", "conflict")
# 引擎结果状态 → TranslationJob.status（引擎 TaskState 值）
_ENGINE_TO_JOB_STATUS = {
    "pending": "pending",
    "in_progress": "in_progress",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "cancelled",
}


class TranslationBoundaryError(RuntimeError):
    """翻译边界内的可预期错误（对象不存在/参数非法），带机器码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _is_within(path: Path, root: Path) -> bool:
    """path 是否在 root 之内（防删到产物目录之外的文件）。"""
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _job_to_contract(row: models.TranslationJob) -> contracts.TranslationJob:
    return contracts.TranslationJob(
        document_id=row.document_id,
        translation_job_id=row.translation_job_id,
        legacy_task_id=row.legacy_task_id,
        schema_version=row.schema_version or contracts.SCHEMA_VERSIONS["translation"],
        tier=row.tier or "fast",
        source_lang=row.source_lang or "en",
        target_lang=row.target_lang or "zh",
        engine=row.engine or "",
        status=row.status or "pending",
        progress=float(row.progress or 0.0),
        error=row.error,
        created_at=iso_utc(row.created_at),
        started_at=iso_utc(row.started_at),
        finished_at=iso_utc(row.finished_at),
    )


def _artifact_to_contract(
    row: models.TranslationArtifact,
) -> contracts.TranslationArtifact:
    return contracts.TranslationArtifact(
        translation_job_id=row.translation_job_id,
        document_id=row.document_id,
        translation_artifact_id=row.translation_artifact_id,
        parse_artifact_id=row.parse_artifact_id,
        translated_path=row.translated_path,
        dual_path=row.dual_path,
        translated_markdown=row.translated_markdown,
        source_sha256=row.source_sha256,
        created_at=iso_utc(row.created_at),
    )


def _binding_to_contract(
    row: models.TranslationBinding,
) -> contracts.TranslationBinding:
    return contracts.TranslationBinding(
        translation_artifact_id=row.translation_artifact_id,
        evidence_key=row.evidence_key,
        translated_text=row.translated_text or "",
        binding_id=row.binding_id,
        status=row.status or "ok",
        created_at=iso_utc(row.created_at),
    )


class TranslationBoundary:
    """翻译旁路边界：翻译任务/产物/绑定只写自己的表与产物文件。

    用法::

        boundary = TranslationBoundary()
        job = boundary.create_job(document_id=1)
        boundary.mark_running(job.translation_job_id)
        artifact = boundary.complete_job(
            job.translation_job_id,
            translated_path=boundary.write_artifact_file(job_id, "mono.pdf", data),
        )
        boundary.bind_translation(
            translation_artifact_id=artifact.translation_artifact_id,
            evidence_key="ev:1:p0_b1",
            translated_text="译文",
        )

    删除（``delete_job`` / ``delete_artifact``）只清理 translation 表与产物目录内
    的文件，**不触碰**文档、解析产物、证据、表格、检索块。
    """

    def __init__(
        self,
        session_factory: Callable[[], Session] | None = None,
        *,
        artifact_root: str | Path | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._artifact_root = Path(artifact_root) if artifact_root is not None else None

    # ---- 路径约定 ----
    @property
    def artifact_root(self) -> Path:
        """产物根目录：显式指定优先；默认 ``storage.OUTPUTS_DIR/translations``。"""
        if self._artifact_root is not None:
            return self._artifact_root
        return Path(storage.OUTPUTS_DIR) / "translations"

    def _job_dir(self, job_id: int) -> Path:
        return self.artifact_root / f"job_{job_id}"

    # ---- Job ----
    def create_job(
        self,
        *,
        document_id: int,
        legacy_task_id: int | None = None,
        tier: str = "fast",
        source_lang: str | None = None,
        target_lang: str | None = None,
        engine: str = "",
    ) -> contracts.TranslationJob:
        """创建翻译任务；``legacy_task_id`` 已存在时幂等返回已有任务。"""
        with self._session_factory() as db:
            doc = db.get(models.Document, document_id)
            if doc is None:
                raise TranslationBoundaryError(
                    "document_not_found", f"document {document_id} 不存在"
                )
            if legacy_task_id is not None:
                existing = db.scalar(
                    select(models.TranslationJob).where(
                        models.TranslationJob.legacy_task_id == legacy_task_id
                    )
                )
                if existing is not None:
                    return _job_to_contract(existing)
            job = models.TranslationJob(
                document_id=document_id,
                legacy_task_id=legacy_task_id,
                tier=tier or "fast",
                source_lang=source_lang or doc.source_lang or "en",
                target_lang=target_lang or doc.target_lang or "zh",
                engine=engine or "",
                status="pending",
                progress=0.0,
                created_at=utc_now(),
            )
            db.add(job)
            db.commit()
            db.refresh(job)
            return _job_to_contract(job)

    def get_job(self, job_id: int) -> contracts.TranslationJob | None:
        with self._session_factory() as db:
            row = db.get(models.TranslationJob, job_id)
            return _job_to_contract(row) if row is not None else None

    def get_job_by_legacy_task_id(
        self, legacy_task_id: int
    ) -> contracts.TranslationJob | None:
        """按旧 ``tasks.id`` 查翻译任务（迁移期兼容映射；无则 None）。"""
        with self._session_factory() as db:
            row = db.scalar(
                select(models.TranslationJob).where(
                    models.TranslationJob.legacy_task_id == legacy_task_id
                )
            )
            return _job_to_contract(row) if row is not None else None

    def reset_job(
        self,
        job_id: int,
        *,
        tier: str | None = None,
        source_lang: str | None = None,
        target_lang: str | None = None,
        engine: str | None = None,
    ) -> contracts.TranslationJob:
        """重跑同一旧任务时把任务重置回 pending（不删历史产物/绑定）。"""
        with self._session_factory() as db:
            job = self._require_job(db, job_id)
            job.status = "pending"
            job.progress = 0.0
            job.error = None
            job.started_at = None
            job.finished_at = None
            if tier is not None:
                job.tier = tier
            if source_lang is not None:
                job.source_lang = source_lang
            if target_lang is not None:
                job.target_lang = target_lang
            if engine is not None:
                job.engine = engine
            db.commit()
            db.refresh(job)
            return _job_to_contract(job)

    def list_jobs(
        self, *, document_id: int | None = None
    ) -> list[contracts.TranslationJob]:
        with self._session_factory() as db:
            stmt = select(models.TranslationJob).order_by(
                models.TranslationJob.translation_job_id
            )
            if document_id is not None:
                stmt = stmt.where(models.TranslationJob.document_id == document_id)
            return [_job_to_contract(row) for row in db.scalars(stmt).all()]

    def mark_running(self, job_id: int) -> contracts.TranslationJob:
        with self._session_factory() as db:
            job = self._require_job(db, job_id)
            job.status = "in_progress"
            if job.started_at is None:
                job.started_at = utc_now()
            job.error = None
            db.commit()
            db.refresh(job)
            return _job_to_contract(job)

    def update_progress(
        self, job_id: int, progress: float
    ) -> contracts.TranslationJob:
        with self._session_factory() as db:
            job = self._require_job(db, job_id)
            value = float(progress)
            job.progress = max(0.0, min(100.0, value))
            db.commit()
            db.refresh(job)
            return _job_to_contract(job)

    def complete_job(
        self,
        job_id: int,
        *,
        translated_path: str | None = None,
        dual_path: str | None = None,
        translated_markdown: str | None = None,
        source_sha256: str | None = None,
        parse_artifact_id: int | None = None,
        bindings: Iterable[Mapping[str, Any]] | None = None,
    ) -> contracts.TranslationArtifact:
        """把任务置为 completed 并登记产物（+可选译文绑定）；不写任何证据表。"""
        with self._session_factory() as db:
            job = self._require_job(db, job_id)
            now = utc_now()
            job.status = "completed"
            job.progress = 100.0
            job.error = None
            if job.started_at is None:
                job.started_at = now
            job.finished_at = now
            artifact = models.TranslationArtifact(
                translation_job_id=job.translation_job_id,
                document_id=job.document_id,
                parse_artifact_id=parse_artifact_id,
                translated_path=translated_path,
                dual_path=dual_path,
                translated_markdown=translated_markdown,
                source_sha256=source_sha256,
                created_at=now,
            )
            db.add(artifact)
            db.flush()
            for item in bindings or ():
                evidence_key = str(item.get("evidence_key") or "").strip()
                if not evidence_key:
                    raise TranslationBoundaryError(
                        "invalid_binding", "binding 缺少 evidence_key"
                    )
                status = str(item.get("status") or "ok")
                if status not in _BINDING_STATUSES:
                    raise TranslationBoundaryError(
                        "invalid_binding_status", f"非法绑定状态：{status}"
                    )
                db.add(
                    models.TranslationBinding(
                        translation_artifact_id=artifact.translation_artifact_id,
                        evidence_key=evidence_key,
                        translated_text=str(item.get("translated_text") or ""),
                        status=status,
                        created_at=now,
                    )
                )
            db.commit()
            db.refresh(artifact)
            return _artifact_to_contract(artifact)

    def fail_job(
        self, job_id: int, error: str | None = None
    ) -> contracts.TranslationJob:
        """标记失败；只改 translation_jobs 一行，不级联任何证据。"""
        with self._session_factory() as db:
            job = self._require_job(db, job_id)
            now = utc_now()
            job.status = "failed"
            job.error = error or "translation_failed"
            if job.started_at is None:
                job.started_at = now
            job.finished_at = now
            db.commit()
            db.refresh(job)
            return _job_to_contract(job)

    def cancel_job(
        self, job_id: int, reason: str | None = None
    ) -> contracts.TranslationJob:
        with self._session_factory() as db:
            job = self._require_job(db, job_id)
            now = utc_now()
            job.status = "cancelled"
            job.error = reason
            if job.started_at is None:
                job.started_at = now
            job.finished_at = now
            db.commit()
            db.refresh(job)
            return _job_to_contract(job)

    # ---- 引擎适配（只包装 TranslateRequest / TranslationResult + 产物落盘） ----
    def build_request(
        self,
        document_id: int,
        *,
        source_path: str | Path | None = None,
        terms_path: str | Path | None = None,
        output_dir: str | Path | None = None,
        tier: str = "fast",
    ) -> TranslateRequest:
        """从 Document 构造 ``TranslateRequest``（只读文档表，不写任何表）。"""
        with self._session_factory() as db:
            doc = db.get(models.Document, document_id)
            if doc is None:
                raise TranslationBoundaryError(
                    "document_not_found", f"document {document_id} 不存在"
                )
            raw_source = source_path or doc.source_path
            if not raw_source:
                raise TranslationBoundaryError(
                    "source_missing", f"document {document_id} 没有原件路径"
                )
            try:
                tier_enum = Tier((tier or "fast").strip().lower())
            except ValueError:
                tier_enum = Tier.FAST
            return TranslateRequest(
                source_path=Path(raw_source),
                source_lang=doc.source_lang or "en",
                target_lang=doc.target_lang or "zh",
                tier=tier_enum,
                terms_path=Path(terms_path) if terms_path else None,
                output_dir=Path(output_dir) if output_dir else None,
            )

    def record_engine_result(
        self,
        job_id: int,
        result: Any,
        *,
        translated_markdown: str | None = None,
        source_sha256: str | None = None,
    ) -> contracts.TranslationArtifact | None:
        """把引擎的 ``TranslationResult`` 落成 TranslationJob/Artifact。

        - completed → 建产物（路径来自 result.translated_path / dual_path）；
        - failed / cancelled → 只改 job 状态；
        - 其余 → 更新进度/运行态。
        ``result.blocks`` **不落库**（不写 task_blocks/evidence_items；块级译文
        需要时由调用方通过 ``bind_translation`` 显式绑定到 evidence_key）。
        """
        status = getattr(result.status, "value", result.status)
        status = _ENGINE_TO_JOB_STATUS.get(str(status), "failed")
        if status == "completed":
            translated = getattr(result, "translated_path", None)
            dual = getattr(result, "dual_path", None)
            return self.complete_job(
                job_id,
                translated_path=str(translated) if translated else None,
                dual_path=str(dual) if dual else None,
                translated_markdown=translated_markdown,
                source_sha256=source_sha256,
            )
        if status == "cancelled":
            self.cancel_job(job_id, getattr(result, "error", None))
            return None
        if status == "failed":
            self.fail_job(job_id, getattr(result, "error", None) or "engine_failed")
            return None
        if status == "in_progress":
            self.mark_running(job_id)
        progress = getattr(result, "progress", None)
        if progress is not None:
            self.update_progress(job_id, float(progress))
        return None

    def write_artifact_file(
        self,
        job_id: int,
        filename: str,
        content: bytes | str,
        *,
        kind: str = "mono",
    ) -> str:
        """把产物写进本边界自己的目录（``<root>/job_{job_id}/``），返回路径字符串。"""
        clean = (filename or "").strip()
        if not clean or clean in {".", ".."} or Path(clean).name != clean:
            raise TranslationBoundaryError(
                "invalid_filename", f"非法产物文件名：{filename!r}"
            )
        with self._session_factory() as db:
            self._require_job(db, job_id)
        directory = self._job_dir(job_id)
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / clean
        if not _is_within(target, self.artifact_root):
            raise TranslationBoundaryError("invalid_filename", "产物路径越界")
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        logger.info("翻译产物已落盘：job=%s kind=%s name=%s", job_id, kind, clean)
        return str(target)

    # ---- Artifact / Binding ----
    def get_artifact(
        self, artifact_id: int
    ) -> contracts.TranslationArtifact | None:
        with self._session_factory() as db:
            row = db.get(models.TranslationArtifact, artifact_id)
            return _artifact_to_contract(row) if row is not None else None

    def list_artifacts(
        self, translation_job_id: int
    ) -> list[contracts.TranslationArtifact]:
        with self._session_factory() as db:
            rows = db.scalars(
                select(models.TranslationArtifact)
                .where(
                    models.TranslationArtifact.translation_job_id
                    == translation_job_id
                )
                .order_by(models.TranslationArtifact.translation_artifact_id)
            ).all()
            return [_artifact_to_contract(row) for row in rows]

    def bind_translation(
        self,
        *,
        translation_artifact_id: int,
        evidence_key: str,
        translated_text: str,
        status: str = "ok",
    ) -> contracts.TranslationBinding:
        """把译文绑定到 evidence_key（只写 translation_bindings；不改 Evidence）。"""
        key = (evidence_key or "").strip()
        if not key:
            raise TranslationBoundaryError("invalid_binding", "evidence_key 不能为空")
        if status not in _BINDING_STATUSES:
            raise TranslationBoundaryError(
                "invalid_binding_status", f"非法绑定状态：{status}"
            )
        with self._session_factory() as db:
            artifact = db.get(models.TranslationArtifact, translation_artifact_id)
            if artifact is None:
                raise TranslationBoundaryError(
                    "artifact_not_found",
                    f"translation_artifact {translation_artifact_id} 不存在",
                )
            existing = db.scalar(
                select(models.TranslationBinding).where(
                    models.TranslationBinding.translation_artifact_id
                    == translation_artifact_id,
                    models.TranslationBinding.evidence_key == key,
                )
            )
            if existing is not None:
                existing.translated_text = translated_text or ""
                existing.status = status
                row = existing
            else:
                row = models.TranslationBinding(
                    translation_artifact_id=translation_artifact_id,
                    evidence_key=key,
                    translated_text=translated_text or "",
                    status=status,
                    created_at=utc_now(),
                )
                db.add(row)
            db.commit()
            db.refresh(row)
            return _binding_to_contract(row)

    def list_bindings(
        self, translation_artifact_id: int
    ) -> list[contracts.TranslationBinding]:
        with self._session_factory() as db:
            rows = db.scalars(
                select(models.TranslationBinding)
                .where(
                    models.TranslationBinding.translation_artifact_id
                    == translation_artifact_id
                )
                .order_by(models.TranslationBinding.binding_id)
            ).all()
            return [_binding_to_contract(row) for row in rows]

    def translated_text_for(
        self, evidence_key: str, *, document_id: int | None = None
    ) -> str | None:
        """只读查询某 evidence_key 的展示译文（无则 None，绝不编造）。"""
        key = (evidence_key or "").strip()
        if not key:
            return None
        with self._session_factory() as db:
            stmt = (
                select(models.TranslationBinding)
                .join(
                    models.TranslationArtifact,
                    models.TranslationArtifact.translation_artifact_id
                    == models.TranslationBinding.translation_artifact_id,
                )
                .where(
                    models.TranslationBinding.evidence_key == key,
                    models.TranslationBinding.status == "ok",
                )
                .order_by(models.TranslationBinding.binding_id.desc())
            )
            if document_id is not None:
                stmt = stmt.where(
                    models.TranslationArtifact.document_id == document_id
                )
            row = db.scalar(stmt)
            return row.translated_text if row is not None else None

    # ---- 删除（只清 translation 表与产物文件，绝不级联证据） ----
    def delete_artifact(
        self, artifact_id: int, *, delete_files: bool = True
    ) -> dict[str, int]:
        with self._session_factory() as db:
            artifact = db.get(models.TranslationArtifact, artifact_id)
            if artifact is None:
                raise TranslationBoundaryError(
                    "artifact_not_found", f"translation_artifact {artifact_id} 不存在"
                )
            paths = [artifact.translated_path, artifact.dual_path]
            bindings = db.scalars(
                select(models.TranslationBinding).where(
                    models.TranslationBinding.translation_artifact_id
                    == artifact_id
                )
            ).all()
            bindings_deleted = len(bindings)
            for binding in bindings:
                db.delete(binding)
            db.delete(artifact)
            db.commit()
        files_deleted = 0
        if delete_files:
            files_deleted = sum(1 for raw in paths if self._remove_file(raw))
        return {
            "artifacts_deleted": 1,
            "bindings_deleted": bindings_deleted,
            "files_deleted": files_deleted,
        }

    def delete_job(self, job_id: int, *, delete_files: bool = True) -> dict[str, int]:
        """删除翻译任务及其产物/绑定；**不触碰**任何证据/文档/检索块表。"""
        with self._session_factory() as db:
            job = db.get(models.TranslationJob, job_id)
            if job is None:
                raise TranslationBoundaryError(
                    "job_not_found", f"translation_job {job_id} 不存在"
                )
            artifacts = db.scalars(
                select(models.TranslationArtifact).where(
                    models.TranslationArtifact.translation_job_id == job_id
                )
            ).all()
            artifact_ids = [a.translation_artifact_id for a in artifacts]
            paths: list[str | None] = []
            bindings_deleted = 0
            for artifact in artifacts:
                paths.extend([artifact.translated_path, artifact.dual_path])
                bindings = db.scalars(
                    select(models.TranslationBinding).where(
                        models.TranslationBinding.translation_artifact_id
                        == artifact.translation_artifact_id
                    )
                ).all()
                bindings_deleted += len(bindings)
                for binding in bindings:
                    db.delete(binding)
                db.delete(artifact)
            db.delete(job)
            db.commit()
        files_deleted = 0
        if delete_files:
            files_deleted = sum(1 for raw in paths if self._remove_file(raw))
            # 本任务独占的产物目录为空时顺手移除（只删空目录，不递归）
            directory = self._job_dir(job_id)
            if _is_within(directory, self.artifact_root) and directory.is_dir():
                try:
                    directory.rmdir()
                except OSError:
                    pass
        return {
            "jobs_deleted": 1,
            "artifacts_deleted": len(artifact_ids),
            "bindings_deleted": bindings_deleted,
            "files_deleted": files_deleted,
        }

    # ---- 内部工具 ----
    def _require_job(self, db: Session, job_id: int) -> models.TranslationJob:
        job = db.get(models.TranslationJob, job_id)
        if job is None:
            raise TranslationBoundaryError(
                "job_not_found", f"translation_job {job_id} 不存在"
            )
        return job

    def _remove_file(self, raw: str | None) -> bool:
        if not raw:
            return False
        try:
            path = Path(raw)
            if not path.is_file():
                return False
            if not _is_within(path, self.artifact_root):
                logger.warning("拒绝删除产物目录之外的文件：%s", path.name)
                return False
            path.unlink()
            return True
        except OSError:
            return False


__all__ = ["TranslationBoundary", "TranslationBoundaryError"]
