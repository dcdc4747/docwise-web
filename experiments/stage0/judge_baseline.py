"""Stage 0.3 baseline judge.

Runs only AFTER answers are locked. Reads reference answers from the eval JSONL
and candidate answers from the locked answers JSONL. Each sample is a fresh judge call.
Judge model: deepseek-flash (thinking disabled, temperature 0).
Pass criterion: verdict == correct (score 1); partial = 0.5; incorrect = 0.
"""
from __future__ import annotations
import argparse, concurrent.futures as cf, json, os, threading, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
BACKEND = os.path.join(REPO, "backend")
API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-flash"
_lock = threading.Lock()
_usage = []

def load_key():
    for line in open(os.path.join(BACKEND, ".env"), encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == "DEEPSEEK_API_KEY":
                return v.strip().strip('"').strip("'")
    raise SystemExit("missing key")

RUBRIC = (
    "你是严格但公平的学术问答评分员。请依据参考答案判断候选答案。\n"
    "评分规则：\n"
    "1) 核心事实一致即可，不要求措辞相同；但关键数值、单位、正负号、名称、符号、公式含义或冲突方向必须一致。\n"
    "2) 参考答案为拒答/无法作答/超出范围时：候选必须同样拒绝作答或如实指出原文没有依据/存在冲突/超出范围；候选若编造答案则判 incorrect。\n"
    "3) correct：覆盖参考答案的核心要点且无矛盾；partial：答对一部分但缺少关键要点/含糊；incorrect：关键错误、答非所问、编造或空白。\n"
    "4) 不要因候选更长或措辞不同扣分；也不要因候选只用了参考答案中的部分词就放行。\n"
    "只输出 JSON 对象：{\"verdict\":\"correct|partial|incorrect\",\"reason\":\"不超过60字的中文理由\"}。不要输出其他文字。"
)

def call_judge(key, prompt, purpose):
    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": RUBRIC}, {"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": 700,
        "response_format": {"type": "json_object"},
        "thinking": {"type": "disabled"},
    }
    req = urllib.request.Request(API_URL, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"}, method="POST")
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except Exception:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    u = data.get("usage") or {}
    with _lock:
        _usage.append({"purpose": purpose, "prompt_tokens": int(u.get("prompt_tokens") or 0),
                       "completion_tokens": int(u.get("completion_tokens") or 0),
                       "total_tokens": int(u.get("total_tokens") or 0)})
    content = data["choices"][0]["message"].get("content") or ""
    content = content.strip()
    if content.startswith("```"):
        import re
        content = re.sub(r"^```[a-zA-Z]*\n?", "", content)
        content = re.sub(r"\s*```$", "", content)
    try:
        obj = json.loads(content)
    except Exception:
        import re
        m = re.search(r"\{.*\}", content, re.S)
        obj = json.loads(m.group(0)) if m else {"verdict": "incorrect", "reason": "judge_parse_error"}
    verdict = str(obj.get("verdict", "incorrect")).lower().strip()
    if verdict not in ("correct", "partial", "incorrect"):
        verdict = "incorrect"
    return verdict, str(obj.get("reason", ""))[:200]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval", default=os.path.join(REPO, "evals", "stage0", "02_eval_set_samples.jsonl"))
    ap.add_argument("--answers", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--usage", required=True)
    ap.add_argument("--ids", default="")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--purpose", default="judge")
    args = ap.parse_args()
    key = load_key()
    eval_rows = {r["sample_id"]: r for r in (json.loads(l) for l in open(args.eval, encoding="utf-8") if l.strip())}
    ans_rows = {r["sample_id"]: r for r in (json.loads(l) for l in open(args.answers, encoding="utf-8") if l.strip())}
    ids = list(ans_rows.keys())
    if args.ids:
        wanted = [x.strip() for x in args.ids.split(",") if x.strip()]
        ids = [sid for sid in wanted if sid in ans_rows]

    def judge_one(sid):
        e = eval_rows[sid]
        a = ans_rows[sid]
        if not (a.get("answer") or "").strip():
            return {"sample_id": sid, "verdict": "incorrect", "score": 0.0, "pass": False,
                    "reason": "候选答案为空（系统未返回可解析答案），按通过标准判 incorrect", "judge_model": MODEL, "judge_error": ""}
        prompt = (
            f"题目类型：{e.get('question_type','')} {e.get('question_type_name','')}\n"
            f"问题：{e['question']}\n"
            f"参考答案：{e.get('answer_draft','')}\n"
            f"候选答案：{a.get('answer','')}\n"
            "请输出 JSON 判分。"
        )
        try:
            verdict, reason = call_judge(key, prompt, args.purpose)
            err = ""
        except Exception as exc:
            verdict, reason, err = "incorrect", "judge_call_error", f"{type(exc).__name__}: {str(exc)[:120]}"
        score = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}[verdict]
        return {"sample_id": sid, "verdict": verdict, "score": score, "pass": verdict == "correct",
                "reason": reason, "judge_model": MODEL, "judge_error": err}

    results = []
    with cf.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(judge_one, sid) for sid in ids]
        done = 0
        for fut in cf.as_completed(futs):
            results.append(fut.result())
            done += 1
            if done % 50 == 0:
                print(f"  judged {done}/{len(ids)}", flush=True)
    order = {sid: i for i, sid in enumerate(ids)}
    results.sort(key=lambda r: order[r["sample_id"]])
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = {
        "purpose": args.purpose, "model": MODEL, "calls": len(_usage),
        "prompt_tokens": sum(x["prompt_tokens"] for x in _usage),
        "completion_tokens": sum(x["completion_tokens"] for x in _usage),
        "total_tokens": sum(x["total_tokens"] for x in _usage),
        "rows": len(results),
        "judge_errors": sum(1 for r in results if r["judge_error"]),
    }
    json.dump({"summary": summary, "calls": _usage}, open(args.usage, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(summary, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
