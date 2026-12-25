"""W3-B1：答案后表号/引用校验（citation_check）三态与边界测试。"""

from __future__ import annotations

from app.decouple import citation_check as cc
from app.decouple.contracts import Evidence, RetrievalHit


def _hit(
    *,
    legacy_block_id: str | None = "p21_b9001",
    chunk_key: str = "chk:50:table:22:1:abcd",
    chunk_type: str = "table",
    table_key: str | None = "tbl:50:E.5",
    table_number: str | None = "E.5",
    flags: list[str] | None = None,
    text: str = "Size Ionization small low 1.771",
) -> RetrievalHit:
    return RetrievalHit(
        chunk_key=chunk_key,
        document_id=50,
        text=text,
        legacy_block_id=legacy_block_id,
        table_key=table_key,
        table_number=table_number,
        chunk_type=chunk_type,
        flags=flags if flags is not None else ["table_body"],
    )


def test_no_requested_table_returns_none_and_unchanged() -> None:
    result = cc.check_table_citations_from_hits(
        "论文的方法是什么？",
        "方法原文。",
        [_hit()],
        source_ids=["p21_b9001"],
    )
    assert result.status is None
    assert result.verification is None
    assert result.answer == "方法原文。"
    assert result.source_ids == ["p21_b9001"]
    verification, answer, source_ids = cc.verify_table_citations(
        "论文的方法是什么？", "方法原文。", ["p21_b9001"], {}
    )
    assert verification is None
    assert answer == "方法原文。"
    assert source_ids == ["p21_b9001"]


def test_table_match_three_state_and_verification_shape() -> None:
    result = cc.check_table_citations_from_hits(
        "Table E.5 中 1.771 是多少？",
        "1.771。",
        [_hit()],
        source_ids=["p21_b9001"],
    )
    assert result.status == cc.TABLE_MATCH
    assert result.ok is True
    assert result.answer == "1.771。"
    assert result.source_ids == ["p21_b9001"]
    assert result.verification == {
        "status": "table_match",
        "requested_tables": ["E.5"],
        "cited_tables": ["E.5"],
        "matched_body_tables": ["E.5"],
    }
    # 表号归一化：表 e.5 / Tab. e.5 与 E.5 等价
    lower = cc.check_table_citations_from_hits(
        "表 e.5 的 1.771 是多少？",
        "1.771。",
        [_hit(table_number="e.5")],
        source_ids=["p21_b9001"],
    )
    assert lower.status == cc.TABLE_MATCH
    assert lower.verification["requested_tables"] == ["E.5"]
    assert lower.verification["cited_tables"] == ["E.5"]


def test_table_unverified_caption_only_appends_note() -> None:
    caption = _hit(
        legacy_block_id="p21_b152",
        chunk_key="chk:50:caption:22:1:beef",
        chunk_type="caption",
        flags=["table_caption"],
        text="Table E.5: Neutral PAH flux ratios.",
    )
    result = cc.check_table_citations_from_hits(
        "Table E.5 的表题是什么？",
        "表题原文。",
        [caption],
        source_ids=["p21_b152"],
    )
    assert result.status == cc.TABLE_UNVERIFIED
    assert result.ok is True
    assert result.source_ids == ["p21_b152"]
    assert result.answer.endswith(
        "（注：引用中未包含 Table E.5 的表体块，表格归属未核验。）"
    )
    assert result.verification["matched_body_tables"] == []
    assert result.verification["cited_tables"] == ["E.5"]


def test_table_mismatch_replaces_answer_and_clears_sources() -> None:
    other = _hit(
        legacy_block_id="p7_b83",
        chunk_key="chk:50:table:8:1:dead",
        table_key="tbl:50:E.6",
        table_number="E.6",
        text="Other table 2.000",
    )
    result = cc.check_table_citations_from_hits(
        "Table E.5 中 1.771 是多少？",
        "错误串表答案。",
        [other],
        source_ids=["p7_b83"],
    )
    assert result.status == cc.TABLE_MISMATCH
    assert result.ok is False
    assert result.source_ids == []
    assert result.answer.startswith("【引用校验未通过】")
    assert "Table E.5" in result.answer and "Table E.6" in result.answer
    assert result.verification == {
        "status": "table_mismatch",
        "requested_tables": ["E.5"],
        "cited_tables": ["E.6"],
        "matched_body_tables": [],
    }


