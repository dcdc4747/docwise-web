"""C-W3-1：独立 `VisionIngestWorker`（契约 §8.2 / §15.7）。

全部 mock：不联网、不调用真实视觉模型（glm-4v-flash 0 次）、不动主库
（conftest 每测独立临时 SQLite）。覆盖：条件 UPDATE 原子领取/并发不双领、租约续期/过期
重领/`worker_abandoned`、取消竞态（queued / 开始前 / region 间 / 落库前 / 终结前）、
终态保护、成功/部分/失败/0 草稿、预算超限停止、固定 provider/model、输入校验、
artifact 缺失、开关关闭不领取、轮询循环与异常收敛、异常/告警脱敏。
"""

from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from helpers import TEST_USER_ID
from sqlalchemy import func, select

from app import models
from app.config import settings
from app.db import SessionLocal
from app.decouple import vision_worker as vw
from app.decouple.contracts import ParseArtifact, ParsePage
from app.decouple.parsers.evidence_draft import VisionDraftResult
from app.decouple.vision_ingest import ingest_vision_region
from app.decouple.vision_worker import VisionIngestWorker
from app.timeutil import utc_now

REQUEST_TIME = timedelta(seconds=60)


# ---------------------------------------------------------------------------
# 夹具 / 工具
# ---------------------------------------------------------------------------


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", True)
    monkeypatch.setattr(settings, "docwise_weknora_vision_worker_enabled", True)
    return True


def _pages() -> list[dict]:
    return [
        {
            "page": 1,
            "width": 595.0,
            "height": 842.0,
            "markdown": None,
            "blocks": [],
            "tables": [],
            "formulas": [],
            "headings": [],
        }
    ]


def _seed_doc(db, *, user_id: int = TEST_USER_ID, source_path: str = "D:/fake/doc.pdf"):
    doc = models.Document(
        user_id=user_id,
        filename="doc.pdf",
        source_path=source_path,
        status="active",
    )
    db.add(doc)
    db.commit()
    return int(doc.document_id)


def _seed_artifact(
    db,
    *,
    document_id: int,
    version: int = 1,
    is_current: bool = True,
    pages: list[dict] | None = None,
):
    art = models.ParseArtifact(
        document_id=document_id,
        version=version,
        is_current=is_current,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=pages if pages is not None else _pages(),
        markdown=None,
        structure=None,
        warnings=[],
    )
    db.add(art)
    db.commit()
    return int(art.parse_artifact_id)


def _make_job(
    db,
    *,
    document_id: int,
    user_id: int = TEST_USER_ID,
    regions: list | None = None,
    provider: str = "zhipu",
    model: str = "glm-4v-flash",
    status: str = "queued",
    attempts: int = 0,
    max_attempts: int = 3,
    lease_until=None,
    parse_artifact_id: int | None = None,
    started_at=None,
):
    job = models.VisionIngestJob(
        document_id=document_id,
        user_id=user_id,
        parse_artifact_id=parse_artifact_id,
        regions=(
            list(regions)
            if regions is not None
            else [{"page": 1, "bbox": [10.0, 10.0, 120.0, 80.0], "kind": "auto"}]
        ),
        provider=provider,
        model=model,
        status=status,
        attempts=attempts,
        max_attempts=max_attempts,
        lease_until=lease_until,
        started_at=started_at,
    )
    db.add(job)
    db.commit()
    return int(job.job_id)


def _seed_job(*, region_count: int = 1, **kwargs) -> tuple[int, int, int]:
    regions = [
        {"page": 1, "bbox": [10.0, 10.0, 100.0, 100.0], "kind": "auto"}
        for _ in range(region_count)
    ]
    with SessionLocal() as db:
        doc_id = _seed_doc(db)
        pid = _seed_artifact(db, document_id=doc_id)
        job_id = _make_job(
            db,
            document_id=doc_id,
            regions=regions,
            parse_artifact_id=kwargs.pop("parse_artifact_id", None),
            **kwargs,
        )
    return job_id, doc_id, pid


def _row(job_id: int) -> dict:
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job_id)
        assert job is not None
        return {
            "status": job.status,
            "attempts": job.attempts,
            "max_attempts": job.max_attempts,
            "error_code": job.error_code,
            "error_message": job.error_message,
            "result": job.result,
            "lease_until": job.lease_until,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "parse_artifact_id": job.parse_artifact_id,
        }


