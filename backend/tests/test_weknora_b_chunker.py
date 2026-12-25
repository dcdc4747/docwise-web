"""W2-B：Chunker v2 纯函数测试（保护区/父子/表行组/面包屑/逻辑键）。"""

from __future__ import annotations

import hashlib
import re

from test_weknora_b_helpers import block, v2_table_draft

from app.decouple import chunker
from app.decouple.contracts import (
    Evidence,
    IndexOptions,
    ParseArtifact,
    ParsePage,
)
from app.decouple.parsers import markdown_v2
from app.decouple.parsers.table_extractor import extract_tables


def _artifact(blocks, tables=None, doc_id=7):
    art = ParseArtifact(
        document_id=doc_id,
        parse_artifact_id=9,
        parser="pymupdf",
        parser_version="v2",
        pages=[ParsePage(page=1, blocks=blocks)],
        structure={"tables": tables or []},
    )
    markdown_v2.attach_markdown_v2(art)
    tbl_contracts = extract_tables(art, parse_artifact_id=9, table_v2=True)
    evs = []
    for idx, b in enumerate(blocks, start=1):
        if b["block_type"] == "table":
            continue
        evs.append(
            Evidence(
                document_id=doc_id,
                parse_artifact_id=9,
                evidence_key=f"ev:{doc_id}:{b['block_id']}",
                text=b["text"],
                page=1,
                block_id=b["block_id"],
                legacy_block_id=b["block_id"],
                ordinal=idx,
                heading_path=[],
            )
        )
    evs.append(
        Evidence(
            document_id=doc_id,
            parse_artifact_id=9,
            evidence_key=f"ev:{doc_id}:tb1",
            text="",
            page=1,
            block_id="tb1",
            legacy_block_id="tb1",
            ordinal=len(blocks),
            heading_path=[],
            table_key=f"tbl:{doc_id}:1",
            table_number="1",
        )
    )
    return art, evs, tbl_contracts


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


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_chunker_sections_parents_breadcrumbs_and_keys() -> None:
    blocks = [
        block("t1", "Paper Title", "title"),
        block("h1", "1 Introduction", "heading", level=1),
        block("b1", "First body sentence is sufficiently long here." * 3, "body"),
        block("f1", "a^2 + b^2 = c^2", "formula"),
    ]
    art, evs, tables = _artifact(blocks)
    res = _build(art, evs, tables)
    assert res.warnings == []
    chunks = res.chunks
    assert [c.chunk_type for c in chunks] == [
        "section", "section", "paragraph", "formula"
    ]
    assert chunks[0].chunk_level == "document"
    assert chunks[1].chunk_level == "section"
    assert chunks[2].parent_chunk_key == chunks[1].chunk_key
    assert chunks[3].chunk_type == "formula"
    assert chunks[3].parent_chunk_key == chunks[1].chunk_key
    # 题名不进 heading_path；章节面包屑进入 heading_path
    assert chunks[0].heading_path == []
    assert chunks[2].heading_path == ["1 Introduction"]
    # chunk_key v2 格式与短哈希
    for chunk in chunks:
        assert re.match(
            r"^chk2:7:g2:[a-z_]+:(1|na):\d+:[0-9a-f]{8}$", chunk.chunk_key
        )
        assert chunk.generation == "g2"
        assert chunk.chunker_version == "weknora-chunker-2.0.0"
        assert chunk.schema_version == "retrieval_chunk.v2"
        short = _sha(f"7|{chunk.logical_key}")[:8]
        assert chunk.chunk_key.endswith(short)
        assert chunk.content_hash == _sha(chunk.text)
        assert chunk.index_state == "fresh"
    # §15.3 logical_key 优先级：node_id > evidence_key
    assert chunks[2].logical_key == f"lk:7:paragraph:{chunks[2].node_ids[0]}"
    assert chunks[3].logical_key == f"lk:7:formula:{chunks[3].node_ids[0]}"
    assert chunks[2].node_ids[0].startswith("n:7:p1:")


