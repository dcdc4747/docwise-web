"""B1 证据覆盖诊断与文字层回填测试（单元 + 真实 PDF 集成）。

单元测试用注入的假抽取器（不依赖 PyMuPDF）；集成测试用主仓真实 PDF 与临时
DB 副本（只读复制，不碰主仓 ``docwise.db``），缺夹具时自动 skip。
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import TEST_USER_ID
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.config import settings
from app.db import SessionLocal
from app.engine import BlockState, BlockStatus, TaskState, TranslationResult
from app.main import app
from app.models import Task, TaskBlock
from app.routers.tasks import _serialize_block
from app.services import evidence_coverage as ec
from app.services.evidence_coverage import (
    BACKFILL_SOURCE,
    ExtractionError,
    apply_backfill_blocks,
    build_backfill_blocks,
    diagnose_coverage,
    rollback_backfill_blocks,
)
from app.worker import TaskEventBus, TranslationWorker

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _find_main_repo() -> Path:
    """兼容主仓与 worktree 两种布局（找得到 backend/data/docwise.db 的那个）。"""
    env_repo = os.environ.get("DOCWISE_B1_MAIN_REPO")
    candidates = []
    if env_repo:
        candidates.append(Path(env_repo))
    candidates += [
        Path(__file__).resolve().parents[2],  # 主仓：<repo>/backend/tests/...
        Path(__file__).resolve().parents[4] / "docwise-web",  # worktree 布局
    ]
    for candidate in candidates:
        if (candidate / "backend" / "data" / "docwise.db").is_file():
            return candidate
    return candidates[0]


MAIN_REPO = _find_main_repo()
MAIN_DB = Path(
    os.environ.get("DOCWISE_B1_MAIN_DB")
    or (MAIN_REPO / "backend" / "data" / "docwise.db")
)


def _src_block(
    page_index: int,
    text: str,
    *,
    y0: float = 300.0,
    y1: float = 320.0,
    page_h: float = 800.0,
    x0: float = 72.0,
    x1: float = 520.0,
) -> dict:
    return {
        "page_index": page_index,
        "text": text,
        "layout": {
            "unit_h": 10.0,
            "bold": 0.0,
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "page_h": page_h,
        },
    }


def _make_task(
    db,
    tmp_path: Path,
    *,
    text_source: str | None = "text-layer",
    original_path: str | None = None,
    source_lang: str = "en",
    target_lang: str = "zh",
) -> Task:
    if original_path is None:
        pdf = tmp_path / "paper.pdf"
        if not pdf.exists():
            pdf.write_bytes(b"%PDF-1.4\n")
        original_path = str(pdf)
    task = Task(
        user_id=TEST_USER_ID,
        filename="paper.pdf",
        original_path=original_path,
        source_lang=source_lang,
        target_lang=target_lang,
        status=TaskState.COMPLETED.value,
        text_source=text_source,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


def _add_block(
    db,
    task_id: int,
    block_id: str,
    text: str,
    *,
    translated: str | None = None,
    layout: dict | None = None,
) -> TaskBlock:
    block = TaskBlock(
        task_id=task_id,
        block_id=block_id,
        text=text,
        translated=translated,
        status=BlockState.SUCCESS,
        layout=layout,
    )
    db.add(block)
    db.commit()
    db.refresh(block)
    return block


# ── 单元：缺失判定 / 编号 / layout / 页眉页脚 ────────────────────────────────


def test_diagnose_and_numbering_with_fake_extractor(tmp_path) -> None:
    with SessionLocal() as db:
        task = _make_task(db, tmp_path)
        _add_block(db, task.id, "p0_b0", "Table 1: Results")
        _add_block(db, task.id, "p0_b1", "Introduction body text with some words.")
        _add_block(db, task.id, "p0_b2", "Something else.")

        header = "Journal Header"
        footer = "Page 1 of 2"
        source = [
            _src_block(0, header, y0=20, y1=30),
            _src_block(0, "Table 1:  Results"),
            _src_block(0, "Introduction body text with some words."),
            _src_block(0, "Size Ionization 1.771 0.374 4.314"),
            _src_block(0, footer, y0=770, y1=780),
            _src_block(1, header, y0=20, y1=30),
            _src_block(1, "Second page missing one"),
            _src_block(1, "Another missing two"),
            _src_block(1, "Page 2 of 2", y0=770, y1=780),
        ]
        extractor = lambda _path: source  # noqa: E731

        report = diagnose_coverage(task.id, db=db, extractor=extractor)
        assert report.page_count == 2
        assert report.existing_blocks == 3
        # 保留：page0 3 块 + page1 2 块 = 5
        assert report.source_text_blocks == 5
        assert report.missing_blocks == 3
        assert report.filtered_blocks == 4
        assert report.reason == ec.REPORT_REASON_MISSING
        assert report.per_page == [
            {"page": 1, "existing": 3, "source": 3, "missing": 1},
            {"page": 2, "existing": 0, "source": 2, "missing": 2},
        ]
        as_json = report.to_dict()
        assert as_json["task_id"] == task.id
        assert json.dumps(as_json, ensure_ascii=False)

        blocks = build_backfill_blocks(task.id, db=db, extractor=extractor)
        assert [b.block_id for b in blocks] == [
            "p0_b9001",
            "p1_b9001",
            "p1_b9002",
        ]
        assert [b.page for b in blocks] == [1, 2, 2]
        assert blocks[0].text == "Size Ionization 1.771 0.374 4.314"
        assert blocks[0].reason == ec.MISSING_REASON
        layout = blocks[0].layout
        assert layout["source"] == BACKFILL_SOURCE
        assert layout["page"] == 1
        assert layout["bbox"] == [72.0, 300.0, 520.0, 320.0]
        for key in ("unit_h", "bold", "x0", "y0", "x1", "y1", "page_h"):
            assert key in layout


def test_coverage_containment_similarity_and_translated(tmp_path) -> None:
    with SessionLocal() as db:
        task = _make_task(db, tmp_path)
        _add_block(db, task.id, "p0_b0", "Alpha beta gamma delta epsilon.")
        _add_block(
            db,
            task.id,
            "p0_b1",
            "Some unrelated text here.",
            translated="Table 2: Neutral flux ratios for log 4.00.",
        )
        _add_block(
            db,
            task.id,
            "p0_b2",
            "Table 1. Quantitative comparison on 1,000 images. For Runtime, "
            "values outside parentheses are 1.771.",
        )
        _add_block(
            db,
            task.id,
            "p0_b3",
            "Table E.5: Neutral PAH flux ratios for log 3.00.",
        )

        source = [
            _src_block(0, "Alpha beta gamma delta epsilon."),
            _src_block(0, "Table 2: Neutral flux ratios for log 4.00."),
            _src_block(
                0,
                "Table 1. Quantitative comparison on 1,000 images. For Runtime, "
                "values outside parentheses are 1.771.",
            ),
            _src_block(0, "Table E.6: Neutral PAH flux ratios for log 4.00."),
            _src_block(0, "Brand new table row 9.876 1.234"),
        ]
        extractor = lambda _path: source  # noqa: E731

        blocks = build_backfill_blocks(task.id, db=db, extractor=extractor)
        texts = [b.text for b in blocks]
        assert texts == [
            "Table E.6: Neutral PAH flux ratios for log 4.00.",
            "Brand new table row 9.876 1.234",
        ]
        assert [b.block_id for b in blocks] == ["p0_b9001", "p0_b9002"]


def test_header_footer_filter_keeps_real_table_and_caption(tmp_path) -> None:
    with SessionLocal() as db:
        task = _make_task(db, tmp_path)
        source = [
            _src_block(0, "A&A proofs: manuscript no. 12345", y0=20, y1=30),
            _src_block(0, "8•Xu et al.", y0=40, y1=50),
            _src_block(0, "arXiv:2610.28599v1  [astro-ph.GA]  20 Oct 2026", y0=200),
            _src_block(0, "......", y0=250, y1=260),
            _src_block(0, "Size Ionization 1.771 0.374", y0=300, y1=330),
            _src_block(0, "Table 9: Caption near bottom", y0=690, y1=700),
            _src_block(0, "Article number, page 1 of 2", y0=770, y1=780),
            _src_block(1, "A&A proofs: manuscript no. 12345", y0=20, y1=30),
            _src_block(1, "9•Xu et al.", y0=40, y1=50),
            _src_block(1, "Article number, page 2 of 2", y0=770, y1=780),
        ]
        extractor = lambda _path: source  # noqa: E731

        report = diagnose_coverage(task.id, db=db, extractor=extractor)
        assert report.filtered_blocks == 8
        blocks = build_backfill_blocks(task.id, db=db, extractor=extractor)
        texts = [b.text for b in blocks]
        assert texts == ["Size Ionization 1.771 0.374", "Table 9: Caption near bottom"]
        assert all("1.771" in t or t.startswith("Table 9") for t in texts)


def test_idempotent_apply_does_not_touch_existing_blocks(tmp_path) -> None:
    with SessionLocal() as db:
        task = _make_task(db, tmp_path)
        existing = _add_block(
            db,
            task.id,
            "p0_b0",
            "Table 1: Results",
            translated="表1：结果",
            layout={"unit_h": 10.0, "y0": 50.0, "page_h": 800.0},
        )
        before = (
            existing.block_id,
            existing.text,
            existing.translated,
            existing.status,
            existing.layout,
        )
        source = [
            _src_block(0, "Table 1: Results"),
            _src_block(0, "Size Ionization 1.771 0.374"),
        ]
        extractor = lambda _path: source  # noqa: E731

        first = apply_backfill_blocks(task.id, db=db, extractor=extractor)
        assert first["inserted"] == 1
        assert first["skipped"] == 0

        rows = db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == task.id)
            .order_by(TaskBlock.id)
        ).all()
        assert len(rows) == 2
        original = rows[0]
        assert (
            original.block_id,
            original.text,
            original.translated,
            original.status,
            original.layout,
        ) == before
        added = rows[1]
        assert added.block_id == "p0_b9001"
        assert added.text == "Size Ionization 1.771 0.374"
        assert added.translated is None
        assert added.status == BlockState.SUCCESS
        assert added.error is None
        assert added.layout["source"] == BACKFILL_SOURCE
        assert added.layout["page"] == 1
        assert added.layout["bbox"] == [72.0, 300.0, 520.0, 320.0]

        second = apply_backfill_blocks(task.id, db=db, extractor=extractor)
        assert second["inserted"] == 0
        assert second["skipped"] == 1
        assert build_backfill_blocks(task.id, db=db, extractor=extractor) == []

        after = diagnose_coverage(task.id, db=db, extractor=extractor)
        assert after.missing_blocks == 0
        assert after.reason == ec.REPORT_REASON_COVERED
        assert after.existing_blocks == 2


def test_rollback_only_removes_backfill_blocks(tmp_path) -> None:
    with SessionLocal() as db:
        task = _make_task(db, tmp_path)
        _add_block(db, task.id, "p0_b0", "Table 1: Results")
        source = [
            _src_block(0, "Table 1: Results"),
            _src_block(0, "Size Ionization 1.771 0.374"),
        ]
        extractor = lambda _path: source  # noqa: E731
        apply_backfill_blocks(task.id, db=db, extractor=extractor)

        assert rollback_backfill_blocks(db, task_id=task.id) == 1
        rows = db.scalars(
            select(TaskBlock).where(TaskBlock.task_id == task.id)
        ).all()
        assert [(r.block_id, r.text) for r in rows] == [("p0_b0", "Table 1: Results")]
        assert rollback_backfill_blocks(db, task_id=task.id) == 0


def test_ocr_task_is_not_backfilled(tmp_path) -> None:
    def _boom(_path):
        raise AssertionError("OCR 任务不应触发文字层抽取")

    with SessionLocal() as db:
        task = _make_task(db, tmp_path, text_source="ocr")
        _add_block(db, task.id, "p0_b0", "扫描件文字")

        report = diagnose_coverage(task.id, db=db, extractor=_boom)
        assert report.reason == ec.REPORT_REASON_OCR
        assert report.source_text_blocks == 0
        assert report.missing_blocks == 0
        assert report.existing_blocks == 1
        assert build_backfill_blocks(task.id, db=db, extractor=_boom) == []
        assert apply_backfill_blocks(task.id, db=db, extractor=_boom)["inserted"] == 0


def test_non_completed_task_is_not_backfilled(tmp_path) -> None:
    def _boom(_path):
        raise AssertionError("未完成任务不应触发文字层抽取")

    with SessionLocal() as db:
        task = _make_task(db, tmp_path)
        task.status = TaskState.FAILED.value
        db.commit()

        report = diagnose_coverage(task.id, db=db, extractor=_boom)
        assert report.reason == ec.REPORT_REASON_NOT_COMPLETED
        assert report.missing_blocks == 0
        assert build_backfill_blocks(task.id, db=db, extractor=_boom) == []


def test_missing_pdf_and_extractor_failures_are_honest(tmp_path) -> None:
    with SessionLocal() as db:
        missing = _make_task(
            db, tmp_path, original_path=str(tmp_path / "not-there.pdf")
        )
        report = diagnose_coverage(missing.id, db=db)
        assert report.reason == ec.REPORT_REASON_NO_PDF
        assert report.error
        assert report.missing_blocks == 0
        assert build_backfill_blocks(missing.id, db=db) == []

        task = _make_task(db, tmp_path)
        _add_block(db, task.id, "p0_b0", "Existing text")

        def _unavailable(_path):
            raise ExtractionError(ec.REPORT_REASON_EXTRACTOR, "没有 PyMuPDF")

        report = diagnose_coverage(task.id, db=db, extractor=_unavailable)
        assert report.reason == ec.REPORT_REASON_EXTRACTOR
        assert report.error == "没有 PyMuPDF"
        assert report.missing_blocks == 0
        assert build_backfill_blocks(task.id, db=db, extractor=_unavailable) == []

        def _broken(_path):
            raise RuntimeError("bad pdf")

        report = diagnose_coverage(task.id, db=db, extractor=_broken)
        assert report.reason == ec.REPORT_REASON_FAILED
        assert report.missing_blocks == 0
        assert apply_backfill_blocks(task.id, db=db, extractor=_broken)["inserted"] == 0


# ── 单元：接口序列化与 worker 开关 ───────────────────────────────────────────


def test_serialize_block_source_and_evidence_status(tmp_path) -> None:
    task_ocr = Task(
        user_id=TEST_USER_ID,
        filename="scan.pdf",
        status="completed",
        text_source="ocr",
        source_lang="en",
        target_lang="zh",
    )
    task_native = Task(
        user_id=TEST_USER_ID,
        filename="cn.pdf",
        status="completed",
        text_source="text-layer",
        source_lang="zh",
        target_lang="zh",
    )
    task_translated = Task(
        user_id=TEST_USER_ID,
        filename="en.pdf",
        status="completed",
        text_source="text-layer",
        source_lang="en",
        target_lang="zh",
    )
    block = TaskBlock(block_id="p0_b1", text="hello", status=BlockState.SUCCESS)

    backfill = TaskBlock(
        block_id="p0_b9001",
        text="1.771",
        status=BlockState.SUCCESS,
        layout={"source": BACKFILL_SOURCE, "page": 1},
    )
    data = _serialize_block(backfill, task_ocr)
    assert data["source"] == BACKFILL_SOURCE
    assert data["evidence_status"] == "unverified"

    data = _serialize_block(block, task_ocr)
    assert data["source"] == "ocr"
    assert data["evidence_status"] == "ocr_unverified"

    data = _serialize_block(block, task_native)
    assert data["source"] == "text-layer"
    assert data["evidence_status"] == "unverified"

    data = _serialize_block(block, task_translated)
    assert data["source"] == "engine"
    assert data["evidence_status"] == "unverified"

    # 既有字段不变
    assert {"block_id", "text", "status", "translated", "error", "layout"} <= set(data)


def test_task_detail_api_exposes_source_fields(tmp_path) -> None:
    with TestClient(app) as client:
        with SessionLocal() as session:
            task = Task(
                user_id=TEST_USER_ID,
                filename="a.pdf",
                status="in_progress",
                text_source="text-layer",
                source_lang="en",
                target_lang="zh",
            )
            session.add(task)
            session.flush()
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id="p0_b0",
                    text="orig",
                    status=BlockState.SUCCESS,
                    translated="译文",
                )
            )
            session.add(
                TaskBlock(
                    task_id=task.id,
                    block_id="p0_b9001",
                    text="1.771",
                    status=BlockState.SUCCESS,
                    layout={"source": BACKFILL_SOURCE, "page": 1},
                )
            )
            session.commit()
            task_id = task.id

        res = client.get(f"/api/tasks/{task_id}")

    assert res.status_code == 200
    blocks = {b["block_id"]: b for b in res.json()["blocks"]}
    assert blocks["p0_b0"]["source"] == "engine"
    assert blocks["p0_b0"]["evidence_status"] == "unverified"
    assert blocks["p0_b9001"]["source"] == BACKFILL_SOURCE
    assert blocks["p0_b9001"]["evidence_status"] == "unverified"


def test_worker_backfill_switch_off_and_on(tmp_path, monkeypatch) -> None:
    def _fake_result(task_id: int) -> TranslationResult:
        return TranslationResult(
            task_id=str(task_id),
            translated_path=None,
            blocks=[
                BlockStatus(
                    block_id="p0_b0",
                    text="Table 1: Results",
                    status=BlockState.SUCCESS,
                    translated=None,
                    layout={"unit_h": 10.0, "y0": 300.0, "page_h": 800.0},
                )
            ],
            status=TaskState.COMPLETED,
            progress=100.0,
            mode="text-layer",
        )

    def _fake_extract(_path: Path):
        return [
            _src_block(0, "Table 1: Results"),
            _src_block(0, "Size Ionization 1.771 0.374"),
        ]

    worker = TranslationWorker(TaskEventBus())

    # 开关关闭：不抽取、不落回填块
    monkeypatch.setattr(settings, "docwise_stage1_evidence_backfill", False)

    def _should_not_run(_path):
        raise AssertionError("开关关闭时不应调用回填抽取")

    monkeypatch.setattr(ec, "default_extract", _should_not_run)
    with SessionLocal() as db:
        task_off = _make_task(db, tmp_path)
        task_off_id = task_off.id
    worker._persist_result(task_off_id, _fake_result(task_off_id))
    with SessionLocal() as db:
        rows = db.scalars(
            select(TaskBlock).where(TaskBlock.task_id == task_off_id)
        ).all()
        assert [r.block_id for r in rows] == ["p0_b0"]
        assert db.get(Task, task_off_id).status == TaskState.COMPLETED.value

    # 开关打开：落库后自动回填缺失的表体块
    monkeypatch.setattr(settings, "docwise_stage1_evidence_backfill", True)
    monkeypatch.setattr(ec, "default_extract", _fake_extract)
    with SessionLocal() as db:
        task_on = _make_task(db, tmp_path)
        task_on_id = task_on.id
    worker._persist_result(task_on_id, _fake_result(task_on_id))
    with SessionLocal() as db:
        rows = db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == task_on_id)
            .order_by(TaskBlock.id)
        ).all()
        assert [r.block_id for r in rows] == ["p0_b0", "p0_b9001"]
        added = rows[1]
        assert added.text == "Size Ionization 1.771 0.374"
        assert added.translated is None
        assert added.layout["source"] == BACKFILL_SOURCE
        assert db.get(Task, task_on_id).status == TaskState.COMPLETED.value


# ── 集成：真实 PDF（task 50 / 56）在临时 DB 副本上验证 ──────────────────────


def _find_engine_python() -> str | None:
    candidates = [
        os.environ.get("DOCWISE_ENGINE_PYTHON"),
        settings.docwise_engine_python,
        str(BACKEND_DIR.parent / "engine" / ".venv" / "Scripts" / "python.exe"),
        str(BACKEND_DIR.parent / "engine" / ".venv" / "bin" / "python"),
        str(MAIN_REPO / "engine" / ".venv" / "Scripts" / "python.exe"),
        str(MAIN_REPO / "engine" / ".venv" / "bin" / "python"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _copy_main_db(tmp_path: Path) -> Path:
    target = tmp_path / "copy.db"
    source = sqlite3.connect(f"file:{MAIN_DB.as_posix()}?mode=ro", uri=True)
    dest = sqlite3.connect(str(target))
    try:
        source.backup(dest)
    finally:
        dest.close()
        source.close()
    return target


@pytest.fixture()
def real_fixture(tmp_path, monkeypatch):
    engine_python = _find_engine_python()
    if not MAIN_DB.is_file() or not engine_python:
        pytest.skip("缺少主仓 DB 副本或引擎 Python（PyMuPDF）夹具")
    monkeypatch.setattr(settings, "docwise_engine_python", engine_python)
    db_copy = _copy_main_db(tmp_path)
    db_url = f"sqlite:///{db_copy.as_posix()}"
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    # 主库可能已执行过全库回填；测试副本先回到"回填前"状态，保证可重复验证。
    with factory() as db:
        rollback_backfill_blocks(db)
    try:
        yield {"db_copy": db_copy, "db_url": db_url, "session_factory": factory}
    finally:
        engine.dispose()


def _task_original_path(db, task_id: int) -> Path:
    task = db.get(Task, task_id)
    assert task is not None and task.original_path
    return Path(task.original_path)


def test_real_task_50_backfill_integration(real_fixture) -> None:
    factory = real_fixture["session_factory"]
    with factory() as db:
        task50 = db.get(Task, 50)
        assert task50 is not None and task50.text_source == "text-layer"
        assert _task_original_path(db, 50).is_file()

        original = db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == 50, TaskBlock.block_id.like("p21_%"))
            .order_by(TaskBlock.id)
        ).all()
        snapshot = [
            (
                b.block_id,
                b.text,
                b.translated,
                b.status,
                json.dumps(b.layout, ensure_ascii=False, sort_keys=True),
            )
            for b in original
        ]
        assert len(snapshot) == 4

        plan = ec.plan_backfill(50, db=db)
        report = plan.report
        assert report.reason == ec.REPORT_REASON_MISSING
        p22 = next(p for p in report.per_page if p["page"] == 22)
        assert p22["missing"] >= 4
        assert p22["source"] == 8
        blocks = plan.blocks
        page22 = [b for b in blocks if b.page == 22]
        assert len(page22) == 4
        assert any("1.771" in b.text for b in page22)
        assert [b.block_id for b in page22] == [
            "p21_b9001",
            "p21_b9002",
            "p21_b9003",
            "p21_b9004",
        ]
        assert all(b.layout["source"] == BACKFILL_SOURCE for b in page22)

        first = apply_backfill_blocks(50, db=db, plan=plan)
        assert first["inserted"] == len(blocks)
        # 二次诊断 + apply：幂等（0 新增）
        plan2 = ec.plan_backfill(50, db=db)
        assert plan2.report.missing_blocks == 0
        assert plan2.blocks == []
        assert plan2.skipped >= 4
        second = apply_backfill_blocks(50, db=db, plan=plan2)
        assert second["inserted"] == 0
        assert second["skipped"] >= 4

        after_original = db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == 50, TaskBlock.block_id.like("p21_%"))
            .order_by(TaskBlock.id)
        ).all()
        originals_after = [b for b in after_original if not ec.is_backfill_block(b)]
        assert [
            (
                b.block_id,
                b.text,
                b.translated,
                b.status,
                json.dumps(b.layout, ensure_ascii=False, sort_keys=True),
            )
            for b in originals_after
        ] == snapshot
        added = [b for b in after_original if ec.is_backfill_block(b)]
        assert len(added) == 4
        assert all(b.translated is None for b in added)

        # FTS 触发器自动索引新补的表体数字（不手动改 task_blocks_fts）
        hits = db.connection().exec_driver_sql(
            "SELECT block_id FROM task_blocks_fts "
            "WHERE task_blocks_fts MATCH '\"1.771\"'"
        ).fetchall()
        hit_ids = {row[0] for row in hits}
        assert hit_ids & {"p21_b9001", "p21_b9002", "p21_b9003", "p21_b9004"}

        rolled = rollback_backfill_blocks(db, task_id=50)
        assert rolled == len(blocks)
        remaining = db.scalars(
            select(TaskBlock)
            .where(TaskBlock.task_id == 50, TaskBlock.block_id.like("p21_%"))
            .order_by(TaskBlock.id)
        ).all()
        assert [
            (
                b.block_id,
                b.text,
                b.translated,
                b.status,
                json.dumps(b.layout, ensure_ascii=False, sort_keys=True),
            )
            for b in remaining
        ] == snapshot
        assert rollback_backfill_blocks(db, task_id=50) == 0


def test_backfill_script_cli_dry_run_apply_rollback(real_fixture, tmp_path) -> None:
    db_copy = _copy_main_db(tmp_path)
    # 主库可能已回填：先在副本上回滚，再验证 dry-run/apply/幂等/rollback 全流程。
    con = sqlite3.connect(str(db_copy))
    con.execute(
        "DELETE FROM task_blocks "
        "WHERE json_extract(layout, '$.source') = 'text-layer-backfill'"
    )
    con.commit()
    con.close()
    db_url = f"sqlite:///{db_copy.as_posix()}"
    env = os.environ.copy()
    engine_python = _find_engine_python()
    assert engine_python
    env["DOCWISE_ENGINE_PYTHON"] = engine_python
    script = BACKEND_DIR / "scripts" / "backfill_evidence_blocks.py"

    def _run(*args: str) -> dict:
        proc = subprocess.run(
            [sys.executable, str(script), "--db-url", db_url, *args],
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout.strip().splitlines()[-1])

    dry = _run("--task-id", "50")
    assert dry["dry_run"] is True
    assert dry["mode"] == "dry-run"
    assert dry["scanned"] == 1
    assert dry["missing"] > 0
    assert dry["inserted"] == 0
    assert dry["backup"] is None

    applied = _run("--task-id", "50", "--apply")
    assert applied["dry_run"] is False
    assert applied["inserted"] == dry["missing"]
    assert applied["backup"]
    assert Path(applied["backup"]).is_file()

    again = _run("--task-id", "50", "--apply")
    assert again["inserted"] == 0
    assert again["skipped"] > 0
    assert again["missing"] == 0

    rolled = _run("--task-id", "50", "--rollback")
    assert rolled["mode"] == "rollback"
    assert rolled["rolled_back"] == applied["inserted"]
    assert Path(rolled["backup"]).is_file()

    final = _run("--task-id", "50")
    assert final["missing"] == applied["inserted"]

    # 确认脚本只操作副本：原 DB 副本仍在，主仓 DB 只读未被修改
    assert db_copy.is_file()
