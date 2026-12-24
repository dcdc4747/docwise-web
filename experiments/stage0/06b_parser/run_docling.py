"""0.6.4 Docling 对照 PoC：按页做「无 OCR」原生抽取（仅问答/Agent 线解析能力对照）。

- 独立 venv：experiments/stage0/06b_parser/.venv（Python 3.12.13，docling==2.159.2）
- 输入：工作区外 manifest（只含 D1–D15 别名、sha256 前缀、页码、本地 PDF 路径）
- 配置：do_ocr=False、do_table_structure=True、do_formula_enrichment=True（其余关闭）
- 输出：
  * 归一化 JSON（含全文/表格网格/阅读顺序/bbox）→ 工作区外 .stage0_work_0.2/06b_parser/normalized/docling/
  * 原始 Docling dict + markdown → 工作区外 .stage0_work_0.2/06b_parser/raw/docling/
  * 轻量摘要（截断片段）→ experiments/stage0/06b_parser/results/docling_pages.json

用法：
  .venv/Scripts/python.exe run_docling.py --manifest <manifest.json> --work <external_work_dir> --results <repo_results_dir>
"""
from __future__ import annotations

import argparse
import json
import re
import time
import traceback
from collections import Counter
from pathlib import Path


def bbox_of(prov, page_no):
    for p in prov or []:
        if p.get("page_no") == page_no or page_no is None:
            b = p.get("bbox") or {}
            return [round(float(b.get(k, 0.0)), 2) for k in ("l", "t", "r", "b")]
        b = p.get("bbox") or {}
        return [round(float(b.get(k, 0.0)), 2) for k in ("l", "t", "r", "b")]
    return None


def table_rows(tbl):
    data = tbl.get("data") or {}
    n_rows = int(data.get("num_rows") or 0)
    n_cols = int(data.get("num_cols") or 0)
    rows = [["" for _ in range(n_cols)] for _ in range(n_rows)]
    cells = []
    for c in data.get("table_cells") or []:
        r0 = int(c.get("start_row_offset_idx", 0))
        c0 = int(c.get("start_col_offset_idx", 0))
        r1 = int(c.get("end_row_offset_idx", r0 + 1))
        c1 = int(c.get("end_col_offset_idx", c0 + 1))
        txt = (c.get("text") or "").strip()
        cells.append({"text": txt, "r0": r0, "c0": c0, "r1": r1, "c1": c1,
                      "column_header": bool(c.get("column_header")), "row_header": bool(c.get("row_header"))})
        if 0 <= r0 < n_rows and 0 <= c0 < n_cols:
            rows[r0][c0] = txt
    return n_rows, n_cols, rows, cells


def grid_markdown(rows):
    out = []
    for r in rows:
        out.append("| " + " | ".join(x.replace("|", "\\|") for x in r) + " |")
    return "\n".join(out)


def walk_body(d):
    """按 body.children 顺序展开（group 递归），返回 [(kind, ref)]。"""
    refs = {"#/texts/": "text", "#/tables/": "table", "#/pictures/": "picture", "#/groups/": "group"}

    def resolve(ref):
        for pre, kind in refs.items():
            if ref.startswith(pre):
                idx = int(ref[len(pre):])
                return kind, idx
        return None, None

    texts = d.get("texts") or []
    tables = d.get("tables") or []
    pictures = d.get("pictures") or []
    groups = d.get("groups") or []
    out = []
    seen = set()

    def visit(ref):
        if ref in seen:
            return
        seen.add(ref)
        kind, idx = resolve(ref)
        if kind == "group":
            g = groups[idx]
            for ch in g.get("children") or []:
                visit(ch.get("$ref"))
        elif kind in ("text", "table", "picture"):
            out.append((kind, idx))

    for ch in (d.get("body") or {}).get("children") or []:
        visit(ch.get("$ref"))
    return out


