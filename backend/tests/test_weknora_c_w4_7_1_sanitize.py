"""C-W4.7-1：代理字符 / 控制符清洗回归（结构化解析输出与 JSON 落盘前）。"""

# ruff: noqa: E501 - 测试内联 payload / 长断言字符串

from __future__ import annotations

import json

from app.decouple.contracts import Document, ParseOptions
from app.decouple.parsers.stage1_adapter import build_artifact_from_stage1
from app.services import structured_parser as sp


def _bad_chars(text: str) -> list[str]:
    out = []
    for ch in text:
        code = ord(ch)
        if 0xD800 <= code <= 0xDFFF:
            out.append(hex(code))
        elif (code < 0x20 and ch not in "\n\t\r") or code == 0x7F:
            out.append(hex(code))
    return out


def test_sanitize_text_cleans_invalid_keeps_valid_multilingual():
    raw = "A\x00B\x01C\x7f 中文 τκΦΩ x² −1\n\tEJK"
    clean = sp.sanitize_text(raw)
    assert "\x00" not in clean and "\x01" not in clean and "\x7f" not in clean
    assert clean == "ABC 中文 τκΦΩ x² −1\n\tEJK"
    # 孤立代理字符 → U+FFFD，不删除占位
    sur = "DINOv2 \ud835\ud835 x"
    cleaned = sp.sanitize_text(sur)
    assert "\ufffd" in cleaned
    assert "DINOv2" in cleaned and "x" in cleaned
    assert sp.sanitize_text(None) == ""


def test_sanitize_value_recursive():
    value = {
        "text": "a\x00b",
        "rows": [["x\ud835y", None]],
        "latex": "τ\x01",
    }
    out = sp.sanitize_value(value)
    assert out["text"] == "ab"
    assert out["latex"] == "τ"
    assert out["rows"][0][0] == "x\ufffdy"
    assert out["rows"][0][1] is None


def test_normalize_pymupdf_formula_text_has_no_controls_or_surrogates():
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
                        "text": "=\x00⟨ζX⟩(τ), ⟨ζY⟩(τ)\x01,(3)",
                        "layout": {"x0": 100.0, "y0": 100.0, "x1": 300.0, "y1": 120.0, "unit_h": 10.0},
                        "spans": [
                            {
                                "text": "=\x00⟨ζX⟩(τ)\x01",
                                "font": "CMSY10",
                                "size": 10.0,
                                "flags": 6,
                                "bbox": [100.0, 90.0, 300.0, 100.0],
                                "origin_y": 100.0,
                            }
                        ],
                    },
                    {
                        "block_id": "p0_b1",
                        "text": "DINOv2 \ud835\ud835\ud835 图",
                        "layout": {"x0": 100.0, "y0": 140.0, "x1": 300.0, "y1": 160.0, "unit_h": 10.0},
                        "spans": [
                            {
                                "text": "DINOv2 \ud835\ud835\ud835 图",
                                "font": "CMR10",
                                "size": 10.0,
                                "flags": 4,
                                "bbox": [100.0, 130.0, 300.0, 140.0],
                                "origin_y": 140.0,
                            }
                        ],
                    },
                ],
            }
        ],
    }
    pages, _warnings = sp._normalize_pymupdf(payload, None, extract_tables=False)
    page = pages[0]
    assert len(page["formulas"]) == 1
    formula = page["formulas"][0]
    assert _bad_chars(formula["text"]) == []
    assert _bad_chars(formula["latex"]) == []
    assert formula["text"] == "=⟨ζX⟩(τ), ⟨ζY⟩(τ),(3)"
    body = next(b for b in page["blocks"] if b["block_id"] == "p0_b1")
    assert _bad_chars(body["text"]) == []
    assert "\ufffd" in body["text"] and "图" in body["text"]
    # 整个结果可安全 UTF-8 编码落 JSON
    encoded = json.dumps(sp.sanitize_value(pages), ensure_ascii=False).encode("utf-8")
    assert encoded


def test_stage1_adapter_and_markdown_v2_output_safe_json():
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
                        "text": "正文\x00含代理\ud835字符 τ",
                        "markdown": "正文\x00含代理\ud835字符 τ",
                        "bbox": [50.0, 60.0, 500.0, 80.0],
                    }
                ],
                "tables": [
                    {
                        "table_id": "p0_t0",
                        "bbox": [50.0, 100.0, 500.0, 160.0],
                        "raw_rows": [
                            ["Method", "Score"],
                            ["A\ud835", "0.9\x01"],
                        ],
                        "header_names": ["Method", "Score"],
                        "header_external": False,
                    }
                ],
                "formulas": [],
            }
        ],
        "warnings": [],
        "source": {"sha256": "a" * 64, "mode": "text-layer"},
    }
    artifact = build_artifact_from_stage1(
        Document(document_id=1, user_id=1, filename="sanitize.pdf"),
        result,
        parser="pymupdf",
        parser_version="pymupdf-parser-1.0.0",
        engine="pymupdf",
        options=ParseOptions(markdown=True, extra={"markdown_v2": True, "table_v2": True}),
    )
    assert artifact.status == "ok"
    dumped = json.dumps(artifact.to_dict(), ensure_ascii=False)
    dumped.encode("utf-8")  # 不抛 UnicodeEncodeError
    page = artifact.pages[0]
    for block in page.blocks:
        assert _bad_chars(str(block.get("text") or "")) == []
        assert _bad_chars(str(block.get("markdown") or "")) == []
    md_doc = (artifact.structure or {}).get("markdown_doc") or {}
    assert _bad_chars(str(md_doc.get("markdown") or "")) == []
    for node in (artifact.structure or {}).get("nodes") or []:
        assert _bad_chars(str(node.get("text") or "")) == []
        assert _bad_chars(str(node.get("markdown") or "")) == []
    # 有效中文/希腊字母保留
    assert "正文" in page.blocks[0]["text"]
    assert "τ" in page.blocks[0]["text"]
    # 表格单元代理/控制符清洗
    table_text = json.dumps(artifact.to_dict(), ensure_ascii=False)
    assert "\x01" not in table_text
