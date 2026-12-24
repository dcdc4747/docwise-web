"""Stage 0.2 expand: glm-4v-flash figure reading for T5 pages (30 pages, 36 items)."""
import base64, json, os, sys, time, urllib.request
import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
ENV_PATH = os.path.join(ROOT, "backend", ".env")
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
PATH_MAP = {
    "D1": r"docwise-web\backend\data\uploads\2c41a5f8df754aa49d50a24810c1a2ee_chem_arXiv_2609.37896v1.pdf",
    "D3": r"docwise-web\backend\data\uploads\4542e5eb47674ff0b9bc2c017a71626c_2610.28599v1.pdf",
    "D4": r"docwise-web\backend\data\uploads\bae9380bd6834cd5a22ac69f40a9fa8a_GS-PI_SA2026.pdf",
    "D5": r"test_samples\stage0_vision_quicktest\样本\英文PDF\pdf_arxiv_02.pdf",
    "D6": r"test_samples\stage0_vision_quicktest\样本\英文PDF\pdf_EBSCO_04.pdf",
    "D11": r"docwise-web\backend\data\uploads\162094f0152a4e2ba4d490880427ea18_pdf_EBSCO_05.pdf",
    "D13": r"docwise-web\backend\data\uploads\73c80f7065dc426fba510f1f33766eb0_cn_paper.pdf",
    "D14": r"test_samples\stage0_vision_quicktest\样本\典型样本\干净\clean_万方_01.pdf",
    "D15": r"test_samples\stage0_vision_quicktest\样本\典型样本\干净\clean_万方_02.pdf",
}
PAGES = {
    "D1": [3, 5, 8, 9],
    "D3": [4, 5, 6, 7, 9, 10, 15],
    "D4": [1, 4, 6, 7, 10, 11],
    "D5": [1, 6],
    "D6": [1, 4],
    "D11": [1, 3, 4, 6],
    "D13": [1, 2],
    "D14": [1, 2],
    "D15": [1],
}
PROMPT = ("Read all figures on this page carefully. Return JSON with keys: "
          "figures: [{figure_no, caption_snippet, axis_labels, legend, visible_values (list), "
          "image_only_detail (a concrete visual detail only visible in the image, e.g. color/position/marking)}]. "
          "If a figure has no text labels, say so. Do not invent values; use null if unreadable.")

def load_key():
    for line in open(ENV_PATH, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            if k.strip() == "ZHIPU_API_KEY":
                return v.strip().strip('"').strip("'")
    raise SystemExit("no key")

def main():
    work = sys.argv[1]
    outdir = os.path.join(work, "renders_t5")
    os.makedirs(outdir, exist_ok=True)
    outpath = os.path.join(work, "t5_visual_results.json")
    results = json.load(open(outpath, encoding="utf-8")) if os.path.exists(outpath) else {}
    key = load_key()
    root = os.path.dirname(ROOT)
    for doc, pages in PAGES.items():
        pdf = pymupdf.open(os.path.join(root, PATH_MAP[doc]))
        for pg in pages:
            name = f"{doc}_p{pg}"
            if name in results:
                continue
            page = pdf[pg - 1]
            pix = page.get_pixmap(dpi=150)
            img = os.path.join(outdir, name + ".png")
            pix.save(img)
            # bbox = union of image rects (fallback page rect)
            rects = [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
            if rects:
                u = pymupdf.Rect(rects[0])
                for r in rects[1:]:
                    u |= r
                u &= page.rect
                if u.width < 20 or u.height < 20:
                    u = page.rect
            else:
                u = page.rect
            bbox = [round(u.x0,1), round(u.y0,1), round(u.x1,1), round(u.y1,1)]
            b64 = base64.b64encode(open(img, "rb").read()).decode("ascii")
            payload = {"model":"glm-4v-flash","messages":[{"role":"user","content":[
                {"type":"image_url","image_url":{"url":"data:image/png;base64,"+b64}},
                {"type":"text","text":PROMPT}]}],
                "temperature":0.0,"max_tokens":900}
            req = urllib.request.Request(API_URL, data=json.dumps(payload).encode(),
                headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"}, method="POST")
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(req, timeout=180) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                    break
                except Exception as e:
                    if attempt == 2: raise
                    time.sleep(4*(attempt+1))
            content = data["choices"][0]["message"]["content"]
            usage = data.get("usage", {})
            results[name] = {"doc":doc,"page":pg,"bbox":bbox,"page_size":[round(page.rect.width,1),round(page.rect.height,1)],
                             "response":content,"usage":usage,"images_used":1}
            json.dump(results, open(outpath,"w",encoding="utf-8"), ensure_ascii=False, indent=1)
            print("done", name, usage.get("total_tokens"), flush=True)
        pdf.close()
    print("TOTAL images", len(results), flush=True)

if __name__ == "__main__":
    main()
