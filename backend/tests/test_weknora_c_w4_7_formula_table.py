"""C-W4.7：公式保真（span → LaTeX）与无框线文字表格重建。"""

# ruff: noqa: E501 - 测试内联 payload / 长断言字符串

from __future__ import annotations

from app.decouple.contracts import Document, ParseOptions
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.services import structured_parser as sp


def _span(text, font="CMR10", size=10.0, flags=4, y=100.0, x=50.0):
    return {
        "text": text,
        "font": font,
        "size": size,
        "flags": flags,
        "bbox": [x, y - size, x + max(len(text), 1) * size * 0.5, y],
        "origin_y": y,
    }


def test_math_text_maps_greek_minus_superscript_and_strips_controls():
    out = sp._math_text("𝐸−1, τ ≥ 0, x², \x00y")
    assert "E-1" in out
    assert r"\tau" in out
    assert r"\ge" in out
    assert "^{2}" in out
    assert "\x00" not in out


def test_spans_to_latex_preserves_sup_sub_and_greek():
    spans = [
        _span("τ", font="CMMI10", size=10.0, flags=6, y=100.0, x=50.0),
        _span(":=", font="CMSY10", size=10.0, flags=6, y=100.0, x=58.0),
        _span("E", font="CMMI10", size=10.0, flags=6, y=100.0, x=70.0),
        _span("JK", font="CMMI7", size=7.0, flags=6, y=102.5, x=76.0),
        _span("2", font="CMR7", size=7.0, flags=7, y=96.0, x=86.0),
    ]
    latex = sp._spans_to_latex(spans)
    assert r"\tau" in latex
    assert "_{JK}" in latex
    assert "^{2}" in latex
    assert ":=" in latex


def test_normalize_pymupdf_emits_formula_with_latex_raw_text_bbox():
    payload = {
        "mode": "text-layer",
        "pages": [
            {
                "page": 1,
                "width": 600.0,
                "height": 800.0,
                "blocks": [
                    {
                        "block_id": "p0_b0",
                        "text": "We describe molecular rotation by the orientation.",
                        "layout": {"x0": 50.0, "y0": 80.0, "x1": 300.0, "y1": 92.0, "unit_h": 10.0},
                        "spans": [
                            _span("We describe molecular rotation by the orientation.", y=90.0)
                        ],
                    },
                    {
                        "block_id": "p0_b1",
                        "text": "EJK = J(J+1)+(A/B-1)K2, τ := Bt/ℏ",
                        "layout": {"x0": 120.0, "y0": 140.0, "x1": 360.0, "y1": 160.0, "unit_h": 10.0},
                        "spans": [
                            _span("E", font="CMMI10", size=10.0, flags=6, y=155.0, x=120.0),
                            _span("JK", font="CMMI7", size=7.0, flags=6, y=157.0, x=127.0),
                            _span(" = J(J+1)+(A/B-1)K", font="CMMI10", size=10.0, flags=6, y=155.0, x=140.0),
                            _span("2", font="CMR7", size=7.0, flags=7, y=151.0, x=300.0),
                            _span(", ", font="CMMI10", size=10.0, flags=6, y=155.0, x=310.0),
                            _span("τ", font="CMMI10", size=10.0, flags=6, y=155.0, x=320.0),
                            _span(" := Bt/ℏ", font="CMSY10", size=10.0, flags=6, y=155.0, x=330.0),
                        ],
                    },
                ],
            }
        ],
    }
    pages, warnings = sp._normalize_pymupdf(payload, None, extract_tables=False)
    assert pages
    page = pages[0]
    assert [b["block_id"] for b in page["blocks"]] == ["p0_b0"]
    assert len(page["formulas"]) == 1
    formula = page["formulas"][0]
    assert formula["block_id"] == "p0_b1"
    assert formula["text"] == "EJK = J(J+1)+(A/B-1)K2, τ := Bt/ℏ"
    assert r"\tau" in formula["latex"]
    assert "^{2}" in formula["latex"]
    assert formula["bbox"] == [120.0, 140.0, 360.0, 160.0]

    result = {
        "status": "ok",
        "engine": "pymupdf",
        "mode": "text-layer",
        "pages": pages,
        "warnings": warnings,
        "source": {"sha256": "a" * 64, "mode": "text-layer"},
    }
    artifact = build_artifact_from_stage1(
        Document(document_id=1, user_id=1, filename="formula.pdf"),
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True}),
    )
    blocks = artifact.pages[0].blocks
    formula_blocks = [b for b in blocks if b.get("block_type") == "formula"]
    assert len(formula_blocks) == 1
    assert formula_blocks[0]["text"] == formula["text"]  # 原始文本保留
    assert formula_blocks[0]["latex"] == formula["latex"]  # LaTeX 保留
    assert formula_blocks[0]["bbox"] == formula["bbox"]  # 位置保留
    nodes = [n for n in (artifact.structure or {}).get("nodes", []) if n["node_type"] == "formula"]
    assert len(nodes) == 1
    assert nodes[0]["page"] == 1
    assert nodes[0]["bbox"] == formula["bbox"]
    assert formula["latex"] in nodes[0]["markdown"]


def test_raw_table_usable_rejects_degenerate_lines_grid():
    degenerate = {
        "raw_rows": [
            ["MaterialAnything 15.25 16.67", "", "", "", ""],
            ["x", "x", "x", "x", "x"],
        ]
    }
    assert sp._raw_table_usable(degenerate) is False
    good = {
        "raw_rows": [
            ["Method", "PSNR", "SSIM"],
            ["A", "15.25", "75.40"],
            ["B", "23.38", "83.28"],
        ]
    }
    assert sp._raw_table_usable(good) is True


def test_reconstruct_text_tables_from_words_rows_columns_and_neighbor_filter():
    # 左栏表格：3 列（名称 + 两个数值），右侧同 y 的邻栏正文应被排除
    words = []
    rows = [
        (100.0, ["Method", "PSNR", "SSIM"]),
        (112.0, ["A", "15.25", "75.40"]),
        (124.0, ["B", "23.38", "83.28"]),
    ]
    xs = [50.0, 130.0, 180.0]
    for y, cells in rows:
        for x, cell in zip(xs, cells):
            words.append([x, y, x + 6.0 * len(cell), y + 8.0, cell])
        words.append([330.0, y, 420.0, y + 8.0, "right column prose text."])
    tables = sp._reconstruct_text_tables(words, 800.0)
    assert len(tables) == 1
    raw = tables[0]["raw_rows"]
    assert raw[0][:3] == ["Method", "PSNR", "SSIM"]
    assert raw[1][:3] == ["A", "15.25", "75.40"]
    assert raw[2][:3] == ["B", "23.38", "83.28"]
    assert all("right column" not in " ".join(r) for r in raw)


def test_detect_table_header_rows_supports_multi_row_header():
    grid = [
        ["PSNR↑", "PSNR↑", "SSIM(%)↑"],
        ["Method", "Method", "Method"],
        ["A", "15.25", "75.40"],
        ["B", "23.38", "83.28"],
    ]
    header, rows = sp.detect_table_header_rows(grid)
    assert header == grid[:2]
    assert rows == grid[2:]
