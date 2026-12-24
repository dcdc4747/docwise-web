"""Stage 0.5 hybrid retrieval PoC on the same 15-doc corpus/gold as Stage 0.4.

Pipeline (per evaluation question; top 8 blocks budget like 0.4):
  - dense: bge-m3 cosine retrieval (SiliconFlow, free) -> top8 blocks -> page collapse
  - hybrid_rrf: RRF(k=60) over FTS5 top8 (existing entry) + dense top8
  - hybrid_rerank: bge-reranker-v2-m3 rerank over union(FTS5 top8, dense top8)
Two scopes: doc-scoped (matches 0.4 A ask._fts_search) and user-global (matches 0.4 C).
No DeepSeek; no production code changes; PDF text stays outside repo except no full text in outputs.
"""
from __future__ import annotations
import argparse, concurrent.futures as cf, json, os, sys, threading, time, urllib.error, urllib.request
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(EXP, "..", ".."))
BACKEND = os.path.join(REPO, "backend")
sys.path.insert(0, EXP)
from retrieval_corpus import (DOCS, load_corpus, build_chunks, create_eval_db, compute_metrics, summarize)

API_BASE = "https://api.siliconflow.cn/v1"
EMBED_MODEL = "BAAI/bge-m3"
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
TOPK_BLOCKS = 8
EMBED_BATCH = 32

