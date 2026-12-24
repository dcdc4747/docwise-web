"""Stage 0.6.2 (0.6a) visual direct-read baseline on the Q&A/Agent line only.

Compares three image conditions per selected eval sample with glm-4v-flash:
  A_page150 : whole page rendered at 150 dpi
  B_roi150  : target-region crop at 150 dpi
  C_roi300  : same target-region crop at 300 dpi

Reads ZHIPU_API_KEY from backend/.env at runtime; never prints/writes the key.
Raw large images are written to the external work dir (default:
<workspace>/.stage0_work_0.2/06a_vision/images). Only lightweight JSON results
are written into the repo.

Usage:
  python run_vision_baseline.py [--smoke] [--max-attempts 60] [--sleep 1.2]
                                 [--only S02-012] [--conditions A_page150,B_roi150]
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pymupdf

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
WORKSPACE = REPO.parent
EVAL_PATH = REPO / "evals" / "stage0" / "02_eval_set_samples.jsonl"
ENV_PATH = REPO / "backend" / ".env"
SAMPLES_PATH = HERE / "samples.json"
RESULTS_PATH = HERE / "06a_vision_results.json"
USAGE_SUMMARY_PATH = HERE / "06a_vision_usage_summary.json"
DEFAULT_WORK = WORKSPACE / ".stage0_work_0.2" / "06a_vision"
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
MODEL = "glm-4v-flash"

VIEW_DESC = {
    "A_page150": "整页渲染图（150 dpi，未裁剪）。画面中可能有多张图、表格或正文，请先定位与问题相关的图/表/区域，不要被无关内容干扰。",
    "B_roi150": "目标区域的裁剪图（150 dpi，从整页按页面坐标裁剪得到）。画面只包含与问题相关的局部区域（可能含少量上下文）。",
    "C_roi300": "目标区域的放大裁剪图（300 dpi，裁剪范围与 150 dpi 裁剪图相同）。画面只包含与问题相关的局部区域，细节更大。",
}


def load_env_key(name: str) -> str:
    if not ENV_PATH.exists():
        raise SystemExit("backend/.env not found")
    with open(ENV_PATH, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == name:
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    raise SystemExit(f"missing env key: {name}")


def load_eval() -> dict:
    rows = {}
    with open(EVAL_PATH, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                rows[r["sample_id"]] = r
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_prompt(question: str, page: int, cond: str, w: int, h: int) -> str:
    return (
        "你是文档问答的视觉读取器。只依据本轮提供的这一张图像作答，不使用外部知识，不猜测、不编造。\n"
        f"图像类型：{VIEW_DESC[cond]}\n"
        f"图像像素尺寸：宽 {w} px，高 {h} px（坐标原点在图像左上角，x 向右、y 向下）。\n"
        f"页码：这是原始文档的第 {page} 页（页码从 1 起，供 page 字段填写）。\n"
        f"问题：{question}\n\n"
        "请只输出一个 JSON 对象（不要 Markdown 代码块、不要任何额外文字），字段固定如下：\n"
        '{"answer": "简洁答案；必须写出题目要求的数值/符号/术语，保持原样的大小写、上下标、括号和单位", '
        '"evidence_quote": "支撑答案的图像内短原文或图形标签（不超过 60 字）；纯图形特征则简短描述", '
        f'"page": {page}, "bbox": [x0, y0, x1, y1], "confidence": "high|medium|low", "unreadable": false}}\n'
        "要求：\n"
        "1) bbox 为支撑答案的证据区域在本次输入图像中的像素坐标（左上为原点，x0<x1，y0<y1）；无法定位时填 null。\n"
        '2) 若图像中找不到作答所需信息、或文字/符号太小无法辨认，answer 填 "无法从图像确认"，unreadable 填 true；不要编造。\n'
        "3) 多小问的题目要逐项回答，不要遗漏。"
    )


def parse_json_answer(content: str):
    if not isinstance(content, str):
        return None, "content_not_str"
    text = content.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    if start < 0:
        return None, "no_json_object"
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[start:])
        if isinstance(obj, dict):
            return obj, None
        return None, "json_not_object"
    except Exception as exc:  # noqa: BLE001
        return None, f"json_decode_error: {type(exc).__name__}"


def post_once(img_bytes: bytes, prompt: str, key: str):
    b64 = base64.b64encode(img_bytes).decode("ascii")
    payload = {
        "model": MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
        "temperature": 0.0,
        "max_tokens": 800,
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)
    content = data["choices"][0]["message"]["content"]
    usage = data.get("usage", {}) or {}
    return content, usage


def append_jsonl(path: Path, obj: dict) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def count_attempts(calls_log: Path) -> int:
    if not calls_log.exists():
        return 0
    with open(calls_log, encoding="utf-8") as fh:
        return sum(1 for line in fh if line.strip())


def save_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true", help="run only the first pending condition of the first sample")
    ap.add_argument("--max-attempts", type=int, default=60, help="hard cap on total HTTP image sends from this script (incl. retries)")
    ap.add_argument("--sleep", type=float, default=1.2, help="polite delay between calls (seconds)")
    ap.add_argument("--only", default="", help="comma-separated sample_ids")
    ap.add_argument("--conditions", default="", help="comma-separated condition names")
    ap.add_argument("--work", default=str(DEFAULT_WORK))
    ap.add_argument("--max-per-call", type=int, default=4, help="max HTTP attempts per condition (incl. first)")
    args = ap.parse_args()

    work = Path(args.work)
    img_dir = work / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    calls_log = work / "calls_log.jsonl"

    cfg = json.loads(SAMPLES_PATH.read_text(encoding="utf-8"))
    samples = cfg["samples"]
    cond_names = list(cfg["conditions"].keys())
    if args.conditions:
        cond_names = [c.strip() for c in args.conditions.split(",") if c.strip()]
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    if only:
        samples = [s for s in samples if s["sample_id"] in only]
    if args.smoke:
        samples = samples[:1]
        cond_names = cond_names[:1]

    eval_rows = load_eval()
    doc_paths = json.loads((work / "doc_paths.json").read_text(encoding="utf-8"))
    key = load_env_key("ZHIPU_API_KEY")
    results = json.loads(RESULTS_PATH.read_text(encoding="utf-8")) if RESULTS_PATH.exists() else {}

    attempts_total = count_attempts(calls_log)
    print(f"resume: existing_results={len(results)} attempts_so_far={attempts_total} max_attempts={args.max_attempts}", flush=True)

    # verify PDF hashes once per doc
    doc_sha_verified: dict[str, str] = {}
    doc_objs: dict[str, pymupdf.Document] = {}

    def get_doc(alias: str):
        if alias in doc_objs:
            return doc_objs[alias]
        rel = doc_paths[alias]
        pdf_path = WORKSPACE / rel
        digest = sha256_file(pdf_path)
        expected = next(r["doc_sha256"] for r in eval_rows.values() if r["doc_alias"] == alias)
        if digest != expected:
            raise SystemExit(f"sha256 mismatch for {alias}")
        doc_sha_verified[alias] = digest
        doc = pymupdf.open(pdf_path)
        doc_objs[alias] = doc
        return doc

    stopped_for_budget = False
    for s in samples:
        sid = s["sample_id"]
        if sid not in eval_rows:
            raise SystemExit(f"unknown sample_id {sid}")
        ev = eval_rows[sid]
        if ev["doc_alias"] != s["doc_alias"] or int(ev["page"]) != int(s["page"]):
            raise SystemExit(f"sample metadata mismatch for {sid}")
        q = ev["question"]
        doc = get_doc(s["doc_alias"])
        page_obj = doc[s["page"] - 1]
        page_w, page_h = page_obj.rect.width, page_obj.rect.height
        roi = [float(v) for v in s["roi"]]
        if roi[0] < 0 or roi[1] < 0 or roi[2] > page_w + 0.01 or roi[3] > page_h + 0.01:
            raise SystemExit(f"roi outside page for {sid}: {roi} vs {page_w}x{page_h}")

        for cond in cond_names:
            if stopped_for_budget:
                break
            key_id = f"{sid}__{cond}"
            if key_id in results and results[key_id].get("ok"):
                continue
            cspec = cfg["conditions"][cond]
            dpi = int(cspec["dpi"])
            if cspec["kind"] == "page":
                clip = None
                clip_rect = [0.0, 0.0, round(page_w, 2), round(page_h, 2)]
            else:
                clip = pymupdf.Rect(*roi)
                clip_rect = roi
            pix = page_obj.get_pixmap(dpi=dpi, clip=clip, alpha=False)
            img_name = f"{key_id}.png"
            img_path = img_dir / img_name
            pix.save(str(img_path))
            img_bytes = img_path.read_bytes()
            w, h = pix.width, pix.height
            prompt = build_prompt(q, int(s["page"]), cond, w, h)

            last_err = None
            res_entry = None
            for attempt in range(1, args.max_per_call + 1):
                if attempts_total >= args.max_attempts:
                    stopped_for_budget = True
                    print(f"STOP: attempt budget reached ({attempts_total}/{args.max_attempts}) before {key_id}", flush=True)
                    break
                attempts_total += 1
                t0 = time.time()
                ts = datetime.now().astimezone().isoformat(timespec="seconds")
                log = {
                    "ts": ts, "sample_id": sid, "condition": cond, "attempt": attempt,
                    "images_sent": 1, "global_attempt_no": attempts_total,
                }
                try:
                    content, usage = post_once(img_bytes, prompt, key)
                    latency_ms = int((time.time() - t0) * 1000)
                    parsed, perr = parse_json_answer(content)
                    log.update({"ok": True, "http_status": 200, "latency_ms": latency_ms, "usage": usage})
                    append_jsonl(calls_log, log)
                    res_entry = {
                        "ok": True, "sample_id": sid, "doc_alias": s["doc_alias"],
                        "doc_sha256_prefix12": doc_sha_verified[s["doc_alias"]][:12],
                        "page": s["page"], "question_type": s["question_type"], "group": s["group"],
                        "evidence_status_eval": s["evidence_status_eval"],
                        "condition": cond, "dpi": dpi, "kind": cspec["kind"],
                        "roi_page_pts": roi, "roi_source": s["roi_source"], "roi_note": s["roi_note"],
                        "clip_page_pts": clip_rect, "page_size_pts": [round(page_w, 1), round(page_h, 1)],
                        "image_file": img_name, "image_px": [w, h], "image_bytes": len(img_bytes),
                        "image_sha256_prefix12": hashlib.sha256(img_bytes).hexdigest()[:12],
                        "prompt": prompt, "raw_response": content,
                        "parsed": parsed, "parse_ok": parsed is not None, "parse_error": perr,
                        "usage": usage, "latency_ms": latency_ms, "attempts": attempt,
                        "key_checks_pre_registered": s.get("key_checks", []),
                    }
                    break
                except urllib.error.HTTPError as exc:
                    latency_ms = int((time.time() - t0) * 1000)
                    body = ""
                    try:
                        body = exc.read().decode("utf-8", errors="replace")[:300]
                    except Exception:  # noqa: BLE001
                        pass
                    last_err = f"HTTP {exc.code}: {body}"
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    log.update({"ok": False, "http_status": exc.code, "latency_ms": latency_ms, "error": last_err})
                    append_jsonl(calls_log, log)
                    print(f"[ERR] {key_id} attempt {attempt}/{args.max_per_call} HTTP {exc.code} ({latency_ms}ms)", flush=True)
                    if exc.code in (429, 500, 502, 503, 504) and attempt < args.max_per_call and attempts_total < args.max_attempts:
                        wait = min(60.0, float(retry_after)) if retry_after and str(retry_after).replace(".", "", 1).isdigit() else [6, 15, 30][min(attempt - 1, 2)]
                        time.sleep(wait)
                        continue
                    break
                except Exception as exc:  # noqa: BLE001
                    latency_ms = int((time.time() - t0) * 1000)
                    last_err = f"{type(exc).__name__}: {str(exc)[:200]}"
                    log.update({"ok": False, "http_status": None, "latency_ms": latency_ms, "error": last_err})
                    append_jsonl(calls_log, log)
                    print(f"[ERR] {key_id} attempt {attempt}/{args.max_per_call} {type(exc).__name__} ({latency_ms}ms)", flush=True)
                    if attempt < args.max_per_call and attempts_total < args.max_attempts:
                        time.sleep([6, 15, 30][min(attempt - 1, 2)])
                        continue
                    break

            if res_entry is not None:
                results[key_id] = res_entry
                save_json(RESULTS_PATH, results)
                print(f"[OK] {key_id} {w}x{h} {res_entry['latency_ms']}ms tokens={res_entry['usage'].get('total_tokens')} parse_ok={res_entry['parse_ok']}", flush=True)
            elif not stopped_for_budget and last_err:
                results[key_id] = {
                    "ok": False, "sample_id": sid, "condition": cond, "error": last_err,
                    "image_file": img_name, "image_px": [w, h],
                }
                save_json(RESULTS_PATH, results)
            if not stopped_for_budget:
                time.sleep(args.sleep)
        if stopped_for_budget:
            break

    # lightweight usage summary in repo
    ok_entries = [v for v in results.values() if v.get("ok")]
    cond_summary = {}
    for cond in cfg["conditions"]:
        items = [v for v in ok_entries if v["condition"] == cond]
        cond_summary[cond] = {
            "calls_ok": len(items),
            "prompt_tokens": sum(i["usage"].get("prompt_tokens", 0) for i in items),
            "completion_tokens": sum(i["usage"].get("completion_tokens", 0) for i in items),
            "total_tokens": sum(i["usage"].get("total_tokens", 0) for i in items),
            "max_latency_ms": max((i["latency_ms"] for i in items), default=0),
            "mean_latency_ms": round(sum(i["latency_ms"] for i in items) / len(items), 1) if items else 0,
            "parse_ok": sum(1 for i in items if i.get("parse_ok")),
        }
    log_rows = []
    if calls_log.exists():
        log_rows = [json.loads(l) for l in calls_log.read_text(encoding="utf-8").splitlines() if l.strip()]
    summary = {
        "model": MODEL,
        "protocol_version": cfg["protocol_version"],
        "script_attempts_total_incl_retries": len(log_rows),
        "script_attempts_ok": sum(1 for r in log_rows if r.get("ok")),
        "script_attempts_failed": sum(1 for r in log_rows if not r.get("ok")),
        "http_status_counts": {str(k): sum(1 for r in log_rows if str(r.get("http_status")) == str(k)) for k in sorted({r.get("http_status") for r in log_rows}, key=str)},
        "by_condition": cond_summary,
        "total_prompt_tokens": sum(c["prompt_tokens"] for c in cond_summary.values()),
        "total_completion_tokens": sum(c["completion_tokens"] for c in cond_summary.values()),
        "total_tokens": sum(c["total_tokens"] for c in cond_summary.values()),
        "prior_stage0_glm4v_images_documented": 41,
        "cumulative_stage0_glm4v_images_after_this_script": 41 + len(log_rows),
        "budget_remaining_after_attempts": 150 - (41 + len(log_rows)),
        "stopped_for_budget": stopped_for_budget,
    }
    save_json(USAGE_SUMMARY_PATH, summary)
    print("SUMMARY", json.dumps({k: summary[k] for k in ("script_attempts_total_incl_retries", "script_attempts_ok", "script_attempts_failed", "total_tokens", "stopped_for_budget")}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
