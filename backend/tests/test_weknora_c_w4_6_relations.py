"""C-W4.6：结构关系稳定生成与传递（正文—图注 / 表题—表格 / 公式—解释 / 标题路径）。

覆盖：
- ParseArtifact 层关系：caption_of_node_id / table_key / parent_node_id / heading_path 稳定、不猜绑定；
- Evidence 层传递：表题 table_key、表体→表题、图注→图（parent_evidence_key）、标题面包屑；
- Chunker 层传递：heading_path / evidence_key / chunk_type / table_key / protected_kinds；
- 打包层：页命中≠图注入上下文（S02-212 复现）；
- 不同 parser 输出一致性（PDF / DOCX / Markdown / 结构化引擎）与 fixture 关系断言。
"""

from __future__ import annotations

import json
from collections import Counter

from test_weknora_c_w4_fixtures import (
    FIXTURE_BUILDERS,
    _load,
    build_formula_explanation_artifact,
    build_image_figures_artifact,
    build_markdown_general_artifact,
    build_pdf_general_artifact,
    build_table_relations_artifact,
)

from app.decouple.adapters.api_adapter import hits_to_ask_items
from app.decouple.chunker import ChunkerV2
from app.decouple.contracts import (
    IndexOptions,
    RetrievalHit,
    RetrievalResult,
)
from app.decouple.evidence_builder import EvidenceBuilder
from app.decouple.parsers import build_markdown_v2, extract_tables
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.services import structured_parser as sp

# ruff: noqa: E501 - 长断言/内联文本


def _nodes_by_id(artifact_or_data) -> dict[str, dict]:
    if isinstance(artifact_or_data, dict):
        nodes = artifact_or_data["structure"]["nodes"]
    else:
        nodes = artifact_or_data.structure["nodes"]
    return {n["node_id"]: n for n in nodes}


def _check_relation_invariants(data: dict, name: str) -> None:
    nodes = data["structure"]["nodes"]
    by_id = {n["node_id"]: n for n in nodes}
    assert len(by_id) == len(nodes), f"{name}: node_id 重复"
    seen_block_ids: set[tuple[int, str]] = set()
    for n in nodes:
        # 必需键一致（跨 parser 一致）
        for key in (
            "node_id",
            "node_type",
            "level",
            "text",
            "markdown",
            "page",
            "bbox",
            "anchor",
            "heading_path",
            "parent_node_id",
            "table_key",
            "evidence_key",
            "protected_kinds",
            "char_start",
            "char_end",
            "block_id",
            "caption_of_node_id",
            "column",
        ):
            assert key in n, f"{name}: 节点缺键 {key}"
        if n["block_id"]:
            key = (int(n["page"]), str(n["block_id"]))
            assert key not in seen_block_ids, f"{name}: 同页 block_id 重复 {key}"
            seen_block_ids.add(key)
        if n["caption_of_node_id"] is not None:
            target = by_id.get(n["caption_of_node_id"])
            assert target is not None, f"{name}: caption_of_node_id 悬空"
            assert target["node_type"] in ("figure", "table"), (
                f"{name}: 题注只能指向 figure/table，实际 {target['node_type']}"
            )
            assert n["node_type"] == "caption", f"{name}: 非题注节点不应有 caption_of_node_id"
        if n["table_key"] is not None:
            assert n["node_type"] in ("table", "caption"), name
        # 标题路径与父引用一致
        pid = n["parent_node_id"]
        if n["node_type"] == "title":
            assert n["heading_path"] == [] and pid is None, name
        elif n["node_type"] == "heading":
            assert n["heading_path"] and n["heading_path"][-1] == " ".join(n["text"].split()), (
                f"{name}: heading 自身应在 heading_path 末尾"
            )
            if pid is not None:
                parent = by_id[pid]
                assert parent["node_type"] == "heading"
                assert n["heading_path"] == parent["heading_path"] + [n["heading_path"][-1]]
        elif pid is not None:
            parent = by_id[pid]
            assert parent["node_type"] in ("heading", "title"), name
            if parent["node_type"] == "heading":
                assert n["heading_path"] == parent["heading_path"], (
                    f"{name}: 非标题节点 heading_path 应等于最近标题"
                )
            else:
                assert n["heading_path"] == [], name
        else:
            assert n["heading_path"] == [], name
    # 表节点与表题 table_key 一致
    table_keys = {t["table_key"] for t in data["structure"]["tables"]}
    for n in nodes:
        if n["node_type"] == "table" and n["table_key"]:
            assert n["table_key"] in table_keys, f"{name}: 表节点 table_key 未在 tables"
        if n["node_type"] == "caption" and n["table_key"]:
            assert n["table_key"] in table_keys, name
            target = by_id.get(n["caption_of_node_id"] or "")
            assert target is not None and target["node_type"] == "table", name
            assert target["table_key"] == n["table_key"], name