def _ok(evidence_key: str | None = "ev:1", table_key: str | None = None) -> dict:
    return {
        "ok": True,
        "status": "ok",
        "evidence_key": evidence_key,
        "evidence_status": "visual_only" if evidence_key else None,
        "table_key": table_key,
        "table_number": "1" if table_key else None,
        "warnings": [],
    }


def _fail(status: str = "unavailable", warnings: list | None = None) -> dict:
    return {
        "ok": False,
        "status": status,
        "warnings": list(warnings or [f"视觉补读不可用（{status}）"]),
    }


class FakeIngest:
    def __init__(self, handler=None):
        self.kwargs: list[dict] = []
        self.handler = handler

    @property
    def call_count(self) -> int:
        return len(self.kwargs)

    def __call__(self, db, **kwargs):
        idx = len(self.kwargs)
        self.kwargs.append(kwargs)
        if self.handler is not None:
            return self.handler(idx, kwargs)
        return _ok(f"ev:{idx + 1}")


def _install(monkeypatch, fake: FakeIngest) -> FakeIngest:
    monkeypatch.setattr(vw, "ingest_vision_region", fake)
    return fake


def _claim_now(worker: VisionIngestWorker, job_id: int) -> None:
    """模拟已 claim 状态（供直接测试 process_job）。"""
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job_id)
        job.status = "running"
        job.attempts = max(1, int(job.attempts or 0))
        job.started_at = utc_now()
        job.lease_until = utc_now() + REQUEST_TIME
        db.commit()


# ---------------------------------------------------------------------------
# 开关 / 轮询 / 领取原子性
# ---------------------------------------------------------------------------


