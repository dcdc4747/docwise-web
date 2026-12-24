"""Stage 0.2 full eval set (300) text/OCR item drafting via deepseek-flash.

- Reads corpus.json exported from local PDFs (outside repo).
- Generates grounded Chinese QA drafts with verbatim anchor quotes.
- Validates anchors against source page/OCR text; checkpoints per batch.
- Does NOT include keys or PDF content in repo output.
"""
import json
import os
import re
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
ENV_PATH = os.path.join(ROOT, "backend", ".env")
API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"

def load_env(name):
    with open(ENV_PATH, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    raise SystemExit("missing key " + name)

def norm(s):
    return re.sub(r"\s+", "", s or "")

def parse_json(content):
    content = content.strip()
    content = re.sub(r"^```(?:json)?\s*", "", content)
    content = re.sub(r"\s*```$", "", content)
    try:
        return json.loads(content)
    except Exception:
        m = re.search(r"\{.*\}", content, re.S)
        if not m:
            raise
        return json.loads(m.group(0))

def call_deepseek(key, prompt, usage_log, purpose):
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "你是严谨的学术文献评测题编写员。只输出合法 JSON，不补充解释。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.35,
        "max_tokens": 8192,
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=240) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except Exception as exc:
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))
    choice = data["choices"][0]
    content = choice["message"].get("content") or ""
    u = data.get("usage", {})
    usage_log.append({"purpose": purpose, "model": MODEL,
                      "prompt_tokens": u.get("prompt_tokens", 0),
                      "completion_tokens": u.get("completion_tokens", 0),
                      "finish_reason": choice.get("finish_reason")})
    if not content.strip():
        raise ValueError("empty content finish=%s usage=%s" % (choice.get("finish_reason"), u))
    return parse_json(content)

TYPE_DESC = {
    "T1": "事实检索/定义：单点事实、定义、编号、人物/机构/属性。risk_tags 可含 双栏/定义/事实。",
    "T2": "数值/单位/小数点：数值读取、小数、负号、单位、上下标、简单比较或代入计算（计算须在答案中写出算式与结果）。risk_tags 至少含 小数点/单位/负号/上下标 中适用的项。",
    "T3": "公式/符号/上下标：公式含义、变量定义、符号/上下标、公式编号、不等式。risk_tags 含 公式/上下标/符号 等。",
    "T6": "跨段/跨页综合：答案必须综合至少两页或明显跨段的信息；输出 related_pages 至少含 1 个与 page 不同的页码，并在 question 中点明结合哪些页码/段落。risk_tags 含 跨页/综合。",
    "T7": "术语/翻译对照：术语含义、英中对照、关键表述一致性；答案保留英文原词并给中文解释。risk_tags 含 术语。",
}

def build_tl_prompt(batch, qtype, corpus):
    total = sum(x["n"] for x in batch)
    head = (
        f"任务：为“学术文献阅读问答评测集”生成 {total} 条【{qtype}｜{TYPE_DESC[qtype]}】题目。\n"
        "硬性规则：\n"
        "1) 只能依据下面给出的文档片段作答，禁止引入片段外知识；\n"
        "2) 题目用中文，保留英文术语/符号；答案简明准确（1–3 句/项）；\n"
        "3) 每题必须给 anchor_quote：从指定页文本中逐字复制的连续片段（约 20–120 字符，勿跨页、勿改写、勿省略号）；\n"
        "4) page 必须是该题证据所在页；doc_alias 必须是下面给出的代号；\n"
        "5) 不同题不得重复同一事实；避开过于空泛的问题；\n"
        "6) 输出 JSON 对象：{\"items\":[{\"doc_alias\":\"D1\",\"page\":2,\"related_pages\":[],\"question\":\"...\",\"answer_draft\":\"...\",\"anchor_quote\":\"...\",\"risk_tags\":[\"...\"]}]}，只输出 JSON。\n\n"
        "本次分配（必须按每个文档的数量交付）：\n"
    )
    lines = []
    blocks = []
    for spec in batch:
        lines.append(f"- {spec['doc']}：{spec['n']} 条；允许页：{spec['pages']}")
        blocks.append(f"=== DOC {spec['doc']} ===")
        pages = {p["page"]: p["text"] for p in corpus[spec["doc"]]["pages"]}
        for pg in spec["pages"]:
            txt = pages.get(pg, "").strip()
            if len(txt) > 9000:
                txt = txt[:9000]
            blocks.append(f"--- PAGE {pg} (len={len(txt)}) ---\n{txt}")
    return head + "\n".join(lines) + "\n\n" + "\n\n".join(blocks)

def validate_tl_item(item, allowed, corpus):
    doc = item.get("doc_alias")
    if doc not in allowed:
        return False, "doc"
    try:
        pg = int(item.get("page"))
    except Exception:
        return False, "page"
    if pg not in allowed[doc]:
        return False, "page_not_allowed"
    q = (item.get("question") or "").strip()
    a = (item.get("answer_draft") or "").strip()
    an = (item.get("anchor_quote") or "").strip()
    if len(q) < 6 or len(a) < 3 or len(an) < 10:
        return False, "short"
    page_text = next(p["text"] for p in corpus[doc]["pages"] if p["page"] == pg)
    if norm(an) not in norm(page_text):
        return False, "anchor_not_verbatim"
    item["page"] = pg
    item["doc_alias"] = doc
    item["question"] = q
    item["answer_draft"] = a
    item["anchor_quote"] = an
    related = item.get("related_pages") or []
    item["related_pages"] = [int(x) for x in related if str(x).isdigit()]
    return True, "ok"