def test_protected_text_preserved_and_breadcrumb_not_in_text() -> None:
    blocks = [
        block("h1", "Methods", "heading", level=1),
        block("b1", "Inline link [site](https://example.org) and $x^2$.", "body"),
        block("c1", "def f(x):\n    return x + 1", "code"),
    ]
    art, evs, tables = _artifact(blocks)
    res = _build(art, evs, tables)
    para = next(c for c in res.chunks if c.chunk_type == "paragraph"
                and "Inline link" in c.text)
    assert "formula" in para.protected_kinds
    assert "link" in para.protected_kinds
    assert "[site](https://example.org)" in para.text
    assert "$x^2$" in para.text
    assert para.heading_path == ["Methods"]
    # 面包屑不进 chunk.text（只在嵌入输入）
    assert "Methods" not in para.text
    code = next(c for c in res.chunks if "def f(x)" in c.text)
    assert "code" in code.protected_kinds
    assert "```" in code.text
    assert "def f(x):\n    return x + 1" in code.text
    assert code.logical_key.startswith("lk:7:code:")


def test_oversized_protected_block_kept_whole_with_warning() -> None:
    code_body = "\n".join(f"line_{i} = {i}" for i in range(120))
    blocks = [block("c1", code_body, "code")]
    art, evs, tables = _artifact(blocks)
    res = _build(art, evs, tables)
    chunks = [c for c in res.chunks if c.chunk_type == "paragraph"]
    assert len(chunks) == 1
    assert len(chunks[0].text) > 900
    assert "code" in chunks[0].protected_kinds
    assert "protected_region_oversize" in res.warnings


def test_split_paragraph_windows_never_cut_protected_region() -> None:
    text = (
        "First sentence is here. " * 12
        + "$$a + b = c$$"
        + " Another sentence follows after formula. " * 12
    )
    start = text.index("$$")
    end = text.index("$$", start + 2) + 2
    windows = chunker.split_paragraph_windows(
        text,
        protected_regions=[(start, end, "formula")],
        max_chars=120,
        overlap_chars=30,
    )
    assert len(windows) > 1
    rejoined = "".join(w.text for w in windows)
    assert "$$a + b = c$$" in rejoined
    for window in windows:
        assert len(window.text) <= 120 or "formula" in window.protected_kinds
    # 任何窗口不得以半个保护区结尾/开头：保护区文本只在单个窗口中完整出现
    containing = [w for w in windows if "$$a + b = c$$" in w.text]
    assert len(containing) >= 1
    assert all(w.text.count("$$a + b = c$$") <= 1 for w in windows)
    # 至少有窗口带 formula 类型
    assert any("formula" in w.protected_kinds for w in windows)


def test_oversized_paragraph_child_windows_and_logical_keys() -> None:
    long_text = " ".join(
        f"This is sentence number {i} in a very long paragraph." for i in range(45)
    )
    blocks = [
        block("h1", "Long Section", "heading", level=1),
        block("b1", long_text, "body"),
    ]
    art, evs, tables = _artifact(blocks)
    res = _build(art, evs, tables, chunk_size_max=300, overlap_chars=40)
    para_chunks = [c for c in res.chunks if c.chunk_type == "paragraph"]
    parent = next(c for c in para_chunks if c.chunk_level == "paragraph")
    children = [c for c in para_chunks if c.chunk_level == "child"]
    assert len(children) >= 2
    assert parent.text == long_text
    for idx, child in enumerate(children):
        assert child.parent_chunk_key == parent.chunk_key
        assert len(child.text) <= 300
        assert child.logical_key == (
            f"lk:7:child:{parent.logical_key[len('lk:7:'):]}:w{idx}"
        )
        assert "Long Section" not in child.text
    assert parent.child_chunk_keys == [c.chunk_key for c in children]
    # 子块 ordinal 紧随父块（阅读顺序）且内容覆盖全文（允许重叠）
    assert children[0].ordinal == parent.ordinal + 1
    assert long_text.startswith(children[0].text)
    assert long_text.endswith(children[-1].text)