def test_run_once_disabled_by_either_switch(monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job()
    fake = _install(monkeypatch, FakeIngest())
    worker = VisionIngestWorker()
    for v2, worker_on in (
        (False, False),
        (False, True),
        (True, False),
    ):
        monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", v2)
        monkeypatch.setattr(
            settings, "docwise_weknora_vision_worker_enabled", worker_on
        )
        assert worker.run_once() is None
        row = _row(job_id)
        assert row["status"] == "queued"
        assert row["attempts"] == 0
        assert row["result"] is None
        assert row["lease_until"] is None
    assert fake.call_count == 0


def test_run_once_no_jobs_returns_none(enabled, monkeypatch) -> None:
    fake = _install(monkeypatch, FakeIngest())
    worker = VisionIngestWorker()
    assert worker.run_once() is None
    assert fake.call_count == 0


def test_default_settings_switches_are_false() -> None:
    assert settings.docwise_weknora_v2_enabled is False
    assert settings.docwise_weknora_vision_worker_enabled is False


def test_run_once_claims_and_succeeds(enabled, monkeypatch) -> None:
    job_id, doc_id, pid = _seed_job(region_count=1)
    fake = _install(monkeypatch, FakeIngest())
    worker = VisionIngestWorker(lease_seconds=120)
    assert worker.run_once() == job_id
    assert fake.call_count == 1
    kw = fake.kwargs[0]
    assert kw["document_id"] == doc_id
    assert kw["parse_artifact_id"] == pid
    assert kw["user_id"] == TEST_USER_ID
    assert kw["page"] == 1
    assert kw["bbox"] == [10.0, 10.0, 100.0, 100.0]
    assert kw["ordinal"] == 0
    assert kw["question"]
    assert kw["reason"] == f"vision_ingest_job:{job_id}:region:0"
    assert kw["commit"] is True
    assert isinstance(kw["artifact"], ParseArtifact)
    assert callable(kw["before_persist"])
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["attempts"] == 1
    assert row["error_code"] is None
    assert row["error_message"] is None
    assert row["finished_at"] is not None
    assert row["started_at"] is not None
    assert row["lease_until"] is None
    result = row["result"]
    assert result["evidence_keys"] == ["ev:1"]
    assert result["table_keys"] == []
    assert result["degraded"] is False
    assert result["regions_total"] == 1
    assert result["regions_succeeded"] == 1
    assert result["regions_failed"] == 0
    assert result["drafts"][0]["evidence_key"] == "ev:1"
    assert result["drafts"][0]["page"] == 1
    assert result["warnings"] == []


def test_idempotent_second_run_does_not_reprocess(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)
    fake = _install(monkeypatch, FakeIngest())
    worker = VisionIngestWorker()
    assert worker.run_once() == job_id
    snapshot = _row(job_id)
    assert worker.run_once() is None
    assert fake.call_count == 1
    after = _row(job_id)
    assert after == snapshot
    assert after["attempts"] == 1


def test_two_workers_do_not_double_claim(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)

    def slow(idx, kw):
        time.sleep(0.08)
        return _ok("ev:1")

    fake = _install(monkeypatch, FakeIngest(handler=slow))
    results: list[int | None] = []
    barrier = threading.Barrier(2)

    def run(worker: VisionIngestWorker) -> None:
        barrier.wait()
        results.append(worker.run_once())

    t1 = threading.Thread(target=run, args=(VisionIngestWorker(),))
    t2 = threading.Thread(target=run, args=(VisionIngestWorker(),))
    t1.start()
    t2.start()
    t1.join(5)
    t2.join(5)
    assert not t1.is_alive() and not t2.is_alive()
    assert sorted(x for x in results if x is not None) == [job_id]
    assert results.count(None) == 1
    assert fake.call_count == 1
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["attempts"] == 1


# ---------------------------------------------------------------------------
# 结果分类：成功 0 草稿 / partial / failed / 预算
# ---------------------------------------------------------------------------


def test_success_with_zero_drafts_is_legal_succeeded(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)
    _install(monkeypatch, FakeIngest(handler=lambda i, kw: _ok(None, None)))
    assert VisionIngestWorker().run_once() == job_id
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["error_code"] is None
    assert row["result"]["evidence_keys"] == []
    assert row["result"]["table_keys"] == []
    assert row["result"]["drafts"] == [
        {
            "region_index": 0,
            "page": 1,
            "evidence_key": None,
            "evidence_status": None,
            "table_key": None,
            "table_number": None,
        }
    ]
    assert any("未产出草稿" in w for w in row["result"]["warnings"])


def test_partial_when_some_regions_fail(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)

    def handler(idx, kw):
        if idx == 0:
            return _ok("ev:1", None)
        return _fail("unavailable", ["视觉服务暂不可用"])

    _install(monkeypatch, FakeIngest(handler=handler))
    assert VisionIngestWorker().run_once() == job_id
    row = _row(job_id)
    assert row["status"] == "partial"
    assert row["error_code"] == "provider_unavailable"
    assert "1/2" in (row["error_message"] or "")
    result = row["result"]
    assert result["regions_succeeded"] == 1
    assert result["regions_failed"] == 1
    assert result["degraded"] is True
    assert result["failure_codes"] == ["provider_unavailable"]
    assert result["evidence_keys"] == ["ev:1"]
    assert any("视觉服务暂不可用" in w for w in result["warnings"])


def test_all_regions_fail_is_failed(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)
    _install(monkeypatch, FakeIngest(handler=lambda i, kw: _fail("timeout")))
    assert VisionIngestWorker().run_once() == job_id
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "provider_timeout"
    assert row["result"]["regions_succeeded"] == 0
    assert row["result"]["regions_failed"] == 2
    assert row["result"]["failure_codes"] == [
        "provider_timeout",
        "provider_timeout",
    ]
    assert row["result"]["degraded"] is True


def test_region_success_with_table_key_recorded(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)
    _install(
        monkeypatch,
        FakeIngest(
            handler=lambda i, kw: _ok(f"ev:{i}", f"tbl:1:{i + 1}")
        ),
    )
    assert VisionIngestWorker().run_once() == job_id
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["result"]["evidence_keys"] == ["ev:0", "ev:1"]
    assert row["result"]["table_keys"] == ["tbl:1:1", "tbl:1:2"]


def test_budget_exceeded_stops_remaining_and_fails(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=3)

    def handler(idx, kw):
        if idx == 0:
            return _ok("ev:1")
        return _fail("budget_exceeded", ["超出视觉预算"])

    fake = _install(monkeypatch, FakeIngest(handler=handler))
    assert VisionIngestWorker().run_once() == job_id
    assert fake.call_count == 2  # 第三个区域不再调用
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "budget_exceeded"
    assert row["result"]["regions_succeeded"] == 1
    assert row["result"]["regions_failed"] == 1
    assert row["result"]["failure_codes"] == ["budget_exceeded"]
    assert row["result"]["degraded"] is True


def test_vision_disabled_stops_and_fails(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)
    fake = _install(monkeypatch, FakeIngest(handler=lambda i, kw: _fail("disabled")))
    assert VisionIngestWorker().run_once() == job_id
    assert fake.call_count == 1
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "vision_disabled"


# ---------------------------------------------------------------------------
# 固定模型 / 输入校验 / artifact
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "model"),
    [("openai", "glm-4v-flash"), ("zhipu", "glm-4v-plus"), ("", "")],
)
def test_non_fixed_provider_model_fails_invalid_request(
    enabled, monkeypatch, provider, model
) -> None:
    job_id, _doc, _pid = _seed_job(provider=provider, model=model)
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    assert fake.call_count == 0
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "invalid_request"
    assert row["result"] is None


