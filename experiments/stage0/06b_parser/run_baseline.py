"""0.6.4 对照基线：现有问答线「轻量抽取」（PyMuPDF 文字层，复用 backend/scripts/extract_blocks.py::_page_blocks）。

只读运行现有脚本函数，不改生产代码；另附：
- task_blocks（本地库只读，COALESCE(translated,text)，与 0.3 问答上下文口径一致）
- 线① OCR 产物（corpus.json 的 ocr_blocks，只作扫描页参照；属翻译线，不评估去留）

用法（用带 PyMuPDF 的现有引擎 Python 只读运行）：
  engine/.venv/Scripts/python.exe run_baseline.py --manifest <manifest.json> --work <external_work_dir> --results <repo_results_dir> --corpus <corpus.json> --db <docwise.db>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "backend" / "scripts"))
from extract_blocks import _page_blocks  # noqa: E402

# 与 docs/stage0/04_eval_baseline_report.md §2 一致的本地任务映射（只读）
TASK_MAP = {"D1": 41, "D2": 51, "D3": 50, "D4": 56, "D6": 27, "D8": 45, "D9": 34, "D10": 33}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--db", required=True)
    args = ap.parse_args()

    import fitz
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    corpus = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    work = Path(args.work)
    norm_dir = work / "normalized" / "baseline"
    norm_dir.mkdir(parents=True, exist_ok=True)
    res_dir = Path(args.results)
    res_dir.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    cur = con.cursor()

    summaries = []
    for m in manifest:
        alias, page, sha12, purpose = m["alias"], m["page"], m["sha12"], m["purpose"]
        key = f"{alias}_p{page}"
        t0 = time.time()
        blocks = []
        raw_text = ""
        try:
            with fitz.open(m["pdf"]) as doc:
                pg = doc.load_page(page - 1)
                raw_text = pg.get_text("text")
                pblocks = _page_blocks(pg, page - 1)
            for i, b in enumerate(pblocks):
                lay = b.get("layout") or {}
                blocks.append({
                    "order": i, "kind": "text", "label": "pymupdf_block", "text": b["text"],
                    "block_id": b["block_id"],
                    "bbox": [lay.get("x0"), lay.get("y0"), lay.get("x1"), lay.get("y1")],
                })
            status, err = "ok", None
        except Exception as e:  # noqa: BLE001
            status, err = "failed", f"{type(e).__name__}: {e}"
        elapsed = time.time() - t0

        # task_blocks（COALESCE(translated,text)），无任务文档为空
        tb = []
        tid = TASK_MAP.get(alias)
        if tid is not None:
            rows = cur.execute(
                "SELECT block_id, COALESCE(translated, text), text, translated FROM task_blocks "
                "WHERE task_id=? ORDER BY rowid", (tid,)).fetchall()
            pref = f"p{page - 1}_b"
            for bid, cot, txt, tr in rows:
                if bid.startswith(pref):
                    tb.append({"block_id": bid, "text_coalesced": cot or "", "text": txt or "",
                               "translated": tr or ""})
        # 线① OCR 产物（扫描页参照）
        ocr_blocks = []
        for ob in corpus.get(alias, {}).get("ocr_blocks") or []:
            if ob.get("page") == page:
                ocr_blocks.append({"block_id": ob.get("block_id"), "text": ob.get("text", "")})

        normalized = {
            "engine": "baseline_pymupdf", "version": fitz.__doc__.split("\n")[0] if fitz.__doc__ else "PyMuPDF",
            "alias": alias, "sha12": sha12, "page": page, "purpose": purpose, "status": status, "error": err,
            "elapsed_s": round(elapsed, 2),
            "blocks": blocks,
            "tables": [],  # PyMuPDF 轻量抽取不做表格结构还原
            "markdown_full": raw_text,
            "raw_text_len": len(raw_text),
            "task_blocks": tb,
            "ocr_blocks_line1": ocr_blocks,
            "eval_items": m.get("eval_items", []),
        }
        (norm_dir / f"{key}.json").write_text(json.dumps(normalized, ensure_ascii=False), encoding="utf-8")
        summaries.append({
            "engine": "baseline_pymupdf", "alias": alias, "sha12": sha12, "page": page, "purpose": purpose,
            "status": status, "error": err, "elapsed_s": round(elapsed, 2),
            "n_blocks": len(blocks), "text_chars": len(raw_text),
            "n_tables": 0, "n_formulas": 0, "n_pictures": 0,
            "task_block_count": len(tb), "task_block_chars": sum(len(x["text_coalesced"]) for x in tb),
            "ocr_block_count": len(ocr_blocks), "ocr_chars": sum(len(x["text"]) for x in ocr_blocks),
            "labels": dict(Counter(b["label"] for b in blocks)),
            "blocks_preview": [{"order": b["order"], "kind": b["kind"], "label": b["label"],
                                "text": b["text"][:220], "bbox": b["bbox"]} for b in blocks[:40]],
        })
        print(json.dumps({"page": key, "status": status, "elapsed_s": round(elapsed, 2),
                          "n_blocks": len(blocks), "text_chars": len(raw_text),
                          "task_blocks": len(tb), "ocr_blocks": len(ocr_blocks), "error": err}, ensure_ascii=False), flush=True)

    con.close()
    out = res_dir / "baseline_pages.json"
    out.write_text(json.dumps({"engine": "baseline_pymupdf", "python_note": "engine/.venv PyMuPDF 1.25.2 只读调用 backend/scripts/extract_blocks.py::_page_blocks",
                               "pages": summaries}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("DONE", len(summaries), "->", out)


if __name__ == "__main__":
    main()