def test_mismatch_beats_match_when_mixed_citations() -> None:
    good = _hit()
    bad_caption = _hit(
        legacy_block_id="p7_b84",
        chunk_key="chk:50:caption:8:1:cafe",
        chunk_type="caption",
        table_key="tbl:50:E.6",
        table_number="E.6",
        flags=["table_caption"],
        text="Table E.6: Another table.",
    )
    result = cc.check_table_citations_from_hits(
        "Table E.5 是多少？",
        "答案",
        [good, bad_caption],
        source_ids=["p21_b9001", "p7_b84"],
    )
    assert result.status == cc.TABLE_MISMATCH
    assert result.source_ids == []
    assert result.verification["cited_tables"] == ["E.5", "E.6"]


def test_continued_table_matches_by_table_number_or_key() -> None:
    continued = _hit(
        legacy_block_id="p31_b9001",
        chunk_key="chk:50:table:32:1:1111",
        table_key="tbl:50:E.5:p3",
        table_number="E.5",
        flags=["table_body", "table_protected"],
    )
    result = cc.check_table_citations_from_hits(
        "Table E.5 续表中的值？",
        "值。",
        [continued],
        source_ids=["p31_b9001"],
    )
    assert result.status == cc.TABLE_MATCH

    # 续表表号缺失时由 table_key 解析根表表号
    continued_no_number = _hit(
        legacy_block_id="p31_b9001",
        chunk_key="chk:50:table:32:1:2222",
        table_key="tbl:50:E.5:p3",
        table_number=None,
        flags=["table_body"],
    )
    info = cc.block_info_from_hits([continued_no_number])
    assert info["p31_b9001"] == ("E.5", True)
    assert cc.effective_table_number(continued_no_number) == "E.5"

    # 其他表的续表仍判串表
    other_cont = _hit(
        legacy_block_id="p40_b9001",
        chunk_key="chk:50:table:41:1:3333",
        table_key="tbl:50:E.6:p4",
        table_number="E.6",
        flags=["table_body"],
    )
    mismatch = cc.check_table_citations_from_hits(
        "Table E.5 续表？", "答案", [other_cont], source_ids=["p40_b9001"]
    )
    assert mismatch.status == cc.TABLE_MISMATCH


def test_no_caption_auto_key_is_not_table_number() -> None:
    auto = _hit(
        legacy_block_id="p40_b9001",
        chunk_key="chk:50:table:41:1:aaaa",
        table_key="tbl:50:p4:1",
        table_number=None,
        flags=["table_body"],
    )
    assert cc.effective_table_number(auto) is None
    info = cc.block_info_from_hits([auto])
    assert info["p40_b9001"] == (None, True)
    result = cc.check_table_citations_from_hits(
        "Table 1 中是多少？",
        "答案",
        [auto],
        source_ids=["p40_b9001"],
    )
    assert result.status == cc.TABLE_UNVERIFIED
    assert result.source_ids == ["p40_b9001"]
    assert result.verification["cited_tables"] == []