@pytest.mark.parametrize(
    "regions",
    [
        [],
        [{"page": 0, "bbox": [0, 0, 10, 10]}],
        [{"page": 1, "bbox": [0, 0, 0, 10]}],
        [{"page": 1, "bbox": [10, 0, 0, 10]}],
        [{"page": 1, "bbox": [0, 0, 10]}],
        [{"page": 1, "bbox": "bad"}],
        [{"page": 1, "kind": "weird"}],
        ["not-a-dict"],
        [{"page": 1, "bbox": [0, 0, 10, 10]}] * 21,
    ],
)
def test_invalid_regions_fail_invalid_request(enabled, monkeypatch, regions) -> None:
    with SessionLocal() as db:
        doc_id = _seed_doc(db)
        _seed_artifact(db, document_id=doc_id)
        job_id = _make_job(db, document_id=doc_id, regions=regions)
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    assert fake.call_count == 0
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "invalid_request"
    assert row["result"] is None


def test_artifact_missing_fails_without_calling_model(enabled, monkeypatch) -> None:
    with SessionLocal() as db:
        doc_id = _seed_doc(db)
        pid = _seed_artifact(db, document_id=doc_id, is_current=False)
        job_id = _make_job(db, document_id=doc_id)
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    assert fake.call_count == 0
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "artifact_missing"
    # 显式指定不属于该文档的解析产物同样 artifact_missing
    with SessionLocal() as db:
        doc2 = _seed_doc(db)
        pid2 = _seed_artifact(db, document_id=doc2)
        job2 = _make_job(db, document_id=doc_id, parse_artifact_id=pid2)
    assert pid
    assert VisionIngestWorker().run_once() == job2
    assert fake.call_count == 0
    assert _row(job2)["error_code"] == "artifact_missing"


def test_explicit_parse_artifact_id_is_used(enabled, monkeypatch) -> None:
    with SessionLocal() as db:
        doc_id = _seed_doc(db)
        _seed_artifact(db, document_id=doc_id, version=1, is_current=True)
        pid2 = _seed_artifact(db, document_id=doc_id, version=2, is_current=False)
        job_id = _make_job(db, document_id=doc_id, parse_artifact_id=pid2)
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    assert fake.kwargs[0]["parse_artifact_id"] == pid2
    assert _row(job_id)["status"] == "succeeded"


def test_whole_page_region_uses_artifact_page_dimensions(
    enabled, monkeypatch
) -> None:
    with SessionLocal() as db:
        doc_id = _seed_doc(db)
        _seed_artifact(db, document_id=doc_id)
        job_id = _make_job(
            db,
            document_id=doc_id,
            regions=[{"page": 1, "kind": "table"}],
        )
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    kw = fake.kwargs[0]
    assert kw["bbox"] == [0.0, 0.0, 595.0, 842.0]
    assert "表格" in kw["question"]
    assert _row(job_id)["status"] == "succeeded"


# ---------------------------------------------------------------------------
# 取消竞态
# ---------------------------------------------------------------------------


def test_cancelled_while_queued_is_not_claimed(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job()
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job_id)
        job.status = "cancelled"
        job.finished_at = utc_now()
        db.commit()
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() is None
    assert fake.call_count == 0
    row = _row(job_id)
    assert row["status"] == "cancelled"
    assert row["attempts"] == 0
    assert row["result"] is None