# ---------------------------------------------------------------------------
# 关系稳定生成 & 跨 parser 一致性
# ---------------------------------------------------------------------------


def test_all_fixtures_relation_invariants_and_stability() -> None:
    names = list(FIXTURE_BUILDERS) + ["parse_artifact_v2_sample.json"]
    for name in names:
        data = _load(name)
        _check_relation_invariants(data, name)
        # 构建器重复构建逐键一致（节点 id / 关系 / 偏移稳定）
        if name in FIXTURE_BUILDERS:
            again = FIXTURE_BUILDERS[name]().to_dict()
            assert json.dumps(again, sort_keys=True, ensure_ascii=False) == json.dumps(
                data, sort_keys=True, ensure_ascii=False
            ), f"{name}: 重建不稳定"


def test_relation_coverage_by_fixture() -> None:
    pdf = _load("parse_artifact_v2_pdf_general_sample.json")
    by_block = {n["block_id"]: n for n in pdf["structure"]["nodes"]}
    assert by_block["p0_b3"]["node_type"] == "caption"
    assert by_block["p0_b3"]["table_key"] == "tbl:3001:1"
    assert by_block["p0_b3"]["caption_of_node_id"] == by_block["p0_t0"]["node_id"]
    # PDF 文字层无图块：图注标 caption 但不猜绑定（unknown）
    assert by_block["p0_b6"]["node_type"] == "caption"
    assert by_block["p0_b6"]["caption_of_node_id"] is None
    # 公式节点与解释段落：无显式关系字段（unknown，不猜绑定）
    assert by_block["p0_f0"]["node_type"] == "formula"
    assert by_block["p0_f0"]["heading_path"] == ["1 引言 Introduction"]
    assert by_block["p0_b5"]["heading_path"] == ["1 引言 Introduction"]

    images = _load("parse_artifact_v2_image_figures_sample.json")
    ib = {n["block_id"]: n for n in images["structure"]["nodes"]}
    assert ib["docx_p1_b3"]["caption_of_node_id"] == ib["docx_p1_b2"]["node_id"]
    assert ib["docx_p1_b6"]["caption_of_node_id"] == ib["docx_p1_b5"]["node_id"]
    # 孤立图注不猜绑定
    assert ib["docx_p1_b8"]["caption_of_node_id"] is None
    # 正文句子不被误判成图注
    assert ib["docx_p1_b4"]["node_type"] == "paragraph"
    assert ib["docx_p1_b7"]["node_type"] == "paragraph"

    tables = _load("parse_artifact_v2_table_relations_sample.json")
    tb = {n["block_id"]: n for n in tables["structure"]["nodes"]}
    assert tb["b3"]["caption_of_node_id"] == tb["b4"]["node_id"]
    assert tb["b6"]["caption_of_node_id"] == tb["b7"]["node_id"]
    # 无表题表：不猜绑定
    assert tb["b9"]["node_type"] == "table"
    assert tb["b9"]["caption_of_node_id"] is None
    drafts = {t["table_key"]: t for t in tables["structure"]["tables"]}
    assert drafts["tbl:3003:1"]["caption"] == "Table 1: 主结果"
    assert drafts["tbl:3003:2"]["caption"] == "Table 2: 对比结果"
    assert drafts["tbl:3003:p1:3"]["caption"] is None
    assert drafts["tbl:3003:p1:3"]["caption_block_id"] is None

    md = _load("parse_artifact_v2_markdown_general_sample.json")
    mb = {n["block_id"]: n for n in md["structure"]["nodes"]}
    assert mb["md_b6"]["caption_of_node_id"] == mb["md_b5"]["node_id"]
    assert mb["md_b3"]["heading_path"] == ["1 概述 Overview"]
    assert mb["md_b6"]["heading_path"] == ["2 图示 Figures"]
    assert mb["md_b12"]["heading_path"] == ["3 结语 Conclusion"]

    formula = _load("parse_artifact_v2_formula_explanation_sample.json")
    fb = {n["block_id"]: n for n in formula["structure"]["nodes"]}
    assert fb["f_b3"]["node_type"] == "formula"
    assert fb["f_b5"]["node_type"] == "formula"
    assert fb["f_b4"]["heading_path"] == ["1 推导 Derivation"]
    assert fb["f_b6"]["heading_path"] == ["1 推导 Derivation"]
    assert all(n["caption_of_node_id"] is None for n in formula["structure"]["nodes"])


