"""Compute Stage 0.3 baseline metrics from eval set + locked answers + judge results."""
from __future__ import annotations
import argparse, collections, json, os

def agg(rows):
    n = len(rows)
    if not n:
        return {"n": 0, "correct": 0, "partial": 0, "incorrect": 0, "pass_rate": 0.0, "weighted_score": 0.0, "partial_rate": 0.0}
    c = sum(1 for r in rows if r["verdict"] == "correct")
    p = sum(1 for r in rows if r["verdict"] == "partial")
    i = sum(1 for r in rows if r["verdict"] == "incorrect")
    return {"n": n, "correct": c, "partial": p, "incorrect": i,
            "pass_rate": round(c / n, 4), "weighted_score": round((c + 0.5 * p) / n, 4),
            "partial_rate": round(p / n, 4)}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", default=os.path.join("evals", "stage0", "02_eval_set_samples.jsonl"))
    ap.add_argument("--answers", required=True)
    ap.add_argument("--judge", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    ev = [json.loads(l) for l in open(args.eval, encoding="utf-8") if l.strip()]
    ans = {r["sample_id"]: r for r in (json.loads(l) for l in open(args.answers, encoding="utf-8") if l.strip())}
    jd = {r["sample_id"]: r for r in (json.loads(l) for l in open(args.judge, encoding="utf-8") if l.strip())}
    assert len(ev) == 300 and len(ans) == 300 and len(jd) == 300, (len(ev), len(ans), len(jd))
    rows = []
    for e in ev:
        j = jd[e["sample_id"]]
        a = ans[e["sample_id"]]
        rows.append({**e, **j, "answer": a.get("answer", ""), "answer_error": a.get("error", ""),
                     "context_source": a.get("context_source", ""), "mode": a.get("mode", "")})
    out = {"total": agg(rows), "buckets": {}}
    out["d3"] = agg([r for r in rows if r["doc_alias"] == "D3"])
    out["non_d3"] = agg([r for r in rows if r["doc_alias"] != "D3"])
    docs = sorted({r["doc_alias"] for r in rows}, key=lambda x: int(x[1:]))
    per_doc = []
    for d in docs:
        rr = [r for r in rows if r["doc_alias"] == d]
        per_doc.append({"doc_alias": d, **agg(rr)})
    out["per_doc"] = per_doc
    rates = [x["pass_rate"] for x in per_doc if x["n"] > 0]
    out["macro_doc_avg_pass_rate"] = round(sum(rates) / len(rates), 4) if rates else 0.0
    out["macro_doc_avg_weighted"] = round(sum(x["weighted_score"] for x in per_doc) / len(per_doc), 4)
    for key, field in [("by_question_type", "question_type"), ("by_evidence_status", "evidence_status"), ("by_source_channel", "source_channel")]:
        vals = sorted({r[field] for r in rows})
        out["buckets"][key] = {v: agg([r for r in rows if r[field] == v]) for v in vals}
    out["buckets"]["by_refusal_category_T8"] = {v: agg([r for r in rows if r["question_type"] == "T8" and r["refusal_reason_category"] == v])
                                                 for v in sorted({r["refusal_reason_category"] for r in rows if r["question_type"] == "T8"})}
    out["buckets"]["by_context_source"] = {}
    for v in sorted({r["context_source"] for r in rows}):
        out["buckets"]["by_context_source"][v] = agg([r for r in rows if r["context_source"] == v])
    out["answer_errors"] = sum(1 for r in rows if r.get("answer_error"))
    out["empty_answers"] = sum(1 for r in rows if not (r.get("answer") or "").strip())
    # typical errors per type (all incorrect/partial, capped later in report)
    wrong = [{"sample_id": r["sample_id"], "doc_alias": r["doc_alias"], "question_type": r["question_type"],
              "evidence_status": r["evidence_status"], "source_channel": r["source_channel"],
              "verdict": r["verdict"], "question": r["question"], "answer_excerpt": (r.get("answer") or "")[:260],
              "reference_excerpt": (r.get("answer_draft") or "")[:260], "judge_reason": r.get("reason", "")}
             for r in rows if r["verdict"] != "correct"]
    out["wrong_count"] = len(wrong)
    out["wrong_examples"] = wrong
    json.dump(out, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ["total", "d3", "non_d3", "macro_doc_avg_pass_rate", "macro_doc_avg_weighted", "buckets", "answer_errors", "empty_answers"]}, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
