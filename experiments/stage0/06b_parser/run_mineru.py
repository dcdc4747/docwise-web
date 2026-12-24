"""0.6.4 MinerU 对照 PoC：按页本地解析（仅问答/Agent 线解析能力对照；非翻译线 OCR 横向比较）。

- 独立 venv：experiments/stage0/06b_parser/.venv_mineru（Python 3.12.13，mineru==4.5.0）
  * 说明：安装到共享 .venv 时 pip 替换 python-pptx 触发运行环境批量删除保护且会覆盖 Docling 的 pptx 依赖，
    因此 MinerU 单独建 .venv_mineru（同属 06b_parser，隔离、未改生产依赖）。
- 模型：MinerU-4.5_models_onnx（basic 档，ModelScope 下载 414MB，缓存于用户目录 ~/.mineru/models）
- 运行参数：tier=basic、parse_mode=auto、image_analysis=False（不调用 VLM/远程服务；basic 仅小模型 ONNX）
  * 注：MinerU 的 basic 档自带 PP-OCRv6 小模型，扫描页会自动 OCR（与 Docling 无 OCR 配置不同，报告中分别标明）
- 输出：工作区外 raw/normalized + 仓库内轻量摘要 results/mineru_pages.json

用法：
  .venv_mineru/Scripts/python.exe run_mineru.py --manifest <manifest.json> --work <external_work_dir> --results <repo_results_dir>
"""
from __future__ import annotations

import argparse
import json
import re
import time
import traceback
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path


class _TableHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append("".join(self._cell).strip())
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


def html_table_to_rows(html: str):
    p = _TableHTML()
    p.feed(html or "")
    rows = p.rows
    n_cols = max((len(r) for r in rows), default=0)
    for r in rows:
        r.extend([""] * (n_cols - len(r)))
    return rows, n_cols


def grid_markdown(rows):
    return "\n".join("| " + " | ".join((x or "").replace("|", "\\|") for x in r) + " |" for r in rows)


