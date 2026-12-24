"""Stage 0.2 OCR-channel item drafting (D9/D10) via deepseek-flash."""
import json, os, re, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from generate_text_items import load_env, call_deepseek, norm

def build_prompt(batch, qtype, corpus):
    total = sum(n for _, _, n in batch)
    desc = {
        "T1": "事实检索/定义：从 OCR 文本中找单点事实、定义、数字、机构/人物；",
        "T2": "数值/单位：OCR 文本中的日期、百分比、人数、金额、编号等数值（注意 OCR 可能粘连/错字，答案只依据给定 OCR 文本）；",
        "T6": "跨页综合：答案需合并至少两页 OCR 文本的信息，block_ids 必须跨页；",
        "T7": "术语/关键表述：解释 OCR 文本中的术语/专有名词/机构名/活动名，保留英文/中文原词。",
    }[qtype]
    lines = [f"任务：为问答/Agent 评测集生成 {total} 条【{qtype}｜{desc}】题目。输入是扫描件的线① OCR 文本（保留 OCR 原始错字/空格，勿自动纠正，除非题目专门考察）。",
             "硬性规则：1) 只依据下面 OCR 块；2) 题目中文，保留原词；3) 每题给 block_ids（可多个）与 anchor_quote（从所列 block 原文逐字复制的连续片段，20–120 字符）；4) block_id 必须原样照抄方括号内编号；5) 不同题不重复同一事实；6) 输出 JSON 对象 {\"items\":[{\"doc_alias\":\"D9\",\"page\":1,\"block_ids\":[\"p0_b3\"],\"question\":\"...\",\"answer_draft\":\"...\",\"anchor_quote\":\"...\",\"risk_tags\":[\"OCR\"]}]}，只输出 JSON。",
             "本次分配："]
    for doc, pages, n in batch:
        lines.append(f"- {doc}: {n} 条，仅可用页 {pages}")
    blocks = []
    for doc, pages, n in batch:
        blocks.append(f"=== DOC {doc} (OCR task {corpus[doc]['ocr_task_id']}) ===")
        for blk in corpus[doc]["ocr_blocks"]:
            if blk["page"] in pages:
                blocks.append(f"[{blk['block_id']}] (page {blk['page']}) {blk['text']}")
    return "\n".join(lines) + "\n\n" + "\n\n".join(blocks)

def main():
    work = sys.argv[1]
    corpus = json.load(open(os.path.join(work, "corpus.json"), encoding="utf-8"))
    key = load_env("DEEPSEEK_API_KEY")
    usage = []
    cache_path = os.path.join(work, "ocr_cache.json")
    done = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}
    specs = [
        ("T1", [("D9",[1,2,3],5),("D10",[1,2,3,4],3)]),
        ("T2", [("D9",[1,2,3,4],4),("D10",[2,3,4,5],4)]),
        ("T6", [("D9",[1,2,3],2),("D10",[1,2,3,4,5],2)]),
        ("T7", [("D9",[1,2,3,4],4),("D10",[4,5,6,7,8],4)]),
    ]
    results = []
    for qtype, batch in specs:
        allowed = {d: pages for d, pages, n in batch}
        blocks_by_id = {}
        for d, _, _ in batch:
            for b in corpus[d]["ocr_blocks"]:
                blocks_by_id[(d, b["block_id"])] = b
        per_doc_target = {d: n for d, _, n in batch}
        bkey = qtype
        if bkey in done:
            results.extend(done[bkey]); continue
        got = []
        for attempt in range(1, 4):
            prompt = build_prompt(batch, qtype, corpus)
            if got:
                prompt += f"\n\n上一轮有效 {len(got)} 条，请补足；可重复已有题但不要新增重复主题。"
            try:
                data = call_deepseek(key, prompt, usage, f"OCR_{qtype}_try{attempt}")
            except Exception as exc:
                print("WARN ocr call failed", qtype, attempt, type(exc).__name__, str(exc)[:120], flush=True)
                time.sleep(2); continue
            items = data.get("items", []) if isinstance(data, dict) else []
            got = []
            for it in items:
                d = it.get("doc_alias"); bids = it.get("block_ids") or []
                if d not in allowed or not bids: continue
                blks = []
                ok = True
                for bid in bids:
                    b = blocks_by_id.get((d, bid))
                    if not b or b["page"] not in allowed[d]: ok = False; break
                    blks.append(b)
                if not ok: continue
                pages = sorted({b["page"] for b in blks})
                q = (it.get("question") or "").strip(); a = (it.get("answer_draft") or "").strip(); an = (it.get("anchor_quote") or "").strip()
                if len(q) < 6 or len(a) < 3 or len(an) < 10: continue
                joined = norm(" ".join(b["text"] for b in blks))
                if norm(an) not in joined: continue
                if qtype == "T6" and len(pages) < 2: continue
                got.append({"doc_alias": d, "page": pages[0], "related_pages": pages[1:],
                            "question_type": qtype, "block_ids": bids, "question": q,
                            "answer_draft": a, "anchor_quote": an,
                            "risk_tags": [str(x) for x in (it.get("risk_tags") or ["OCR"])],
                            "ocr_task_id": corpus[d]["ocr_task_id"]})
            capped, cnt = [], {}
            for it in got:
                d = it["doc_alias"]; cnt[d] = cnt.get(d, 0) + 1
                if cnt[d] <= per_doc_target[d]: capped.append(it)
            got = capped
            if len(got) >= sum(per_doc_target.values()):
                break
        print("OCR batch", qtype, len(got), "/", sum(per_doc_target.values()), flush=True)
        done[bkey] = got
        json.dump(done, open(cache_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        results.extend(got)
    json.dump(results, open(os.path.join(work, "ocr_items.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(usage, open(os.path.join(work, "deepseek_ocr_usage.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("OCR total", len(results), "calls", len(usage))

if __name__ == "__main__":
    main()
