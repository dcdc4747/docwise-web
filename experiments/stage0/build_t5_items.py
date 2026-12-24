"""Stage 0.2 T5 item drafting from page text + glm-4v-flash figure readings."""
import json, os, re, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from generate_text_items import load_env, call_deepseek, norm

TARGETS = {
 "D1": {3:2, 5:1, 8:2, 9:1},
 "D3": {4:1, 5:2, 6:1, 7:1, 9:2, 10:1, 15:1},
 "D4": {1:1, 4:1, 6:2, 7:2, 10:1, 11:1},
 "D5": {1:1, 6:1},
 "D6": {1:1, 4:1},
 "D11": {1:1, 3:1, 4:1, 6:1},
 "D13": {1:1, 2:1},
 "D14": {1:1, 2:1},
 "D15": {1:1},
}
PROMPT_HEAD = (
    "任务：基于该页的图注/正文与 glm-4v-flash 读图结果，生成 {n} 条【T5 图表/图注】评测题。\n"
    "硬性规则：\n"
    "1) 只依据下面的页面文本与视觉模型读图结果；不得引入外部知识或编造数值；\n"
    "2) 题目用中文，保留英文标签/符号；答案 1–3 句；\n"
    "3) 优先覆盖：图号、轴标签、图例、可见数值/范围、面板布局、颜色/位置等视觉细节，或图注与正文对应的事实；\n"
    "4) anchor_quote：若页面文本能直接支持答案，给出来自页面文本的逐字连续片段（15–100 字符）；若只有读图可知，写 null；\n"
    "5) visual_only：true=必须看图才能答（文本无直接支持）；false=页面文本（图注/正文）与图均可支持；\n"
    "6) 输出 JSON 对象：{{\"items\":[{{\"question\":\"...\",\"answer_draft\":\"...\",\"anchor_quote\":null或\"...\",\"visual_only\":true/false,\"risk_tags\":[\"...\"]}}]}}，只输出 JSON。\n\n"
    "=== 文档 {doc} 第 {page} 页 ===\n"
)
def key_tokens(s):
    return [m.lower() for m in re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}|\d+(?:\.\d+)?%?", s or "")]
def token_check(ans, anchor, glm_resp):
    toks = key_tokens(ans)
    if not toks: return False
    a = norm(anchor).lower(); g = norm(glm_resp).lower(); ok = 0
    for t in toks:
        tt = t.replace(" ", "")
        if tt in a and tt in g: ok += 1
    return ok >= max(1, int(len(toks) * 0.7))

def main():
    work = sys.argv[1]
    corpus = json.load(open(os.path.join(work, "corpus.json"), encoding="utf-8"))
    vis = json.load(open(os.path.join(work, "t5_visual_results.json"), encoding="utf-8"))
    key = load_env("DEEPSEEK_API_KEY")
    usage = []
    outpath = os.path.join(work, "t5_items.json")
    cache_path = os.path.join(work, "t5_cache.json")
    ls = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}
    results = []
    for doc, pmap in TARGETS.items():
        for page, n in pmap.items():
            ck = f"{doc}_p{page}"
            if ck in ls:
                results.extend(ls[ck]); continue
            v = vis.get(ck)
            if not v:
                print("MISSING visual", ck, flush=True); continue
            ptext = next(p["text"] for p in corpus[doc]["pages"] if p["page"] == page)
            ctx = ptext[:3200]
            prompt = PROMPT_HEAD.format(n=n, doc=doc, page=page) + "--- 页面文本（截断）---\n" + ctx + "\n\n--- 视觉模型读图结果 ---\n" + (v["response"] or "")[:2200]
            got = []
            for attempt in range(1, 4):
                try:
                    data = call_deepseek(key, prompt, usage, f"T5_{ck}_try{attempt}")
                except Exception as e:
                    print("WARN call", ck, attempt, type(e).__name__, str(e)[:120], flush=True); time.sleep(2); continue
                items = data.get("items", []) if isinstance(data, dict) else []
                fixed = []
                for it in items:
                    q = (it.get("question") or "").strip(); a = (it.get("answer_draft") or "").strip()
                    if len(q) < 6 or len(a) < 3: continue
                    ar = it.get("anchor_quote")
                    if ar:
                        ar = str(ar).strip()
                        if len(ar) < 8 or norm(ar) not in norm(ptext): ar = None
                    vo = bool(it.get("visual_only", True))
                    fixed.append({"question": q, "answer_draft": a, "anchor_quote": ar, "visual_only": vo,
                                  "risk_tags": [str(x) for x in (it.get("risk_tags") or ["图表"])]})
                got = fixed[:n]
                if len(got) >= n: break
                prompt += f"\n\n上次只得到 {len(got)} 条有效题，请补足 {n} 条（保持同样 JSON 格式）。"
            print("T5", ck, len(got), "/", n, flush=True)
            ls[ck] = []
            for it in got:
                # determine status conservatively
                status = "visual_only"; cross = None; hist = [{"stage":"initial","status":"visual_only"}]
                if (not it["visual_only"]) and it.get("anchor_quote") and token_check(it["answer_draft"], it["anchor_quote"], v["response"]):
                    status = "verified_cross_modal"; cross = "text-layer"
                    hist.append({"stage":"final","status":"verified_cross_modal","basis":"初始 visual_only；页面文本片段与 glm-4v-flash 读图结果同时支持答案（关键词重合校验通过）"})
                rec = {"doc_alias": doc, "doc_sha256": corpus[doc]["sha256"], "page": page, "related_pages": [],
                       "question_type": "T5", "question_type_name": "图表/图注", "risk_tags": it["risk_tags"],
                       "source_channel": "visual", "cross_checked_with": cross,
                       "evidence_status": status, "status_history": hist,
                       "evidence_basis": ("初始 visual_only；页面文本与 glm-4v-flash 读图一致（关键词重合校验）后升级" if status == "verified_cross_modal"
                                          else "仅视觉页面（图/图注）可支持；glm-4v-flash 读图结果见 PoC 记录；保持 visual_only"),
                       "anchor_quote": it.get("anchor_quote"), "block_ids": [], "ocr": None,
                       "visual": {"page": page, "bbox": v["bbox"], "dpi": 150},
                       "question": it["question"], "answer_draft": it["answer_draft"],
                       "answer_status": "pending_human_verification", "refusal_reason_category": None}
                ls[ck].append(rec); results.append(rec)
            json.dump(ls, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(results, open(outpath, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(usage, open(os.path.join(work, "deepseek_t5_usage.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("T5 total", len(results), "calls", len(usage))

if __name__ == "__main__":
    main()
