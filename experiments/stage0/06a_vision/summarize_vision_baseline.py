"""Aggregate Stage 0.6.2 (0.6a) visual-read baseline results.

Reads 06a_vision_results.json + 06a_vision_grades.json + samples.json and writes
06a_vision_summary.json. No network calls, no key access.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = json.loads((HERE / "06a_vision_results.json").read_text(encoding="utf-8"))
GRADES = json.loads((HERE / "06a_vision_grades.json").read_text(encoding="utf-8"))["grades"]
CFG = json.loads((HERE / "samples.json").read_text(encoding="utf-8"))
SAMPLES = {s["sample_id"]: s for s in CFG["samples"]}
CONDS = ["A_page150", "B_roi150", "C_roi300"]
COND_LABEL = {"A_page150": "A 整页150dpi", "B_roi150": "B 裁剪150dpi", "C_roi300": "C 裁剪300dpi"}


def norm_text(val) -> str:
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False)


def bbox_metrics(entry: dict):
    p = entry.get("parsed") or {}
    bb = p.get("bbox")
    w, h = entry["image_px"]
    out = {"bbox_present": False, "bbox_valid": False, "bbox_null": bb is None, "bbox_full_image": False}
    if isinstance(bb, (list, tuple)) and len(bb) == 4 and all(isinstance(v, (int, float)) for v in bb):
        x0, y0, x1, y1 = [float(v) for v in bb]
        out["bbox_present"] = True
        valid = (0 <= x0 < x1 <= w) and (0 <= y0 < y1 <= h)
        out["bbox_valid"] = valid
        if valid:
            area = (x1 - x0) * (y1 - y0) / (w * h)
            out["bbox_area_frac"] = round(area, 4)
            out["bbox_full_image"] = area >= 0.9
            if entry["condition"] == "A_page150":
                scale = entry["dpi"] / 72.0
                roi = entry["roi_page_pts"]
                tx0, ty0, tx1, ty1 = [v * scale for v in roi]
                ix0, iy0 = max(x0, tx0), max(y0, ty0)
                ix1, iy1 = min(x1, tx1), min(y1, ty1)
                inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
                union = (x1 - x0) * (y1 - y0) + (tx1 - tx0) * (ty1 - ty0) - inter
                out["iou_with_target_px"] = round(inter / union, 3) if union > 0 else 0.0
                out["target_intersect_ratio"] = round(inter / ((tx1 - tx0) * (ty1 - ty0)), 3)
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                out["center_in_target"] = bool(tx0 <= cx <= tx1 and ty0 <= cy <= ty1)
    return out


rows = []
for key, entry in RES.items():
    if not entry.get("ok"):
        continue
    sid, cond = key.split("__")
    s = SAMPLES[sid]
    grade, why = GRADES[sid][cond]
    p = entry.get("parsed") or {}
    ans_text = norm_text(p.get("answer"))
    full_text = ans_text + " " + norm_text(p.get("evidence_quote"))
    keys = s.get("key_checks", [])
    hits_ans = [k for k in keys if k.lower() in ans_text.lower()] if keys else []
    hits_full = [k for k in keys if k.lower() in full_text.lower()] if keys else []
    row = {
        "sample_id": sid, "doc_alias": s["doc_alias"], "page": s["page"],
        "question_type": s["question_type"], "group": s["group"],
        "evidence_status_eval": s["evidence_status_eval"], "condition": cond,
        "grade": grade, "grade_note": why,
        "parse_ok": entry["parse_ok"], "unreadable_flag": p.get("unreadable"),
        "confidence": p.get("confidence"), "latency_ms": entry["latency_ms"],
        "total_tokens": entry["usage"].get("total_tokens"),
        "key_check_hits_answer": hits_ans, "key_check_hits_full": hits_full,
        "key_check_total": len(keys),
        "image_px": entry["image_px"], "image_bytes": entry["image_bytes"],
    }
    row.update(bbox_metrics(entry))
    rows.append(row)

summary = {"n_calls": len(rows), "conditions": {}, "by_group_condition": {}, "by_qtype_condition": {},
           "by_status_condition": {}, "overall": {}, "conflict_samples": {}, "unreadable_cases": []}

for cond in CONDS:
    sub = [r for r in rows if r["condition"] == cond]
    c = Counter(r["grade"] for r in sub)
    n = len(sub)
    summary["conditions"][cond] = {
        "label": COND_LABEL[cond], "n": n, "correct": c.get("C", 0), "partial": c.get("P", 0),
        "fail": c.get("F", 0), "parse_fail": c.get("X", 0),
        "strict_pass_rate": round(c.get("C", 0) / n, 4) if n else None,
        "weighted_score": round((c.get("C", 0) + 0.5 * c.get("P", 0)) / n, 4) if n else None,
        "mean_latency_ms": round(sum(r["latency_ms"] for r in sub) / n, 1) if n else None,
        "total_tokens": sum(r["total_tokens"] for r in sub),
        "key_hits_answer_rate": round(sum(len(r["key_check_hits_answer"]) for r in sub) / max(1, sum(r["key_check_total"] for r in sub)), 4),
        "key_hits_full_rate": round(sum(len(r["key_check_hits_full"]) for r in sub) / max(1, sum(r["key_check_total"] for r in sub)), 4),
        "parsed_json_rate": round(sum(1 for r in sub if r["parse_ok"]) / n, 4),
        "bbox_present": sum(1 for r in sub if r["bbox_present"]),
        "bbox_null": sum(1 for r in sub if r["bbox_null"]),
        "bbox_valid": sum(1 for r in sub if r["bbox_valid"]),
        "bbox_full_image": sum(1 for r in sub if r["bbox_full_image"]),
    }

# A-condition bbox localization quality (only where page coords vs target ROI are comparable)
a_rows = [r for r in rows if r["condition"] == "A_page150" and r["bbox_valid"]]
summary["bbox_A_vs_target"] = {
    "valid_bboxes": len(a_rows),
    "iou_gt_0": sum(1 for r in a_rows if r.get("iou_with_target_px", 0) > 0),
    "iou_ge_0.3": sum(1 for r in a_rows if r.get("iou_with_target_px", 0) >= 0.3),
    "iou_ge_0.5": sum(1 for r in a_rows if r.get("iou_with_target_px", 0) >= 0.5),
    "center_in_target": sum(1 for r in a_rows if r.get("center_in_target")),
    "full_image_bbox": sum(1 for r in a_rows if r["bbox_full_image"]),
    "per_sample": [{"sample_id": r["sample_id"], "iou": r.get("iou_with_target_px"),
                    "center_in_target": r.get("center_in_target"), "area_frac": r.get("bbox_area_frac"),
                    "full_image": r["bbox_full_image"]} for r in a_rows],
}

for dim, keyname in [("group", "by_group_condition"), ("question_type", "by_qtype_condition"), ("evidence_status_eval", "by_status_condition")]:
    groups = sorted({r[dim] for r in rows})
    for g in groups:
        summary[keyname][g] = {}
        for cond in CONDS:
            sub = [r for r in rows if r[dim] == g and r["condition"] == cond]
            c = Counter(r["grade"] for r in sub)
            summary[keyname][g][cond] = {"n": len(sub), "C": c.get("C", 0), "P": c.get("P", 0), "F": c.get("F", 0), "X": c.get("X", 0)}

c_all = Counter(r["grade"] for r in rows)
summary["overall"] = {"n": len(rows), "C": c_all.get("C", 0), "P": c_all.get("P", 0), "F": c_all.get("F", 0), "X": c_all.get("X", 0),
                      "strict_pass_rate": round(c_all.get("C", 0) / len(rows), 4),
                      "weighted_score": round((c_all.get("C", 0) + 0.5 * c_all.get("P", 0)) / len(rows), 4)}

for sid, s in SAMPLES.items():
    if s["evidence_status_eval"] == "conflict":
        summary["conflict_samples"][sid] = {cond: {"grade": GRADES[sid][cond][0], "note": GRADES[sid][cond][1]} for cond in CONDS}

for r in rows:
    if r["unreadable_flag"] is True:
        summary["unreadable_cases"].append({"sample_id": r["sample_id"], "condition": r["condition"], "grade": r["grade"]})

out = {"note": "Aggregated from 06a_vision_results.json + 06a_vision_grades.json (manual agent grading; reference answers pending_human_verification).",
       "summary": summary, "rows": rows}
(HERE / "06a_vision_summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print(json.dumps({k: summary[k] for k in ("overall", "conditions", "bbox_A_vs_target", "by_group_condition", "by_qtype_condition", "by_status_condition", "unreadable_cases")}, ensure_ascii=False, indent=1))
