"""W4-C1：视觉补读 → 草稿落库编排入口测试（`vision_ingest.ingest_vision_region`）。

全部 mock 视觉 transport（`_render_pdf_region` / `_http_chat`），0 网络/0 付费调用；
临时 DB（conftest 每测重建）验证落库/幂等/父表头继承/状态封顶/不写旧表/失败降级。
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from helpers import TEST_USER_ID
from sqlalchemy import func, select

from app import models
from app.db import SessionLocal
from app.decouple import chunk_store
from app.decouple.vision_ingest import ingest_vision_region
from app.services import vision_read as vr
from app.timeutil import utc_now

# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _png(width: int = 100, height: int = 100) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\x0dIHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x02\x00\x00\x00"
    )


def _pages(mode: str = "text-layer") -> list[dict]:
    channel = "ocr" if mode == "ocr" else "text-layer"
    return [
        {
            "page": 1,
            "width": 595.0,
            "height": 842.0,
            "markdown": None,
            "blocks": [
                {
                    "block_id": "p0_b0",
                    "text": "Table 1: value 12.5",
                    "bbox": [60.0, 100.0, 500.0, 120.0],
                    "block_type": "body",
                    "source_channel": channel,
                    "table_key": None,
                    "heading_path": [],
                }
            ],
            "tables": [],
            "formulas": [],
            "headings": [],
        }
    ]


def _seed(
    db,
    *,
    source_path: str | None = "D:/fake/vision.pdf",
    mode: str = "text-layer",
    user_id: int = TEST_USER_ID,
    deleted: bool = False,
) -> tuple[int, int]:
    doc = models.Document(
        user_id=user_id,
        filename="vision.pdf",
        source_path=source_path,
        status="deleted" if deleted else "active",
        deleted_at=utc_now() if deleted else None,
    )
    db.add(doc)
    db.flush()
    artifact = models.ParseArtifact(
        document_id=doc.document_id,
        version=1,
        is_current=True,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode=mode,
        status="ok",
        page_count=1,
        pages=_pages(mode),
        markdown=None,
        structure=None,
        warnings=[],
    )
    db.add(artifact)
    db.flush()
    db.commit()
    return doc.document_id, artifact.parse_artifact_id


def _seed_table(
    db,
    *,
    document_id: int,
    parse_artifact_id: int,
    table_key: str,
    header_rows: list[list[str]],
    rows: list[list[str]],
    table_number: str | None = None,
    page: int = 1,
) -> None:
    db.add(
        models.ParsedTable(
            document_id=document_id,
            parse_artifact_id=parse_artifact_id,
            table_key=table_key,
            table_number=table_number,
            table_label=f"Table {table_number}" if table_number else None,
            page=page,
            header_rows=header_rows,
            rows=rows,
            n_rows=len(rows),
            n_cols=max([len(r) for r in header_rows + rows] or [0]),
            source_channel="text-layer",
            evidence_status="unverified",
            quality={"trust": "structured_unverified", "issues": []},
        )
    )
    db.commit()


def _setup_vision(
    monkeypatch,
    tmp_path: Path,
    *,
    content=None,
    transport=None,
    enabled: bool = True,
    api_key: str | None = "test-key",
):
    vr._reset_runtime_state()
    monkeypatch.setenv("DOCWISE_STAGE1_VISION_READ", "true" if enabled else "false")
    if api_key is None:
        monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
        monkeypatch.setattr(vr, "_api_key", lambda: None)
    else:
        monkeypatch.setenv("ZHIPU_API_KEY", api_key)
    calls: list = []
    renders: list = []

    def fake_render(*a, **k):
        renders.append(1)
        return _png()

    monkeypatch.setattr(vr, "_render_pdf_region", fake_render)
    monkeypatch.setattr(vr, "_SLEEP", lambda _s: None)

    def fake_chat(payload, api_key_, base_url):
        calls.append(payload)
        if transport is not None:
            return transport(payload)
        body = (
            content
            if content is not None
            else {"answer": "12.5", "numbers": ["12.5"]}
        )
        return {
            "content": json.dumps(body, ensure_ascii=False),
            "usage": {"total_tokens": 100},
        }

    monkeypatch.setattr(vr, "_http_chat", fake_chat)
    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    return calls, renders, pdf


def _counts() -> dict[str, int]:
    tables = {
        "task_blocks": models.TaskBlock,
        "evidence_items": models.EvidenceItem,
        "tables": models.ParsedTable,
    }
    with SessionLocal() as session:
        return {
            name: int(session.scalar(select(func.count()).select_from(model)) or 0)
            for name, model in tables.items()
        }


def _ingest(db, doc_id, pid, pdf, **overrides):
    params = {
        "document_id": doc_id,
        "parse_artifact_id": pid,
        "source_path": str(pdf),
        "page": 1,
        "bbox": [10.0, 20.0, 300.0, 400.0],
        "question": "数值是多少",
    }
    params.update(overrides)
    return ingest_vision_region(db, **params)


# ---------------------------------------------------------------------------
# 成功落库 / 幂等 / 自动键 / 状态
# ---------------------------------------------------------------------------


def test_ingest_success_persists_evidence_and_table_idempotent(
    tmp_path, monkeypatch
) -> None:
    content = {
        "answer": "12.5",
        "numbers": ["12.5"],
        "table": {"rows": [["Method", "Acc"], ["A", "0.9"], ["B", "0.8"]]},
    }
    calls, renders, pdf = _setup_vision(monkeypatch, tmp_path, content=content)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf)
        assert res["ok"] is True and res["degraded"] is False
        assert res["failure_state"] is None and res["status"] == "ok"
        assert res["evidence_key"] == f"ev:{doc_id}:p0_v1"
        assert res["evidence_status"] == "verified_cross_modal"
        assert res["table_key"] == f"tbl:{doc_id}:p1:v1"
        assert res["table_number"] is None
        assert res["persisted"] == {
            "evidence_created": 1,
            "evidence_updated": 0,
            "evidence_skipped": 0,
            "tables_created": 1,
            "tables_updated": 0,
        }
        assert len(calls) == 1 and len(renders) == 1

        # 幂等：同参数再调用 → 视觉缓存命中、同内容跳过
        second = _ingest(db, doc_id, pid, pdf)
        assert second["ok"] is True
        assert second["vision"]["cached"] is True
        assert second["persisted"]["evidence_created"] == 0
        assert second["persisted"]["evidence_skipped"] == 1
        assert second["persisted"]["tables_created"] == 0
        assert second["persisted"]["tables_updated"] == 0
        assert len(calls) == 1

    assert _counts() == {"task_blocks": 0, "evidence_items": 1, "tables": 1}
    with SessionLocal() as db:
        ev = db.scalar(select(models.EvidenceItem))
        assert ev is not None
        assert ev.source_channel == "vision"
        assert ev.evidence_status == "verified_cross_modal"
        assert ev.evidence_key == f"ev:{doc_id}:p0_v1"
        assert ev.text == "12.5"
        assert ev.page == 1 and ev.block_id == "p0_v1"
        assert ev.table_key == f"tbl:{doc_id}:p1:v1"
        assert ev.table_number is None
        assert ev.translated_text is None
        assert ev.version == 1 and ev.status == "active"
        assert ev.source_locator["bbox"] == [10.0, 20.0, 300.0, 400.0]
        table = db.scalar(select(models.ParsedTable))
        assert table is not None
        assert table.table_key == f"tbl:{doc_id}:p1:v1"
        assert table.table_number is None  # 视觉自动键不当表号
        assert table.source_channel == "vision"
        assert table.evidence_status == "visual_only"  # 视觉表封顶
        assert table.header_rows == [["Method", "Acc"]]
        assert table.rows == [["A", "0.9"], ["B", "0.8"]]
        assert table.n_rows == 2 and table.n_cols == 2
        assert table.quality and table.quality["trust"] == "structured_unverified"


def test_ingest_existing_table_key_preserves_header_and_updates(
    tmp_path, monkeypatch
) -> None:
    content = {
        "answer": "0.9",
        "numbers": ["0.9"],
        "table": {"rows": [["A", "0.9"], ["B", "0.8"]]},
    }
    calls, _, pdf = _setup_vision(monkeypatch, tmp_path, content=content)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        key = f"tbl:{doc_id}:1"
        _seed_table(
            db,
            document_id=doc_id,
            parse_artifact_id=pid,
            table_key=key,
            table_number="1",
            header_rows=[["Method", "Acc"]],
            rows=[["Z", "0.1"]],
        )
        res = _ingest(
            db, doc_id, pid, pdf, table_key=key, table_number="1",
            table_label="Table 1",
        )
        assert res["ok"] is True
        assert res["table_key"] == key
        assert res["table_number"] == "1"
        assert res["evidence_status"] == "visual_only"
        assert res["persisted"]["evidence_created"] == 1
        assert res["persisted"]["tables_updated"] == 1

    with SessionLocal() as db:
        table = db.scalar(
            select(models.ParsedTable).where(
                models.ParsedTable.table_key == key
            )
        )
        assert table is not None
        assert table.table_number == "1"
        assert table.header_rows == [["Method", "Acc"]]  # 既有表头保留，不被清空
        assert table.rows == [["A", "0.9"], ["B", "0.8"]]
        assert table.n_rows == 2
        assert table.source_channel == "vision"
        assert table.evidence_status == "visual_only"
        ev = db.scalar(select(models.EvidenceItem))
        assert ev is not None and ev.table_key == key and ev.table_number == "1"


def test_ingest_parent_table_header_inherited(tmp_path, monkeypatch) -> None:
    content = {"answer": "3", "numbers": ["3"], "table": {"rows": [["3", "4"]]}}
    _, _, pdf = _setup_vision(monkeypatch, tmp_path, content=content)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        parent_key = f"tbl:{doc_id}:1"
        _seed_table(
            db,
            document_id=doc_id,
            parse_artifact_id=pid,
            table_key=parent_key,
            table_number="1",
            header_rows=[["H1", "H2"]],
            rows=[["1", "2"]],
        )
        vision_key = f"tbl:{doc_id}:p2:v1"
        res = _ingest(
            db,
            doc_id,
            pid,
            pdf,
            page=2,
            table_key=vision_key,
            parent_table_key=parent_key,
        )
        assert res["ok"] is True
        assert res["table_key"] == vision_key
        assert res["table_number"] is None

    with SessionLocal() as db:
        table = db.scalar(
            select(models.ParsedTable).where(
                models.ParsedTable.table_key == vision_key
            )
        )
        assert table is not None
        assert table.parent_table_key == parent_key
        assert table.table_number is None
        assert table.header_rows == [["H1", "H2"]]  # 沿父表继承根表表头
        assert table.rows == [["3", "4"]]
        assert table.n_cols == 2
        assert table.evidence_status == "visual_only"


def test_ingest_conflict_status_preserved_and_table_capped(
    tmp_path, monkeypatch
) -> None:
    content = {
        "answer": "12.5",
        "numbers": ["12.5"],
        "table": {"rows": [["a", "b"], ["12.5"]]},
    }
    _setup_vision(monkeypatch, tmp_path, content=content)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        pdf = tmp_path / "sample.pdf"
        res = _ingest(db, doc_id, pid, pdf)
        assert res["ok"] is True
        assert res["evidence_status"] == "conflict"
        assert any("conflict" in w for w in res["warnings"])
    with SessionLocal() as db:
        ev = db.scalar(select(models.EvidenceItem))
        table = db.scalar(select(models.ParsedTable))
        assert ev is not None and ev.evidence_status == "conflict"
        assert table is not None and table.evidence_status == "conflict"


def test_ingest_ocr_artifact_never_cross_modal(tmp_path, monkeypatch) -> None:
    _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db, mode="ocr")
        pdf = tmp_path / "sample.pdf"
        res = _ingest(db, doc_id, pid, pdf)
        assert res["ok"] is True
        assert res["evidence_status"] == "visual_only"
    with SessionLocal() as db:
        ev = db.scalar(select(models.EvidenceItem))
        assert ev is not None and ev.evidence_status == "visual_only"
        assert ev.source_channel == "vision"


# ---------------------------------------------------------------------------
# 失败 / 降级：不落库、不伪造、不抛异常、不调模型（关闭时）
# ---------------------------------------------------------------------------


def test_ingest_switch_off_no_model_no_write(tmp_path, monkeypatch) -> None:
    calls, renders, pdf = _setup_vision(
        monkeypatch, tmp_path, enabled=False
    )
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf)
    assert res["ok"] is False
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "disabled"
    assert res["persisted"] is None
    assert calls == [] and renders == []
    assert any("未落库" in w for w in res["warnings"])
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_no_api_key_degraded_no_write(tmp_path, monkeypatch) -> None:
    calls, _, pdf = _setup_vision(monkeypatch, tmp_path, api_key=None)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf)
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "unavailable"
    assert res["persisted"] is None
    assert calls == []
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_budget_exceeded_degraded_no_write(tmp_path, monkeypatch) -> None:
    calls, renders, pdf = _setup_vision(monkeypatch, tmp_path)
    monkeypatch.setattr(vr, "MAX_IMAGES_PER_TASK", 0)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf)
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "budget_exceeded"
    assert res["persisted"] is None
    assert calls == [] and renders == []
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_timeout_degraded_no_write(tmp_path, monkeypatch) -> None:
    def transport(payload):
        raise vr._VisionCallError("超时", status="timeout", retryable=False)

    _, _, pdf = _setup_vision(monkeypatch, tmp_path, transport=transport)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf)
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "timeout"
    assert res["persisted"] is None
    assert any("timeout" in w for w in res["warnings"])
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_invalid_response_degraded_no_write(tmp_path, monkeypatch) -> None:
    _setup_vision(monkeypatch, tmp_path, content={"answer": "", "numbers": []})
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        pdf = tmp_path / "sample.pdf"
        res = _ingest(db, doc_id, pid, pdf)
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "invalid_response"
    assert res["persisted"] is None
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


@pytest.mark.parametrize(
    ("overrides", "expected_status"),
    [
        ({"question": "   "}, "invalid_request"),
        ({"bbox": None}, "no_region"),
        ({"page": 0}, "invalid_request"),
        ({"bbox": [1, 2, 3]}, "invalid_request"),
    ],
)
def test_ingest_bad_request_degraded_no_write(
    tmp_path, monkeypatch, overrides, expected_status
) -> None:
    calls, _, pdf = _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf, **overrides)
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == expected_status
    assert res["persisted"] is None
    assert calls == []
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_missing_or_mismatched_artifact_degraded(
    tmp_path, monkeypatch
) -> None:
    calls, _, pdf = _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        missing = _ingest(db, doc_id, pid + 999, pdf)
        assert missing["degraded"] is True
        assert missing["failure_state"] == "visual_unavailable"
        assert missing["status"] == "unavailable"
        assert any("解析产物" in w for w in missing["warnings"])
        other_doc_id, other_pid = _seed(db)
        mismatched = _ingest(db, doc_id, other_pid, pdf)
        assert mismatched["degraded"] is True
        assert mismatched["persisted"] is None
    assert calls == []
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_missing_source_file_degraded(tmp_path, monkeypatch) -> None:
    calls, _, pdf = _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        res = _ingest(db, doc_id, pid, pdf, source_path=str(tmp_path / "nope.pdf"))
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "unavailable"
    assert res["persisted"] is None
    assert calls == []
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_document_checks(tmp_path, monkeypatch) -> None:
    calls, _, pdf = _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        missing_doc = _ingest(db, doc_id + 999, pid, pdf)
        assert missing_doc["degraded"] is True
        assert missing_doc["failure_state"] == "visual_unavailable"
        wrong_user = _ingest(db, doc_id, pid, pdf, user_id=TEST_USER_ID + 1)
        assert wrong_user["degraded"] is True
        assert any("无权" in w for w in wrong_user["warnings"])
        del_id, del_pid = _seed(db, deleted=True)
        deleted = _ingest(db, del_id, del_pid, pdf)
        assert deleted["degraded"] is True
        assert any("已删除" in w for w in deleted["warnings"])
    assert calls == []
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_persist_exception_rolls_back_and_degrades(
    tmp_path, monkeypatch
) -> None:
    _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        pdf = tmp_path / "sample.pdf"

        def boom(*_args, **_kwargs):
            raise RuntimeError("db down")

        monkeypatch.setattr(chunk_store, "persist_vision_drafts", boom)
        res = _ingest(db, doc_id, pid, pdf)
    assert res["ok"] is False
    assert res["degraded"] is True
    assert res["failure_state"] == "visual_unavailable"
    assert res["status"] == "error"
    assert "db down" in (res["error"] or "")
    assert res["persisted"] is None
    assert any("已回滚" in w for w in res["warnings"])
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_commit_false_leaves_transaction_to_caller(
    tmp_path, monkeypatch
) -> None:
    _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        pdf = tmp_path / "sample.pdf"
        res = _ingest(db, doc_id, pid, pdf, commit=False)
        assert res["ok"] is True
        assert res["persisted"]["evidence_created"] == 1
        # 同一会话可见（已 flush），但未提交
        assert db.scalar(
            select(func.count()).select_from(models.EvidenceItem)
        ) == 1
        db.rollback()
    assert _counts() == {"task_blocks": 0, "evidence_items": 0, "tables": 0}


def test_ingest_with_explicit_artifact_skips_artifact_lookup(
    tmp_path, monkeypatch
) -> None:
    _setup_vision(monkeypatch, tmp_path)
    with SessionLocal() as db:
        doc_id, pid = _seed(db)
        row = db.get(models.ParseArtifact, pid)
        artifact = chunk_store.artifact_to_contract(row)
        # 故意给一个不存在的 parse_artifact_id，走显式 artifact 分支仍可落库
        pdf = tmp_path / "sample.pdf"
        res = _ingest(
            db, doc_id, pid, pdf, artifact=artifact
        )
        assert res["ok"] is True
        assert res["evidence_key"] == f"ev:{doc_id}:p0_v1"
    assert _counts()["evidence_items"] == 1