def test_same_parser_family_node_key_sets_identical() -> None:
    key_sets = {}
    for name in FIXTURE_BUILDERS:
        data = _load(name)
        key_sets[name] = {tuple(sorted(n.keys())) for n in data["structure"]["nodes"]}
    all_keys = set().union(*key_sets.values())
    assert len(all_keys) == 1, f"节点键集不一致：{all_keys}"


# ---------------------------------------------------------------------------
# 结构化引擎：docling/mineru 表题/图注关系（C 修复）
# ---------------------------------------------------------------------------


def _enable_structured(monkeypatch, tmp_path, engine="docling"):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    if engine == "docling":
        monkeypatch.setenv("DOCWISE_STAGE1_DOCLING_PYTHON", str(exe))
    else:
        monkeypatch.setenv("DOCWISE_STAGE1_MINERU_PYTHON", str(exe))


def _text_block(text, *, kind="text", label="text", raw_index=0, bbox=None):
    return {
        "raw_index": raw_index,
        "label": label,
        "kind": kind,
        "text": text,
        "bbox": bbox or [40.0, 80.0, 500.0, 100.0],
        "captions": [],
        "table": None,
        "formula": None,
    }


def test_docling_table_caption_and_picture_caption_relations(
    tmp_path, monkeypatch
) -> None:
    from app.decouple.contracts import Document, ParseOptions

    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    _enable_structured(monkeypatch, tmp_path)
    table_md = "| A | B |\n| --- | --- |\n| 1 | 2 |"
    payload = {
        "engine": "docling",
        "version": "2.159.2",
        "mode": "structured",
        "pages": [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "bbox_space": "pt-top-left",
                "blocks": [
                    _text_block("1 Results", kind="heading", label="section_header", raw_index=0),
                    {
                        "raw_index": 1,
                        "label": "table",
                        "kind": "table",
                        "text": table_md,
                        "bbox": [40.0, 140.0, 500.0, 220.0],
                        "captions": ["Table 1: Results table"],
                        "formula": None,
                        "table": {
                            "n_rows": 2,
                            "n_cols": 2,
                            "rows": [["A", "B"], ["1", "2"]],
                            "cells": [],
                            "markdown": table_md,
                        },
                    },
                    {
                        "raw_index": 2,
                        "label": "picture",
                        "kind": "figure",
                        "text": "Figure 1: Curve",
                        "bbox": [40.0, 260.0, 300.0, 360.0],
                        "captions": ["Figure 1: Curve"],
                        "table": None,
                        "formula": None,
                    },
                    {
                        "raw_index": 3,
                        "label": "table",
                        "kind": "table",
                        "text": table_md,
                        "bbox": [40.0, 400.0, 500.0, 480.0],
                        "captions": [],
                        "formula": None,
                        "table": {
                            "n_rows": 2,
                            "n_cols": 2,
                            "rows": [["C", "D"], ["3", "4"]],
                            "cells": [],
                            "markdown": table_md,
                        },
                    },
                ],
            }
        ],
        "errors": {},
        "elapsed_ms": 10,
        "peak_rss_mb": 100.0,
    }
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling")
    page = result["pages"][0]
    blocks = page["blocks"]
    types = [b["block_type"] for b in blocks]
    assert types.count("caption") == 2
    assert types.count("figure") == 1
    assert types.count("table") == 0  # 表格由 tables 承载
    caption_texts = [b["text"] for b in blocks if b["block_type"] == "caption"]
    assert "Table 1: Results table" in caption_texts
    assert "Figure 1: Curve" in caption_texts
    fig_block = next(b for b in blocks if b["block_type"] == "figure")
    fig_cap = next(b for b in blocks if b["text"] == "Figure 1: Curve")
    assert fig_cap["caption_of_block_id"] == fig_block["block_id"]
    tables = page["tables"]
    assert len(tables) == 2
    assert tables[0]["caption"] == "Table 1: Results table"
    assert tables[0]["caption_block_id"]
    assert tables[1]["caption"] is None and tables[1]["caption_block_id"] is None

    artifact = build_artifact_from_stage1(
        Document(document_id=42, user_id=1, filename="x.pdf"),
        result,
        parser="docling",
        parser_version="docling-parser-1.0.0",
        engine="docling",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True, "table_v2": True}),
    )
    nodes = artifact.structure["nodes"]
    by_type: dict[str, list[dict]] = {}
    for n in nodes:
        by_type.setdefault(n["node_type"], []).append(n)
    table_nodes = by_type.get("table", [])
    caption_nodes = by_type.get("caption", [])
    assert len(table_nodes) == 2
    table_cap = next(c for c in caption_nodes if c["text"].startswith("Table 1:"))
    fig_cap_node = next(c for c in caption_nodes if c["text"].startswith("Figure 1:"))
    fig_node = by_type["figure"][0]
    assert table_cap["caption_of_node_id"] == table_nodes[0]["node_id"]
    assert table_cap["table_key"] == table_nodes[0]["table_key"]
    assert fig_cap_node["caption_of_node_id"] == fig_node["node_id"]
    # 无表题表：caption_of_node_id 不存在/为 None
    assert table_nodes[1]["caption_of_node_id"] is None