def flatten_content(content, inline_math):
    """把 MinerU block.content（list[dict] 或 str）展平为可读文本，同时收集行内公式 LaTeX。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for c in content:
        if isinstance(c, str):
            parts.append(c)
            continue
        t = c.get("type")
        inner = c.get("content")
        if t == "equation_inline":
            if isinstance(inner, str):
                inline_math.append(inner)
                parts.append(" $" + inner + "$ ")
            else:
                parts.append(flatten_content(inner, inline_math))
        elif t == "equation_block":
            if isinstance(inner, str):
                inline_math.append(inner)
                parts.append(" $$" + inner + "$$ ")
            else:
                parts.append(flatten_content(inner, inline_math))
        elif t == "text":
            parts.append(inner if isinstance(inner, str) else flatten_content(inner, inline_math))
        elif t in ("image", "figure"):
            parts.append("")
        else:
            parts.append(flatten_content(inner, inline_math) if inner is not None else "")
    return "".join(parts)


def summarize(normalized):
    blocks = normalized["blocks"]
    tables = normalized["tables"]
    return {
        "engine": "mineru", "version": "4.5.0", "alias": normalized["alias"], "sha12": normalized["sha12"],
        "page": normalized["page"], "purpose": normalized["purpose"], "status": normalized["status"],
        "error": normalized.get("error"), "config": normalized["config"], "elapsed_s": normalized["elapsed_s"],
        "n_blocks": len(blocks), "label_counts": dict(Counter(b["label"] for b in blocks)),
        "n_tables": len(tables),
        "tables": [{"order": t["order"], "n_rows": t["n_rows"], "n_cols": t["n_cols"], "n_cells": t["n_cells"],
                    "captions": t.get("captions", []), "markdown_preview": t["markdown"][:700]} for t in tables],
        "n_formulas": sum(1 for b in blocks if b["kind"] == "formula"),
        "n_inline_formulas": normalized.get("n_inline_formulas", 0),
        "n_pictures": sum(1 for b in blocks if b["kind"] == "picture"),
        "text_chars": sum(len(b.get("text") or "") for b in blocks if b["kind"] != "table")
                      + sum(len(t["markdown"]) for t in tables),
        "blocks_preview": [
            ({"order": b["order"], "kind": "table", "label": b["label"], "n_rows": b["n_rows"],
              "n_cols": b["n_cols"], "preview": b["markdown"][:500]} if b["kind"] == "table" else
             {"order": b["order"], "kind": b["kind"], "label": b["label"], "text": (b.get("text") or "")[:220],
              "bbox": b.get("bbox")})
            for b in blocks[:40]
        ],
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--tier", default="basic")
    AP = ap.parse_args()

    from mineru.parser import MinerUParser

    t_init = time.time()
    parser = MinerUParser(tier=AP.tier, parse_mode="auto", image_analysis=False)
    cfg = {
        "version": "4.5.0", "tier": AP.tier, "parse_mode": "auto", "image_analysis": False,
        "small_backend": "onnx (default auto; no torch in venv)", "vlm_engine": "not used (image_analysis=False, basic tier)",
        "model_repo": "MinerU-4.5_models_onnx (basic tier; from ModelScope)",
        "ocr": "PP-OCRv6 small ONNX (basic tier default; scan pages will be OCR'd)",
        "license_expression_metadata": "LicenseRef-MinerU-Open-Source-License",
    }
    print(json.dumps({"stage": "init", "parser_init_s": round(time.time() - t_init, 2), "config": cfg},
                     ensure_ascii=False), flush=True)

    manifest = json.loads(Path(AP.manifest).read_text(encoding="utf-8"))
    if AP.only:
        keep = set(AP.only.split(","))
        manifest = [m for m in manifest if f"{m['alias']}p{m['page']}" in keep]

    work = Path(AP.work)
    raw_dir, norm_dir, log_dir = work / "raw" / "mineru", work / "normalized" / "mineru", work / "logs"
    res_dir = Path(AP.results)
    for d in (raw_dir, norm_dir, log_dir, res_dir):
        d.mkdir(parents=True, exist_ok=True)

    summaries = []
    for m in manifest:
        alias, page, sha12, purpose = m["alias"], m["page"], m["sha12"], m["purpose"]
        key = f"{alias}_p{page}"
        t0 = time.time()
        status, err = "ok", None
        normalized = {"engine": "mineru", "version": "4.5.0", "alias": alias, "sha12": sha12, "page": page,
                      "purpose": purpose, "config": cfg, "blocks": [], "tables": [], "markdown_full": "",
                      "inline_formulas": [], "eval_items": m.get("eval_items", [])}
        try:
            res = parser.parse(m["pdf"], page_range=str(page))
            raw = res.to_dict()
            md = res.markdown()
            (raw_dir / f"{key}.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            (raw_dir / f"{key}.md").write_text(md, encoding="utf-8")
            # 归一化文本去掉内嵌图片 base64（图片本身不作为文字；原始 md 已在 raw 目录保留）
            md_text = re.sub(r"data:image/[^;)\"']+;base64,[A-Za-z0-9+/=]+", "data:image/<omitted>;base64,<omitted>", md)
            normalized["markdown_full"] = md_text
            pages = raw.get("pages") or []
            normalized["n_pages"] = len(pages)
            pg = pages[0] if pages else {"blocks": []}
            order = 0
            inline_all: list[str] = []
            for blk in pg.get("blocks") or []:
                btype = blk.get("type") or "text"
                bbox = blk.get("bbox")
                cont = blk.get("content")
                if btype in ("equation", "formula"):
                    latex = cont if isinstance(cont, str) else flatten_content(cont, [])
                    normalized["blocks"].append({"order": order, "kind": "formula", "label": btype,
                                                 "text": latex, "bbox": bbox})
                elif btype == "table":
                    caps, htmls = [], []
                    for c in cont or []:
                        if not isinstance(c, dict):
                            continue
                        ct = c.get("type")
                        if ct == "table_caption":
                            tmp = []
                            caps.append(flatten_content(c.get("content"), tmp).strip())
                            inline_all.extend(tmp)
                        elif ct == "table_body":
                            body = c.get("content")
                            htmls.append(body if isinstance(body, str) else flatten_content(body, []))
                    html = "\n".join(htmls)
                    rows, n_cols = html_table_to_rows(html)
                    tmark = grid_markdown(rows)
                    titem = {"order": order, "kind": "table", "label": "table", "n_rows": len(rows),
                             "n_cols": n_cols, "n_cells": sum(len(r) for r in rows), "rows": rows,
                             "cells": [], "captions": caps, "markdown": tmark, "html": html, "bbox": bbox}
                    normalized["tables"].append(titem)
                    normalized["blocks"].append(titem)
                else:
                    tmp = []
                    txt = flatten_content(cont, tmp).strip()
                    inline_all.extend(tmp)
                    kind = {"paragraph_title": "title", "title": "title", "header": "text", "footer": "text",
                            "page_number": "text", "figure": "picture", "image": "picture",
                            "caption": "caption", "list": "text", "table_caption": "caption",
                            "figure_caption": "caption"}.get(btype, "text")
                    normalized["blocks"].append({"order": order, "kind": kind, "label": btype, "text": txt,
                                                 "bbox": bbox})
                order += 1
            normalized["inline_formulas"] = inline_all
            normalized["n_inline_formulas"] = len(inline_all)
            status = "ok"
        except Exception as e:  # noqa: BLE001
            status = "failed"
            err = f"{type(e).__name__}: {e}"
            (log_dir / f"mineru_{key}.err.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(f"[FAIL] {key}: {err}", flush=True)
        elapsed = time.time() - t0
        normalized["status"], normalized["error"], normalized["elapsed_s"] = status, err, round(elapsed, 2)
        (norm_dir / f"{key}.json").write_text(json.dumps(normalized, ensure_ascii=False), encoding="utf-8")
        summ = summarize(normalized)
        summaries.append(summ)
        print(json.dumps({"page": key, "status": status, "elapsed_s": round(elapsed, 2),
                          "n_blocks": summ["n_blocks"], "n_tables": summ["n_tables"],
                          "n_formulas": summ["n_formulas"], "n_inline_formulas": summ["n_inline_formulas"],
                          "text_chars": summ["text_chars"], "labels": summ["label_counts"], "error": err},
                         ensure_ascii=False), flush=True)

    out_path = res_dir / "mineru_pages.json"
    if AP.only and out_path.exists():
        prev = {f"{x['alias']}_p{x['page']}": x for x in json.loads(out_path.read_text(encoding="utf-8"))["pages"]}
        for s in summaries:
            prev[f"{s['alias']}_p{s['page']}"] = s
        merged = [prev[k] for k in sorted(prev)]
    else:
        merged = summaries
    out_path.write_text(json.dumps({"engine": "mineru", "version": "4.5.0", "config": cfg, "python": "3.12.13",
                                    "pages": merged}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("DONE", len(merged), "pages ->", out_path, flush=True)


if __name__ == "__main__":
    main()
