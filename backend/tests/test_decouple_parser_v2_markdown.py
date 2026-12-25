"""C-W1-1：结构化 Markdown v2 + 可追溯结构节点 + 保护区（契约 §1）。

全部纯函数测试，不调模型、不写数据库。覆盖：
- node_id 稳定；anchor 写入 Markdown；anchors 对齐；
- char_start/char_end 切片 == 节点 markdown；保护区偏移切片 == region.text；
- 公式/代码不被改写（原文进入节点 markdown 与保护区）；
- 无标题不造层级；title 不进 heading_path；标题栈出栈正确；
- 表格保护区带 table_key（缺失时 warning、不编造）；
- 行内公式/链接/裸 URL/HTML 表格识别；货币美元不误判；
- 挂接到 ParseArtifact（共享字段未落地时降级写 structure，不报错）。
"""

from __future__ import annotations

from app.decouple.contracts import Document, ParseArtifact, ParsePage
from app.decouple.parsers.markdown_v2 import (
    MARKDOWN_DOC_SCHEMA_VERSION,
    attach_markdown_v2,
    build_markdown_v2,
    build_outline,
    scan_protected_regions,
)

DOC_ID = 7


def _pages() -> list[dict]:
    return [
        {
            "page": 1,
            "blocks": [
                {
                    "block_type": "title",
                    "text": "Chiral Dynamics",
                    "block_id": "t1",
                    "bbox": [10, 20, 300, 40],
                },
                {"block_type": "heading", "text": "1. Introduction", "block_id": "h1"},
                {
                    "block_type": "body",
                    "text": "Energy is $E=mc^2$ per [paper](https://x.org/p) ok.",
                    "block_id": "b1",
                    "bbox": [1, 2, 3, 4],
                },
                {"block_type": "heading", "text": "1.1 Background", "block_id": "h2"},
                {
                    "block_type": "body",
                    "text": "See https://example.org/a for details.",
                    "block_id": "b2",
                },
                {"block_type": "heading", "text": "2. Methods", "block_id": "h3"},
                {
                    "block_type": "body",
                    "text": "Plain paragraph after section 2.",
                    "block_id": "b3",
                },
            ],
        },
        {
            "page": 2,
            "blocks": [
                {
                    "block_type": "formula",
                    "text": "x=1",
                    "latex": "\\alpha + \\beta",
                    "block_id": "f1",
                },
                {
                    "block_type": "table",
                    "text": "draft",
                    "markdown": "| a | b |\n| --- | --- |\n| 1 | 2 |",
                    "block_id": "tb1",
                    "table_key": "tbl:7:2",
                },
            ],
        },
    ]


# ---------------------------------------------------------------------------
# 节点 / 锚点 / 偏移
# ---------------------------------------------------------------------------


def test_node_ids_stable_and_anchors_written() -> None:
    first = build_markdown_v2(_pages(), document_id=DOC_ID)
    second = build_markdown_v2(_pages(), document_id=DOC_ID)
    ids_a = [n["node_id"] for n in first["nodes"]]
    ids_b = [n["node_id"] for n in second["nodes"]]
    assert ids_a == ids_b
    assert ids_a[0] == "n:7:p1:1"
    assert ids_a[-1] == "n:7:p2:2"
    md = first["markdown_doc"]["markdown"]
    assert md == second["markdown_doc"]["markdown"]
    for node in first["nodes"]:
        assert node["anchor"] == node["node_id"]
        assert f'<a id="{node["anchor"]}"></a>' in md
    assert first["markdown_doc"]["node_count"] == len(first["nodes"])
    assert first["markdown_doc"]["schema_version"] == MARKDOWN_DOC_SCHEMA_VERSION
    assert first["markdown_doc"]["schema_version"] == "markdown.v2"