def summarize(alias, sha12, page, purpose, cfg, elapsed, doc, normalized):
    blocks = normalized["blocks"]
    tables = normalized["tables"]
    texts = [b for b in blocks if b["kind"] in ("text", "formula", "caption", "title")]
    snippets = []
    for b in blocks[:40]:
        if b["kind"] == "table":
            snippets.append({"order": b["order"], "kind": "table", "label": b["label"],
                             "n_rows": b["n_rows"], "n_cols": b["n_cols"],
                             "preview": b["markdown"][:500]})
        elif b["kind"] == "picture":
            snippets.append({"order": b["order"], "kind": "picture", "label": b["label"], "bbox": b.get("bbox"),
                             "captions": b.get("captions", [])})
        else:
            snippets.append({"order": b["order"], "kind": b["kind"], "label": b["label"],
                             "text": (b.get("text") or "")[:220], "bbox": b.get("bbox")})
    return {
        "engine": "docling", "version": "2.159.2", "alias": alias, "sha12": sha12, "page": page, "purpose": purpose,
        "status": normalized["status"], "error": normalized.get("error"),
        "config": cfg, "elapsed_s": round(elapsed, 2),
        "n_blocks": len(blocks), "label_counts": dict(Counter(b["label"] for b in blocks)),
        "n_tables": len(tables),
        "tables": [{"order": t["order"], "n_rows": t["n_rows"], "n_cols": t["n_cols"],
                    "n_cells": t["n_cells"], "captions": t.get("captions", []),
                    "markdown_preview": t["markdown"][:700]} for t in tables],
        "n_formulas": sum(1 for b in blocks if b["kind"] == "formula"),
        "n_pictures": sum(1 for b in blocks if b["kind"] == "picture"),
        "text_chars": sum(len(b.get("text") or "") for b in texts) + sum(len(b.get("text") or "") for b in blocks if b["kind"] == "picture")
                      + sum(len(t["markdown"]) for t in tables),
        "blocks_preview": snippets,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    t_import = time.time()
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    t_conv = time.time()
    opts = PdfPipelineOptions()
    opts.do_ocr = False                     # 无 OCR：不调用任何 OCR 引擎
    opts.ocr_options.force_full_page_ocr = False
    opts.do_table_structure = True          # TableFormer 表格结构
    opts.table_structure_options.do_cell_matching = True
    opts.do_formula_enrichment = True       # 公式 → LaTeX（CodeFormulaV2）
    opts.do_code_enrichment = False
    opts.do_picture_classification = False
    opts.do_picture_description = False
    opts.do_chart_extraction = False
    opts.generate_page_images = False
    opts.generate_picture_images = False
    opts.enable_remote_services = False
    opts.allow_external_plugins = False
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    cfg = {
        "do_ocr": False, "force_full_page_ocr": False, "do_table_structure": True,
        "table_structure_mode": str(opts.table_structure_options.mode), "do_cell_matching": True,
        "do_formula_enrichment": True, "do_code_enrichment": False,
        "do_picture_classification": False, "do_picture_description": False, "do_chart_extraction": False,
        "generate_page_images": False, "generate_picture_images": False,
        "enable_remote_services": False, "allow_external_plugins": False,
        "ocr_options_class": type(opts.ocr_options).__name__, "accelerator": str(opts.accelerator_options.device),
    }
    print(json.dumps({"stage": "init", "import_s": round(t_conv - t_import, 2),
                      "converter_init_s": round(time.time() - t_conv, 2), "config": cfg}, ensure_ascii=False), flush=True)

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if args.only:
        keep = set(args.only.split(","))
        manifest = [m for m in manifest if f"{m['alias']}p{m['page']}" in keep]

    work = Path(args.work)
    raw_dir = work / "raw" / "docling"
    norm_dir = work / "normalized" / "docling"
    log_dir = work / "logs"
    res_dir = Path(args.results)
    for d in (raw_dir, norm_dir, log_dir, res_dir):
        d.mkdir(parents=True, exist_ok=True)

    summaries = []
    for m in manifest:
        alias, page, sha12, purpose = m["alias"], m["page"], m["sha12"], m["purpose"]
        key = f"{alias}_p{page}"
        t0 = time.time()
        status, err = "ok", None
        normalized = {"engine": "docling", "version": "2.159.2", "alias": alias, "sha12": sha12, "page": page,
                      "purpose": purpose, "config": cfg, "blocks": [], "tables": [], "markdown_full": "",
                      "status": status, "error": None, "eval_items": m.get("eval_items", [])}
        try:
            res = converter.convert(Path(m["pdf"]), page_range=(page, page))
            doc = res.document
            raw = doc.export_to_dict()
            (raw_dir / f"{key}.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            md = doc.export_to_markdown()
            (raw_dir / f"{key}.md").write_text(md, encoding="utf-8")
            normalized["markdown_full"] = md
            normalized["n_pages"] = len(raw.get("pages") or {})

            # 页尺寸
            pages_obj = raw.get("pages") or {}
            pg = next(iter(pages_obj.values()), {}) if pages_obj else {}
            size = pg.get("size") or {}
            normalized["page_size"] = [size.get("width"), size.get("height")]

            texts = raw.get("texts") or []
            tables_raw = raw.get("tables") or []
            pictures = raw.get("pictures") or []

            order = 0
            table_ord = 0
            text_by_ref = {t["self_ref"]: t for t in texts}

            def add_text_item(t, kind_override=None, extra_caption=False):
                nonlocal order
                label = t.get("label") or "text"
                txt = t.get("text") or ""
                kind = kind_override or ("formula" if label == "formula" else
                                         "caption" if label in ("caption", "footnote") else
                                         "title" if label in ("title", "section_header") else "text")
                normalized["blocks"].append({
                    "order": order, "kind": kind, "label": label, "text": txt,
                    "bbox": bbox_of(t.get("prov"), page), "captions": extra_caption or [],
                    "content_layer": t.get("content_layer"),
                })
                order += 1

            for kind, idx in walk_body(raw):
                if kind == "text":
                    add_text_item(texts[idx])
                elif kind == "table":
                    tb = tables_raw[idx]
                    n_rows, n_cols, rows, cells = table_rows(tb)
                    caps = []
                    for cref in tb.get("captions") or []:
                        ct = text_by_ref.get(cref.get("$ref"))
                        if ct:
                            caps.append(ct.get("text") or "")
                    tmark = grid_markdown(rows)
                    titem = {
                        "order": order, "kind": "table", "label": tb.get("label") or "table",
                        "n_rows": n_rows, "n_cols": n_cols, "n_cells": len(cells),
                        "rows": rows, "cells": cells, "captions": caps, "markdown": tmark,
                        "bbox": bbox_of(tb.get("prov"), page),
                    }
                    normalized["tables"].append(titem)
                    normalized["blocks"].append(titem)
                    order += 1
                    table_ord += 1
                elif kind == "picture":
                    pb = pictures[idx]
                    pcaps = []
                    for cref in pb.get("captions") or []:
                        ct = text_by_ref.get(cref.get("$ref"))
                        if ct:
                            pcaps.append(ct.get("text") or "")
                    normalized["blocks"].append({
                        "order": order, "kind": "picture", "label": pb.get("label") or "picture",
                        "text": " ".join(pcaps), "captions": pcaps, "bbox": bbox_of(pb.get("prov"), page),
                    })
                    order += 1

            # 检查 enrichment：formula label 统计
            formula_texts = [t.get("text") for t in texts if t.get("label") == "formula"]
            normalized["n_formula_items"] = len(formula_texts)
            normalized["formula_items"] = formula_texts[:20]
            normalized["raw_text_labels"] = dict(Counter(t.get("label") for t in texts))
            status = "ok"
        except Exception as e:  # noqa: BLE001
            status = "failed"
            err = f"{type(e).__name__}: {e}"
            (log_dir / f"docling_{key}.err.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(f"[FAIL] {key}: {err}", flush=True)
        elapsed = time.time() - t0
        normalized["status"] = status
        normalized["error"] = err
        normalized["elapsed_s"] = round(elapsed, 2)
        (norm_dir / f"{key}.json").write_text(json.dumps(normalized, ensure_ascii=False), encoding="utf-8")
        summary = summarize(alias, sha12, page, purpose, cfg, elapsed, None, normalized)
        summaries.append(summary)
        print(json.dumps({"page": key, "status": status, "elapsed_s": round(elapsed, 2),
                          "n_blocks": summary["n_blocks"], "n_tables": summary["n_tables"],
                          "n_formulas": summary["n_formulas"], "text_chars": summary["text_chars"],
                          "labels": summary["label_counts"], "error": err}, ensure_ascii=False), flush=True)

    # 合并保留上一次结果（若用了 --only）
    out_path = res_dir / "docling_pages.json"
    if args.only and out_path.exists():
        prev = {f"{x['alias']}_p{x['page']}": x for x in json.loads(out_path.read_text(encoding="utf-8"))["pages"]}
        for s in summaries:
            prev[f"{s['alias']}_p{s['page']}"] = s
        merged = [prev[k] for k in sorted(prev)]
    else:
        merged = summaries
    out_path.write_text(json.dumps({"engine": "docling", "version": "2.159.2", "config": cfg,
                                    "python": "3.12.13", "pages": merged}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
    print("DONE", len(merged), "pages ->", out_path, flush=True)


if __name__ == "__main__":
    main()