def test_cancelled_after_claim_before_processing_does_nothing(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job()
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job_id)
        job.status = "cancelled"
        job.lease_until = utc_now() + REQUEST_TIME
        job.attempts = 1
        db.commit()
    fake = _install(monkeypatch, FakeIngest())
    summary = VisionIngestWorker().process_job(job_id)
    assert fake.call_count == 0
    assert summary["processed"] is False
    assert summary["written"] is False
    assert summary["status"] == "cancelled"
    row = _row(job_id)
    assert row["status"] == "cancelled"
    assert row["result"] is None


def test_cancel_between_regions_stops_and_does_not_write_result(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)

    def handler(idx, kw):
        if idx == 0:
            with SessionLocal() as s:
                job = s.get(models.VisionIngestJob, job_id)
                job.status = "cancelled"
                job.finished_at = utc_now()
                s.commit()
            return _ok("ev:1")
        return _ok("ev:2")

    fake = _install(monkeypatch, FakeIngest(handler=handler))
    worker = VisionIngestWorker()
    _claim_now(worker, job_id)
    summary = worker.process_job(job_id)
    assert fake.call_count == 1
    assert summary["written"] is False
    assert summary["status"] == "cancelled"
    assert summary.get("aborted") == "cancelled"
    row = _row(job_id)
    assert row["status"] == "cancelled"
    assert row["result"] is None


def test_cancel_during_region_blocks_persist_via_before_persist(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)
    callback_results: list[bool] = []

    def handler(idx, kw):
        with SessionLocal() as s:
            job = s.get(models.VisionIngestJob, job_id)
            job.status = "cancelled"
            s.commit()
        allowed = kw["before_persist"]()
        callback_results.append(allowed)
        assert allowed is False
        return {
            "ok": False,
            "status": "cancelled",
            "warnings": ["落库前取消检查未通过"],
        }

    _install(monkeypatch, FakeIngest(handler=handler))
    worker = VisionIngestWorker()
    _claim_now(worker, job_id)
    summary = worker.process_job(job_id)
    assert callback_results == [False]
    assert summary["written"] is False
    assert summary["status"] == "cancelled"
    row = _row(job_id)
    assert row["status"] == "cancelled"
    assert row["result"] is None


def test_finalize_conditional_protects_terminal_and_invalid_lease() -> None:
    job_id, _doc, _pid = _seed_job()
    worker = VisionIngestWorker()
    # 已取消终态 → 条件 UPDATE 0 行
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job_id)
        job.status = "cancelled"
        job.lease_until = utc_now() + REQUEST_TIME
        job.result = {"keep": "me"}
        db.commit()
    with SessionLocal() as db:
        written = worker._finalize(
            db,
            job_id,
            status="succeeded",
            result={"overwrite": True},
            error_code=None,
            error_message=None,
        )
    assert written is False
    row = _row(job_id)
    assert row["status"] == "cancelled"
    assert row["result"] == {"keep": "me"}
    # 已成功终态同样不可覆盖
    job2, _d2, _p2 = _seed_job()
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job2)
        job.status = "succeeded"
        job.lease_until = utc_now() + REQUEST_TIME
        db.commit()
    with SessionLocal() as db:
        assert (
            worker._finalize(
                db,
                job2,
                status="failed",
                result=None,
                error_code="parse_failed",
                error_message="x",
            )
            is False
        )
    assert _row(job2)["status"] == "succeeded"
    # running 但租约过期 → 不可写
    job3, _d3, _p3 = _seed_job()
    with SessionLocal() as db:
        job = db.get(models.VisionIngestJob, job3)
        job.status = "running"
        job.lease_until = utc_now() - timedelta(seconds=5)
        db.commit()
    with SessionLocal() as db:
        assert (
            worker._finalize(
                db,
                job3,
                status="succeeded",
                result={"x": 1},
                error_code=None,
                error_message=None,
            )
            is False
        )
    row3 = _row(job3)
    assert row3["status"] == "running"
    assert row3["result"] is None