def test_char_offsets_slice_equals_node_markdown() -> None:
    result = build_markdown_v2(_pages(), document_id=DOC_ID)
    md = result["markdown_doc"]["markdown"]
    for node in result["nodes"]:
        assert node["char_start"] is not None
        assert node["char_end"] is not None
        assert md[node["char_start"] : node["char_end"]] == node["markdown"]
        # 锚点紧邻节点开头（在 char_start 之前）
        prefix = md[: node["char_start"]]
        assert prefix.rstrip("\n").endswith(f'<a id="{node["anchor"]}"></a>')
    anchors = result["markdown_doc"]["anchors"]
    assert [a["node_id"] for a in anchors] == [n["node_id"] for n in result["nodes"]]
    for anchor, node in zip(anchors, result["nodes"], strict=True):
        assert anchor["char_start"] == node["char_start"]
        assert anchor["char_end"] == node["char_end"]
        assert anchor["page"] == node["page"]


def test_protected_region_offsets_match_text() -> None:
    result = build_markdown_v2(_pages(), document_id=DOC_ID)
    md = result["markdown_doc"]["markdown"]
    regions = result["markdown_doc"]["protected_regions"]
    assert regions
    for region in regions:
        assert md[region["start"] : region["end"]] == region["text"]
        assert region["region_id"].startswith(f"pr:{region['node_id']}:")
        assert region["text"]
    by_node = {}
    for region in regions:
        by_node.setdefault(region["node_id"], []).append(region)
    n3 = by_node["n:7:p1:3"]
    assert [r["kind"] for r in n3] == ["formula", "link"]
    assert all(r["inline"] for r in n3)
    assert n3[0]["text"] == "$E=mc^2$"
    assert n3[1]["text"] == "[paper](https://x.org/p)"
    # 裸 URL
    n5 = by_node["n:7:p1:5"]
    assert [r["kind"] for r in n5] == ["link"]
    assert n5[0]["text"] == "https://example.org/a"
    # 公式块 / 表格块
    assert by_node["n:7:p2:1"][0]["kind"] == "formula"
    assert by_node["n:7:p2:1"][0]["text"] == "$$\\alpha + \\beta$$"
    table_region = by_node["n:7:p2:2"][0]
    assert table_region["kind"] == "table"
    assert table_region["inline"] is False
    assert table_region["table_key"] == "tbl:7:2"
    # 节点 protected_kinds 汇总
    node_by_id = {n["node_id"]: n for n in result["nodes"]}
    assert node_by_id["n:7:p1:3"]["protected_kinds"] == ["formula", "link"]
    assert node_by_id["n:7:p2:2"]["protected_kinds"] == ["table"]
    assert node_by_id["n:7:p1:1"]["protected_kinds"] == []


# ---------------------------------------------------------------------------
# 公式 / 代码原样保护
# ---------------------------------------------------------------------------


def test_formula_and_code_not_rewritten() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {
                    "block_type": "body",
                    "text": "Before $$\\int_0^1 f(x)\\,dx$$ after.",
                },
                {
                    "block_type": "body",
                    "text": "Run `a = b + 1` then done.",
                },
                {"block_type": "code", "text": "def f(x):\n    return x * 2"},
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    md = result["markdown_doc"]["markdown"]
    assert "$$\\int_0^1 f(x)\\,dx$$" in md
    assert "`a = b + 1`" in md
    assert "def f(x):\n    return x * 2" in md
    kinds = [r["kind"] for r in result["markdown_doc"]["protected_regions"]]
    assert kinds.count("formula") == 1
    assert kinds.count("code") == 2
    display = [
        r
        for r in result["markdown_doc"]["protected_regions"]
        if r["kind"] == "formula"
    ][0]
    assert display["inline"] is False
    assert display["text"] == "$$\\int_0^1 f(x)\\,dx$$"
    # 代码块节点带 fenced 围栏且原文未被折叠
    code_node = [
        n for n in result["nodes"] if n["node_type"] == "code"
    ][0]
    assert code_node["markdown"] == "```\ndef f(x):\n    return x * 2\n```"