# ---------------------------------------------------------------------------
# Evidence 层传递
# ---------------------------------------------------------------------------


def test_evidence_table_relations_and_no_guessing() -> None:
    artifact = build_table_relations_artifact()
    tables = extract_tables(artifact)
    result = EvidenceBuilder().build(artifact, tables)
    by_text = {ev.text: ev for ev in result.evidence}
    cap1 = by_text["Table 1: 主结果"]
    cap2 = by_text["Table 2: 对比结果"]
    assert cap1.table_key == "tbl:3003:1" and cap1.table_number == "1"
    assert cap2.table_key == "tbl:3003:2" and cap2.table_number == "2"
    bodies = [ev for ev in result.evidence if ev.table_key == "tbl:3003:1" and ev is not cap1]
    assert bodies and all(ev.parent_evidence_key == cap1.evidence_key for ev in bodies)
    # 无表题表：表体 parent 回落到标题（不挂假表题）
    uncaptioned = [ev for ev in result.evidence if ev.table_key == "tbl:3003:p1:3"]
    assert uncaptioned
    assert all(ev.parent_evidence_key != cap1.evidence_key for ev in uncaptioned)
    heading = by_text["1 结果 Results"]
    assert all(ev.parent_evidence_key == heading.evidence_key for ev in uncaptioned)


def test_evidence_figure_caption_parent_points_to_figure() -> None:
    artifact = build_image_figures_artifact()
    result = EvidenceBuilder().build(artifact, [])
    by_text = {ev.text: ev for ev in result.evidence}
    figures = [ev for ev in result.evidence if ev.text == "[图片]"]
    assert len(figures) == 2
    cap1 = by_text["Figure 1: 头像照片 Portrait photo"]
    cap2 = by_text["Figure 2: 流程图 Flow chart"]
    assert cap1.parent_evidence_key == figures[0].evidence_key
    assert cap2.parent_evidence_key == figures[1].evidence_key
    # 孤立图注保持既有标题父级（此文档有 title，无 heading → 父级为 title），不猜绑定图
    orphan = by_text["Figure 3: 孤立图注（无对应图块）"]
    assert orphan.parent_evidence_key == by_text["图像与图注样例 Figures and Captions"].evidence_key
    assert orphan.parent_evidence_key != figures[0].evidence_key
    assert orphan.parent_evidence_key != figures[1].evidence_key
    assert orphan.table_key is None


def test_evidence_heading_path_propagates_across_parsers() -> None:
    for artifact in (
        build_pdf_general_artifact(),
        build_markdown_general_artifact(),
        build_formula_explanation_artifact(),
    ):
        nodes = _nodes_by_id(artifact)
        result = EvidenceBuilder().build(artifact, extract_tables(artifact))
        assert result.evidence
        by_block = {n["block_id"]: n for n in nodes.values() if n["block_id"]}
        for ev in result.evidence:
            node = by_block.get(ev.block_id or "")
            if node is not None:
                assert ev.heading_path == node["heading_path"], (
                    artifact.parser,
                    ev.text[:30],
                )


