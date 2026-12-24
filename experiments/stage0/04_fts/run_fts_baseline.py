"""Stage 0.4: FTS5 baseline using the ACTUAL existing entry points on an eval-local DB.

Runs:
 A) app.routers.ask._fts_search (task-scoped, production ask fallback path)
 B) app.services.search.search_blocks(task_id=doc task) (same scope)
 C) app.services.search.search_blocks(task_id=None) (user-global Agent search path)

No DeepSeek / SiliconFlow / Zhipu calls. No PDF text is copied into repo outputs.
"""
from __future__ import annotations
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(EXP, "..", ".."))
BACKEND = os.path.join(REPO, "backend")
sys.path.insert(0, EXP)
from retrieval_corpus import (DOCS, load_corpus, build_chunks, create_eval_db,
                               retrieve_pages_from_ask, retrieve_pages_from_search,
                               compute_metrics, summarize, query_subset)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", default=os.path.join(REPO, "evals", "stage0", "02_eval_set_samples.jsonl"))
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--source-db", default=os.path.join(BACKEND, "data", "docwise.db"))
    ap.add_argument("--work", required=True)
    ap.add_argument("--out-dir", default=HERE)
    args = ap.parse_args()
    os.makedirs(args.work, exist_ok=True)
    corpus = load_corpus(args.corpus)
    chunks = build_chunks(corpus, args.source_db)
    db_path = os.path.join(args.work, "eval_retrieval_fts.db")
    task_map = create_eval_db(db_path, chunks)
    task_inv = {v: k for k, v in task_map.items()}
    print(f"chunks={len(chunks)} docs={len(task_map)} db={db_path}", flush=True)

    # Import actual backend code in a clean env/cwd (no backend/.env auto-load).
    os.chdir(args.work)
    sys.path.insert(0, BACKEND)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import app.routers.ask as ask_mod
    import app.services.search as search_mod
    engine = create_engine("sqlite:///" + db_path.replace("\\", "/"))
    db = Session(engine)
    eval_rows = [json.loads(l) for l in open(args.eval, encoding="utf-8") if l.strip()]

    per = {"ask_task": [], "search_task": [], "search_user": []}
    errors = 0
    for i, row in enumerate(eval_rows, 1):
        doc = row["doc_alias"]; tid = task_map[doc]; q = row["question"]
        subset = query_subset(q, ask_mod)
        try:
            hits_a = ask_mod._fts_search(db, tid, q)
            rp = retrieve_pages_from_ask(hits_a, doc)
            m = compute_metrics(row, rp); m["subset"] = subset
            m["n_hits_blocks"] = len(hits_a); m["n_retrieved_pages"] = len(rp)
            per["ask_task"].append(m)
        except Exception as e:
            errors += 1; print("ERR ask_task", row["sample_id"], type(e).__name__, str(e)[:120], flush=True)
        try:
            hits_b = search_mod.search_blocks(db, user_id=1, query=q, limit=8, task_id=tid)
            rp = retrieve_pages_from_search(hits_b, task_inv)
            m = compute_metrics(row, rp); m["subset"] = subset
            m["n_hits_blocks"] = len(hits_b); m["n_retrieved_pages"] = len(rp)
            per["search_task"].append(m)
        except Exception as e:
            errors += 1; print("ERR search_task", row["sample_id"], type(e).__name__, str(e)[:120], flush=True)
        try:
            hits_c = search_mod.search_blocks(db, user_id=1, query=q, limit=8, task_id=None)
            rp = retrieve_pages_from_search(hits_c, task_inv)
            m = compute_metrics(row, rp); m["subset"] = subset
            m["n_hits_blocks"] = len(hits_c); m["n_retrieved_pages"] = len(rp)
            per["search_user"].append(m)
        except Exception as e:
            errors += 1; print("ERR search_user", row["sample_id"], type(e).__name__, str(e)[:120], flush=True)
        if i % 100 == 0:
            print(f"  done {i}/{len(eval_rows)}", flush=True)

    os.makedirs(args.out_dir, exist_ok=True)
    summary = {"n_eval": len(eval_rows), "n_chunks": len(chunks), "n_docs": len(task_map),
               "errors": errors, "k_primary": 5, "source_db": "backend/data/docwise.db (read-only)",
               "entries": {}}
    for key, rows in per.items():
        with open(os.path.join(args.out_dir, f"per_query_{key}.jsonl"), "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
        entry = {"overall": summarize(rows), "by_subset": {}, "by_question_type": {}}
        for sub in sorted({r["subset"] for r in rows}):
            entry["by_subset"][sub] = summarize([r for r in rows if r["subset"] == sub])
        for qt in sorted({r["question_type"] for r in rows}):
            entry["by_question_type"][qt] = summarize([r for r in rows if r["question_type"] == qt])
        summary["entries"][key] = entry
    json.dump(summary, open(os.path.join(args.out_dir, "metrics.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # compact summary print
    for key, entry in summary["entries"].items():
        o = entry["overall"]
        print(key, "n", o["n"], "R@1", o["recall@1"], "R@3", o["recall@3"], "R@5", o["recall@5"],
              "MRR@5", o["mrr@5"], "nDCG@5", o["ndcg@5"], "R@8", o["recall@8"], "MRR@8", o["mrr@8"], flush=True)
    print("subsets", {k: v["n"] for k, v in summary["entries"]["ask_task"]["by_subset"].items()}, flush=True)
    db.close()

if __name__ == "__main__":
    main()