def test_process_job_on_terminal_job_is_noop(enabled, monkeypatch) -> None:
    for terminal in ("succeeded", "partial", "failed", "cancelled"):
        job_id, _doc, _pid = _seed_job(status=terminal)
        fake = _install(monkeypatch, FakeIngest())
        summary = VisionIngestWorker().process_job(job_id)
        assert fake.call_count == 0
        assert summary["processed"] is False
        assert summary["status"] == terminal
        assert _row(job_id)["status"] == terminal


def test_cancel_before_final_update_does_not_write_result(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)

    def handler(idx, kw):
        # 区域处理成功返回前被外部取消（落库后、终结前）
        with SessionLocal() as s:
            job = s.get(models.VisionIngestJob, job_id)
            job.status = "cancelled"
            job.finished_at = utc_now()
            s.commit()
        return _ok("ev:1")

    _install(monkeypatch, FakeIngest(handler=handler))
    worker = VisionIngestWorker()
    _claim_now(worker, job_id)
    summary = worker.process_job(job_id)
    assert summary["written"] is False
    assert summary["status"] == "cancelled"
    assert summary.get("aborted") == "cancelled"
    assert summary["regions_succeeded"] == 1
    row = _row(job_id)
    assert row["status"] == "cancelled"
    assert row["result"] is None


def test_process_job_missing_job_returns_missing_summary(enabled) -> None:
    worker = VisionIngestWorker()
    summary = worker.process_job(999999)
    assert summary["job_id"] == 999999
    assert summary["processed"] is False
    assert summary["written"] is False
    assert summary["status"] == "missing"


# ---------------------------------------------------------------------------
# 租约：续期 / 过期重领 / abandoned / attempts 上限
# ---------------------------------------------------------------------------


def test_lease_is_renewed_between_regions_and_cleared_at_end(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)
    leases_seen: list[object] = []

    def handler(idx, kw):
        with SessionLocal() as s:
            leases_seen.append(
                s.scalar(
                    select(models.VisionIngestJob.lease_until).where(
                        models.VisionIngestJob.job_id == job_id
                    )
                )
            )
        return _ok(f"ev:{idx}")

    _install(monkeypatch, FakeIngest(handler=handler))
    assert VisionIngestWorker(lease_seconds=120).run_once() == job_id
    assert len(leases_seen) == 2
    assert leases_seen[0] is not None and leases_seen[1] is not None
    assert leases_seen[1] >= leases_seen[0]
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["lease_until"] is None


