"""Shared retrieval corpus + gold/metrics helpers for Stage 0.4 / 0.5.

Corpus: 15 docs (D1-D15) from local source-derived page/OCR text (JSON).
Chunking: one block per paragraph-ish chunk <= ~550 chars per page (page info encoded as
p{page-1}_b{i}); OCR docs D9/D10 use existing OCR block ids/texts. No PDF bytes stored.
Gold: evidence page(s) = eval.page plus related_pages; page unit = (doc_alias, page).
"""
from __future__ import annotations
import json, math, os, re, sqlite3

DOCS = [f"D{i}" for i in range(1, 16)]
OCR_DOCS = {"D9", "D10"}
MAX_CHUNK = 560

def load_corpus(path):
    return json.load(open(path, encoding="utf-8"))

TASK_MAP = {"D1": 41, "D2": 51, "D3": 50, "D4": 56, "D6": 27, "D8": 45,
            "D9": 34, "D10": 33, "D11": 20, "D12": 43, "D13": 38}

def _pages_from_blocks(rows, doc):
    out = []
    for bid, txt, tr in rows:
        t = (txt or "").strip(); tr = (tr or "").strip() or None
        if not t and not tr:
            continue
        pg = block_page(bid)
        if pg:
            out.append({"doc_alias": doc, "block_id": bid, "page": pg, "text": t, "translated": tr})
    return out

def build_chunks(corpus, task_db=None):
    """Use production task_blocks (text + translated) for 11 mapped docs; source-derived
    chunks for the 4 docs with no local task (D5/D7/D14/D15)."""
    chunks = []
    if task_db and os.path.exists(task_db):
        con = sqlite3.connect(f"file:{task_db}?mode=ro", uri=True)
        for doc, tid in TASK_MAP.items():
            rows = con.execute("SELECT block_id,text,translated FROM task_blocks WHERE task_id=? ORDER BY id", (tid,)).fetchall()
            chunks.extend(_pages_from_blocks(rows, doc))
        con.close()
    for doc in DOCS:
        if doc in TASK_MAP:
            continue
        if doc in OCR_DOCS:
            for b in corpus[doc]["ocr_blocks"]:
                t = (b["text"] or "").strip()
                if t:
                    chunks.append({"doc_alias": doc, "block_id": b["block_id"], "page": int(b["page"]), "text": t, "translated": None})
            continue
        for p in corpus[doc]["pages"]:
            pg = int(p["page"])
            text = (p.get("text") or "").strip()
            if not text:
                continue
            lines = [x.strip() for x in text.splitlines() if x.strip()]
            buf, idx = "", 0
            def flush(buf, idx):
                if buf.strip():
                    chunks.append({"doc_alias": doc, "block_id": f"p{pg-1}_b{idx}", "page": pg, "text": buf.strip(), "translated": None})
                    idx += 1
                return idx
            for line in lines:
                if len(buf) + len(line) + 1 > MAX_CHUNK and buf:
                    idx = flush(buf, idx)
                    buf = line
                else:
                    buf = (buf + "\n" + line).strip() if buf else line
            if buf.strip():
                idx = flush(buf, idx)
    return chunks

