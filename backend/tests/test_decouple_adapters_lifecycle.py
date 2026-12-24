"""W3-D1：worker 翻译退出证据生命周期测试。

- 默认 `DOCWISE_DECOUPLE_ENABLED=false`：旧行为逐字不变（不写 translation 表）；
- 开启：经 TranslationBoundary 只写 translation_jobs/artifacts/bindings 与产物路径，
  **不写** evidence_items/retrieval_chunks/tables/parse_artifacts；
- 翻译失败/删除不级联任何证据。
"""

from __future__ import annotations

import tempfile
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID, upload_pdf
from sqlalchemy import func, select

from app.config import settings
from app.db import SessionLocal
from app.decouple.contracts import (
    TranslationArtifact,
    TranslationBinding,
    TranslationJob,
)
from app.decouple.translation import TranslationBoundary
from app.engine import BlockState, BlockStatus, TaskState, TranslationResult
from app.main import app
from app.models import (
    Document,
    EvidenceItem,
    ParseArtifact,
    ParsedTable,
    RetrievalChunk,
    Task,
    TaskBlock,
)
from app.models import (
    TranslationArtifact as TranslationArtifactRow,
)
from app.models import (
    TranslationBinding as TranslationBindingRow,
)
from app.models import (
    TranslationJob as TranslationJobRow,
)

PROTECTED_MODELS = (EvidenceItem, RetrievalChunk, ParsedTable, ParseArtifact)


@pytest.fixture
def sample_pdf():
    path = Path(tempfile.gettempdir()) / f"docwise_w3d1_{uuid.uuid4().hex}.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


class _CompletedEngine:
    name = "open-source"

    def translate(self, request, cancel=None) -> TranslationResult:
        del request, cancel
        return TranslationResult(
            task_id="fake",
            translated_path=Path("/tmp/out.pdf"),
            dual_path=Path("/tmp/dual.pdf"),
            blocks=[
                BlockStatus(
                    block_id="b1",
                    text="hello",
                    status=BlockState.SUCCESS,
                    translated="你好",
                ),
                BlockStatus(
                    block_id="b2",
                    text="world",
                    status=BlockState.SUCCESS,
                    translated=None,
                ),
            ],
            status=TaskState.COMPLETED,
            progress=1.0,
            mode="text-layer",
        )


class _FailingEngine:
    name = "open-source"

    def translate(self, request, cancel=None) -> TranslationResult:
        del request, cancel
        raise RuntimeError("engine_boom")


def _patch_engine(monkeypatch, engine) -> None:
    monkeypatch.setattr("app.worker.get_engine", lambda *a, **kw: engine)