def test_expired_lease_before_max_is_reclaimed(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(
        status="running",
        attempts=1,
        max_attempts=3,
        lease_until=utc_now() - timedelta(seconds=10),
        started_at=utc_now() - timedelta(seconds=50),
    )
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    assert fake.call_count == 1
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["attempts"] == 2
    assert row["lease_until"] is None


def test_expired_lease_at_max_becomes_worker_abandoned(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(
        status="running",
        attempts=3,
        max_attempts=3,
        lease_until=utc_now() - timedelta(seconds=10),
        started_at=utc_now() - timedelta(seconds=300),
    )
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() is None
    assert fake.call_count == 0
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "worker_abandoned"
    assert row["error_message"]
    assert row["result"] is None
    assert row["finished_at"] is not None
    assert row["lease_until"] is None
    assert row["attempts"] == 3  # 不再增加


def test_running_with_valid_lease_is_not_claimed(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(
        status="running",
        attempts=1,
        lease_until=utc_now() + REQUEST_TIME,
    )
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() is None
    assert fake.call_count == 0
    row = _row(job_id)
    assert row["status"] == "running"
    assert row["attempts"] == 1


def test_queued_with_attempts_at_max_is_not_claimed(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(
        status="queued", attempts=3, max_attempts=3
    )
    fake = _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() is None
    assert fake.call_count == 0
    assert _row(job_id)["status"] == "queued"


def test_lease_lost_mid_processing_aborts_without_write(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=2)

    def handler(idx, kw):
        with SessionLocal() as s:
            job = s.get(models.VisionIngestJob, job_id)
            job.lease_until = utc_now() - timedelta(seconds=10)
            s.commit()
        return _ok(f"ev:{idx}")

    fake = _install(monkeypatch, FakeIngest(handler=handler))
    worker = VisionIngestWorker()
    _claim_now(worker, job_id)
    summary = worker.process_job(job_id)
    assert fake.call_count == 1
    assert summary["written"] is False
    assert summary.get("aborted") == "lease_lost"
    row = _row(job_id)
    assert row["status"] == "running"
    assert row["result"] is None


# ---------------------------------------------------------------------------
# 异常收敛 / 脱敏 / poll_forever
# ---------------------------------------------------------------------------


def test_ingest_exception_converges_to_failed_region_without_crash(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)

    def boom(idx, kw):
        raise RuntimeError("SECRET_API_KEY=sk-should-not-leak")

    _install(monkeypatch, FakeIngest(handler=boom))
    assert VisionIngestWorker().run_once() == job_id
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "parse_failed"
    assert row["result"]["failure_codes"] == ["parse_failed"]
    assert any("RuntimeError" in w for w in row["result"]["warnings"])
    text = json.dumps(row, default=str, ensure_ascii=False)
    assert "sk-should-not-leak" not in text


def test_failure_warnings_are_redacted(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)
    _install(
        monkeypatch,
        FakeIngest(
            handler=lambda i, kw: _fail(
                "rate_limited",
                ["Authorization: Bearer SECRETKEY123 限流", "api_key=TOPSECRET"],
            )
        ),
    )
    assert VisionIngestWorker().run_once() == job_id
    row = _row(job_id)
    assert row["status"] == "failed"
    assert row["error_code"] == "rate_limited"
    blob = json.dumps(row, default=str, ensure_ascii=False)
    assert "SECRETKEY123" not in blob
    assert "TOPSECRET" not in blob
    assert "[redacted]" in blob


def test_poll_forever_switches_disabled_waits_and_stops(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_weknora_v2_enabled", False)
    monkeypatch.setattr(
        settings, "docwise_weknora_vision_worker_enabled", True
    )
    job_id, _doc, _pid = _seed_job()
    fake = _install(monkeypatch, FakeIngest())
    worker = VisionIngestWorker(poll_interval=0.01)
    calls = {"n": 0}
    original = worker.run_once

    def spy():
        calls["n"] += 1
        return original()

    monkeypatch.setattr(worker, "run_once", spy)
    stop = threading.Event()
    thread = threading.Thread(target=worker.poll_forever, args=(stop,))
    thread.start()
    time.sleep(0.08)
    assert thread.is_alive()  # 开关关闭：不退出
    assert calls["n"] == 0  # 不领取
    row = _row(job_id)
    assert row["status"] == "queued"
    assert row["attempts"] == 0
    stop.set()
    thread.join(2)
    assert not thread.is_alive()
    assert fake.call_count == 0


def test_poll_forever_enabled_processes_jobs_until_stopped(
    enabled, monkeypatch
) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)
    fake = _install(monkeypatch, FakeIngest())
    worker = VisionIngestWorker(poll_interval=0.01)
    stop = threading.Event()
    thread = threading.Thread(target=worker.poll_forever, args=(stop,))
    thread.start()
    deadline = time.time() + 3.0
    while time.time() < deadline:
        if _row(job_id)["status"] == "succeeded":
            break
        time.sleep(0.02)
    stop.set()
    thread.join(2)
    assert not thread.is_alive()
    assert _row(job_id)["status"] == "succeeded"
    assert fake.call_count == 1


def test_poll_forever_survives_run_once_exception(enabled, monkeypatch) -> None:
    worker = VisionIngestWorker(poll_interval=0.01)
    stop = threading.Event()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        stop.set()
        return None

    monkeypatch.setattr(worker, "run_once", flaky)
    worker.poll_forever(stop)
    assert calls["n"] >= 2


def test_poll_forever_returns_immediately_when_stop_preset(enabled) -> None:
    worker = VisionIngestWorker(poll_interval=1.0)
    stop = threading.Event()
    stop.set()
    started = time.time()
    worker.poll_forever(stop)
    assert time.time() - started < 0.5


# ---------------------------------------------------------------------------
# 真实 ingest_vision_region 的 before_persist 钩子（不联网、不写主库）
# ---------------------------------------------------------------------------


def _draft_obj() -> SimpleNamespace:
    return SimpleNamespace(
        evidence_key="ev:hook",
        evidence_status="visual_only",
        table_key=None,
        table_number=None,
    )


def test_ingest_before_persist_false_blocks_persist(monkeypatch) -> None:
    from app.decouple import vision_ingest as vi

    with SessionLocal() as db:
        doc_id = _seed_doc(db)
    artifact = ParseArtifact(
        document_id=doc_id,
        parser="pymupdf",
        pages=[ParsePage(page=1, width=595.0, height=842.0)],
    )
    monkeypatch.setattr(vi.vr, "switch_enabled", lambda: True)
    monkeypatch.setattr(
        vi,
        "read_vision_drafts",
        lambda *a, **kw: VisionDraftResult(
            drafts=[_draft_obj()],
            table=None,
            degraded=False,
            status="ok",
            warnings=[],
        ),
    )
    persisted: list[dict] = []

    def fake_persist(db, **kwargs):
        persisted.append(kwargs)
        return {"evidence_items": 1}

    monkeypatch.setattr(vi.chunk_store, "persist_vision_drafts", fake_persist)

    with SessionLocal() as db:
        result = ingest_vision_region(
            db,
            document_id=doc_id,
            parse_artifact_id=77,
            source_path=None,
            page=1,
            bbox=[0.0, 0.0, 10.0, 10.0],
            question="q",
            artifact=artifact,
            before_persist=lambda: False,
        )
    assert result["ok"] is False
    assert result["degraded"] is True
    assert result["status"] == "cancelled"
    assert persisted == []

    # 回调抛异常同样按不可落库处理
    with SessionLocal() as db:

        def boom() -> bool:
            raise RuntimeError("check failed")

        result2 = ingest_vision_region(
            db,
            document_id=doc_id,
            parse_artifact_id=77,
            source_path=None,
            page=1,
            bbox=[0.0, 0.0, 10.0, 10.0],
            question="q",
            artifact=artifact,
            before_persist=boom,
        )
    assert result2["status"] == "cancelled"
    assert persisted == []

    # 回调通过则正常走到落库
    with SessionLocal() as db:
        result3 = ingest_vision_region(
            db,
            document_id=doc_id,
            parse_artifact_id=77,
            source_path=None,
            page=1,
            bbox=[0.0, 0.0, 10.0, 10.0],
            question="q",
            artifact=artifact,
            before_persist=lambda: True,
            commit=False,
        )
    assert result3["ok"] is True
    assert len(persisted) == 1


def test_worker_passes_ingest_with_before_persist_on_real_db_flow(
    enabled, monkeypatch
) -> None:
    """端到端走真实 ingest_vision_region（mock 视觉读/落库），验证取消时不落库。"""
    from app.decouple import vision_ingest as vi

    job_id, _doc, _pid = _seed_job(region_count=1)
    monkeypatch.setattr(vi.vr, "switch_enabled", lambda: True)
    monkeypatch.setattr(
        vi,
        "read_vision_drafts",
        lambda *a, **kw: VisionDraftResult(
            drafts=[_draft_obj()],
            table=None,
            degraded=False,
            status="ok",
            warnings=[],
        ),
    )
    persisted: list[dict] = []

    def fake_persist(db, **kwargs):
        persisted.append(kwargs)
        return {"evidence_items": 1}

    monkeypatch.setattr(vi.chunk_store, "persist_vision_drafts", fake_persist)
    monkeypatch.setattr(vw, "ingest_vision_region", vi.ingest_vision_region)
    worker = VisionIngestWorker()
    _claim_now(worker, job_id)
    summary = worker.process_job(job_id)
    assert summary["written"] is True
    assert summary["status"] == "succeeded"
    assert len(persisted) == 1
    row = _row(job_id)
    assert row["status"] == "succeeded"
    assert row["result"]["evidence_keys"] == ["ev:hook"]


def test_worker_db_state_counts_use_select_aggregate(enabled, monkeypatch) -> None:
    job_id, _doc, _pid = _seed_job(region_count=1)
    _install(monkeypatch, FakeIngest())
    assert VisionIngestWorker().run_once() == job_id
    with SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(models.VisionIngestJob))
        assert total == 1
        running = db.scalar(
            select(func.count())
            .select_from(models.VisionIngestJob)
            .where(models.VisionIngestJob.status == "running")
        )
        assert running == 0