def test_vision_auto_key_p_page_v_seq_not_table_number() -> None:
    vision = _hit(
        legacy_block_id="p2_v1",
        chunk_key="chk:50:table:3:1:vvvv",
        table_key="tbl:50:p3:v1",
        table_number=None,
        flags=["table_body", "table_protected"],
        text="Method Acc A 0.9",
    )
    assert cc.effective_table_number(vision) is None
    info = cc.block_info_from_hits([vision])
    assert info["p2_v1"] == (None, True)
    # 即使脏数据把 p3:v1 塞进 table_number，也不得当表号
    dirty = _hit(
        legacy_block_id="p2_v1",
        chunk_key="chk:50:table:3:1:vvvv",
        table_key="tbl:50:p3:v1",
        table_number="P3:V1",
        flags=["table_body"],
    )
    assert cc.effective_table_number(dirty) is None
    result = cc.check_table_citations_from_hits(
        "Table 1 中是多少？",
        "答案",
        [vision],
        source_ids=["p2_v1"],
    )
    assert result.status == cc.TABLE_UNVERIFIED
    assert result.verification["cited_tables"] == []


def test_caption_text_effective_number_and_caption_mismatch() -> None:
    caption = _hit(
        legacy_block_id="p5_b1",
        chunk_key="chk:50:caption:6:1:cap1",
        chunk_type="caption",
        table_key=None,
        table_number=None,
        flags=["table_caption"],
        text="Table 2: Results summary.",
    )
    info = cc.block_info_from_hits([caption])
    assert info["p5_b1"] == ("2", False)
    unverified = cc.check_table_citations_from_hits(
        "Table 2 的表题？", "答案", [caption], source_ids=["p5_b1"]
    )
    assert unverified.status == cc.TABLE_UNVERIFIED
    mismatch = cc.check_table_citations_from_hits(
        "Table 1 的内容？", "答案", [caption], source_ids=["p5_b1"]
    )
    assert mismatch.status == cc.TABLE_MISMATCH
    # 正文 `Table 2 shows ...` 不是表题，不产生表号
    prose = _hit(
        legacy_block_id="p5_b2",
        chunk_key="chk:50:paragraph:6:1:para",
        chunk_type="paragraph",
        table_key=None,
        table_number=None,
        flags=[],
        text="Table 2 shows the results clearly.",
    )
    assert cc.block_info_from_hits([prose]) == {}


def test_table_row_counts_as_body_and_evidence_items_supported() -> None:
    row = _hit(
        legacy_block_id="p21_b9002",
        chunk_key="chk:50:table_row:22:2:row1",
        chunk_type="table_row",
        table_key="tbl:50:E.5",
        table_number="E.5",
        flags=["table_row", "table_protected"],
        text="small | low | 1.771",
    )
    result = cc.check_table_citations_from_hits(
        "Table E.5 的 small 行？", "答案", [row], source_ids=["p21_b9002"]
    )
    assert result.status == cc.TABLE_MATCH
    assert cc.block_info_from_hits([row])["p21_b9002"] == ("E.5", True)

    body_ev = Evidence(
        document_id=50,
        parse_artifact_id=501,
        evidence_key="ev:50:p21_b9001",
        text="Size Ionization 1.771",
        legacy_block_id="p21_b9001",
        block_id="p21_b9001",
        table_key="tbl:50:E.5",
        table_number="E.5",
        ordinal=1,
    )
    cap_ev = Evidence(
        document_id=50,
        parse_artifact_id=501,
        evidence_key="ev:50:p21_b152",
        text="Table E.5: Neutral PAH flux ratios.",
        legacy_block_id="p21_b152",
        block_id="p21_b152",
        table_key="tbl:50:E.5",
        table_number="E.5",
        ordinal=2,
    )
    info = cc.block_info_from_evidence([body_ev, cap_ev])
    assert info["p21_b9001"] == ("E.5", True)
    assert info["p21_b152"] == ("E.5", False)


def test_block_info_sanitizes_malformed_auto_table_number() -> None:
    result = cc.verify_table_citations(
        "Table 1 中是多少？",
        "答案",
        ["p2_v1"],
        {"p2_v1": ("P3:V1", True)},
    )
    verification, answer, source_ids = result
    assert verification["status"] == cc.TABLE_UNVERIFIED
    assert verification["cited_tables"] == []
    assert answer.endswith("表格归属未核验。）")
    assert source_ids == ["p2_v1"]
