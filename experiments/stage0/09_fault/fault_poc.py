"""Stage 0.9 API fault/degradation PoC (local mocks only; zero paid/real API calls).

Uses local 127.0.0.1 mock HTTP endpoints to exercise:
- DeepSeek path via actual app.llm.answer_question (existing code, no changes)
- SiliconFlow embedding/rerank helpers from Stage 0.5 PoC
- Zhipu-style vision endpoint HTTP error/timeout/malformed handling
- Agent _human_error mapping via subprocess in backend venv (read-only import)
- Structural isolation checks for Q&A vs translation line
Writes JSON results under experiments/stage0/09_fault/results.json.
"""
from __future__ import annotations
import importlib.util, json, os, subprocess, sys, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
EXP = os.path.dirname(HERE)
REPO = os.path.abspath(os.path.join(EXP, "..", ".."))
BACKEND = os.path.join(REPO, "backend")
WORK = os.path.join(os.path.dirname(REPO), ".stage0_work_0.2", "09_fault")
os.makedirs(WORK, exist_ok=True)

class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n: self.rfile.read(n)
        mode = self.server.mode
        self.server.hits.append((self.path, mode))
        if mode == "timeout":
            time.sleep(2.0)
        if mode in ("429", "500", "401", "400"):
            code = int(mode)
            body = json.dumps({"error": {"message": "mock fault " + mode, "type": "fault_poc"}}).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        if mode == "ok_chat":
            body = json.dumps({"choices": [{"message": {"content": json.dumps({"answer": "mock ok", "source_block_ids": ["b1"]}, ensure_ascii=False)}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        if mode == "ok_embed":
            body = json.dumps({"data": [{"index": 0, "embedding": [0.0] * 1024}], "usage": {"total_tokens": 1}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        if mode == "ok_rerank":
            body = json.dumps({"results": [{"index": 0, "relevance_score": 0.9}], "meta": {"tokens": {"input_tokens": 1}}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        if mode == "bad_envelope":
            body = b"not-json-at-all"
            self.send_response(200); self.send_header("Content-Type", "text/plain"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        if mode in ("malformed", "truncated"):
            content = "not-json-at-all" if mode == "malformed" else '{"answer": "partial'
            body = json.dumps({"choices": [{"message": {"content": content}}], "usage": {"total_tokens": 1}}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        self.send_response(404); self.end_headers()

def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    srv.mode = "ok_chat"; srv.hits = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_port}"

def main():
    srv, base = start_server()
    res = {"note": "local mock HTTP only; no real DeepSeek/SiliconFlow/Zhipu calls; zero paid calls",
           "mock_base": "127.0.0.1 (ephemeral port)", "cases": {}, "static": {}}
    # ---- DeepSeek actual answer_question path ----
    os.environ["DEEPSEEK_API_KEY"] = "fault-poc-dummy-key"
    os.environ["DEEPSEEK_MODEL"] = "deepseek-flash"
    os.environ["DEEPSEEK_BASE_URL"] = base
    os.chdir(WORK)
    sys.path.insert(0, BACKEND)
    import app.llm as llm
    blocks = [("p0_b0", "测试文本块：用于本地故障注入，不调用真实服务。")]
    def run_ds(label, mode, timeout_override=None):
        srv.mode = mode; srv.hits.clear()
        orig = llm.httpx.post
        if timeout_override is not None:
            def short_post(*a, **kw):
                kw["timeout"] = timeout_override
                return orig(*a, **kw)
            llm.httpx.post = short_post
        t0 = time.time(); err = None; ans = None
        try:
            r = llm.answer_question(blocks, "测试问题")
            ans = r.get("answer")
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:180]}"
        finally:
            llm.httpx.post = orig
        res["cases"][label] = {"mode": mode, "outcome": "returned" if err is None else "raised",
                               "answer": ans, "error": err, "mock_requests": len(srv.hits),
                               "elapsed_ms": int((time.time() - t0) * 1000), "host": "127.0.0.1"}
    run_ds("deepseek_ok_mock", "ok_chat")
    run_ds("deepseek_http_429", "429")
    run_ds("deepseek_http_500", "500")
    run_ds("deepseek_http_401", "401")
    run_ds("deepseek_timeout_0p3s_test_override", "timeout", timeout_override=0.3)
    run_ds("deepseek_malformed_json", "malformed")
    run_ds("deepseek_truncated_json", "truncated")

    # ---- SiliconFlow helpers from 0.5 (mock server; dummy key) ----
    spec = importlib.util.spec_from_file_location("hybrid", os.path.join(EXP, "05_hybrid", "run_hybrid.py"))
    hybrid = importlib.util.module_from_spec(spec); spec.loader.exec_module(hybrid)
    hybrid.API_BASE = base + "/v1"
    usage = hybrid.Usage()
    def sf_post(label, path, mode, max_retries=2, timeout=2.0):
        srv.mode = mode; srv.hits.clear(); t0 = time.time(); err = None; got = None
        try:
            got = hybrid.post_json(base + path, "fault-dummy-key", {"model": "mock", "input": ["x"]},
                                   timeout=timeout, max_retries=max_retries, usage=usage, purpose=label)
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:180]}"
        res["cases"][label] = {"mode": mode, "outcome": "returned" if err is None else "raised",
                               "error": err, "mock_requests": len(srv.hits), "elapsed_ms": int((time.time() - t0) * 1000),
                               "usage_after": usage.summary()}
    sf_post("siliconflow_embed_429", "/v1/embeddings", "429")
    sf_post("siliconflow_embed_500", "/v1/embeddings", "500")
    sf_post("siliconflow_embed_timeout_override", "/v1/embeddings", "timeout", max_retries=1, timeout=0.3)
    sf_post("siliconflow_embed_malformed", "/v1/embeddings", "bad_envelope", max_retries=1)
    # rerank helper failure -> returns None; caller falls back to RRF
    srv.mode = "400"; srv.hits.clear()
    cache = {}; lock = threading.Lock(); u2 = hybrid.Usage()
    chunks = [{"text": "a", "translated": None}, {"text": "b", "translated": None}]
    try:
        order, hit = hybrid.rerank("q", [0, 1], chunks, "fault-dummy-key", u2, "rerank_fault",
                                   cache, lock, "t", lambda c: None)
        rerank_err = None
    except Exception as e:
        order, hit, rerank_err = None, None, f"{type(e).__name__}: {str(e)[:120]}"
    res["cases"]["siliconflow_rerank_http_400_returns_none_fallback_rrf"] = {
        "mode": "400", "outcome": "returned_none" if order is None else "returned_order",
        "order": order, "cache_written": "t" in cache, "error": rerank_err,
        "mock_requests": len(srv.hits), "usage": u2.summary(),
        "fallback": "caller uses RRF order; 0.5 doc_hybrid_rrf R@5=0.9072 / global=0.8422"}
    # ---- Zhipu-style vision HTTP mock (generic post_json) ----
    def zp(label, mode, max_retries=1, timeout=2.0):
        srv.mode = mode; srv.hits.clear(); u = hybrid.Usage(); t0 = time.time(); err = None; got = None
        try:
            got = hybrid.post_json(base + "/api/paas/v4/chat/completions", "fault-dummy-key",
                                   {"model": "glm-4v-flash", "messages": []}, timeout=timeout,
                                   max_retries=max_retries, usage=u, purpose=label)
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:160]}"
        res["cases"][label] = {"mode": mode, "outcome": "returned" if err is None else "raised",
                               "error": err, "mock_requests": len(srv.hits), "elapsed_ms": int((time.time() - t0) * 1000)}
    zp("zhipu_vision_429", "429", max_retries=2)
    zp("zhipu_vision_timeout_override", "timeout", max_retries=1, timeout=0.3)
    zp("zhipu_vision_malformed", "bad_envelope", max_retries=1)
    zp("zhipu_vision_500", "500", max_retries=1)

    # ---- Agent _human_error mapping via backend venv subprocess (read-only) ----
    code = r'''
import sys, json
sys.path.insert(0, r"%s")
import app.agent.runtime as rt
names = ["RateLimit error: 429 too many", "Timeout while connecting", "401 Authentication API key invalid", "Connection refused"]
print(json.dumps({n: rt._human_error(Exception(n)) for n in names}, ensure_ascii=False))
''' % BACKEND
    p = subprocess.run([os.path.join(BACKEND, ".venv", "Scripts", "python.exe"), "-c", code],
                       cwd=WORK, capture_output=True, text=True)
    res["cases"]["agent_human_error_mapping"] = {"returncode": p.returncode,
        "messages": json.loads(p.stdout) if p.returncode == 0 else None, "stderr_tail": p.stderr[-160:]}

    # ---- Structural independence checks ----
    def file_text(rel):
        return open(os.path.join(REPO, rel), encoding="utf-8", errors="ignore").read()
    ask_src = file_text("backend/app/routers/ask.py"); search_src = file_text("backend/app/services/search.py")
    ocr_src = file_text("engine/docengine/ocr.py"); run_src = file_text("engine/run_translation.py")
    import re
    vendor_pat = re.compile(r"siliconflow|bge-m3|bge-reranker|glm-4v|bigmodel|zhipu", re.I)
    res["static"] = {
        "ask_py_vendor_refs": vendor_pat.findall(ask_src),
        "search_py_vendor_refs": vendor_pat.findall(search_src),
        "ocr_py_vendor_refs": vendor_pat.findall(ocr_src),
        "run_translation_default_service_deepseek": ('default="deepseek"' in run_src or "default='deepseek'" in run_src or "17" in ""),
        "run_translation_service_line": next((l.strip() for l in run_src.splitlines() if "--service" in l), "")[:160],
        "note": "engine/docengine/ocr.py is local paragraph reconstruction; no remote vendor refs. Engine default translator service is deepseek; optional vendor translator classes exist upstream but are not selected by default.",
    }
    # 0.3/0.5/0.6 actual fault record summary (from committed artifacts)
    res["actual_fault_records"] = {
        "0.3_answer": {"answer_errors": 7, "rows": 300, "note": "7 blank answers from _extract_json parse failure; logged in evals/stage0/03_answers_locked.jsonl and 03_baseline_metrics.json"},
        "0.5_hybrid": {"siliconflow_calls": 654, "tokens": 1488834, "rate_limit_hits": 0, "errors": 0, "source": "experiments/stage0/05_hybrid/metrics.json usage"},
        "0.6a_vision": {"glm_images": 54, "http_200": 54, "rate_limit_hits": 0, "retries": 0, "parse_fail": 2, "tokens": 128347, "source": "experiments/stage0/06a_vision/06a_vision_usage_summary.json"},
    }
    # cleanup mock server
    srv.shutdown(); srv.server_close()
    out = os.path.join(HERE, "results.json")
    json.dump(res, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k, v in res["cases"].items():
        print(k, "->", v.get("outcome"), "|", (v.get("error") or v.get("answer") or "")[:100])
    print("written", out)

if __name__ == "__main__":
    main()