def _wait_terminal(client: TestClient, task_id: int, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get(f"/api/tasks/{task_id}")
        assert resp.status_code == 200
        status = resp.json()["status"]
        if status in ("completed", "failed", "cancelled"):
            return status
        time.sleep(0.05)
    raise AssertionError("任务未在限定时间内达到终态")


def _counts() -> dict[str, int]:
    with SessionLocal() as session:
        return {
            model.__name__: int(
                session.scalar(select(func.count()).select_from(model))
            )
            for model in PROTECTED_MODELS
        }


def test_worker_decouple_disabled_keeps_old_behavior(sample_pdf, monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", False)
    _patch_engine(monkeypatch, _CompletedEngine())
    with TestClient(app) as client:
        task_id = upload_pdf(client, sample_pdf)["id"]
        assert _wait_terminal(client, task_id) == "completed"
        detail = client.get(f"/api/tasks/{task_id}").json()
    assert [block["block_id"] for block in detail["blocks"]] == ["b1", "b2"]
    assert detail["blocks"][0]["translated"] == "你好"
    with SessionLocal() as session:
        assert session.scalars(select(TranslationJobRow)).all() == []
        assert session.scalars(select(TranslationArtifactRow)).all() == []
        assert session.scalars(select(TranslationBindingRow)).all() == []
        assert (
            session.scalar(
                select(func.count())
                .select_from(Document)
                .where(Document.legacy_task_id == task_id)
            )
            == 0
        )


def test_worker_decouple_enabled_writes_translation_only(
    sample_pdf, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    _patch_engine(monkeypatch, _CompletedEngine())
    before = _counts()
    with TestClient(app) as client:
        task_id = upload_pdf(client, sample_pdf)["id"]
        assert _wait_terminal(client, task_id) == "completed"
        detail = client.get(f"/api/tasks/{task_id}").json()
    # 旧兼容层（tasks/task_blocks）照旧，老界面/legacy 检索不破
    assert detail["blocks"][0]["translated"] == "你好"

    with SessionLocal() as session:
        doc = session.scalar(
            select(Document).where(Document.legacy_task_id == task_id)
        )
        assert doc is not None and doc.user_id == TEST_USER_ID
        job = session.scalar(
            select(TranslationJobRow).where(
                TranslationJobRow.legacy_task_id == task_id
            )
        )
        assert job is not None
        assert job.document_id == doc.document_id
        assert job.status == "completed" and job.engine == "legacy-worker"
        assert job.finished_at is not None
        artifacts = session.scalars(
            select(TranslationArtifactRow).where(
                TranslationArtifactRow.translation_job_id
                == job.translation_job_id
            )
        ).all()
        assert len(artifacts) == 1
        assert Path(artifacts[0].translated_path) == Path("/tmp/out.pdf")
        assert Path(artifacts[0].dual_path) == Path("/tmp/dual.pdf")
        bindings = session.scalars(
            select(TranslationBindingRow).where(
                TranslationBindingRow.translation_artifact_id
                == artifacts[0].translation_artifact_id
            )
        ).all()
        assert [(b.evidence_key, b.translated_text) for b in bindings] == [
            (f"ev:{doc.document_id}:b1", "你好")
        ]
        assert bindings[0].status == "ok"
        # 契约数据类型可读回
        contract_job = TranslationBoundary().get_job(job.translation_job_id)
        assert isinstance(contract_job, TranslationJob)
        contract_artifact = TranslationBoundary().get_artifact(
            artifacts[0].translation_artifact_id
        )
        assert isinstance(contract_artifact, TranslationArtifact)
        contract_binding = TranslationBoundary().list_bindings(
            artifacts[0].translation_artifact_id
        )[0]
        assert isinstance(contract_binding, TranslationBinding)
    # 证据/检索块/表/解析产物一张都没写
    assert _counts() == before
    assert all(count == 0 for count in before.values())


def test_worker_decouple_enabled_failure_does_not_touch_evidence(
    sample_pdf, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    _patch_engine(monkeypatch, _FailingEngine())
    before = _counts()
    with TestClient(app) as client:
        task_id = upload_pdf(client, sample_pdf)["id"]
        assert _wait_terminal(client, task_id) == "failed"
    with SessionLocal() as session:
        job = session.scalar(
            select(TranslationJobRow).where(
                TranslationJobRow.legacy_task_id == task_id
            )
        )
        assert job is not None
        assert job.status == "failed"
        assert "engine_boom" in (job.error or "")
        assert session.scalars(select(TranslationArtifactRow)).all() == []
        assert session.scalars(select(TranslationBindingRow)).all() == []
    assert _counts() == before


def test_delete_translation_job_does_not_cascade_evidence(
    sample_pdf, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    _patch_engine(monkeypatch, _CompletedEngine())
    with TestClient(app) as client:
        task_id = upload_pdf(client, sample_pdf)["id"]
        assert _wait_terminal(client, task_id) == "completed"

    with SessionLocal() as session:
        doc = session.scalar(
            select(Document).where(Document.legacy_task_id == task_id)
        )
        assert doc is not None
        artifact = ParseArtifact(
            document_id=doc.document_id,
            version=1,
            is_current=True,
            parser="pymupdf",
            parser_version="pymupdf-parser-1.0.0",
            mode="structured",
            status="ok",
            page_count=1,
            pages=[],
            structure=None,
            warnings=[],
        )
        session.add(artifact)
        session.flush()
        session.add(
            ParsedTable(
                document_id=doc.document_id,
                parse_artifact_id=artifact.parse_artifact_id,
                table_key=f"tbl:{doc.document_id}:E.5",
                table_number="E.5",
                page=1,
                header_rows=[],
                rows=[],
                source_channel="text-layer",
                evidence_status="unverified",
            )
        )
        session.add(
            EvidenceItem(
                document_id=doc.document_id,
                parse_artifact_id=artifact.parse_artifact_id,
                evidence_key=f"ev:{doc.document_id}:b1",
                legacy_block_id="b1",
                page=1,
                block_id="b1",
                source_channel="text-layer",
                evidence_status="unverified",
                text="hello",
                heading_path=[],
                source_locator={"document_id": doc.document_id},
                ordinal=1,
                status="active",
            )
        )
        session.add(
            RetrievalChunk(
                document_id=doc.document_id,
                parse_artifact_id=artifact.parse_artifact_id,
                chunk_key=f"chk:{doc.document_id}:paragraph:1:1:abcd1234",
                chunk_type="paragraph",
                chunk_level="paragraph",
                evidence_key=f"ev:{doc.document_id}:b1",
                evidence_keys=[f"ev:{doc.document_id}:b1"],
                ordinal=1,
                page=1,
                text="hello",
                heading_path=[],
                table_protected=False,
                source_locator={"document_id": doc.document_id},
                source_channel="text-layer",
                evidence_status="unverified",
                revision=1,
                content_hash="x",
                status="active",
            )
        )
        session.commit()
        document_id = doc.document_id
    evidence_before = _counts()
    assert all(count >= 1 for count in evidence_before.values())

    boundary = TranslationBoundary()
    job = boundary.get_job_by_legacy_task_id(task_id)
    assert job is not None
    removed = boundary.delete_job(job.translation_job_id, delete_files=False)
    assert removed["jobs_deleted"] == 1
    assert removed["artifacts_deleted"] == 1
    assert removed["bindings_deleted"] == 1

    assert _counts() == evidence_before
    with SessionLocal() as session:
        assert session.get(Document, document_id) is not None
        assert session.get(Task, task_id) is not None
        blocks = session.scalars(
            select(TaskBlock).where(TaskBlock.task_id == task_id)
        ).all()
        assert len(blocks) == 2
        assert session.scalars(select(TranslationJobRow)).all() == []
        assert session.scalars(select(TranslationArtifactRow)).all() == []
        assert session.scalars(select(TranslationBindingRow)).all() == []


def test_worker_rerun_resets_same_job_and_records_new_artifact(
    sample_pdf, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "docwise_decouple_enabled", True)
    _patch_engine(monkeypatch, _CompletedEngine())
    with TestClient(app) as client:
        task_id = upload_pdf(client, sample_pdf)["id"]
        assert _wait_terminal(client, task_id) == "completed"

    with SessionLocal() as session:
        task = session.get(Task, task_id)
        task.status = "pending"
        session.commit()

    # 触发第二次处理：复用同一 TranslationJob（legacy_task_id 唯一），
    # 产物可追加；证据表仍不写。
    before = _counts()
    from app.worker import TaskEventBus, TranslationWorker

    worker = TranslationWorker(TaskEventBus())
    job_id = worker._decouple_begin(task_id)
    assert job_id is not None
    assert worker._decouple_enabled() is True
    worker._record_decouple_result(
        task_id,
        TranslationResult(
            task_id=str(task_id),
            translated_path=Path("/tmp/out2.pdf"),
            blocks=[
                BlockStatus(
                    block_id="b1",
                    text="hello",
                    status=BlockState.SUCCESS,
                    translated="你好2",
                )
            ],
            status=TaskState.COMPLETED,
            progress=1.0,
        ),
    )
    with SessionLocal() as session:
        jobs = session.scalars(
            select(TranslationJobRow).where(
                TranslationJobRow.legacy_task_id == task_id
            )
        ).all()
        assert len(jobs) == 1
        assert jobs[0].translation_job_id == job_id
        assert jobs[0].status == "completed"
        artifacts = session.scalars(
            select(TranslationArtifactRow).where(
                TranslationArtifactRow.translation_job_id == job_id
            )
        ).all()
        assert len(artifacts) == 2
    assert _counts() == before