def test_min_paragraph_merge_anchors_first_evidence_and_stays_in_section() -> None:
    blocks = [
        block("h1", "Sec One", "heading", level=1),
        block("b1", "Short one.", "body"),
        block("b2", "Short two.", "body"),
        block("h2", "Sec Two", "heading", level=1),
        block("b3", "Short three.", "body"),
    ]
    art, evs, tables = _artifact(blocks)
    res = _build(art, evs, tables)
    merged = [c for c in res.chunks if c.chunk_type == "paragraph"]
    assert len(merged) == 2
    first = merged[0]
    assert "Short one." in first.text and "Short two." in first.text
    # 合并短段：锚定首块 evidence_key
    assert first.logical_key == "lk:7:paragraph:ev:7:b1"
    assert first.evidence_keys == ["ev:7:b1", "ev:7:b2"]
    assert len(first.node_ids) == 2
    # 不跨章节合并
    assert "Short three." in merged[1].text
    assert "Short one." not in merged[1].text


def test_table_v2_html_spans_no_fake_gfm_and_no_duplicate_header() -> None:
    draft = v2_table_draft(
        7,
        suffix="2",
        table_number="2",
        header_rows=[["Metric", "Value"]],
        rows=[["x", "1"], ["", "2"]],
        spans=[{
            "section": "body", "row": 0, "col": 0,
            "rowspan": 2, "colspan": 1, "text": "x",
        }],
    )
    assert draft["has_spans"] is True
    assert draft["render_format"] == "html"
    assert draft["gfm_markdown"] is None
    blocks = [
        block(
            "tb1",
            draft["html_markdown"],
            "table",
            table_key="tbl:7:2",
        )
    ]
    art = ParseArtifact(
        document_id=7, parse_artifact_id=9, parser="pymupdf",
        pages=[ParsePage(page=1, blocks=blocks)],
        structure={"tables": [draft]},
    )
    markdown_v2.attach_markdown_v2(art)
    tables = extract_tables(art, parse_artifact_id=9, table_v2=True)
    assert tables[0].render_format == "html"
    assert tables[0].gfm_markdown is None
    evs = [
        Evidence(
            document_id=7, parse_artifact_id=9,
            evidence_key="ev:7:tb1", text="", page=1,
            block_id="tb1", legacy_block_id="tb1", ordinal=1,
            table_key="tbl:7:2", table_number="2",
        )
    ]
    res = _build(art, evs, tables)
    table_chunk = next(c for c in res.chunks if c.chunk_type == "table")
    assert table_chunk.editable is False
    assert table_chunk.table_protected is True
    assert "table" in table_chunk.protected_kinds
    assert "<table" in table_chunk.text
    assert "| --- |" not in table_chunk.text
    assert table_chunk.markdown == draft["html_markdown"]
    assert table_chunk.text == (
        "Metric | Value\n" + draft["html_markdown"]
    ).strip()
    assert table_chunk.logical_key == "lk:7:table:tbl:7:2"
    rows = [c for c in res.chunks if c.chunk_type == "table_row"]
    assert rows and all(r.table_protected for r in rows)
    assert all(r.editable is False for r in rows)
    assert all(
        r.table_number == "2" and r.table_key == "tbl:7:2" for r in rows
    )
    assert all(r.text.startswith("Metric | Value\n") for r in rows)


