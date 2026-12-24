"""Stage 0.3 baseline answer runner.

Calls the EXISTING backend Q&A function (`app.llm.answer_question`) with only:
  - the evaluation question text
  - the document's normal full-context blocks (task_blocks, or extracted source text
    for the four documents that have no local task row)
No reference answers, evidence anchors, block hints, labels, or generation history are passed.
Each sample is a fresh single call (no conversation history). Answers are locked to a
separate JSONL before judging.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sqlite3
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
BACKEND = os.path.join(REPO, "backend")
WORK_DEFAULT = os.path.abspath(os.path.join(REPO, "..", ".stage0_work_0.2"))

TASK_MAP = {
    "D1": 41, "D2": 51, "D3": 50, "D4": 56, "D6": 27,
    "D8": 45, "D9": 34, "D10": 33, "D11": 20, "D12": 43, "D13": 38,
}
SYNTHETIC_DOCS = ["D5", "D7", "D14", "D15"]

_lock = threading.Lock()
_usage = []

def load_env_file(path):
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out

def make_synthetic_blocks(pages):
    """Split source page text into paragraph-ish blocks for the missing-task docs."""
    blocks = []
    for p in pages:
        pg = p["page"]
        text = (p.get("text") or "").strip()
        if not text:
            continue
        paras = [x.strip() for x in re.split(r"\n\s*\n", text) if x.strip()]
        if len(paras) <= 1:
            lines = [x.strip() for x in text.splitlines() if x.strip()]
            paras = []
            cur = ""
            for line in lines:
                if len(cur) + len(line) + 1 > 900 and cur:
                    paras.append(cur)
                    cur = line
                else:
                    cur = (cur + "\n" + line).strip() if cur else line
            if cur:
                paras.append(cur)
        chunks = []
        cur = ""
        for para in paras:
            if len(cur) + len(para) + 2 > 1200 and cur:
                chunks.append(cur)
                cur = para
            else:
                cur = (cur + "\n\n" + para).strip() if cur else para
        if cur:
            chunks.append(cur)
        for i, chunk in enumerate(chunks):
            blocks.append((f"p{pg - 1}_b{i}", chunk))
    return blocks

def build_contexts(db_path, corpus_path):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    contexts = {}
    for doc, tid in TASK_MAP.items():
        rows = con.execute(
            "SELECT block_id, COALESCE(NULLIF(translated, ''), text) AS t "
            "FROM task_blocks WHERE task_id = ? ORDER BY id", (tid,)
        ).fetchall()
        blocks = [(r["block_id"], (r["t"] or "").strip()) for r in rows if (r["t"] or "").strip()]
        contexts[doc] = {"blocks": blocks, "source_kind": "task_blocks", "task_id": tid}
    con.close()
    corpus = json.load(open(corpus_path, encoding="utf-8"))
    for doc in SYNTHETIC_DOCS:
        blocks = make_synthetic_blocks(corpus[doc]["pages"])
        contexts[doc] = {"blocks": blocks, "source_kind": "synthetic_from_source_pdf_text", "task_id": None,
                         "doc_sha256": corpus[doc]["sha256"]}
    # sanity: total chars
    for doc, c in contexts.items():
        c["chars"] = sum(len(t) for _, t in c["blocks"])
        c["n_blocks"] = len(c["blocks"])
        c["mode"] = "full_context" if c["chars"] <= 300_000 else "fts_fallback"
        assert c["blocks"], doc
    return contexts

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", default=os.path.join(REPO, "evals", "stage0", "02_eval_set_samples.jsonl"))
    ap.add_argument("--db", default=os.path.join(BACKEND, "data", "docwise.db"))
    ap.add_argument("--corpus", default=os.path.join(WORK_DEFAULT, "corpus.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--usage", required=True)
    ap.add_argument("--ids", default="")
    ap.add_argument("--reuse", default="")
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--smoke-log", default="")
    args = ap.parse_args()

    # Load only the fields needed for answering; deliberately ignore answer/evidence fields.
    eval_rows = [json.loads(l) for l in open(args.eval, encoding="utf-8") if l.strip()]
    eval_by_id = {r["sample_id"]: {"sample_id": r["sample_id"], "doc_alias": r["doc_alias"], "question": r["question"]} for r in eval_rows}

    reuse = {}
    if args.reuse and os.path.exists(args.reuse):
        for line in open(args.reuse, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                reuse[r["sample_id"]] = r

    target_ids = [sid for sid in eval_by_id if sid not in reuse]
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        target_ids = [sid for sid in target_ids if sid in wanted]

    contexts = build_contexts(args.db, args.corpus)
    print("contexts:")
    for doc, c in sorted(contexts.items()):
        print(f"  {doc}: {c['source_kind']} task={c['task_id']} blocks={c['n_blocks']} chars={c['chars']} mode={c['mode']}", flush=True)

    # Read DeepSeek key locally (never printed) and configure existing app.llm.
    env = load_env_file(os.path.join(BACKEND, ".env"))
    os.environ["DEEPSEEK_API_KEY"] = env["DEEPSEEK_API_KEY"]
    os.environ["DEEPSEEK_MODEL"] = "deepseek-flash"
    os.chdir(os.path.dirname(args.out) and os.path.abspath(os.path.dirname(args.out)))
    sys.path.insert(0, BACKEND)
    import app.llm as llm  # noqa: E402
    orig_post = llm.httpx.post

    def tracked_post(*a, **kw):
        resp = orig_post(*a, **kw)
        try:
            data = resp.json()
            u = data.get("usage") or {}
            with _lock:
                _usage.append({
                    "purpose": "answer",
                    "prompt_tokens": int(u.get("prompt_tokens") or 0),
                    "completion_tokens": int(u.get("completion_tokens") or 0),
                    "total_tokens": int(u.get("total_tokens") or 0),
                })
        except Exception:
            pass
        return resp

    llm.httpx.post = tracked_post

    def answer_one(sid):
        row = eval_by_id[sid]
        doc = row["doc_alias"]
        ctx = contexts[doc]
        blocks = ctx["blocks"]
        known = {bid for bid, _ in blocks}
        t0 = time.time()
        err = ""
        ans = ""
        sources = []
        try:
            res = llm.answer_question(blocks, row["question"])
            ans = (res.get("answer") or "").strip()
            raw_sources = res.get("source_block_ids") or []
            # same whitelist behavior as routers/ask.py
            seen = set()
            for b in raw_sources:
                if b in known and b not in seen:
                    seen.add(b)
                    sources.append(b)
        except Exception as exc:  # one retry for transient network errors
            try:
                res = llm.answer_question(blocks, row["question"])
                ans = (res.get("answer") or "").strip()
                raw_sources = res.get("source_block_ids") or []
                seen = set()
                for b in raw_sources:
                    if b in known and b not in seen:
                        seen.add(b)
                        sources.append(b)
            except Exception as exc2:
                err = f"{type(exc).__name__}: {str(exc)[:120]} | retry: {type(exc2).__name__}: {str(exc2)[:120]}"
        return {
            "sample_id": sid,
            "doc_alias": doc,
            "question": row["question"],
            "answer": ans,
            "source_block_ids": sources,
            "mode": ctx["mode"],
            "context_source": ("task_blocks:" + str(ctx["task_id"])) if ctx["task_id"] else "synthetic_doc_text",
            "context_blocks": ctx["n_blocks"],
            "context_chars": ctx["chars"],
            "answer_model": "deepseek-flash",
            "input_scope": "question + document_context_only",
            "latency_ms": int((time.time() - t0) * 1000),
            "error": err,
            "answer_locked": True,
        }

    new_rows = []
    if target_ids:
        with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = {ex.submit(answer_one, sid): sid for sid in target_ids}
            done = 0
            for fut in cf.as_completed(futs):
                sid = futs[fut]
                try:
                    r = fut.result()
                except Exception as exc:
                    r = {"sample_id": sid, "doc_alias": eval_by_id[sid]["doc_alias"],
                         "question": eval_by_id[sid]["question"], "answer": "", "source_block_ids": [],
                         "mode": contexts[eval_by_id[sid]["doc_alias"]]["mode"],
                         "context_source": "task_blocks", "context_blocks": 0, "context_chars": 0,
                         "answer_model": "deepseek-flash", "input_scope": "question + document_context_only",
                         "latency_ms": 0, "error": f"{type(exc).__name__}: {str(exc)[:160]}", "answer_locked": True}
                new_rows.append(r)
                done += 1
                if done % 50 == 0:
                    print(f"  answered {done}/{len(target_ids)}", flush=True)

    all_map = dict(reuse)
    for r in new_rows:
        all_map[r["sample_id"]] = r
    # If --ids was used, output only those ids; otherwise full eval order.
    if args.ids:
        out_ids = [sid for sid in eval_by_id if sid in all_map and sid in {x.strip() for x in args.ids.split(",") if x.strip()}]
    else:
        out_ids = [sid for sid in eval_by_id if sid in all_map]
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        for sid in out_ids:
            fh.write(json.dumps(all_map[sid], ensure_ascii=False) + "\n")

    usage_summary = {
        "purpose": "answer",
        "model": "deepseek-flash",
        "calls": len(_usage),
        "prompt_tokens": sum(x["prompt_tokens"] for x in _usage),
        "completion_tokens": sum(x["completion_tokens"] for x in _usage),
        "total_tokens": sum(x["total_tokens"] for x in _usage),
        "errors": sum(1 for r in new_rows if r.get("error")),
        "samples_written": len(out_ids),
    }
    json.dump({"summary": usage_summary, "calls": _usage}, open(args.usage, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    if args.smoke_log:
        json.dump({"summary": usage_summary, "rows": new_rows}, open(args.smoke_log, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(usage_summary, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