def run_tl_batches(key, corpus, usage_log, out_path, cache_path):
    done = {}
    if os.path.exists(cache_path):
        done = json.load(open(cache_path, encoding="utf-8"))
    batches = []
    # (type, [(doc, pages, n), ...])
    T1 = [("D1",[1,2,6,9],4),("D2",[1,2,10],2),("D3",[1,2,8,11],4),("D4",[1,2,9,10],3),
          ("D5",[1,2,10],3),("D6",[1,3,4],2),("D7",[1,4,6,7],2),("D8",[1,2,3],1),
          ("D11",[1,2,3,6],3),("D12",[1],2),("D13",[1,2,3,4],1),("D14",[1,2],1)]
    T2 = [("D1",[2,3,6,9,15],5),("D2",[5,10,11,12,14],5),("D3",[8,9,10,13,14,22],7),
          ("D4",[5,6,7,8,9],5),("D5",[2,5,6,7,12],5),("D6",[1,2],1),("D7",[3,4,6],1),
          ("D8",[1,2,3],1),("D11",[2,3,4,6],2),("D12",[1],1),("D13",[1,2,3,4,5,6,7,8],2),
          ("D14",[1,2],1),("D15",[1],1)]
    T3 = [("D1",[2,4,6,7,9,12,15],6),("D2",[4,5,8,9,10,11,12,13,14,15],10),
          ("D3",[9,10,11,12],3),("D4",[3,5,6,9],4),("D5",[1,2,3,4,10,11,12,13,14],5),
          ("D7",[1,2,3,4,5,6,7,8],5),("D12",[1],1),("D13",[1,2,3,4,5,6,7,8],1),("D14",[1,2],1)]
    T6 = [("D1",[1,2,8,9,10,11],3),("D2",[1,10,11,14,15],2),("D3",[1,2,8,11,12,13,14],4),
          ("D4",[1,2,5,7,8,9,10],3),("D5",[1,2,5,6,7,10,11],3),("D6",[1,2,3,4],1),
          ("D7",[1,4,6,7,8],1),("D8",[1,2,3],1),("D11",[1,2,6,7,8,9],2),("D12",[1],1),
          ("D13",[1,2,3,4,5,6,7,8],1),("D14",[1,2],1)]
    T7 = [("D1",[1,2,4,7,9],2),("D2",[1,2,3,9],1),("D3",[1,2,8,9,11],2),("D4",[1,3,5,7,8],2),
          ("D5",[1,2,3,10],2),("D6",[1,2,3,4],1),("D7",[1,3,6],1),("D8",[1,2,3],1),
          ("D11",[1,2,3,4,6],2),("D12",[1],1),("D13",[1,2,3,4,5,6,7,8],2),("D14",[1,2],1),("D15",[1],1)]
    for qtype, specs in (("T1",T1),("T2",T2),("T3",T3),("T6",T6),("T7",T7)):
        cur, cur_n = [], 0
        for doc, pages, n in specs:
            cur.append({"doc":doc,"pages":pages,"n":n}); cur_n += n
            if cur_n >= 8:
                batches.append((qtype, cur)); cur, cur_n = [], 0
        if cur:
            batches.append((qtype, cur))
    results = []
    for idx, (qtype, batch) in enumerate(batches):
        bkey = f"{qtype}_{idx}"
        if bkey in done:
            results.extend(done[bkey])
            continue
        allowed = {s["doc"]: s["pages"] for s in batch}
        need = {(s["doc"], p): s["n"] for s in batch for p in [s["doc"]]}
        got = []
        attempts = 0
        while attempts < 3:
            attempts += 1
            prompt = build_tl_prompt(batch, qtype, corpus)
            if got:
                prompt += ("\n\n注意：上一轮有效题不足。已有 %d 条，请再补足 %d 条；"
                           "避免重复，仍按各文档数量要求输出全部题目（可包含已有）。" %
                           (len(got), sum(s["n"] for s in batch) - len(got)))
            try:
                data = call_deepseek(key, prompt, usage_log, f"TL_{qtype}_{idx}_try{attempts}")
            except Exception as exc:
                print("WARN batch call failed", bkey, attempts, type(exc).__name__, str(exc)[:160], flush=True)
                time.sleep(2)
                continue
            items = data.get("items", []) if isinstance(data, dict) else []
            got = []
            for it in items:
                ok, why = validate_tl_item(it, allowed, corpus)
                if ok:
                    got.append(it)
            # cap per doc to requested n
            per_doc_target = {s["doc"]: s["n"] for s in batch}
            capped, cnt = [], {}
            for it in got:
                d = it["doc_alias"]
                cnt[d] = cnt.get(d, 0) + 1
                if cnt[d] <= per_doc_target[d]:
                    capped.append(it)
            got = capped
            if len(got) >= sum(per_doc_target.values()):
                break
        if len(got) < sum(s["n"] for s in batch):
            print("WARN short batch", qtype, idx, len(got), "of", sum(s["n"] for s in batch), flush=True)
        # normalize fields
        fixed = []
        for it in got:
            it["question_type"] = qtype
            it["risk_tags"] = [str(t) for t in (it.get("risk_tags") or [])]
            fixed.append(it)
        done[bkey] = fixed
        json.dump(done, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        results.extend(fixed)
        print("batch", bkey, qtype, len(fixed), "/", sum(s["n"] for s in batch), flush=True)
    json.dump(done, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return results

if __name__ == "__main__":
    work = sys.argv[1]
    corpus = json.load(open(os.path.join(work, "corpus.json"), encoding="utf-8"))
    key = load_env("DEEPSEEK_API_KEY")
    usage = []
    res = run_tl_batches(key, corpus, usage, os.path.join(work, "tl_items.json"),
                         os.path.join(work, "tl_cache.json"))
    json.dump(res, open(os.path.join(work, "tl_items.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(usage, open(os.path.join(work, "deepseek_tl_usage.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("TL total", len(res), "calls", len(usage))