def test_table_row_group_limits_and_cross_table_isolation() -> None:
    rows = [[f"r{i}", str(i)] for i in range(10)]
    groups = chunker.group_table_rows(rows, max_rows=8, max_chars=600)
    assert groups == [(0, 8), (8, 10)]
    groups_chars = chunker.group_table_rows(
        [["a" * 10, "b" * 10], ["c" * 10, "d" * 10], ["e" * 10, "f" * 10]],
        max_rows=8,
        max_chars=35,
    )
    # 每行渲染 "aaaaaaaaaa | bbbbbbbbbb" = 23 字符；两行 47 > 35 → 逐行
    assert groups_chars == [(0, 1), (1, 2), (2, 3)]

    draft1 = v2_table_draft(
        7, suffix="1", table_number="1",
        header_rows=[["H1", "H2"]], rows=rows,
    )
    draft2 = v2_table_draft(
        7, suffix="p1:2", table_number=None,
        header_rows=[], rows=[["z1", "z2"]],
        caption=None, parent_table_key="tbl:7:1",
    )
    blocks = [
        block("tb1", draft1["gfm_markdown"], "table",
              table_key="tbl:7:1"),
        block("tb2", draft2["gfm_markdown"], "table",
              table_key="tbl:7:p1:2"),
    ]
    art = ParseArtifact(
        document_id=7, parse_artifact_id=9, parser="pymupdf",
        pages=[ParsePage(page=1, blocks=blocks)],
        structure={"tables": [draft1, draft2]},
    )
    markdown_v2.attach_markdown_v2(art)
    tables = extract_tables(art, parse_artifact_id=9, table_v2=True)
    evs = [
        Evidence(
            document_id=7, parse_artifact_id=9, evidence_key="ev:7:tb1",
            text="", page=1, block_id="tb1", legacy_block_id="tb1",
            ordinal=1, table_key="tbl:7:1", table_number="1",
        ),
        Evidence(
            document_id=7, parse_artifact_id=9, evidence_key="ev:7:tb2",
            text="", page=1, block_id="tb2", legacy_block_id="tb2",
            ordinal=2, table_key="tbl:7:p1:2", table_number=None,
        ),
    ]
    res = _build(art, evs, tables)
    table_chunks = [c for c in res.chunks if c.chunk_type == "table"]
    assert len(table_chunks) == 2
    first_rows = [
        c for c in res.chunks
        if c.chunk_type == "table_row"
        and c.parent_chunk_key == table_chunks[0].chunk_key
    ]
    second_rows = [
        c for c in res.chunks
        if c.chunk_type == "table_row"
        and c.parent_chunk_key == table_chunks[1].chunk_key
    ]
    assert [(r.table_row_start, r.table_row_end) for r in first_rows] == [
        (0, 8), (8, 10)
    ]
    assert len(second_rows) == 1
    assert (second_rows[0].table_row_start, second_rows[0].table_row_end) \
        == (0, 1)
    # 两张表的行不混进同一子块
    assert "z1" not in "".join(r.text for r in first_rows)
    # 续表空表头沿 parent_table_key 继承，不编造表号
    assert second_rows[0].header_context == "H1 | H2"
    assert table_chunks[1].table_number is None
    assert second_rows[0].table_number is None
    # 行子块逻辑键闭开区间
    assert first_rows[0].logical_key == "lk:7:table_row:tbl:7:1:0-8"
    assert first_rows[1].logical_key == "lk:7:table_row:tbl:7:1:8-10"


def test_fallback_when_no_v2_structure_is_honest() -> None:
    art = ParseArtifact(
        document_id=7, parse_artifact_id=9, parser="pymupdf",
        pages=[ParsePage(page=1, blocks=[block("b1", "Legacy text here.", "body")])],
        structure={},
    )
    evs = [
        Evidence(
            document_id=7, parse_artifact_id=9, evidence_key="ev:7:b1",
            text="Legacy text here.", page=1, block_id="b1",
            legacy_block_id="b1", ordinal=1, heading_path=[],
        )
    ]
    options = IndexOptions(chunker_version="weknora-chunker-2.0.0")
    res = chunker.ChunkerV2.build(7, art, evs, [], options, "g3")
    assert any("chunker_v2_fallback_v1_structure" in w for w in res.warnings)
    assert res.chunks
    assert all(c.chunk_key.startswith("chk2:7:g3:") for c in res.chunks)
    assert res.chunks[0].logical_key == "lk:7:paragraph:ev:7:b1"