# ---------------------------------------------------------------------------
# Chunker 层传递（标题路径 / 表键 / 公式 / 图注文本）
# ---------------------------------------------------------------------------


def _build_chunks(artifact) -> list:
    tables = extract_tables(artifact)
    evidence = EvidenceBuilder().build(artifact, tables).evidence
    built = ChunkerV2.build(
        document_id=int(artifact.document_id),
        artifact=artifact,
        evidence=evidence,
        tables=tables,
        options=IndexOptions(),
        generation="g2",
    )
    return built.chunks


def test_chunks_preserve_heading_path_table_key_and_formula() -> None:
    artifact = build_pdf_general_artifact()
    chunks = _build_chunks(artifact)
    types = Counter(c.chunk_type for c in chunks)
    assert types["section"] >= 1
    assert types["table"] >= 1
    assert types["caption"] >= 2
    assert types["formula"] == 1
    formula = next(c for c in chunks if c.chunk_type == "formula")
    assert "E=mc^2" in formula.text
    assert formula.text.strip() == "$$E=mc^2$$"  # 公式原文不改写（保护区口径）
    assert formula.heading_path == ["1 引言 Introduction"]
    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert any(c.table_key == "tbl:3001:1" and c.table_number == "1" for c in table_chunks)
    caption_chunks = [c for c in chunks if c.chunk_type == "caption"]
    assert any("Table 1:" in c.text for c in caption_chunks)
    assert any("Figure 1:" in c.text for c in caption_chunks)
    body = next(c for c in chunks if "正文段落" in c.text)
    assert body.heading_path == ["1 引言 Introduction"]

    md_artifact = build_markdown_general_artifact()
    md_chunks = _build_chunks(md_artifact)
    list_chunk = next(c for c in md_chunks if "第一条" in c.text)
    assert list_chunk.text.startswith("- ")
    code_chunk = next(c for c in md_chunks if "print('general')" in c.text)
    assert "code" in code_chunk.protected_kinds
    formula_md = next(c for c in md_chunks if c.chunk_type == "formula")
    assert formula_md.heading_path == ["2 图示 Figures"]
    assert any("图 1 流程图" in c.text and c.chunk_type == "caption" for c in md_chunks)


# ---------------------------------------------------------------------------
# S02-212 复现：页命中但图注未进最终上下文
# ---------------------------------------------------------------------------


def _s02_212_artifact():
    """复刻 D11 p3 关键块：图注文本作为普通 body（无图块/无 Figure 前缀）。"""
    blocks = [
        {
            "block_id": "p2_b24",
            "block_type": "body",
            "text": "What is the best professional advice you’ve received, and how have you applied it in your career?",
        },
        {
            "block_id": "p2_b25",
            "block_type": "body",
            "text": "One of the best pieces of professional advice I ever received came at the end of a AALL Annual Meeting & Conference.",
        },
        {
            "block_id": "p2_b26",
            "block_type": "body",
            "text": "LIZ REPPE\nState Law Librarian\nMinnesota State Law Library\nSt. Paul, Minnesota",
        },
        {
            "block_id": "p2_b27",
            "block_type": "body",
            "text": "Please tell us about your career path and professional experience.",
        },
    ]
    built = build_markdown_v2(
        [{"page": 3, "blocks": blocks}],
        document_id=11,
    )
    from app.decouple.contracts import ParseArtifact, ParsePage

    page = ParsePage(page=3, markdown=None, blocks=blocks, tables=[], formulas=[], headings=[])
    artifact = ParseArtifact(
        document_id=11,
        parse_artifact_id=26,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        schema_version="parse_artifact.v2",
        mode="text-layer",
        status="ok",
        page_count=1,
        markdown=built["markdown_doc"]["markdown"],
        pages=[page],
        structure={
            "headings": [],
            "tables": [],
            "nodes": built["nodes"],
            "outline": built["outline"],
            "markdown_doc": built["markdown_doc"],
        },
        warnings=[],
        created_at="2026-12-26T00:00:00+00:00",
    )
    return artifact


