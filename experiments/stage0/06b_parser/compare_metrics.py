"""0.6.4 规则化对照指标（只测问答线解析能力，不调用任何 LLM、不做翻译质量/OCR 横向比较）。

对照对象（同一批 15 页 × 各页 eval 题）：
- baseline_pymupdf：现有轻量抽取（PyMuPDF 文字层，backend/scripts/extract_blocks.py::_page_blocks）
- baseline_task_blocks：现有问答上下文（本地 task_blocks 的 COALESCE(translated,text)；仅 11 篇有任务文档）
- docling：Docling 2.159.2，do_ocr=False、表格结构 + 公式 LaTeX
- mineru：MinerU 4.5.0 basic（ONNX 小模型，自带 PP-OCRv6；扫描页会自动 OCR，单独注明）
- line1_ocr：翻译线 OCR 产物（corpus.json ocr_blocks，仅 D9/D10 扫描页；属线①，只作参照，不评估去留）

规则：
1) anchor_token_recall：eval 的 anchor_quote（非空）中「数字(小数/≥2位) + 英文词(去停用词,≥3字母) + 中文二元组」
   出现在抽取全文（去空白/连字符、NFKC、小写）中的比例 —— 只表示「可定位/可读到」，不是答案判分。
2) anchor_num_recall：仅数字 token 的覆盖率（表格数值、单位、公式编号更敏感）。
3) symbol_recall：anchor_quote 中的数学/希腊符号在抽取文本（含 LaTeX 命令）中可找到的比例。
4) row_coverage：对带数字 anchor 的题，计算「任一单行/单表格行」覆盖该题数字的最大比例；
   row_complete = 该比例为 1 的题占比（衡量同一行/行列关系是否可还原）。
   * Docling/MinerU 的行 = 检测到的表格行；PyMuPDF/task_blocks/line1_ocr 的行 = 文本行（无表格结构）。
5) table_num_recall：数字落在检测到的表格单元格文本中的比例（仅结构化引擎；基线无表格结构 → null）。
6) 公式结构统计：公式块数、含 ^ 或 _ 的 LaTeX 公式占比（上下标可读性代理）。
7) 扫描页：Docling 无 OCR 记 0 字符/0 命中（“不识别”，非失败伪造）；MinerU 自动 OCR 的产出单列说明。

用法：
  python compare_metrics.py --eval <jsonl> --manifest <manifest.json> --work <external_work_dir> --results <repo_results_dir> --out-work <external_work_dir>
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

STOP = set("""the and for with that this from are was were which have has not but its their been than then they
into such can may also more most other these those there where when what how who why all any each both
between within using used use based show shows shown given respectively including include includes
however therefore thus while under over about after before during only some same very more most such
will would could should does did done being had here our your out off own too just both few many much""".split())

GREEK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ϵ": "epsilon", "ζ": "zeta",
    "η": "eta", "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi",
    "ο": "omicron", "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau", "υ": "upsilon", "φ": "phi",
    "ϕ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
    "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi", "Π": "Pi", "Σ": "Sigma",
    "Φ": "Phi", "Ψ": "Psi", "Ω": "Omega",
}
SYMBOL_ALIASES = {
    "˙": ["\\dot", "˙", "\u0307"], "¨": ["\\ddot", "¨", "\u0308"],
    "×": ["\\times", "×"], "·": ["\\cdot", "·", "\\boldsymbol"], "⋅": ["\\cdot", "⋅"],
    "∥": ["\\|", "∥", "\\parallel", "\\lVert", "\\Vert"], "‖": ["\\|", "‖", "\\parallel", "\\lVert"],
    "∝": ["\\propto", "∝"], "∈": ["\\in", "∈"], "≤": ["\\le", "\\leq", "≤"], "≥": ["\\ge", "\\geq", "≥"],
    "→": ["\\rightarrow", "\\to", "→"], "≡": ["\\equiv", "≡"], "∑": ["\\sum", "∑"], "∞": ["\\infty", "∞"],
    "∂": ["\\partial", "∂"], "∫": ["\\int", "∫"], "⊥": ["\\perp", "⊥"], "≈": ["\\approx", "≈"],
    "≃": ["\\simeq", "≃"], "∼": ["\\sim", "∼"], "≠": ["\\neq", "≠"], "∪": ["\\cup", "∪"],
    "−": ["-", "−"], "∗": ["*", "∗", "\\ast"], "±": ["±", "\\pm"], "∇": ["\\nabla", "∇"],
}

RE_NUM = re.compile(r"\d+\.\d+|\d{2,}")
RE_WORD = re.compile(r"[A-Za-z][A-Za-z']{2,}")
RE_CJK = re.compile(r"[\u4e00-\u9fff]+")


def flat(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("\u00ad", "")
    s = re.sub(r"[\s\u200b]+", "", s)
    for ch in ("-", "–", "—", "−", "_"):
        s = s.replace(ch, "")
    return s


def tokens_of(s: str):
    s = unicodedata.normalize("NFKC", s or "")
    nums = set(RE_NUM.findall(s))
    words = {w.lower() for w in RE_WORD.findall(s) if w.lower() not in STOP}
    cjk = set()
    for run in RE_CJK.findall(s):
        if len(run) == 1:
            cjk.add(run)
        else:
            cjk.update(run[i:i + 2] for i in range(len(run) - 1))
    return nums, words | cjk


def symbols_of(s: str):
    s = unicodedata.normalize("NFKC", s or "")
    out = []
    for ch in s:
        if ch in GREEK or ch in SYMBOL_ALIASES or ch in ("^", "_"):
            out.append(ch)
    return sorted(set(out))


def symbol_hit(ch: str, raw_text: str, low_text: str) -> bool:
    if ch == "^":
        return "^" in raw_text or "^" in raw_text.replace(" ", "")
    if ch == "_":
        return "_" in raw_text
    if ch in GREEK:
        name = GREEK[ch]
        latex = "\\" + name
        if ch in raw_text:
            return True
        if latex in raw_text:
            return True
        if ch.lower() in low_text and ch.islower():
            return True
        return False
    for al in SYMBOL_ALIASES.get(ch, [ch]):
        if al in raw_text or al in low_text:
            return True
    return False


def num_set_of(text: str):
    # 兼容 LaTeX/公式识别里小数点两侧带空格的情况（如 "0 . 1" → "0.1"）
    t = re.sub(r"(\d)\s*\.\s*(\d)", r"\1.\2", text or "")
    return set(RE_NUM.findall(unicodedata.normalize("NFKC", t)))


def row_stats(anchor_nums, rows):
    """rows: list[str]；返回该题的 max 单行覆盖比例与是否完整（按数字 token 精确匹配，避免跨单元格/子串误命中）。"""
    if not anchor_nums:
        return None, None
    best = 0.0
    for r in rows:
        if not r:
            continue
        rn = num_set_of(r)
        if not rn:
            continue
        hits = sum(1 for n in anchor_nums if n in rn)
        cov = hits / len(anchor_nums)
        if cov > best:
            best = cov
            if best == 1.0:
                break
    return round(best, 3), best == 1.0


def get_engine_views(work: Path, m: dict, key: str):
    """返回 {engine_name: {status, text_raw, rows, tables_text, n_tables, tables, formula_blocks, n_picture, elapsed_s}}"""
    views = {}
    base_p = work / "normalized" / "baseline" / f"{key}.json"
    base = json.loads(base_p.read_text(encoding="utf-8")) if base_p.exists() else None
    # 1) baseline_pymupdf
    if base:
        blocks = base.get("blocks") or []
        lines = []
        for b in blocks:
            lines.extend([ln for ln in (b.get("text") or "").splitlines() if ln.strip()])
        views["baseline_pymupdf"] = {
            "status": base.get("status"), "text_raw": base.get("markdown_full") or "", "rows": lines,
            "tables_text": "", "n_tables": 0, "tables": [], "formula_blocks": [], "n_picture": 0,
            "elapsed_s": base.get("elapsed_s"), "note": "PyMuPDF 文字层（无表格结构）",
        }
        # 2) task_blocks
        tb = base.get("task_blocks") or []
        if tb:
            lines = []
            for b in tb:
                lines.extend([ln for ln in (b.get("text_coalesced") or "").splitlines() if ln.strip()])
            views["baseline_task_blocks"] = {
                "status": "ok", "text_raw": "\n".join(b.get("text_coalesced") or "" for b in tb), "rows": lines,
                "tables_text": "", "n_tables": 0, "tables": [], "formula_blocks": [], "n_picture": 0,
                "elapsed_s": None, "note": "task_blocks COALESCE(translated,text)（现有问答上下文）",
            }
        else:
            views["baseline_task_blocks"] = {"status": "na", "note": "该文档无本地任务（D5/D7）", "text_raw": "",
                                              "rows": [], "n_tables": 0, "tables": [], "formula_blocks": [],
                                              "n_picture": 0, "elapsed_s": None}
        # 3) line1_ocr
        ocr = base.get("ocr_blocks_line1") or []
        if ocr:
            views["line1_ocr"] = {
                "status": "ok", "text_raw": "\n".join(x.get("text") or "" for x in ocr),
                "rows": [x.get("text") or "" for x in ocr if (x.get("text") or "").strip()],
                "tables_text": "", "n_tables": 0, "tables": [], "formula_blocks": [], "n_picture": 0,
                "elapsed_s": None, "note": "线① OCR 产物（只作扫描页参照）",
            }
        else:
            views["line1_ocr"] = {"status": "na", "note": "仅扫描页 D9/D10 有", "text_raw": "", "rows": [],
                                  "n_tables": 0, "tables": [], "formula_blocks": [], "n_picture": 0, "elapsed_s": None}
    # docling / mineru
    for eng in ("docling", "mineru"):
        p = work / "normalized" / eng / f"{key}.json"
        if not p.exists():
            views[eng] = {"status": "missing", "text_raw": "", "rows": [], "tables_text": "", "n_tables": 0,
                          "tables": [], "formula_blocks": [], "n_picture": 0, "elapsed_s": None}
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        blocks = d.get("blocks") or []
        tables = d.get("tables") or []
        rows = []
        table_texts = []
        for t in tables:
            for r in t.get("rows") or []:
                joined = " ".join(x for x in r if x)
                rows.append(joined)
                table_texts.append(joined)
        formulas = [b.get("text") or "" for b in blocks if b.get("kind") == "formula"]
        if eng == "mineru":
            formulas = formulas + list(d.get("inline_formulas") or [])
        # 行候选：表格行 + 文本行（T5/正文 anchor 需要文本行）
        for b in blocks:
            if b.get("kind") in ("table",):
                continue
            txt = b.get("text") or ""
            if txt.strip():
                rows.extend([ln for ln in txt.splitlines() if ln.strip()])
        views[eng] = {
            "status": d.get("status"), "text_raw": d.get("markdown_full") or "", "rows": rows,
            "tables_text": "\n".join(table_texts), "n_tables": len(tables), "tables": tables,
            "formula_blocks": formulas, "n_picture": sum(1 for b in blocks if b.get("kind") == "picture" or b.get("label") in ("image", "chart")),
            "elapsed_s": d.get("elapsed_s"),
            "note": d.get("error") or "",
            "caption_texts": [c for t in tables for c in (t.get("captions") or [])] + [b.get("text") or "" for b in blocks if b.get("kind") == "caption"],
        }
    return views


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--results", required=True)
    args = ap.parse_args()

    eval_rows = [json.loads(l) for l in Path(args.eval).read_text(encoding="utf-8").splitlines() if l.strip()]
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    work = Path(args.work)
    res_dir = Path(args.results)
    res_dir.mkdir(parents=True, exist_ok=True)

    # 参考表格形状（人工按原页/表题与两引擎交叉核对；用于结构审计，不是引擎输出）
    REF_TABLES = {
        "D3_p13": [{"name": "Table A.1", "rows": 49, "cols": 9}],
        "D3_p22": [{"name": f"Table E.{i}", "rows": 10, "cols": 7} for i in (5, 6, 7, 8)],
        "D4_p8": [{"name": "Table 1", "rows": 9, "cols": 14}, {"name": "Table 2", "rows": 7, "cols": 4},
                  {"name": "Table 3", "rows": 6, "cols": 4}],
        "D5_p5": [{"name": "Table 1", "rows": 24, "cols": 14},
                  {"name": "Table 2 (6 panels a-f)", "rows": None, "cols": None}],
    }

    engines = ["baseline_pymupdf", "baseline_task_blocks", "docling", "mineru", "line1_ocr"]
    page_out = []
    detail_out = []
    agg = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))  # engine -> qtype -> metric sums
    agg["_by_purpose"] = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))

    def new_acc():
        return {"n_items": 0, "n_with_anchor": 0,
                "num_total": 0, "num_hits": 0, "tok_total": 0, "tok_hits": 0,
                "sym_total": 0, "sym_hits": 0,
                "row_items": 0, "row_cov_sum": 0.0, "row_complete": 0,
                "table_items": 0, "table_num_total": 0, "table_num_hits": 0}

    for m in manifest:
        alias, page, purpose = m["alias"], m["page"], m["purpose"]
        key = f"{alias}_p{page}"
        items = [r for r in eval_rows if r["doc_alias"] == alias and r["page"] == page]
        views = get_engine_views(work, m, key)
        page_rec = {"alias": alias, "sha12": m["sha12"], "page": page, "purpose": purpose, "key": key,
                    "n_items": len(items),
                    "qtypes": dict(sorted({r["question_type"]: sum(1 for x in items if x["question_type"] == r["question_type"]) for r in items}.items())),
                    "engines": {}}
        for eng in engines:
            v = views.get(eng)
            raw = v.get("text_raw") or ""
            raw_low = raw.lower()
            flat_text = flat(raw)
            num_set = num_set_of(raw)
            rows = v.get("rows") or []
            table_nums = num_set_of(v.get("tables_text") or "")
            acc = new_acc()
            for it in items:
                acc["n_items"] += 1
                aq = it.get("anchor_quote")
                if not aq:
                    continue
                acc["n_with_anchor"] += 1
                nums, toks = tokens_of(aq)
                all_toks = set(nums) | toks
                # token / num recall（数字按 token 集合精确匹配；词/中文按去空白连字符子串匹配）
                nh = sum(1 for n in nums if n in num_set)
                th = nh + sum(1 for t in (all_toks - nums) if flat(t) in flat_text)
                acc["num_total"] += len(nums)
                acc["num_hits"] += nh
                acc["tok_total"] += len(all_toks)
                acc["tok_hits"] += th
                # symbols
                syms = symbols_of(aq)
                sh = sum(1 for s in syms if symbol_hit(s, raw, raw_low))
                acc["sym_total"] += len(syms)
                acc["sym_hits"] += sh
                # rows
                cov, complete = row_stats(nums, rows)
                if cov is not None:
                    acc["row_items"] += 1
                    acc["row_cov_sum"] += cov
                    acc["row_complete"] += 1 if complete else 0
                    if v.get("n_tables", 0) > 0:
                        acc["table_items"] += 1
                        acc["table_num_total"] += len(nums)
                        acc["table_num_hits"] += sum(1 for n in nums if n in table_nums)
                detail_out.append({
                    "key": key, "sample_id": it["sample_id"], "qtype": it["question_type"], "engine": eng,
                    "has_anchor": True,
                    "nums": sorted(nums), "num_hits": [n for n in nums if n in num_set],
                    "num_miss": [n for n in nums if n not in num_set],
                    "tok_total": len(all_toks), "tok_hits": th,
                    "sym_total": len(syms), "sym_hits": sh,
                    "row_cov": cov, "row_complete": complete,
                })
            def ratio(a, b):
                return round(a / b, 4) if b else None
            fm = v.get("formula_blocks") or []
            n_f = len(fm)
            n_sub = sum(1 for x in fm if ("^" in x or "_" in x or "\\dot" in x or "\\ddot" in x or "\\frac" in x))
            e = {
                "status": v.get("status"), "elapsed_s": v.get("elapsed_s"), "text_chars": len(raw),
                "n_tables": v.get("n_tables", 0),
                "table_shapes": [[t.get("n_rows"), t.get("n_cols")] for t in (v.get("tables") or [])],
                "n_formula_items": n_f,
                "n_subsup_items": n_sub,
                "subsup_rate": round(n_sub / n_f, 3) if n_f else None,
                "n_picture": v.get("n_picture", 0),
                "n_items": acc["n_items"], "n_with_anchor": acc["n_with_anchor"],
                "num_recall": ratio(acc["num_hits"], acc["num_total"]),
                "token_recall": ratio(acc["tok_hits"], acc["tok_total"]),
                "symbol_recall": ratio(acc["sym_hits"], acc["sym_total"]),
                "row_items": acc["row_items"],
                "row_coverage": round(acc["row_cov_sum"] / acc["row_items"], 4) if acc["row_items"] else None,
                "row_complete_rate": ratio(acc["row_complete"], acc["row_items"]),
                "table_num_recall": ratio(acc["table_num_hits"], acc["table_num_total"]) if v.get("n_tables", 0) > 0 else None,
                "note": v.get("note", ""),
            }
            page_rec["engines"][eng] = e
            if v.get("status") == "na":
                continue
            # per qtype 汇总（用 detail 明细二次汇总）
            for qt in sorted({r["question_type"] for r in items}):
                sub = [d for d in detail_out if d["key"] == key and d["engine"] == eng and d["qtype"] == qt]
                n_tot_num = sum(len(d["nums"]) for d in sub)
                n_hit_num = sum(len(d["num_hits"]) for d in sub)
                n_tok = sum(d["tok_total"] for d in sub)
                n_tok_hit = sum(d["tok_hits"] for d in sub)
                n_sym = sum(d["sym_total"] for d in sub)
                n_sym_hit = sum(d["sym_hits"] for d in sub)
                rc = [d["row_cov"] for d in sub if d["row_cov"] is not None]
                for a in (agg[eng][qt], agg[eng]["ALL"], agg["_by_purpose"][purpose][eng]):
                    a["n_items"] += len(sub)
                    a["n_with_anchor"] += sum(1 for d in sub if d.get("has_anchor"))
                    a["num_total"] += n_tot_num
                    a["num_hits"] += n_hit_num
                    a["tok_total"] += n_tok
                    a["tok_hits"] += n_tok_hit
                    a["sym_total"] += n_sym
                    a["sym_hits"] += n_sym_hit
                    a["row_items"] += len(rc)
                    a["row_cov_sum"] += sum(rc)
                    a["row_complete"] += sum(1 for d in sub if d["row_complete"])
                    if v.get("n_tables", 0) > 0:
                        a["table_items"] += len(sub)
                        a["table_num_total"] += n_tot_num
                        a["table_num_hits"] += n_hit_num
        page_out.append(page_rec)
        print("done", key, flush=True)

    def finish(a):
        d = dict(a)
        d["num_recall"] = round(a["num_hits"] / a["num_total"], 4) if a["num_total"] else None
        d["token_recall"] = round(a["tok_hits"] / a["tok_total"], 4) if a["tok_total"] else None
        d["symbol_recall"] = round(a["sym_hits"] / a["sym_total"], 4) if a["sym_total"] else None
        d["row_coverage"] = round(a["row_cov_sum"] / a["row_items"], 4) if a["row_items"] else None
        d["row_complete_rate"] = round(a["row_complete"] / a["row_items"], 4) if a["row_items"] else None
        d["table_num_recall"] = round(a["table_num_hits"] / a["table_num_total"], 4) if a["table_num_total"] else None
        return d

    summary = {"engines": {}, "by_purpose": {}, "table_audit": {}}
    for eng in engines:
        summary["engines"][eng] = {"ALL": finish(agg[eng]["ALL"]),
                                   "by_qtype": {qt: finish(agg[eng][qt]) for qt in sorted(k for k in agg[eng] if k != "ALL")}}
    for purpose, em in agg["_by_purpose"].items():
        summary["by_purpose"][purpose] = {eng: finish(em[eng]) for eng in engines}
    # 表格结构审计
    for key, ref in REF_TABLES.items():
        pr = next((p for p in page_out if p["key"] == key), None)
        if not pr:
            continue
        aud = {"reference": ref, "engines": {}}
        for eng in ("baseline_pymupdf", "baseline_task_blocks", "docling", "mineru"):
            e = pr["engines"].get(eng, {})
            aud["engines"][eng] = {"status": e.get("status"), "n_tables": e.get("n_tables"),
                                   "table_shapes": e.get("table_shapes"), "table_num_recall": e.get("table_num_recall"),
                                   "row_coverage": e.get("row_coverage"), "row_complete_rate": e.get("row_complete_rate")}
        summary["table_audit"][key] = aud

    # docling/mineru 表格数值重合（单独重读，避免缓存复杂化）
    for key in REF_TABLES:
        def tnums(eng):
            p = work / "normalized" / eng / f"{key}.json"
            if not p.exists():
                return set()
            d = json.loads(p.read_text(encoding="utf-8"))
            s = " ".join(" ".join(r) for t in d.get("tables") or [] for r in t.get("rows") or [])
            return num_set_of(s)
        a, b = tnums("docling"), tnums("mineru")
        if a or b:
            summary["table_audit"][key]["docling_mineru_table_num_jaccard"] = round(len(a & b) / len(a | b), 3)
            summary["table_audit"][key]["docling_table_num_n"] = len(a)
            summary["table_audit"][key]["mineru_table_num_n"] = len(b)
            summary["table_audit"][key]["only_docling"] = sorted(a - b)[:20]
            summary["table_audit"][key]["only_mineru"] = sorted(b - a)[:20]

    (res_dir / "page_metrics.json").write_text(json.dumps({"pages": page_out}, ensure_ascii=False, indent=1), encoding="utf-8")
    (res_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (work / "metrics_detail.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in detail_out), encoding="utf-8")
    print("WROTE", res_dir / "page_metrics.json", res_dir / "summary.json", flush=True)


if __name__ == "__main__":
    main()
