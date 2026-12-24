"""0.6b 结果脱敏：移除正文预览、表格文本/图注与任何可能泄漏的原文片段。

保留：引擎/版本/别名(D1–D15)/sha256 前缀/页码/用途/状态/耗时/计数/结构形状/指标摘要。
移除：blocks_preview、tables[].markdown_preview、tables[].captions 等文本字段。
原始归一化产物与完整预览只保存在工作区外临时目录，不入库。

用法：
  python sanitize_results.py --results results
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

KEEP_BASELINE = [
    "engine", "alias", "sha12", "page", "purpose", "status", "error", "elapsed_s",
    "n_blocks", "text_chars", "n_tables", "n_formulas", "n_pictures",
    "task_block_count", "task_block_chars", "ocr_block_count", "ocr_chars", "labels",
]
KEEP_DOCLING = [
    "engine", "version", "alias", "sha12", "page", "purpose", "status", "error", "config",
    "elapsed_s", "n_blocks", "label_counts", "n_tables", "n_formulas", "n_pictures", "text_chars",
]
KEEP_MINERU = [
    "engine", "version", "alias", "sha12", "page", "purpose", "status", "error", "config",
    "elapsed_s", "n_blocks", "label_counts", "n_tables", "n_formulas", "n_inline_formulas",
    "n_pictures", "text_chars",
]
NOTE = "已脱敏：仅保留 D1–D15 代号、sha256 前缀、页码与计数/指标；正文预览、表格文本与图注已移除，原始产物在工作区外不入库。"


def table_shapes(tables):
    shapes = []
    cells = 0
    for t in tables or []:
        shapes.append([t.get("n_rows"), t.get("n_cols")])
        cells += int(t.get("n_cells") or 0)
    return shapes, cells


def sanitize_pages(path: Path, engine: str):
    data = json.loads(path.read_text(encoding="utf-8"))
    pages = []
    for p in data["pages"]:
        keep = KEEP_BASELINE if engine == "baseline" else KEEP_DOCLING if engine == "docling" else KEEP_MINERU
        row = {k: p.get(k) for k in keep}
        if engine in ("docling", "mineru"):
            if "tables" in p:
                shapes, cells = table_shapes(p.get("tables"))
                row["table_shapes"] = shapes
                row["n_cells"] = cells
            else:
                row["table_shapes"] = p.get("table_shapes") or []
                row["n_cells"] = p.get("n_cells")
        pages.append(row)
    out = {k: v for k, v in data.items() if k != "pages"}
    out["sanitized"] = True
    out["note"] = NOTE
    out["pages"] = pages
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"sanitized {engine}: {len(pages)} pages -> {path.name}")


def sanitize_summary(path: Path):
    """表格审计中的参考表名改为序号，只保留行列数。"""
    data = json.loads(path.read_text(encoding="utf-8"))
    for aud in (data.get("table_audit") or {}).values():
        ref = aud.get("reference") or []
        aud["reference"] = [
            {"idx": i + 1, "rows": x.get("rows"), "cols": x.get("cols")}
            for i, x in enumerate(ref)
        ]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"sanitized summary: {path.name}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    args = ap.parse_args()
    res = Path(args.results)
    sanitize_pages(res / "baseline_pages.json", "baseline")
    sanitize_pages(res / "docling_pages.json", "docling")
    sanitize_pages(res / "mineru_pages.json", "mineru")
    sanitize_summary(res / "summary.json")


if __name__ == "__main__":
    main()
