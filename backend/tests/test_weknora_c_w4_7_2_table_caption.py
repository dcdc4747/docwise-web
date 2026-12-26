"""C-W4.7-2：表题变体识别、同页多表绑定与误绑防护。"""

# ruff: noqa: E501 - 测试内联 payload / 长断言字符串

from __future__ import annotations

from app.decouple.contracts import Document, ParseOptions
from app.decouple.parsers import extract_tables
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.decouple.parsers.table_extractor import (
    bind_table_captions,
    looks_like_table_caption,
    parse_table_caption_info,
)


def _blk(bid, text, y0, y1, btype="body", page=1):
    return {
        "block_id": bid,
        "text": text,
        "block_type": btype,
        "bbox": [60.0, y0, 400.0, y1],
        "page": page,
    }


def _tbl(y0, y1, page=1):
    return {"bbox": [60.0, y0, 400.0, y1], "page": page}


def test_parse_table_caption_variants_dot_colon_appendix_and_chinese():
    cases = {
        "Table 1. Quantitative comparison on 1,000 images.": "1",
        "Table 2: Ablation study": "2",
        "Table A.1: GOALS sample properties.": "A.1",
        "Table E.5: Neutral PAH flux ratios for log U = 3.00.": "E.5",
        "Table E.5. Neutral PAH flux ratios": "E.5",
        "Tab. 3 (continued): Results": "3",
        "表1 实验结果": "1",
        "表 1：实验结果": "1",
        "表A.1 样本性质": "A.1",
        "Table 1.5 Results": "1.5",
    }
    for text, expected in cases.items():
        info = parse_table_caption_info(text)
        assert info is not None, text
        assert info["table_id"] == expected, text
        assert looks_like_table_caption(text) is True


def test_table_caption_rejects_body_sentences_and_figures():
    rejects = [
        "Table 1 shows the results of our experiment.",
        "Table 2 presents ablation results.",
        "Table 1 of the paper is about runtime.",
        "表 1 显示了实验结果。",
        "表 2 给出了不同方法的对比。",
        "Figure 1: curve",
        "Fig. 5: distribution",
        "This is a body paragraph.",
        "Table 1.5.2 nested",
    ]
    for text in rejects:
        assert parse_table_caption_info(text) is None, text
        assert looks_like_table_caption(text, from_body=True) is False, text


def test_bind_same_page_multiple_tables_in_y_order_with_body_captions():
    blocks = [
        _blk("c1", "Table E.5: Neutral PAH flux ratios for log U = 3.00.", 55.6, 65.9),
        _blk("c2", "Table E.6: Neutral PAH flux ratios for log U = 4.00.", 201.7, 212.0),
        _blk("c3", "Table E.7: Neutral PAH flux ratios for log U = 5.00.", 347.8, 358.0),
        _blk("c4", "Table E.8: Neutral PAH flux ratios for log U = 6.00.", 493.8, 504.1),
    ]
    tables = [_tbl(79.6, 188.7), _tbl(225.7, 334.7), _tbl(371.7, 480.8), _tbl(517.8, 626.8)]
    bindings = bind_table_captions(blocks, tables)
    assert [b["table_number"] for b in bindings] == ["E.5", "E.6", "E.7", "E.8"]
    assert [b["caption_block_id"] for b in bindings] == ["c1", "c2", "c3", "c4"]
    assert all(b["caption"].startswith("Table E.") for b in bindings)


def test_bind_skips_caption_without_table_and_does_not_steal_next_table():
    # D4 场景：Table 2 表题存在但无表体；Table 3 表题紧邻 Table 3 表体
    blocks = [
        _blk("c1", "Table 1. Quantitative comparison on 1,000 images.", 78.6, 97.8),
        _blk("c2", "Table 2. Ablation study of the Stage II model.", 229.5, 268.6),
        _blk("c3", "Table 3. Ablation study of the Stage III distillation.", 389.5, 428.7),
    ]
    tables = [_tbl(113.9, 211.5), _tbl(444.8, 505.1)]
    bindings = bind_table_captions(blocks, tables)
    assert bindings[0]["table_number"] == "1"
    assert bindings[0]["caption_block_id"] == "c1"
    assert bindings[1]["table_number"] == "3"
    assert bindings[1]["caption_block_id"] == "c3"


def test_bind_guard_rejects_body_sentence_and_other_page():
    blocks = [
        _blk("b1", "Table 1 shows the results of our experiment.", 100.0, 115.0),
        _blk("b2", "表 2 显示了不同方法的对比。", 300.0, 315.0),
        _blk("c_other_page", "Table 3: Other page caption", 100.0, 115.0, page=2),
    ]
    tables = [_tbl(140.0, 220.0, page=1), _tbl(340.0, 420.0, page=1), _tbl(140.0, 220.0, page=1)]
    bindings = bind_table_captions(blocks, tables)
    assert bindings == [None, None, None]


def test_stage1_adapter_body_caption_becomes_caption_and_binds_table():
    result = {
        "status": "ok",
        "engine": "pymupdf",
        "mode": "text-layer",
        "pages": [
            {
                "page": 1,
                "width": 600.0,
                "height": 800.0,
                "blocks": [
                    {
                        "block_id": "p0_b0",
                        "block_type": "body",
                        "text": "Table 1. Quantitative comparison",
                        "bbox": [60.0, 78.0, 400.0, 98.0],
                    },
                    {
                        "block_id": "p0_b1",
                        "block_type": "body",
                        "text": "Body paragraph after table.",
                        "bbox": [60.0, 220.0, 400.0, 240.0],
                    },
                ],
                "tables": [
                    {
                        "table_id": "p0_t0",
                        "bbox": [60.0, 113.0, 500.0, 211.0],
                        "header_rows": [["Method", "PSNR"]],
                        "rows": [["Ours", "26.94"]],
                        "n_rows": 1,
                        "n_cols": 2,
                    }
                ],
                "formulas": [],
            }
        ],
        "warnings": [],
        "source": {"sha256": "a" * 64, "mode": "text-layer"},
    }
    artifact = build_artifact_from_stage1(
        Document(document_id=4, user_id=1, filename="d4.pdf"),
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True, "table_v2": True}),
    )
    assert artifact.status == "ok"
    tables = extract_tables(artifact)
    assert len(tables) == 1
    table = tables[0]
    assert table.table_number == "1"
    assert table.caption and table.caption.startswith("Table 1.")
    assert table.table_key == "tbl:4:1"
    blocks = artifact.pages[0].blocks
    caption_blocks = [b for b in blocks if b["block_type"] == "caption"]
    assert [b["block_id"] for b in caption_blocks] == ["p0_b0"]
    assert caption_blocks[0]["table_key"] == "tbl:4:1"
    table_blocks = [b for b in blocks if b["block_type"] == "table"]
    assert table_blocks and table_blocks[0]["table_number"] == "1"
    assert table_blocks[0]["caption"].startswith("Table 1.")
    # 正文段落不误升格
    body_ids = [b["block_id"] for b in blocks if b["block_type"] == "body"]
    assert "p0_b1" in body_ids