def test_latex_forms_and_currency_not_misdetected() -> None:
    text = (
        "Display \\[E=mc^2\\] and \\begin{align}a&=b\\\\c&=d\\end{align}. "
        "Price is $5 and $10, so not math. Inline $x$ yes."
    )
    regions = scan_protected_regions(text)
    kinds = [(r["kind"], r["inline"], text[r["start"] : r["end"]]) for r in regions]
    assert ("formula", False, "\\[E=mc^2\\]") in kinds
    assert ("formula", False, "\\begin{align}a&=b\\\\c&=d\\end{align}") in kinds
    assert ("formula", True, "$x$") in kinds
    assert not any("$5" in item[2] for item in kinds)


def test_html_table_and_missing_table_key_warns() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {
                    "block_type": "table",
                    "text": "",
                    "markdown": (
                        '<table><tr><th colspan="2">T</th></tr>'
                        "<tr><td>1</td><td>2</td></tr></table>"
                    ),
                }
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    region = result["markdown_doc"]["protected_regions"][0]
    assert region["kind"] == "table"
    assert region["table_key"] is None  # 不编造
    assert any(
        w.startswith("table_region_without_table_key") for w in result["warnings"]
    )


# ---------------------------------------------------------------------------
# 标题层级 / 面包屑
# ---------------------------------------------------------------------------


def test_title_not_in_heading_path_and_no_fake_levels() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {"block_type": "title", "text": "Doc Title"},
                {"block_type": "body", "text": "Intro paragraph."},
                {"block_type": "heading", "text": "1 Intro"},
                {"block_type": "heading", "text": "1.1 Scope"},
                {"block_type": "body", "text": "Body A."},
                {"block_type": "heading", "text": "2 Method"},
                {"block_type": "body", "text": "Body B."},
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    nodes = result["nodes"]
    assert nodes[0]["node_type"] == "title"
    assert nodes[0]["level"] == 1
    assert nodes[0]["heading_path"] == []
    assert nodes[0]["parent_node_id"] is None
    assert nodes[1]["heading_path"] == []  # 题名不进章节栈
    assert nodes[1]["parent_node_id"] is None
    assert nodes[2]["node_type"] == "heading"
    assert nodes[2]["level"] == 2
    assert nodes[2]["heading_path"] == ["1 Intro"]
    assert nodes[3]["level"] == 3
    assert nodes[3]["heading_path"] == ["1 Intro", "1.1 Scope"]
    assert nodes[4]["parent_node_id"] == nodes[3]["node_id"]
    assert nodes[5]["level"] == 2
    assert nodes[5]["heading_path"] == ["2 Method"]
    assert nodes[6]["heading_path"] == ["2 Method"]
    assert "Doc Title" not in " > ".join(nodes[6]["heading_path"])


def test_no_headings_keeps_empty_heading_path() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {"block_type": "body", "text": "just a paragraph"},
                {"block_type": "body", "text": "another paragraph"},
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    assert [n["node_type"] for n in result["nodes"]] == ["paragraph", "paragraph"]
    assert all(n["heading_path"] == [] for n in result["nodes"])
    assert all(n["level"] == 0 for n in result["nodes"])
    assert all(n["parent_node_id"] is None for n in result["nodes"])
    # 无标题时不会凭空生成 heading 节点
    assert not any(n["node_type"] == "heading" for n in result["nodes"])


def test_outline_tree_derived_from_nodes() -> None:
    result = build_markdown_v2(_pages(), document_id=DOC_ID)
    outline = result["outline"]
    assert outline == build_outline(result["nodes"])
    ids = [root["node_id"] for root in outline]
    # title 不进栈 → 两个一级章节都是根；title 自身也是根
    assert ids == ["n:7:p1:1", "n:7:p1:2", "n:7:p1:6"]
    intro = outline[1]
    assert intro["text"] == "1. Introduction"
    child_ids = [c["node_id"] for c in intro["children"]]
    assert "n:7:p1:4" in child_ids  # 1.1 Background 挂在 1. Introduction 之下


# ---------------------------------------------------------------------------
# 定位字段 / 降级
# ---------------------------------------------------------------------------


