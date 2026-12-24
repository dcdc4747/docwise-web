"""A 集成补充测试（W3）：C 的视觉表自动键与 B 的表号解析边界。

W3-C1 新增视觉表自动键 `tbl:{doc}:p{page}:v{seq}`（A 已确认，契约 §5 只追加扩展）。
B 的 `table_number_from_key` / `_is_auto_table_key` 必须把它当自动键（返回 None /
True），不得把 `p{page}:v{seq}` 当成表号；`EvidenceBuilder` 也不得把该键改写成
表号键或编造 `table_number`。
"""

from __future__ import annotations

from app.decouple.contracts import ParseArtifact, ParsePage, Table
from app.decouple.evidence_builder import (
    EvidenceBuilder,
    _is_auto_table_key,
    table_number_from_key,
)


def _block(
    block_id: str, text: str, block_type: str, table_key: str | None = None
) -> dict:
    return {
        "block_id": block_id,
        "text": text,
        "bbox": [60.0, 150.0, 460.0, 250.0],
        "block_type": block_type,
        "source_channel": "vision",
        "table_key": table_key,
        "heading_path": [],
    }


def test_visual_auto_table_key_is_not_parsed_as_table_number() -> None:
    assert table_number_from_key("tbl:7:p3:v1") is None
    assert table_number_from_key("tbl:7:p12:v2") is None
    assert _is_auto_table_key("tbl:7:p3:v1") is True
    assert _is_auto_table_key("tbl:7:p3:1") is True
    # 既有口径不回退
    assert table_number_from_key("tbl:7:p3:1") is None
    assert table_number_from_key("tbl:7:1") == "1"
    assert table_number_from_key("tbl:7:E.5:p2") == "E.5"
    assert _is_auto_table_key("tbl:7:1") is False


def test_builder_keeps_vision_auto_table_key_without_inventing_number() -> None:
    pages = [
        ParsePage(
            page=3,
            blocks=[_block("p2_v1", "Method Acc A 0.9", "table", "tbl:7:p3:v1")],
        )
    ]
    artifact = ParseArtifact(
        document_id=7,
        parse_artifact_id=701,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        mode="text-layer",
        status="ok",
        page_count=1,
        pages=pages,
    )
    tables = [
        Table(
            document_id=7,
            parse_artifact_id=701,
            table_key="tbl:7:p3:v1",
            page=3,
            table_number=None,
            header_rows=[["Method", "Acc"]],
            rows=[["A", "0.9"]],
            n_rows=1,
            n_cols=2,
            markdown="| Method | Acc |\n|---|---|\n| A | 0.9 |",
            source_channel="vision",
            evidence_status="visual_only",
        )
    ]
    result = EvidenceBuilder().build(artifact, tables)
    table = result.tables[0]
    assert table.table_key == "tbl:7:p3:v1"
    assert table.table_number is None
    assert table.evidence_status == "visual_only"
    body = next(ev for ev in result.evidence if ev.legacy_block_id == "p2_v1")
    assert body.table_key == "tbl:7:p3:v1"
    assert body.table_number is None