def load_env(name):
    for line in open(os.path.join(BACKEND, ".env"), encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == name:
                return v.strip().strip('"').strip("'")
    raise SystemExit("missing key " + name)

def ctext(c):
    t = (c.get("text") or "").strip()
    tr = (c.get("translated") or "").strip()
    return (t + ("\n" + tr if tr else "")).strip()

class Usage:
    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.rate_limit_hits = 0
        self.errors = 0
    def add(self, purpose, model, tokens, extra=None):
        with self.lock:
            self.calls.append({"purpose": purpose, "model": model, "tokens": int(tokens or 0), **(extra or {})})
    def add_rate_limit(self):
        with self.lock: self.rate_limit_hits += 1
    def add_error(self):
        with self.lock: self.errors += 1
    def summary(self):
        out = {}
        for c in self.calls:
            k = c["purpose"]
            d = out.setdefault(k, {"calls": 0, "tokens": 0})
            d["calls"] += 1; d["tokens"] += c["tokens"]
        return {"by_purpose": out, "total_calls": len(self.calls),
                "total_tokens": sum(c["tokens"] for c in self.calls),
                "rate_limit_hits": self.rate_limit_hits, "errors": self.errors}

def post_json(url, key, payload, timeout=240, max_retries=6, usage=None, purpose=""):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    for attempt in range(max_retries):
        req = urllib.request.Request(url, data=data, method="POST",
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            code = e.code
            if code == 429:
                if usage: usage.add_rate_limit()
                time.sleep(min(30, 2 * (attempt + 1)))
                continue
            if 500 <= code < 600:
                time.sleep(min(20, 2 * (attempt + 1)))
                continue
            body = ""
            try: body = e.read(240).decode("utf-8", errors="ignore")
            except Exception: pass
            raise RuntimeError(f"HTTP {code} {body[:160]}")
        except Exception as e:
            if attempt == max_retries - 1:
                raise
            time.sleep(min(10, 1.5 * (attempt + 1)))
    raise RuntimeError(f"retries exhausted {purpose}")

def embed_texts(texts, key, usage, purpose):
    out = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i:i + EMBED_BATCH]
        d = post_json(API_BASE + "/embeddings", key, {"model": EMBED_MODEL, "input": batch}, usage=usage, purpose=purpose)
        rows = sorted(d["data"], key=lambda x: x.get("index", 0))
        if len(rows) != len(batch):
            raise RuntimeError(f"embed count mismatch {len(rows)} != {len(batch)}")
        for r in rows:
            out.append(r["embedding"])
        usage.add(purpose, EMBED_MODEL, (d.get("usage") or {}).get("total_tokens", 0), {"batch": len(batch)})
        if (i // EMBED_BATCH) % 10 == 0:
            print(f"  embed {purpose} {min(i+EMBED_BATCH,len(texts))}/{len(texts)}", flush=True)
    arr = np.asarray(out, dtype=np.float32)
    return arr

def l2norm(a):
    n = np.linalg.norm(a, axis=1, keepdims=True)
    return a / np.maximum(n, 1e-12)

def collapse_pages(idxs, chunks):
    out, seen = [], set()
    for idx in idxs:
        c = chunks[int(idx)]
        u = (c["doc_alias"], int(c["page"]))
        if u not in seen:
            seen.add(u); out.append(u)
    return out

def rrf(rank_lists, k=60):
    scores = {}
    for lst in rank_lists:
        for pos, idx in enumerate(lst, 1):
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + pos)
    return sorted(scores, key=lambda i: (-scores[i], i))

def rerank(query, cand_idxs, chunks, key, usage, purpose, cache, cache_lock, cache_key, save_cb):
    if cache_key in cache:
        return list(cache[cache_key]), True
    docs = [ctext(chunks[i])[:1200] for i in cand_idxs]
    payload = {"model": RERANK_MODEL, "query": query, "documents": docs,
               "top_n": len(docs), "return_documents": False}
    try:
        d = post_json(API_BASE + "/rerank", key, payload, usage=usage, purpose=purpose)
        results = d.get("results") or []
        scores = {int(r["index"]): float(r.get("relevance_score", 0.0)) for r in results}
        order_pos = sorted(range(len(docs)), key=lambda i: (-scores.get(i, -1e9), i))
        out = [cand_idxs[i] for i in order_pos]
        toks = (((d.get("meta") or {}).get("tokens") or {}).get("input_tokens") or 0)
        usage.add(purpose, RERANK_MODEL, toks, {"candidates": len(docs)})
    except Exception as exc:
        usage.add_error()
        print("  RERANK FAIL", cache_key, type(exc).__name__, str(exc)[:100], flush=True)
        return None, False
    with cache_lock:
        cache[cache_key] = [int(x) for x in out]
    save_cb(cache)
    return out, False

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", default=os.path.join(REPO, "evals", "stage0", "02_eval_set_samples.jsonl"))
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--source-db", default=os.path.join(BACKEND, "data", "docwise.db"))
    ap.add_argument("--work", required=True)
    ap.add_argument("--out-dir", default=HERE)
    ap.add_argument("--workers", type=int, default=5)
    args = ap.parse_args()
    os.makedirs(args.work, exist_ok=True); os.makedirs(args.out_dir, exist_ok=True)
    key = load_env("SILICONFLOW_API_KEY")
    usage = Usage()
    corpus = load_corpus(args.corpus)
    chunks = build_chunks(corpus, args.source_db)
    N = len(chunks)
    print("chunks", N, flush=True)
    eval_rows = [json.loads(l) for l in open(args.eval, encoding="utf-8") if l.strip()]
    task_map = {d: i + 1 for i, d in enumerate(DOCS)}
    task_inv = {v: k for k, v in task_map.items()}
    doc_chunk_idxs = {d: [i for i, c in enumerate(chunks) if c["doc_alias"] == d] for d in DOCS}
    key_to_idx = {(c["doc_alias"], c["block_id"]): i for i, c in enumerate(chunks)}

    # ---- embeddings (cache) ----
    chunk_texts = [ctext(c) for c in chunks]
    q_texts = [r["question"] for r in eval_rows]
    ec_path = os.path.join(args.work, "emb_chunks.npy"); eq_path = os.path.join(args.work, "emb_queries.npy")
    if os.path.exists(ec_path) and os.path.exists(eq_path):
        E = np.load(ec_path); Q = np.load(eq_path)
        if E.shape == (N, 1024) and Q.shape == (len(eval_rows), 1024):
            print("loaded embedding cache", E.shape, Q.shape, flush=True)
        else:
            E = Q = None
    else:
        E = Q = None
    if E is None:
        t0 = time.time()
        E = embed_texts(chunk_texts, key, usage, "embed_chunks")
        np.save(ec_path, E)
        Q = embed_texts(q_texts, key, usage, "embed_queries")
        np.save(eq_path, Q)
        print("embedded", E.shape, Q.shape, "sec", round(time.time() - t0, 1), flush=True)
    En = l2norm(E); Qn = l2norm(Q)
    sims = Qn @ En.T  # (300, N)

    # ---- FTS5 top8 (actual existing implementations on eval-local DB) ----
    db_path = os.path.join(args.work, "eval_retrieval_fts.db")
    create_eval_db(db_path, chunks)
    os.chdir(args.work); sys.path.insert(0, BACKEND)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    import app.routers.ask as ask_mod
    import app.services.search as search_mod
    db = Session(create_engine("sqlite:///" + db_path.replace("\\", "/")))
    fts = {"doc": {}, "global": {}}
    for row in eval_rows:
        sid = row["sample_id"]; doc = row["doc_alias"]; q = row["question"]
        hits_a = ask_mod._fts_search(db, task_map[doc], q)
        idxs = []
        for bid, _ in hits_a:
            k = (doc, bid)
            if k in key_to_idx: idxs.append(key_to_idx[k])
        fts["doc"][sid] = idxs[:TOPK_BLOCKS]
        hits_c = search_mod.search_blocks(db, user_id=1, query=q, limit=8, task_id=None)
        idxs_c = []
        for h in hits_c:
            d = task_inv.get(h.get("task_id")); bid = h.get("block_id")
            k = (d, bid)
            if k in key_to_idx: idxs_c.append(key_to_idx[k])
        fts["global"][sid] = idxs_c[:TOPK_BLOCKS]
    db.close()
    print("fts precomputed", flush=True)

    methods = ["dense", "hybrid_rrf", "hybrid_rerank"]
    per = {scope: {m: [] for m in methods} for scope in ["doc", "global"]}
    # precompute dense & rrf orders
    dense_orders = {"doc": {}, "global": {}}
    rrf_orders = {"doc": {}, "global": {}}
    cand_lists = {"doc": {}, "global": {}}
    for qi, row in enumerate(eval_rows):
        sid = row["sample_id"]; doc = row["doc_alias"]
        score_row = sims[qi]
        for scope in ["doc", "global"]:
            idxs = doc_chunk_idxs[doc] if scope == "doc" else list(range(N))
            arr = score_row[idxs]
            top_pos = np.argsort(-arr, kind="stable")[:TOPK_BLOCKS]
            dense_idx = [int(idxs[p]) for p in top_pos]
            dense_orders[scope][sid] = dense_idx
            fts_idx = fts[scope][sid]
            rrf_idx = rrf([fts_idx, dense_idx])
            rrf_orders[scope][sid] = rrf_idx
            # rerank candidate union: FTS top8 + dense top8 (dedup, <=16)
            seen = set(); cand = []
            for x in fts_idx + dense_idx:
                if x not in seen:
                    seen.add(x); cand.append(x)
            cand_lists[scope][sid] = cand
            for m, order in [("dense", dense_idx), ("hybrid_rrf", rrf_idx)]:
                pages = collapse_pages(order, chunks)
                mm = compute_metrics(row, pages)
                per[scope][m].append(mm)

    # ---- rerank (doc + global), with cache ----
    cache_path = os.path.join(args.work, "rerank_cache.json")
    cache = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {"doc": {}, "global": {}}
    for sc in ["doc", "global"]: cache.setdefault(sc, {})
    cache_lock = threading.Lock()
    done_cnt = [0]
    def save_cache(c):
        with cache_lock:
            tmp = cache_path + ".tmp"
            json.dump(cache, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
            os.replace(tmp, cache_path)
    jobs = []
    for scope in ["doc", "global"]:
        for row in eval_rows:
            jobs.append((scope, row["sample_id"], row["question"], cand_lists[scope][row["sample_id"]]))
    def do_job(job):
        scope, sid, q, cand = job
        out, hit = rerank(q, cand, chunks, key, usage, "rerank_" + scope, cache[scope], cache_lock, sid, save_cache)
        return scope, sid, out, hit
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(do_job, j) for j in jobs]
        for fut in cf.as_completed(futs):
            scope, sid, out, hit = fut.result()
            done_cnt[0] += 1
            if done_cnt[0] % 50 == 0:
                print("  rerank", done_cnt[0], "/", len(jobs), flush=True)
    save_cache(cache)
    for row in eval_rows:
        sid = row["sample_id"]
        for scope in ["doc", "global"]:
            order = cache[scope].get(sid)
            if not order:
                usage.add_error()
                order = rrf_orders[scope][sid]  # fallback, counted as failure
            per[scope]["hybrid_rerank"].append(compute_metrics(row, collapse_pages(order, chunks)))

    # save per-query + metrics
    summary = {"n_eval": len(eval_rows), "n_chunks": N, "embed_model": EMBED_MODEL,
               "reranker_model": RERANK_MODEL, "topk_blocks": TOPK_BLOCKS,
               "embed_batch": EMBED_BATCH, "usage": usage.summary(), "methods": {}}
    for scope in ["doc", "global"]:
        for m in methods:
            rows = per[scope][m]
            with open(os.path.join(args.out_dir, f"per_query_{scope}_{m}.jsonl"), "w", encoding="utf-8") as fh:
                for r in rows:
                    fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            ent = {"overall": summarize(rows), "by_question_type": {}, "by_doc": {}}
            for qt in sorted({r["question_type"] for r in rows}):
                ent["by_question_type"][qt] = summarize([r for r in rows if r["question_type"] == qt])
            for d in DOCS:
                ent["by_doc"][d] = summarize([r for r in rows if r["doc_alias"] == d])
            summary["methods"][f"{scope}_{m}"] = ent
    json.dump(summary, open(os.path.join(args.out_dir, "metrics.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    # also rich breakdown with status/channel removed? attach from per-query + eval metadata later
    for k, ent in summary["methods"].items():
        o = ent["overall"]
        print(k, "R@1", o["recall@1"], "R@3", o["recall@3"], "R@5", o["recall@5"],
              "MRR@5", o["mrr@5"], "nDCG@5", o["ndcg@5"], "R@8", o["recall@8"], flush=True)
    print("usage", json.dumps(usage.summary(), ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