def test_missing_locator_fields_are_null() -> None:
    pages = [
        {
            "page": 3,
            "blocks": [
                {"block_type": "body", "text": "no bbox block"},
                {"block_type": "body", "text": "bad bbox", "bbox": ["x", 1, 2, 3]},
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    for node in result["nodes"]:
        assert node["bbox"] is None
        assert node["page"] == 3
        assert node["table_key"] is None
        assert node["evidence_key"] is None


def test_build_skips_empty_blocks_and_marks_code_protection() -> None:
    pages = [
        {
            "page": 1,
            "blocks": [
                {"block_type": "body", "text": "   "},
                {"block_type": "body", "text": "real text"},
            ],
        }
    ]
    result = build_markdown_v2(pages, document_id=DOC_ID)
    assert len(result["nodes"]) == 1
    assert result["nodes"][0]["node_id"] == "n:7:p1:1"


def test_attach_markdown_v2_to_artifact() -> None:
    artifact = ParseArtifact(
        document_id=DOC_ID,
        parser="pymupdf",
        markdown="old markdown",
        pages=[
            ParsePage(
                page=1,
                markdown="# t",
                blocks=[
                    {"block_type": "title", "text": "T", "block_id": "t1"},
                    {"block_type": "body", "text": "Body $x$", "block_id": "b1"},
                ],
            )
        ],
        structure={"tables": []},
    )
    result = attach_markdown_v2(artifact)
    md_doc = result["markdown_doc"]
    if hasattr(artifact, "markdown_doc"):
        assert artifact.markdown_doc == md_doc
    assert artifact.structure["nodes"] == result["nodes"]
    assert artifact.structure["outline"] == result["outline"]
    assert artifact.structure["markdown_doc"] == md_doc
    assert artifact.markdown == md_doc["markdown"]
    if hasattr(artifact, "parser_supports"):
        # A-W1-0 落地后优先写顶层 parser_supports（契约 §1.1）
        assert "markdown_v2" in artifact.parser_supports
    else:
        assert "markdown_v2" in artifact.structure["parser_supports"]
    # 页级 markdown 保持 v1 视图不动
    assert artifact.pages[0].markdown == "# t"


def test_document_roundtrip_without_pages() -> None:
    result = build_markdown_v2([], document_id=DOC_ID)
    assert result["nodes"] == []
    assert result["markdown_doc"]["markdown"] == ""
    assert result["markdown_doc"]["node_count"] == 0
    assert result["markdown_doc"]["protected_regions"] == []
    # Document 仅用于确保契约类型未变
    doc = Document(document_id=DOC_ID, user_id=1, filename="a.pdf")
    assert doc.document_id == DOC_ID


def test_stage1_markdown_v2_is_explicit_opt_in() -> None:
    from app.decouple.contracts import ParseOptions
    from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1

    payload = {
        "status": "ok",
        "source": {"mode": "text-layer", "sha256": "abc"},
        "pages": [
            {
                "page": 1,
                "width": 100,
                "height": 200,
                "blocks": [
                    {
                        "block_id": "b1",
                        "text": "Hello $x$ world",
                        "bbox": [0, 0, 10, 10],
                        "block_type": "body",
                    }
                ],
            }
        ],
    }
    doc = Document(document_id=DOC_ID, user_id=1, filename="a.pdf")
    v1 = build_artifact_from_stage1(
        doc, payload, parser="pymupdf", parser_version="1", engine="pymupdf"
    )
    assert "nodes" not in (v1.structure or {})
    v2 = build_artifact_from_stage1(
        doc,
        payload,
        parser="pymupdf",
        parser_version="1",
        engine="pymupdf",
        options=ParseOptions(extra={"markdown_v2": True}),
    )
    assert v2.structure["nodes"]
    assert v2.markdown == v2.structure["markdown_doc"]["markdown"]
    assert v2.structure["markdown_doc"]["protected_regions"][0]["kind"] == "formula"
