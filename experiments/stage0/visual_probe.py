"""Stage 0.2 visual probe: sends rendered page crops to glm-4v-flash and stores replies.

Usage: python visual_probe.py <work_dir>
Reads ZHIPU_API_KEY from backend/.env; never prints key values.
"""
import base64
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
ENV_PATH = os.path.join(ROOT, "backend", ".env")
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"

def load_key(name: str) -> str:
    with open(ENV_PATH, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == name:
                return value.strip().strip('"').strip("'")
    raise SystemExit(f"missing env key: {name}")

PROBES = [
    ("D1_p7", "FIG4", "Read Figure 4 on this page. The diagram shows two steps transforming a molecule. "
     "Report in JSON: first_arrow_symbol (symbol on the horizontal reflection arrow), second_arrow_symbol "
     "(symbol on the diagonal rotation arrow), small_frame_axes (axis labels in the small coordinate frame at bottom right), "
     "and exact_labels_visible (list up to 8 text labels or symbols you can read in the figure)."),
    ("D3_p9", "FIG5", "Look at Fig. 5 on this page (two scatter panels at top). Report in JSON: "
     "colorbar_label, colorbar_range_numeric, left_y_axis_label, right_y_axis_label, x_axis_label, "
     "x_axis_tick_labels_visible (list). Do not guess; write null if unreadable."),
    ("D4_p7", "FIG7", "Look at Fig. 7 on this page (the ablation grid with red boxes). Report in JSON: "
     "rows (row labels top to bottom), columns (column labels left to right), n_rows, n_cols."),
    ("D4_p8", "TABLE1", "Look at Table 1 on this page. Report in JSON the exact values for: "
     "row_Ours (PSNR relight, SSIM(%) relight, LPIPS(%) relight, Runtime(min)), "
     "row_GS-IR_runtime, row_LumiGauss_runtime, row_MaterialAnything_runtime. Keep parentheses exactly as printed."),
    ("D5_p3", "FIG2", "Look at Figure 2 on this page. Report in JSON: top_block_label (text inside the repeated blocks at top), "
     "bottom_block_label (text inside the repeated blocks at bottom), top_repeat_marker, bottom_repeat_marker, "
     "connector_module_label, inset_attention_labels (list the labels in the two small attention diagrams)."),
    ("D5_p5", "TABLE1", "Look at Table 1 on this page. Find the row 'ParVL-1B (Pv = 4, Pl = 4)'. "
     "Report in JSON: average_group_values (the four numbers under the far-right 'Average' header group: General, Math, OCR, All), "
     "and math_group_values (the six numbers under the Math header group)."),
    ("D10_p6", "OCR_CONFLICT", "Read the first paragraph of this scanned Chinese page carefully. "
     "Transcribe the first two sentences exactly. In particular, state the exact two characters between '按照赛项专业分类' "
     "and '产生'. Return JSON with keys: exact_phrase, full_sentence, confidence."),
]

def call_one(img_path: str, prompt: str, key: str) -> dict:
    with open(img_path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    payload = {
        "model": "glm-4v-flash",
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
                {"type": "text", "text": prompt},
            ],
        }],
        "temperature": 0.0,
        "max_tokens": 700,
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    usage = data.get("usage", {})
    return {"content": content, "usage": usage}

def main() -> None:
    work = sys.argv[1]
    key = load_key("ZHIPU_API_KEY")
    results_path = os.path.join(work, "visual_probe_results.json")
    results = {}
    if os.path.exists(results_path):
        results = json.load(open(results_path, encoding="utf-8"))
    for prefix, tag, prompt in PROBES:
        if prefix in results:
            print("skip existing", prefix)
            continue
        img = os.path.join(work, "renders", prefix + ".png")
        r = call_one(img, prompt, key)
        results[prefix] = {"tag": tag, "response": r["content"], "usage": r["usage"], "images_used": 1}
        with open(results_path, "w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=1)
        print("done", prefix, "usage", r["usage"].get("total_tokens"))
    print("total_images_used", len(results))

if __name__ == "__main__":
    main()
