"""W4-B：真实重建语料回归修复（跨页短段不合并 / 同 table_key 不重复建表块）。"""

from __future__ import annotations

from test_weknora_b_helpers import block

from app.decouple import chunker
from app.decouple.contracts import IndexOptions, ParseArtifact, ParsePage
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import markdown_v2
from app.decouple.parsers.table_extractor import extract_tables


def _artifact(pages, tables=None):
    art = ParseArtifact(
        document_id=7,
        parse_artifact_id=9,
        parser="pymupdf",
        parser_version="v2",
        pages=[
            ParsePage(page=number, blocks=blocks)
            for number, blocks in pages
        ],
        structure={"tables": tables or []},
    )
    markdown_v2.attach_markdown_v2(art)
    tbl_contracts = extract_tables(art, parse_artifact_id=9, table_v2=True)
    build = EvidenceBuilder().build(art, tbl_contracts)
    return art, build.evidence, tbl_contracts


def _build(art, evs, tables, **opts):
    options = IndexOptions(
        preserve_edits=True,
        chunker_version="weknora-chunker-2.0.0",
        protect_spans=True,
        **opts,
    )
    return chunker.ChunkerV2.build(
        7, art, evs, tables, options, generation="g2"
    )


def test_short_paragraph_merge_never_crosses_page() -> None:
    pages = [
        (1, [block("b1", "Short page one paragraph.", "body")]),
        (2, [block("b2", "Short page two paragraph.", "body")]),
    ]
    art, evs, tables = _artifact(pages)
    ev_page = {ev.evidence_key: ev.page for ev in evs}
    res = _build(art, evs, tables)
    paras = [c for c in res.chunks if c.chunk_type == "paragraph"]
    assert len(paras) == 2
    by_page = {c.page: c for c in paras}
    assert set(by_page) == {1, 2}
    assert "Short page one" in by_page[1].text
    assert "Short page two" not in by_page[1].text
    assert "Short page two" in by_page[2].text
    for page, chunk in by_page.items():
        assert len(chunk.evidence_keys) == 1
        assert ev_page[chunk.evidence_keys[0]] == page
        assert chunk.source_locator["page"] == page


def test_short_paragraph_merge_still_works_within_same_page() -> None:
    pages = [
        (
            1,
            [
                block("b1", "Short same page one.", "body"),
                block("b2", "Short same page two.", "body"),
            ],
        ),
    ]
    art, evs, tables = _artifact(pages)
    ev_page = {ev.evidence_key: ev.page for ev in evs}
    res = _build(art, evs, tables)
    paras = [c for c in res.chunks if c.chunk_type == "paragraph"]
    assert len(paras) == 1
    merged = paras[0]
    assert merged.page == 1
    assert "Short same page one." in merged.text
    assert "Short same page two." in merged.text
    assert len(merged.evidence_keys) == 2
    assert {ev_page[key] for key in merged.evidence_keys} == {1}


def test_duplicate_table_nodes_with_same_key_emit_single_table_chunk() -> None:
    table_md = "| A | B |\n| --- | --- |\n| 1 | 2 |"
    pages = [
        (
            1,
            [
                block("tb1", table_md, "table", table_key="tbl:7:1"),
                block("tb2", table_md, "table", table_key="tbl:7:1"),
            ],
        ),
    ]
    art, evs, tables = _artifact(pages)
    for table_list in (tables, []):
        res = _build(art, evs, table_list)
        table_chunks = [c for c in res.chunks if c.chunk_type == "table"]
        assert len(table_chunks) == 1
        assert table_chunks[0].table_key == "tbl:7:1"
        assert not any(
            w.startswith("duplicate_logical_key") for w in res.warnings
        )


def test_structured_short_block_is_not_merged_into_neighbor() -> None:
    author_block = (
        "LIZ REPPE\nState Law Librarian\n"
        "Minnesota State Law Library\nSt. Paul, Minnesota"
    )
    pages = [
        (
            1,
            [
                block("b1", author_block, "body"),
                block(
                    "b2",
                    "Please tell us about your career path and "
                    "professional experience.",
                    "body",
                ),
            ],
        ),
    ]
    art, evs, tables = _artifact(pages)
    res = _build(art, evs, tables)
    paras = [c for c in res.chunks if c.chunk_type == "paragraph"]
    assert len(paras) == 2
    assert paras[0].text == "LIZ REPPE State Law Librarian Minnesota " \
        "State Law Library St. Paul, Minnesota"
    assert paras[0].evidence_keys == [evs[0].evidence_key]
    assert paras[1].evidence_keys == [evs[1].evidence_key]
    assert "LIZ REPPE" not in paras[1].text