def test_s02_212_caption_text_survives_parse_evidence_chunk() -> None:
    artifact = _s02_212_artifact()
    nodes = artifact.structure["nodes"]
    caption_node = next(n for n in nodes if "LIZ REPPE" in n["text"])
    # 解析层：无图块、无 Figure 前缀 → 只能按 body/paragraph 表达；关系标 unknown（不猜）
    assert caption_node["node_type"] == "paragraph"
    assert caption_node["caption_of_node_id"] is None
    assert all(n["node_type"] not in ("figure", "caption") for n in nodes)

    evidence = EvidenceBuilder().build(artifact, []).evidence
    ev = next(e for e in evidence if "LIZ REPPE" in e.text)
    assert ev.block_id == "p2_b26"
    assert ev.evidence_key == "ev:11:p2_b26"
    assert ev.heading_path == []

    chunks = _build_chunks(artifact)
    chunk = next(c for c in chunks if "LIZ REPPE" in c.text)
    assert chunk.evidence_key == "ev:11:p2_b26"
    assert chunk.page == 3
    assert chunk.chunk_type == "paragraph"
    # 图注文本未在传递链上丢失（Evidence 与 chunk 均在）
    assert len([c for c in chunks if c.page == 3]) >= 2


def test_s02_212_page_hit_without_caption_chunk_does_not_enter_context() -> None:
    """页命中（同页其它 chunk 入 top8）≠ 图注块入上下文：无关系时打包不会自动扩展。"""
    other_hit = RetrievalHit(
        chunk_key="chk2:11:g2:paragraph:3:27:bb6d9983",
        document_id=11,
        text="What is the best professional advice you’ve received, and how have you applied it in your career?",
        evidence_key="ev:11:p2_b24",
        page=3,
        heading_path=[],
        chunk_type="paragraph",
        chunk_level="paragraph",
        generation="g2",
        chunker_version="weknora-chunker-2.0.0",
    )
    caption_hit = RetrievalHit(
        chunk_key="chk2:11:g2:paragraph:3:31:cea1aed4",
        document_id=11,
        text="LIZ REPPE State Law Librarian Minnesota State Law Library St. Paul, Minnesota",
        evidence_key="ev:11:p2_b26",
        page=3,
        heading_path=[],
        chunk_type="paragraph",
        chunk_level="paragraph",
        generation="g2",
        chunker_version="weknora-chunker-2.0.0",
    )
    result_other = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        items=[other_hit],
        generation="g2",
    )
    items_other = hits_to_ask_items(result_other)
    assert items_other and all("LIZ REPPE" not in text for _, text in items_other)
    result_caption = RetrievalResult(
        requested="auto",
        used="chunk_hybrid_rerank",
        items=[caption_hit],
        generation="g2",
    )
    items_caption = hits_to_ask_items(result_caption)
    assert any("LIZ REPPE" in text for _, text in items_caption)


# ---------------------------------------------------------------------------
# W4.6-2 对接：表题按「同页 + 显式表号」补绑定（legacy 重建节点缺 table_key 场景）
# ---------------------------------------------------------------------------


def _legacy_like_artifact(caption_blocks, table_blocks, *, page=3):
    blocks = list(caption_blocks) + list(table_blocks)
    built = build_markdown_v2([{"page": page, "blocks": blocks}], document_id=3)
    return built["nodes"]


def test_markdown_v2_binds_table_caption_by_page_and_number() -> None:
    nodes = _legacy_like_artifact(
        [
            {"block_id": "p2_b149", "block_type": "caption", "text": "Table E.2: Neutral PAH flux ratios."},
            {"block_id": "p2_b150", "block_type": "body", "text": "Table E.2 shows the flux ratios."},
            {"block_id": "p2_b151", "block_type": "body", "text": "表 E.3 显示了结果。"},
            {"block_id": "p2_b152", "block_type": "caption", "text": "表 E.3 实验结果"},
        ],
        [
            {
                "block_id": "p2_b9001",
                "block_type": "table",
                "text": "| A | B |\n| --- | --- |\n| 1 | 2 |",
                "table_key": "tbl:3:E.2",
            },
            {
                "block_id": "p2_b9002",
                "block_type": "table",
                "text": "| A | B |\n| --- | --- |\n| 3 | 4 |",
                "table_key": "tbl:3:E.3",
            },
        ],
    )
    by_block = {n["block_id"]: n for n in nodes}
    # 唯一匹配（同页 + 显式表号）→ 补 table_key 与 caption_of_node_id
    cap = by_block["p2_b149"]
    assert cap["node_type"] == "caption"
    assert cap["table_key"] == "tbl:3:E.2"
    assert cap["caption_of_node_id"] == by_block["p2_b9001"]["node_id"]
    # 中文表题同页唯一匹配 → 绑定
    cap_cn = by_block["p2_b152"]
    assert cap_cn["table_key"] == "tbl:3:E.3"
    assert cap_cn["caption_of_node_id"] == by_block["p2_b9002"]["node_id"]
    # 正文句子（英文小写 / 中文「显示了」）不误判、不绑定
    assert by_block["p2_b150"]["node_type"] == "paragraph"
    assert by_block["p2_b150"]["table_key"] is None
    assert by_block["p2_b151"]["node_type"] == "paragraph"
    assert by_block["p2_b151"]["table_key"] is None


