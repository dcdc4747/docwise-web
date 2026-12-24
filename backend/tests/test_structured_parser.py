"""阶段1 / C1 测试：可选结构化解析（契约 §5）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.services import structured_parser as sp


def _pdf(tmp_path: Path) -> Path:
    path = tmp_path / "sample.pdf"
    path.write_bytes(b"%PDF-1.4 fake")
    return path


def _pymupdf_payload(pages):
    out = []
    for page_no, texts in pages:
        blocks = []
        for idx, text in enumerate(texts):
            blocks.append(
                {
                    "block_id": f"p{page_no - 1}_b{idx}",
                    "text": text,
                    "layout": {
                        "unit_h": 10.0,
                        "bold": 0.0,
                        "x0": 40.0,
                        "y0": 80.0 + idx * 20,
                        "x1": 500.0,
                        "y1": 95.0 + idx * 20,
                        "page_h": 842.0,
                    },
                    "bbox": [40.0, 80.0 + idx * 20, 500.0, 95.0 + idx * 20],
                }
            )
        out.append(
            {"page": page_no, "width": 595.0, "height": 842.0, "blocks": blocks}
        )
    return {
        "engine": "pymupdf",
        "version": "1.25.2",
        "mode": "text-layer",
        "pages": out,
        "errors": {},
        "elapsed_ms": 12,
        "peak_rss_mb": 40.0,
    }


def _structured_payload(engine, pages):
    return {
        "engine": engine,
        "version": "2.159.2" if engine == "docling" else "4.5.0",
        "mode": "structured",
        "pages": pages,
        "errors": {},
        "elapsed_ms": 100,
        "peak_rss_mb": 900.0,
    }


def _text_block(text, kind="text", label="text", raw_index=0):
    return {
        "raw_index": raw_index,
        "label": label,
        "kind": kind,
        "text": text,
        "bbox": [40.0, 80.0, 500.0, 100.0],
        "captions": [],
        "table": None,
        "formula": None,
    }


def _table_block(rows, raw_index=1):
    md = "\n".join("| " + " | ".join(r) + " |" for r in rows)
    return {
        "raw_index": raw_index,
        "label": "table",
        "kind": "table",
        "text": md,
        "bbox": [40.0, 200.0, 500.0, 400.0],
        "captions": [],
        "table": {
            "n_rows": len(rows),
            "n_cols": max((len(r) for r in rows), default=0),
            "rows": rows,
            "cells": [],
            "markdown": md,
        },
        "formula": None,
    }


def _enable_structured(monkeypatch, tmp_path, engine="docling"):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    exe = tmp_path / "fake_python.exe"
    exe.write_text("", encoding="utf-8")
    if engine == "docling":
        monkeypatch.setenv("DOCWISE_STAGE1_DOCLING_PYTHON", str(exe))
    else:
        monkeypatch.setenv("DOCWISE_STAGE1_MINERU_PYTHON", str(exe))
    return exe


# ---------- 开关与配置 ----------


def test_default_engine_is_pymupdf_and_switch_off(monkeypatch):
    monkeypatch.delenv("DOCWISE_STAGE1_STRUCTURED_PARSER", raising=False)
    monkeypatch.delenv("DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE", raising=False)
    assert sp.switch_enabled() is False
    assert sp.configured_engine() == "pymupdf"


def test_configured_engine_requires_switch(monkeypatch):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "false")
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE", "docling")
    assert sp.configured_engine() == "pymupdf"
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    assert sp.configured_engine() == "docling"
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE", "bogus")
    assert sp.configured_engine() == "pymupdf"


# ---------- 默认 PyMuPDF 路径 ----------


def test_default_parse_pymupdf_contract_shape(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    seen = {}

    def fake_run(engine, pdf_path, pages, python):
        seen["engine"] = engine
        seen["pages"] = pages
        return _pymupdf_payload([(1, ["1. Introduction", "This is body text."])])

    monkeypatch.setattr(sp, "_run_engine", fake_run)
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    result = sp.parse_document(str(pdf))
    assert seen["engine"] == "pymupdf"
    assert result["status"] == "ok"
    assert result["engine"] == "pymupdf"
    assert result["engine_version"] == "1.25.2"
    assert result["references"] is None
    for key in (
        "status",
        "engine",
        "engine_version",
        "pages",
        "headings",
        "references",
        "warnings",
        "elapsed_ms",
    ):
        assert key in result
    page = result["pages"][0]
    assert page["page"] == 1
    assert page["tables"] == []
    assert page["formulas"] == []
    first = page["blocks"][0]
    assert first["block_id"] == "p0_b0"
    assert first["block_type"] == "heading"
    assert first["text"] == "1. Introduction"
    assert first["bbox"] == [40.0, 80.0, 500.0, 95.0]
    assert result["headings"][0]["block_id"] == "p0_b0"
    assert result["headings"][0]["text"] == "1. Introduction"


def test_pages_filter_keeps_requested_pages(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    monkeypatch.setattr(
        sp,
        "_run_engine",
        lambda *a: _pymupdf_payload([(1, ["page one"]), (2, ["page two"])]),
    )
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    result = sp.parse_document(str(pdf), pages=[2])
    assert [p["page"] for p in result["pages"]] == [2]


def test_ocr_mode_clears_pixel_bbox_without_false_warnings(
    tmp_path, monkeypatch
):
    pdf = _pdf(tmp_path)
    payload = _pymupdf_payload([(1, ["扫描件识别文本"])])
    payload["mode"] = "ocr"
    block = payload["pages"][0]["blocks"][0]
    block["layout"] = {
        "unit_h": 30.0,
        "x0": 100.0,
        "y0": 2000.0,
        "x1": 900.0,
        "y1": 2100.0,
        "page_h": 2200.0,
    }
    block["bbox"] = [100.0, 2000.0, 900.0, 2100.0]
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    result = sp.parse_document(str(pdf))
    assert result["status"] == "ok"
    assert result["pages"][0]["blocks"][0]["bbox"] is None
    assert not any("坐标异常" in w for w in result["warnings"])
    assert result["source"]["mode"] == "ocr"


def test_missing_source_file_returns_error(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    result = sp.parse_document(str(tmp_path / "missing.pdf"))
    assert result["status"] == "error"
    assert "源文件不存在" in result["warnings"][0]


def test_unsupported_engine(tmp_path):
    result = sp.parse_document(str(_pdf(tmp_path)), engine="tesseract")
    assert result["status"] == "unsupported"
    assert "不支持的解析引擎" in result["warnings"][0]
    assert result["pages"] == []


def test_bad_pages_argument(tmp_path):
    result = sp.parse_document(str(_pdf(tmp_path)), pages=["x"])  # type: ignore
    assert result["status"] == "unsupported"


# ---------- 可选引擎：开关 / 不可用 ----------


def test_structured_engine_switch_off_returns_unavailable(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "false")

    def fail_run(*_args):
        raise AssertionError("开关关闭时不应启动子进程")

    monkeypatch.setattr(sp, "_run_engine", fail_run)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "unavailable"
    assert result["engine"] == "docling"
    assert result["pages"] == []
    assert "开关未开启" in result["warnings"][0]


def test_structured_engine_missing_python_returns_unavailable(
    tmp_path, monkeypatch
):
    pdf = _pdf(tmp_path)
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER", "true")
    monkeypatch.delenv("DOCWISE_STAGE1_DOCLING_PYTHON", raising=False)
    monkeypatch.delenv("DOCWISE_STAGE1_STRUCTURED_PARSER_DOCLING_PYTHON", raising=False)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "unavailable"
    assert "未配置 Docling 解释器" in result["warnings"][0]


def test_structured_engine_python_path_missing_returns_unavailable(
    tmp_path, monkeypatch
):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    monkeypatch.setenv(
        "DOCWISE_STAGE1_DOCLING_PYTHON", str(tmp_path / "no_such.exe")
    )
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "unavailable"
    assert "解释器不存在" in result["warnings"][0]


# ---------- Docling 结构化输出映射 ----------


def test_docling_result_maps_tables_formulas_blocks(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    rows = [["model", "acc", "f1"], ["A", "0.91", "0.88"], ["B", "0.93", "0.90"]]
    payload = _structured_payload(
        "docling",
        [
            {
                "page": 3,
                "width": 595.0,
                "height": 842.0,
                "bbox_space": "pt-top-left",
                "blocks": [
                    _text_block("Results", kind="heading", label="section_header"),
                    _table_block(rows, raw_index=1),
                    {
                        **_text_block("E = mc^2", kind="formula", label="formula"),
                        "formula": {"latex": "E = mc^2"},
                        "raw_index": 2,
                    },
                    _text_block("Table 1: results", kind="caption", label="caption"),
                ],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling", pages=[3])
    assert result["status"] == "ok"
    assert result["engine"] == "docling"
    assert result["engine_version"] == "2.159.2"
    assert result["warnings"] == []
    page = result["pages"][0]
    assert page["page"] == 3
    assert len(page["tables"]) == 1
    table = page["tables"][0]
    assert table["table_id"] == "p2_t0"
    assert table["page"] == 3
    assert table["source"] == "docling"
    assert table["evidence_status"] == "unverified"
    assert table["n_rows"] == 3 and table["n_cols"] == 3
    assert table["markdown"].startswith("| model | acc | f1 |")
    assert table["quality"] == {
        "trust": "structured_unverified",
        "issues": [],
    }
    assert len(page["formulas"]) == 1
    assert page["formulas"][0]["latex"] == "E = mc^2"
    assert page["formulas"][0]["quality"]["trust"] == "structured_unverified"
    kinds = [(b["text"], b["block_type"]) for b in page["blocks"]]
    assert ("Results", "heading") in kinds
    assert ("Table 1: results", "caption") in kinds
    assert all(b["block_id"].startswith("p2_b") for b in page["blocks"])
    assert [h["text"] for h in result["headings"]] == ["Results"]


def test_suspect_table_is_flagged_and_warned(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    rows = [
        ["a", "b", "", "d"],
        ["1", "2", "", "4"],
        ["5", "6", ""],
        ["7", "8", "", "9"],
        ["10", "11", "", "12"],
    ]
    payload = _structured_payload(
        "docling",
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [_table_block(rows)],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling")
    table = result["pages"][0]["tables"][0]
    assert table["quality"]["trust"] == "suspect"
    assert "ragged_rows" in table["quality"]["issues"]
    assert "missing_cells_row:2" in table["quality"]["issues"]
    assert "empty_column:2" in table["quality"]["issues"]
    assert table["evidence_status"] == "unverified"
    assert any("可疑" in w for w in result["warnings"])


def test_duplicate_header_and_numeric_outlier():
    dup = sp._check_table([["x", "x"], ["1", "2"], ["3", "4"]])
    assert "duplicate_header" in dup["quality"]["issues"]
    mixed = sp._check_table(
        [
            ["name", "value"],
            ["a", "1.0"],
            ["b", "2.0"],
            ["c", "3.0"],
            ["d", "4.0"],
            ["e", "a long spilled text from next column"],
        ]
    )
    assert "numeric_column_outlier:1" in mixed["quality"]["issues"]
    clean = sp._check_table([["a", "b"], ["1", "2"], ["3", "4"]])
    assert clean["quality"]["trust"] == "structured_unverified"
    assert clean["quality"]["trust"] != "verified"


def test_formula_and_bbox_checks():
    assert sp._check_formula("")["quality"]["issues"] == ["empty_formula"]
    assert "unbalanced_braces" in sp._check_formula(r"\frac{1}{2")["quality"]["issues"]
    assert sp._check_formula(r"\frac{1}{2}")["quality"]["trust"] == (
        "structured_unverified"
    )
    assert sp._check_bbox([0, 0, 10, 10], 595, 842) == []
    assert "bbox_inverted" in sp._check_bbox([10, 10, 0, 0], 595, 842)
    assert "bbox_out_of_page" in sp._check_bbox([0, 0, 900, 10], 595, 842)


def test_mineru_normalized_bbox_scaled_with_page_sizes(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path, engine="mineru")
    payload = _structured_payload(
        "mineru",
        [
            {
                "page": 1,
                "bbox_space": "normalized",
                "width": None,
                "height": None,
                "blocks": [
                    {
                        **_table_block([["a", "b"], ["1", "2"]]),
                        "bbox": [0.1, 0.2, 0.9, 0.5],
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    monkeypatch.setattr(sp, "_page_sizes", lambda *a: {1: (595.0, 842.0)})
    result = sp.parse_document(str(pdf), engine="mineru")
    assert result["status"] == "ok"
    assert result["engine"] == "mineru"
    table = result["pages"][0]["tables"][0]
    assert table["bbox"] == [59.5, 168.4, 535.5, 421.0]
    assert table["quality"]["trust"] == "structured_unverified"
    assert not any("坐标异常" in w for w in result["warnings"])


def test_mineru_without_page_sizes_clears_bbox_with_warning(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path, engine="mineru")
    payload = _structured_payload(
        "mineru",
        [
            {
                "page": 1,
                "bbox_space": "normalized",
                "width": None,
                "height": None,
                "blocks": [{**_text_block("text"), "bbox": [0.1, 0.2, 0.9, 0.5]}],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    monkeypatch.setattr(sp, "_page_sizes", lambda *a: {})
    result = sp.parse_document(str(pdf), engine="mineru")
    block = result["pages"][0]["blocks"][0]
    assert block["bbox"] is None


def test_empty_structured_output_warns_but_status_ok(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    payload = _structured_payload(
        "docling",
        [
            {
                "page": 1,
                "width": 595.0,
                "height": 842.0,
                "blocks": [
                    {
                        **_text_block("", kind="figure", label="picture"),
                        "captions": [],
                    }
                ],
            }
        ],
    )
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "ok"
    assert result["pages"][0]["blocks"] == []
    assert any("未解析出文本" in w for w in result["warnings"])


def test_page_error_is_reported_and_all_failed_is_error(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)
    payload = _structured_payload("docling", [])
    payload["errors"] = {"1": "RuntimeError: boom"}
    monkeypatch.setattr(sp, "_run_engine", lambda *a: payload)
    result = sp.parse_document(str(pdf), engine="docling", pages=[1])
    assert result["status"] == "error"
    assert any("第 1 页解析失败" in w for w in result["warnings"])


# ---------- 失败路径 ----------


def test_engine_failure_returns_error_status(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)

    def boom(*_args):
        raise sp._ParseFailure("error", "docling 崩溃：模拟")

    monkeypatch.setattr(sp, "_run_engine", boom)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "error"
    assert "模拟" in result["warnings"][0]
    assert result["pages"] == []


def test_engine_unavailable_returns_unavailable_status(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)

    def missing(*_args):
        raise sp._ParseFailure("unavailable", "No module named docling")

    monkeypatch.setattr(sp, "_run_engine", missing)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "unavailable"
    assert "No module named docling" in result["warnings"][0]


def test_subprocess_timeout_maps_to_error(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)

    def fake_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="x", timeout=1, output=b"slow")

    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "error"
    assert "超时" in result["warnings"][0]


def test_subprocess_missing_module_is_unavailable(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)

    def fake_run(*_args, **_kwargs):
        class Proc:
            returncode = 1
            stdout = b"ModuleNotFoundError: No module named 'docling'"

        return Proc()

    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "unavailable"
    assert "No module named" in result["warnings"][0]


def test_runner_payload_doc_error_maps_to_unavailable(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    _enable_structured(monkeypatch, tmp_path)

    def fake_run(cmd, **_kwargs):
        out_path = Path(cmd[cmd.index("--output") + 1])
        out_path.write_text(
            json.dumps(
                {"errors": {"_doc": "ModuleNotFoundError: No module named 'docling'"}}
            ),
            encoding="utf-8",
        )

        class Proc:
            returncode = 1
            stdout = b""

        return Proc()

    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    result = sp.parse_document(str(pdf), engine="docling")
    assert result["status"] == "unavailable"


def test_schema_version_present(tmp_path, monkeypatch):
    pdf = _pdf(tmp_path)
    monkeypatch.setattr(
        sp, "_run_engine", lambda *a: _pymupdf_payload([(1, ["hello world"])])
    )
    monkeypatch.setenv("DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON", str(tmp_path))
    result = sp.parse_document(str(pdf))
    assert result["schema_version"] == "stage1.parse.v1"
    assert result["source"]["sha256"]
    assert result["metrics"]["pages_total"] == 1