def create_eval_db(db_path, chunks):
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    con.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE tasks (id INTEGER PRIMARY KEY, filename TEXT, user_id INTEGER,
        archived_at DATETIME, deleted_at DATETIME, status TEXT, source_lang TEXT, target_lang TEXT);
    CREATE TABLE task_blocks (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER,
        block_id TEXT, text TEXT, translated TEXT, status TEXT);
    CREATE VIRTUAL TABLE task_blocks_fts USING fts5(
        block_id UNINDEXED, text, translated,
        content='task_blocks', content_rowid='id', tokenize='trigram');
    CREATE TRIGGER task_blocks_fts_ai AFTER INSERT ON task_blocks BEGIN
      INSERT INTO task_blocks_fts(rowid, block_id, text, translated)
      VALUES (new.id, new.block_id, new.text, new.translated); END;
    CREATE TRIGGER task_blocks_fts_ad AFTER DELETE ON task_blocks BEGIN
      INSERT INTO task_blocks_fts(task_blocks_fts, rowid, block_id, text, translated)
      VALUES ('delete', old.id, old.block_id, old.text, old.translated); END;
    CREATE TRIGGER task_blocks_fts_au AFTER UPDATE ON task_blocks BEGIN
      INSERT INTO task_blocks_fts(task_blocks_fts, rowid, block_id, text, translated)
      VALUES ('delete', old.id, old.block_id, old.text, old.translated);
      INSERT INTO task_blocks_fts(rowid, block_id, text, translated)
      VALUES (new.id, new.block_id, new.text, new.translated); END;
    """)
    task_map = {d: i + 1 for i, d in enumerate(DOCS)}
    for d, tid in task_map.items():
        con.execute("INSERT INTO tasks(id,filename,user_id,archived_at,deleted_at,status,source_lang,target_lang) "
                    "VALUES(?,?,?,?,?,?,?,?)", (tid, d, 1, None, None, "completed", "en" if d not in ("D7","D10","D13","D14","D15") else "zh", "zh"))
    for c in chunks:
        con.execute("INSERT INTO task_blocks(task_id,block_id,text,translated,status) VALUES(?,?,?,?,?)",
                    (task_map[c["doc_alias"]], c["block_id"], c.get("text") or "", c.get("translated"), "translated"))
    con.execute("INSERT INTO task_blocks_fts(task_blocks_fts) VALUES('rebuild')")
    con.commit()
    con.close()
    return task_map

def block_page(block_id):
    m = re.match(r"p(\d+)_b", block_id or "")
    return int(m.group(1)) + 1 if m else None

def gold_pages(row):
    gp = {int(row["page"])}
    for p in row.get("related_pages") or []:
        if str(p).isdigit():
            gp.add(int(p))
    return {(row["doc_alias"], p) for p in gp}

def retrieve_pages_from_ask(hits, doc):
    """hits = [(block_id, text)] -> unique (doc,page) order."""
    out, seen = [], set()
    for bid, _ in hits:
        pg = block_page(bid)
        if pg:
            u = (doc, pg)
            if u not in seen:
                seen.add(u); out.append(u)
    return out

def retrieve_pages_from_search(hits, task_map_inv):
    out, seen = [], set()
    for h in hits:
        doc = task_map_inv.get(h.get("task_id"))
        pg = block_page(h.get("block_id"))
        if doc and pg:
            u = (doc, pg)
            if u not in seen:
                seen.add(u); out.append(u)
    return out

def query_subset(question, ask_mod=None):
    """Classify token availability for the FTS trigram path."""
    if ask_mod is not None:
        toks = ask_mod._query_tokens(question)
        short = ask_mod._short_cjk_terms(question)
    else:
        toks, short = [], []
    if toks:
        return "trigram_terms" if len(toks) >= 1 else "empty"
    if short:
        return "short_cjk_like"
    return "no_terms"

def compute_metrics(row, retrieved_pages, ks=(1, 3, 5, 8)):
    gold = gold_pages(row)
    ret = retrieved_pages[:max(ks)]
    out = {"sample_id": row["sample_id"], "doc_alias": row["doc_alias"], "question_type": row["question_type"],
           "gold_pages": sorted([list(x) for x in gold]), "retrieved_pages": [list(x) for x in ret],
           "n_gold": len(gold)}
    for k in ks:
        top = retrieved_pages[:k]
        hits = [1 if p in gold else 0 for p in top]
        covered = len({p for p in top if p in gold})
        rec = covered / len(gold) if gold else 0.0
        hit = 1.0 if covered > 0 else 0.0
        first = next((i + 1 for i, h in enumerate(hits) if h), None)
        mrr = 1.0 / first if first else 0.0
        dcg = sum(1.0 / math.log2(i + 2) for i, h in enumerate(hits) if h)
        idcg = sum(1.0 / math.log2(i + 2) for i in range(min(len(gold), k)))
        ndcg = dcg / idcg if idcg else 0.0
        out[f"recall@{k}"] = round(rec, 4)
        out[f"hit@{k}"] = round(hit, 4)
        out[f"mrr@{k}"] = round(mrr, 4)
        out[f"ndcg@{k}"] = round(ndcg, 4)
    return out

def summarize(per_query, ks=(1, 3, 5, 8)):
    n = len(per_query)
    out = {"n": n}
    for k in ks:
        out[f"recall@{k}"] = round(sum(r[f"recall@{k}"] for r in per_query) / n, 4) if n else 0
        out[f"hit@{k}"] = round(sum(r[f"hit@{k}"] for r in per_query) / n, 4) if n else 0
        out[f"mrr@{k}"] = round(sum(r[f"mrr@{k}"] for r in per_query) / n, 4) if n else 0
        out[f"ndcg@{k}"] = round(sum(r[f"ndcg@{k}"] for r in per_query) / n, 4) if n else 0
    return out
