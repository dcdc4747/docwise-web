"""W3-C1：C1 结构化解析 / C2 视觉补读 → EvidenceDraft 测试（`decoupling-v1.1`）。

覆盖：C1→EvidenceDraft（文本/表题/表格、表号/表头/续表继承、状态不升级、不写库）、
C2→视觉 EvidenceDraft/Table（visual_only/verified_cross_modal/conflict、失败降级
visual_unavailable、不伪造）、视觉解耦入口的开关/预算/缓存/交叉核验、C→B 形状对齐。
视觉模型调用全部 mock（`_render_pdf_region`/`_http_chat`），0 网络/付费调用。
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.decouple.contracts import Document, Evidence, ParseArtifact
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import (
    EvidenceDraft,
    PyMuPDFParser,
    artifact_text_layer,
    drafts_from_artifact,
    extract_tables,
    read_vision_drafts,
    vision_drafts_from_result,
)
from app.models import EvidenceItem, ParsedTable, RetrievalChunk, TaskBlock
from app.models import ParseArtifact as ParseArtifactRow
from app.services import structured_parser as sp
from app.services import vision_read as vr

DOC_ID = 7


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _png(width: int = 100, height: int = 100) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\x0dIHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x02\x00\x00\x00"
    )


def _block(block_id: str, text: str, y0: float) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "layout": {
            "unit_h": 11.0,
            "bold": 0.0,
            "x0": 60.0,
            "y0": y0,
            "x1": 500.0,
            "y1": y0 + 11.0,
            "page_h": 842.0,
        },
        "bbox": [60.0, y0, 500.0, y0 + 11.0],
    }


def _legacy_table(table_id, bbox, header_rows, rows):
    return {
        "table_id": table_id,
        "bbox": bbox,
        "header_rows": header_rows,
        "rows": rows,
        "n_rows": len(rows),
        "n_cols": max([len(r) for r in header_rows + rows] or [0]),
        "markdown": "",
    }


def _payload(text_extra: str = "value 12.5") -> dict:
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    _block("p0_b0", "1. Introduction", 52.8),
                    _block("p0_b1", f"Body text with {text_extra}.", 88.2),
                    _block("p0_b2", "Table 1: Results", 128.2),
                ],
                "tables": [
                    _legacy_table(
                        "p0_t0",
                        [60.0, 150.0, 460.0, 250.0],
                        [["Method", "Acc", "Time"]],
                        [["A", "0.9", "3s"]],
                    )
                ],
            },
            {
                "page": 2,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p1_b0", "Table 1 (continued): Results", 60.0)],
                "tables": [
                    _legacy_table(
                        "p1_t0",
                        [60.0, 80.0, 460.0, 160.0],
                        [],
                        [["B", "0.8", "4s"]],
                    )
                ],
            },
        ],
        "errors": {},
        "elapsed_ms": 12,
        "peak_rss_mb": 40.0,
    }


def _enable_pymupdf(monkeypatch, tmp_path: Path) -> None:
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(exe))


def _artifact(tmp_path, monkeypatch, *, payload=None, mode=None) -> ParseArtifact:
    _enable_pymupdf(monkeypatch, tmp_path)
    data = payload or _payload()
    if mode:
        data = dict(data, mode=mode)
    monkeypatch.setattr(sp, "_run_engine", lambda *a: data)
    doc = Document(
        document_id=DOC_ID, user_id=1, filename="sample.pdf", source_path="sample.pdf"
    )
    artifact = PyMuPDFParser().parse(doc, str(_pdf(tmp_path)))
    artifact.parse_artifact_id = 1
    return artifact


def _ocr_artifact(tmp_path, monkeypatch) -> ParseArtifact:
    data = {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "ocr",
        "pages": [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_block("p0_b0", "扫描件文本 12.5", 100.0)],
                "tables": [],
            }
        ],
        "errors": {},
        "elapsed_ms": 12,
        "peak_rss_mb": 40.0,
    }
    return _artifact(tmp_path, monkeypatch, payload=data)


def _decouple_counts() -> dict[str, int]:
    models = {
        "task_blocks": TaskBlock,
        "evidence_items": EvidenceItem,
        "tables": ParsedTable,
        "retrieval_chunks": RetrievalChunk,
        "parse_artifacts": ParseArtifactRow,
    }
    with SessionLocal() as session:
        return {
            name: int(session.scalar(select(func.count()).select_from(model)) or 0)
            for name, model in models.items()
        }


def _setup_vision(
    monkeypatch,
    tmp_path: Path,
    *,
    content=None,
    transport=None,
    enabled: bool = True,
    api_key: str | None = "test-key",
) -> tuple[list, Path]:
    vr._reset_runtime_state()
    monkeypatch.setenv(
        "DOCWISE_STAGE1_VISION_READ", "true" if enabled else "false"
    )
    if api_key is None:
        monkeypatch.delenv("ZHIPU_API_KEY", raising=False)
        monkeypatch.setattr(vr, "_api_key", lambda: None)
    else:
        monkeypatch.setenv("ZHIPU_API_KEY", api_key)
    monkeypatch.setattr(vr, "_render_pdf_region", lambda *a, **k: _png())
    monkeypatch.setattr(vr, "_SLEEP", lambda _s: None)
    calls: list = []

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
    return calls, _pdf(tmp_path)


# ---------------------------------------------------------------------------
# C1：ParseArtifact → EvidenceDraft
# ---------------------------------------------------------------------------


def test_drafts_from_artifact_text_and_table_fields(tmp_path, monkeypatch) -> None:
    artifact = _artifact(tmp_path, monkeypatch)
    drafts = drafts_from_artifact(artifact, parse_artifact_id=1)
    assert drafts
    by_id = {d.block_id: d for d in drafts if d.block_id}

    heading = by_id["p0_b0"]
    assert heading.draft_kind == "text"
    assert heading.source_channel == "text-layer"
    assert heading.evidence_status == "unverified"
    assert heading.heading_path == ["1. Introduction"]
    assert heading.translated_text is None
    assert heading.page == 1 and heading.ordinal == 1
    assert heading.evidence_key == f"ev:{DOC_ID}:p0_b0"
    assert isinstance(heading.source_locator, dict) or hasattr(
        heading.source_locator, "page"
    )
    loc = heading.to_evidence().source_locator
    assert isinstance(loc, dict) and loc["page"] == 1
    assert loc["block_id"] == "p0_b0" and loc["document_id"] == DOC_ID

    body = by_id["p0_b1"]
    assert body.parent_evidence_key == heading.evidence_key
    assert body.heading_path == ["1. Introduction"]

    caption = by_id["p0_b2"]
    assert caption.draft_kind == "table_caption"
    assert caption.table_key == f"tbl:{DOC_ID}:1"
    assert caption.table_number == "1"
    assert caption.evidence_status == "unverified"

    table = by_id["p0_t0"]
    assert table.draft_kind == "table"
    assert table.table_key == f"tbl:{DOC_ID}:1"
    assert table.table_number == "1"
    assert table.table_label == "Table 1"
    assert table.header_rows == [["Method", "Acc", "Time"]]
    assert table.parent_table_key is None
    assert table.parent_evidence_key == caption.evidence_key
    tloc = table.to_evidence().source_locator
    assert isinstance(tloc, dict)
    assert tloc["table_key"] == f"tbl:{DOC_ID}:1"
    assert tloc["table_number"] == "1"

    # 跨页续表：表头沿 parent_table_key 继承根表，不编造
    cont = by_id["p1_t0"]
    assert cont.draft_kind == "table"
    assert cont.table_key == f"tbl:{DOC_ID}:1:p2"
    assert cont.parent_table_key == f"tbl:{DOC_ID}:1"
    assert cont.header_rows == [["Method", "Acc", "Time"]]
    assert cont.parent_evidence_key == by_id["p1_b0"].evidence_key

    # 解析文本永不标视觉/已验证
    for draft in drafts:
        assert draft.source_channel != "vision"
        assert draft.evidence_status in ("unverified", "ocr_unverified")
        assert draft.translated_text is None
        ev = draft.to_evidence()
        assert isinstance(ev, Evidence)
        assert ev.schema_version == "evidence.v1"


def test_drafts_keys_and_ordinals_align_with_b_evidence_builder(
    tmp_path, monkeypatch
) -> None:
    artifact = _artifact(tmp_path, monkeypatch)
    tables = extract_tables(artifact, parse_artifact_id=1)
    drafts = drafts_from_artifact(artifact, parse_artifact_id=1, tables=tables)
    result = EvidenceBuilder().build(artifact, tables)
    assert [d.evidence_key for d in drafts] == [
        e.evidence_key for e in result.evidence
    ]
    assert [d.ordinal for d in drafts] == [e.ordinal for e in result.evidence]
    assert {t.table_key for t in result.tables} == {
        t.table_key for t in tables
    }


def test_drafts_from_artifact_ocr_status(tmp_path, monkeypatch) -> None:
    artifact = _ocr_artifact(tmp_path, monkeypatch)
    drafts = drafts_from_artifact(artifact, parse_artifact_id=1)
    assert drafts
    for draft in drafts:
        assert draft.source_channel == "ocr"
        assert draft.evidence_status == "ocr_unverified"
        assert draft.source_channel != "vision"


def test_drafts_from_artifact_empty_or_failed(tmp_path, monkeypatch) -> None:
    artifact = _artifact(tmp_path, monkeypatch)
    artifact.status = "unavailable"
    assert drafts_from_artifact(artifact, parse_artifact_id=1) == []
    artifact.status = "error"
    assert drafts_from_artifact(artifact, parse_artifact_id=1) == []
    artifact.status = "ok"
    for page in artifact.pages:
        for block in page.blocks:
            block["text"] = "   "
    assert drafts_from_artifact(artifact, parse_artifact_id=1) == []


def test_drafts_from_artifact_table_without_header_not_fabricated(
    tmp_path, monkeypatch
) -> None:
    data = _payload()
    data["pages"] = [data["pages"][0]]
    data["pages"][0]["tables"] = [
        _legacy_table(
            "p0_t0", [60.0, 150.0, 460.0, 250.0], [], [["Alpha", "1"], ["Beta", "2"]]
        )
    ]
    artifact = _artifact(tmp_path, monkeypatch, payload=data)
    drafts = drafts_from_artifact(artifact, parse_artifact_id=1)
    table = next(d for d in drafts if d.draft_kind == "table")
    assert table.header_rows == []
    assert table.table_number == "1"  # 表题仍绑定，但表头不编造


def test_drafts_to_dict_json_roundtrip(tmp_path, monkeypatch) -> None:
    artifact = _artifact(tmp_path, monkeypatch)
    drafts = drafts_from_artifact(artifact, parse_artifact_id=1)
    payload = json.loads(json.dumps([d.to_dict() for d in drafts], ensure_ascii=False))
    table = next(d for d in payload if d["draft_kind"] == "table")
    assert table["table_key"] == f"tbl:{DOC_ID}:1"
    assert table["header_rows"] == [["Method", "Acc", "Time"]]
    assert table["vision"] is None
    assert "evidence_key" in table and "source_locator" in table


def test_artifact_text_layer_excludes_ocr(tmp_path, monkeypatch) -> None:
    artifact = _artifact(tmp_path, monkeypatch)
    text = artifact_text_layer(artifact, 1)
    assert "value 12.5" in text and "1. Introduction" in text
    assert artifact_text_layer(artifact, 99) == ""
    ocr = _ocr_artifact(tmp_path, monkeypatch)
    assert artifact_text_layer(ocr, 1) == ""
    # 即便 mode 不是 ocr，ocr 来源的块也不进文字层
    ocr.mode = "text-layer"
    assert artifact_text_layer(ocr, 1) == ""


# ---------------------------------------------------------------------------
# C2：视觉结果 → EvidenceDraft / Table（纯转换）
# ---------------------------------------------------------------------------


def _vision_result(**overrides) -> dict:
    base = {
        "status": "ok",
        "page": 1,
        "bbox": [10.0, 20.0, 300.0, 400.0],
        "text": "12.5",
        "structured": None,
        "source": "vision",
        "evidence_status": "visual_only",
        "model": "glm-4v-flash",
        "cached": False,
        "error": None,
        "checks": {"cross_verified": False, "conflicts": []},
    }
    base.update(overrides)
    return base


def test_vision_result_ok_visual_only_draft() -> None:
    out = vision_drafts_from_result(
        _vision_result(),
        document_id=DOC_ID,
        parse_artifact_id=1,
        ordinal=1,
        table_key=f"tbl:{DOC_ID}:1",
        table_number="1",
        heading_path=["1. Introduction"],
    )
    assert out.degraded is False and out.failure_state is None
    assert out.status == "ok"
    assert len(out.drafts) == 1 and out.table is None
    draft = out.drafts[0]
    assert isinstance(draft, EvidenceDraft)
    assert draft.draft_kind == "vision"
    assert draft.source_channel == "vision"
    assert draft.evidence_status == "visual_only"
    assert draft.text == "12.5"
    assert draft.block_id == "p0_v1"
    assert draft.evidence_key == f"ev:{DOC_ID}:p0_v1"
    assert draft.table_key == f"tbl:{DOC_ID}:1"
    assert draft.table_number == "1"
    assert draft.heading_path == ["1. Introduction"]
    assert draft.translated_text is None
    assert draft.vision and draft.vision["model"] == "glm-4v-flash"
    assert draft.vision["cached"] is False
    assert draft.vision["checks"]["cross_verified"] is False
    ev = draft.to_evidence()
    assert ev.source_channel == "vision"
    assert ev.evidence_status == "visual_only"
    loc = ev.source_locator
    assert isinstance(loc, dict) and loc["page"] == 1
    assert loc["bbox"] == [10.0, 20.0, 300.0, 400.0]
    assert loc["block_id"] == "p0_v1"


def test_vision_result_cross_modal_guard() -> None:
    verified = vision_drafts_from_result(
        _vision_result(
            evidence_status="verified_cross_modal",
            checks={"cross_verified": True, "conflicts": []},
        ),
        document_id=DOC_ID,
        parse_artifact_id=1,
    )
    assert verified.drafts[0].evidence_status == "verified_cross_modal"
    downgraded = vision_drafts_from_result(
        _vision_result(
            evidence_status="verified_cross_modal",
            checks={"cross_verified": False, "conflicts": []},
        ),
        document_id=DOC_ID,
        parse_artifact_id=1,
    )
    assert downgraded.drafts[0].evidence_status == "visual_only"
    assert any("降级为 visual_only" in w for w in downgraded.warnings)
    # 视觉流程绝不产出 verified_text / unverified
    for raw_status in ("verified_text", "unverified", "ocr_unverified"):
        out = vision_drafts_from_result(
            _vision_result(evidence_status=raw_status),
            document_id=DOC_ID,
            parse_artifact_id=1,
        )
        assert out.drafts[0].evidence_status == "visual_only"
    conflict = vision_drafts_from_result(
        _vision_result(evidence_status="conflict"),
        document_id=DOC_ID,
        parse_artifact_id=1,
    )
    assert conflict.drafts[0].evidence_status == "conflict"
    assert any("conflict" in w for w in conflict.warnings)


def test_vision_result_structured_table_draft() -> None:
    structured = {
        "rows": [["Method", "Acc"], ["A", "0.9"], ["B", "0.8"]],
        "header_rows": [["Method", "Acc"]],
    }
    out = vision_drafts_from_result(
        _vision_result(structured=structured),
        document_id=DOC_ID,
        parse_artifact_id=1,
        table_key=f"tbl:{DOC_ID}:1",
        table_number="1",
        table_label="Table 1",
    )
    assert out.table is not None
    table = out.table
    assert table.schema_version == "table.v1"
    assert table.table_key == f"tbl:{DOC_ID}:1"
    assert table.table_number == "1"
    assert table.table_label == "Table 1"
    assert table.header_rows == [["Method", "Acc"]]
    assert table.rows == [["A", "0.9"], ["B", "0.8"]]
    assert table.n_rows == 2 and table.n_cols == 2
    assert table.source_channel == "vision"
    assert table.evidence_status == "visual_only"
    assert table.quality and table.quality["trust"] in (
        "structured_unverified",
        "suspect",
    )
    assert "| Method | Acc |" in (table.markdown or "")
    draft = out.drafts[0]
    assert draft.table_key == f"tbl:{DOC_ID}:1"
    assert draft.header_rows == [["Method", "Acc"]]
    assert draft.vision["structured"]["rows"][0] == ["Method", "Acc"]

    # 无 header_rows：不编造表头；无 table_key 时生成视觉自动键
    no_header = vision_drafts_from_result(
        _vision_result(structured={"rows": [["A", "0.9"], ["B", "0.8"]]}),
        document_id=DOC_ID,
        parse_artifact_id=1,
        ordinal=2,
    )
    assert no_header.table is not None
    assert no_header.table.header_rows == []
    assert no_header.table.table_key == f"tbl:{DOC_ID}:p1:v2"
    assert no_header.table.evidence_status == "visual_only"

    # conflict 结果 → 表也标 conflict（不自动 verified）
    conflict = vision_drafts_from_result(
        _vision_result(evidence_status="conflict", structured=structured),
        document_id=DOC_ID,
        parse_artifact_id=1,
    )
    assert conflict.table is not None
    assert conflict.table.evidence_status == "conflict"

    # 显式表头 + rows 只含数据行（不含表头）→ 原样保留数据行
    data_only = vision_drafts_from_result(
        _vision_result(
            structured={
                "rows": [["A", "0.9"], ["B", "0.8"]],
                "header_rows": [["Method", "Acc"]],
            }
        ),
        document_id=DOC_ID,
        parse_artifact_id=1,
    )
    assert data_only.table is not None
    assert data_only.table.header_rows == [["Method", "Acc"]]
    assert data_only.table.rows == [["A", "0.9"], ["B", "0.8"]]


@pytest.mark.parametrize(
    "status",
    [
        "disabled",
        "unavailable",
        "budget_exceeded",
        "timeout",
        "rate_limited",
        "invalid_response",
        "no_region",
        "invalid_request",
    ],
)
def test_vision_result_degraded_no_draft(status) -> None:
    result = _vision_result(
        status=status,
        text="",
        error="中文原因",
        failure_state="visual_unavailable",
        evidence_status="unverified",
    )
    out = vision_drafts_from_result(result, document_id=DOC_ID, parse_artifact_id=1)
    assert out.degraded is True
    assert out.failure_state == "visual_unavailable"
    assert out.drafts == []
    assert out.table is None
    assert any(status in w and "不伪造" in w for w in out.warnings)


def test_vision_result_empty_or_invalid_degraded() -> None:
    empty = vision_drafts_from_result(
        _vision_result(text="   "), document_id=DOC_ID, parse_artifact_id=1
    )
    assert empty.degraded is True
    assert empty.failure_state == "visual_unavailable"
    assert empty.drafts == [] and empty.table is None
    none_out = vision_drafts_from_result(
        None, document_id=DOC_ID, parse_artifact_id=1
    )
    assert none_out.degraded is True and none_out.drafts == []
    assert none_out.failure_state == "visual_unavailable"


def test_vision_draft_to_dict_roundtrip() -> None:
    out = vision_drafts_from_result(
        _vision_result(
            structured={
                "rows": [["H1", "H2"], ["1", "2"]],
                "header_rows": [["H1", "H2"]],
            }
        ),
        document_id=DOC_ID,
        parse_artifact_id=1,
    )
    data = json.loads(json.dumps(out.to_dict(), ensure_ascii=False))
    assert data["degraded"] is False
    assert data["table"]["source_channel"] == "vision"
    assert data["drafts"][0]["draft_kind"] == "vision"
    assert data["drafts"][0]["vision"]["status"] == "ok"


# ---------------------------------------------------------------------------
# C2 解耦入口：开关/预算/缓存/交叉核验/不写库
# ---------------------------------------------------------------------------


def test_read_vision_document_switch_off(tmp_path, monkeypatch) -> None:
    calls, pdf = _setup_vision(monkeypatch, tmp_path, enabled=False)
    artifact = _artifact(tmp_path, monkeypatch)
    result = vr.read_region_for_document(
        document_id=DOC_ID,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="值是多少",
    )
    assert result["status"] == "disabled"
    assert result["failure_state"] == "visual_unavailable"
    assert calls == []
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="值是多少",
    )
    assert out.degraded is True
    assert out.failure_state == "visual_unavailable"
    assert out.drafts == [] and out.table is None
    assert calls == []


def test_read_vision_document_validation_paths(tmp_path, monkeypatch) -> None:
    calls, pdf = _setup_vision(monkeypatch, tmp_path)
    assert vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=0,
        bbox=[10, 20, 300, 400], question="q",
    )["status"] == "invalid_request"
    assert vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="  ",
    )["status"] == "invalid_request"
    assert vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1, bbox=None, question="q"
    )["status"] == "no_region"
    assert vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1, bbox=[1, 2, 3],
        question="q",
    )["status"] == "invalid_request"
    assert vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(tmp_path / "nope.pdf"), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )["status"] == "unavailable"
    assert calls == []


def test_read_vision_document_missing_key(tmp_path, monkeypatch) -> None:
    calls, pdf = _setup_vision(monkeypatch, tmp_path, api_key=None)
    result = vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert result["status"] == "unavailable"
    assert "密钥" in result["error"]
    assert result["failure_state"] == "visual_unavailable"
    assert calls == []


def test_read_vision_document_ok_and_cross_check(tmp_path, monkeypatch) -> None:
    calls, pdf = _setup_vision(monkeypatch, tmp_path)
    artifact = _artifact(tmp_path, monkeypatch)
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="值是多少",
    )
    assert out.degraded is False
    assert len(out.drafts) == 1 and out.table is None
    draft = out.drafts[0]
    assert draft.source_channel == "vision"
    # 12.5 在文字层原文命中且无冲突 → verified_cross_modal
    assert draft.evidence_status == "verified_cross_modal"
    assert len(calls) == 1


def test_read_vision_drafts_ocr_never_cross_modal(tmp_path, monkeypatch) -> None:
    calls, pdf = _setup_vision(monkeypatch, tmp_path)
    artifact = _ocr_artifact(tmp_path, monkeypatch)
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="值是多少",
    )
    assert out.degraded is False
    assert out.drafts[0].evidence_status == "visual_only"
    assert out.drafts[0].source_channel == "vision"


def test_read_vision_document_cache_and_budget(tmp_path, monkeypatch) -> None:
    calls, pdf = _setup_vision(monkeypatch, tmp_path)
    monkeypatch.setattr(vr, "MAX_IMAGES_PER_TASK", 1)
    first = vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert first["status"] == "ok" and first["cached"] is False
    hit = vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert hit["status"] == "ok" and hit["cached"] is True
    assert len(calls) == 1
    # 不同 bbox 触发每文档预算上限
    over = vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[11, 21, 301, 401], question="q",
    )
    assert over["status"] == "budget_exceeded"
    assert over["failure_state"] == "visual_unavailable"
    assert len(calls) == 1
    # 另一个文档仍可调用（每日预算未超）
    other = vr.read_region_for_document(
        document_id=DOC_ID + 1, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert other["status"] == "ok"
    assert len(calls) == 2
    # 每日预算
    monkeypatch.setattr(vr, "MAX_IMAGES_PER_DAY", 2)
    day_over = vr.read_region_for_document(
        document_id=DOC_ID + 2, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert day_over["status"] == "budget_exceeded"


def test_read_vision_document_failure_not_cached(tmp_path, monkeypatch) -> None:
    state = {"n": 0}

    def transport(payload):
        state["n"] += 1
        if state["n"] == 1:
            raise vr._VisionCallError("超时", status="timeout", retryable=False)
        return {
            "content": json.dumps({"answer": "12.5", "numbers": ["12.5"]}),
            "usage": {},
        }

    _setup_vision(monkeypatch, tmp_path, transport=transport)
    pdf = tmp_path / "sample.pdf"
    first = vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert first["status"] == "timeout"
    assert first["failure_state"] == "visual_unavailable"
    second = vr.read_region_for_document(
        document_id=DOC_ID, source_path=str(pdf), page=1,
        bbox=[10, 20, 300, 400], question="q",
    )
    assert second["status"] == "ok" and second["cached"] is False


def test_read_vision_drafts_structured_table_and_number(
    tmp_path, monkeypatch
) -> None:
    content = {
        "answer": "表格 1 的数值是 0.9",
        "numbers": ["0.9"],
        "table": {
            "rows": [["Method", "Acc"], ["A", "0.9"]],
            "header_rows": [["Method", "Acc"]],
        },
    }
    calls, pdf = _setup_vision(monkeypatch, tmp_path, content=content)
    artifact = _artifact(tmp_path, monkeypatch)
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="表格数值",
        table_key=f"tbl:{DOC_ID}:1",
        table_number="1",
        table_label="Table 1",
    )
    assert out.degraded is False
    assert len(calls) == 1
    assert out.table is not None
    assert out.table.table_key == f"tbl:{DOC_ID}:1"
    assert out.table.table_number == "1"
    assert out.table.table_label == "Table 1"
    assert out.table.source_channel == "vision"
    assert out.table.evidence_status in ("visual_only", "conflict")
    assert out.table.header_rows == [["Method", "Acc"]]
    assert out.table.rows == [["A", "0.9"]]
    draft = out.drafts[0]
    assert draft.table_key == f"tbl:{DOC_ID}:1"
    assert draft.table_number == "1"
    assert draft.header_rows == [["Method", "Acc"]]


def test_read_vision_drafts_timeout_degrades(tmp_path, monkeypatch) -> None:
    def transport(payload):
        raise vr._VisionCallError("超时", status="timeout", retryable=False)

    _setup_vision(monkeypatch, tmp_path, transport=transport)
    artifact = _artifact(tmp_path, monkeypatch)
    pdf = tmp_path / "sample.pdf"
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="q",
    )
    assert out.degraded is True
    assert out.failure_state == "visual_unavailable"
    assert out.drafts == [] and out.table is None
    assert any("timeout" in w for w in out.warnings)


def test_read_vision_drafts_invalid_response_degrades(tmp_path, monkeypatch) -> None:
    _setup_vision(monkeypatch, tmp_path, content={"answer": "", "numbers": []})
    artifact = _artifact(tmp_path, monkeypatch)
    pdf = tmp_path / "sample.pdf"
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="q",
    )
    assert out.degraded is True
    assert out.failure_state == "visual_unavailable"
    assert out.drafts == [] and out.table is None


def test_read_vision_degraded_does_not_block_text_drafts(
    tmp_path, monkeypatch
) -> None:
    def transport(payload):
        raise vr._VisionCallError("超时", status="timeout", retryable=False)

    _setup_vision(monkeypatch, tmp_path, transport=transport)
    artifact = _artifact(tmp_path, monkeypatch)
    pdf = tmp_path / "sample.pdf"
    text_drafts = drafts_from_artifact(artifact, parse_artifact_id=1)
    vision_out = read_vision_drafts(
        artifact, source_path=str(pdf), page=1, bbox=[10, 20, 300, 400],
        question="q",
    )
    assert text_drafts and all(
        d.source_channel != "vision" for d in text_drafts
    )
    assert vision_out.degraded is True
    assert vision_out.failure_state == "visual_unavailable"
    assert vision_out.drafts == [] and vision_out.table is None


def test_read_vision_and_drafts_write_no_tables(tmp_path, monkeypatch) -> None:
    before = _decouple_counts()
    _setup_vision(monkeypatch, tmp_path)
    artifact = _artifact(tmp_path, monkeypatch)
    pdf = tmp_path / "sample.pdf"
    drafts_from_artifact(artifact, parse_artifact_id=1)
    out = read_vision_drafts(
        artifact,
        source_path=str(pdf),
        page=1,
        bbox=[10, 20, 300, 400],
        question="值是多少",
    )
    assert out.drafts
    after = _decouple_counts()
    assert after == before
    assert all(count == 0 for count in after.values())