def test_markdown_v2_does_not_guess_ambiguous_or_other_page_caption() -> None:
    # 同页同号但不同 table_key → 不绑定
    nodes = _legacy_like_artifact(
        [{"block_id": "c1", "block_type": "caption", "text": "Table 1: Results"}],
        [
            {"block_id": "t1", "block_type": "table", "text": "| A |\n| --- |\n| 1 |", "table_key": "tbl:3:1"},
            {"block_id": "t2", "block_type": "table", "text": "| A |\n| --- |\n| 2 |", "table_key": "tbl:3:1:p3:2"},
        ],
    )
    cap = next(n for n in nodes if n["block_id"] == "c1")
    # 两个表键不同（主表/续表）→ 不猜，保持 null
    assert cap["table_key"] is None
    assert cap["caption_of_node_id"] is None

    # 不同页 → 不绑定
    built = build_markdown_v2(
        [
            {"page": 3, "blocks": [{"block_id": "c1", "block_type": "caption", "text": "Table 1: Results"}]},
            {
                "page": 4,
                "blocks": [
                    {"block_id": "t1", "block_type": "table", "text": "| A |\n| --- |\n| 1 |", "table_key": "tbl:3:1"}
                ],
            },
        ],
        document_id=3,
    )
    cap2 = next(n for n in built["nodes"] if n["block_id"] == "c1")
    assert cap2["table_key"] is None
    assert cap2["caption_of_node_id"] is None

    # 同页同号且多个表节点同 table_key（拆表）→ 表键唯一，可补 table_key
    built2 = build_markdown_v2(
        [
            {
                "page": 3,
                "blocks": [
                    {"block_id": "c1", "block_type": "caption", "text": "Table E.2: Results"},
                    {"block_id": "t1", "block_type": "table", "text": "| A |\n| --- |\n| 1 |", "table_key": "tbl:3:E.2"},
                    {"block_id": "t2", "block_type": "table", "text": "| B |\n| --- |\n| 2 |", "table_key": "tbl:3:E.2"},
                ],
            }
        ],
        document_id=3,
    )
    cap3 = next(n for n in built2["nodes"] if n["block_id"] == "c1")
    assert cap3["table_key"] == "tbl:3:E.2"
    assert cap3["caption_of_node_id"] == next(
        n for n in built2["nodes"] if n["block_id"] == "t1"
    )["node_id"]


# ---------------------------------------------------------------------------
# W4.6-2 对接：表头行/header_context 可读但无独立块来源（table_header 保持空）
# ---------------------------------------------------------------------------


def test_table_header_rows_exist_only_in_table_object_and_chunk_context() -> None:
    artifact = build_table_relations_artifact()
    tables = extract_tables(artifact)
    table1 = next(t for t in tables if t.table_key == "tbl:3003:1")
    assert table1.header_rows == [["Method", "Score"]]
    # 表头不是独立节点/证据块（无独立 source_id 可引用）
    nodes = artifact.structure["nodes"]
    assert all(n["node_type"] != "table_header" for n in nodes)
    evidence = EvidenceBuilder().build(artifact, tables).evidence
    assert all(ev.text.strip() != "Method Score" for ev in evidence)
    chunks = _build_chunks(artifact)
    table_chunks = [c for c in chunks if c.chunk_type == "table"]
    assert table_chunks
    assert any(
        c.table_key == "tbl:3003:1"
        and (c.header_context or "").strip()
        and c.text.startswith(c.header_context.strip())
        for c in table_chunks
    )
