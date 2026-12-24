"""只读对比：本地 engine/ 嵌入代码 vs 上游发行版（0.8 AGPL 审计用）。

前置（不随仓库保存上游源码）：
  - BabelDOC 0.2.33 sdist 解压目录（含 babeldoc/）
  - PDFMathTranslate main 快照解压目录（含 pdf2zh/）

输出：只写统计数字与「修改了哪些文件」，不复制上游源码正文。
用法：
  python experiments/stage0/08_security/compare_upstream.py \
      --babeldoc <.../babeldoc-0.2.33/babeldoc> --pdf2zh <.../PDFMathTranslate-main/pdf2zh> \
      --out experiments/stage0/08_security/upstream_diff_summary.json
"""
from __future__ import annotations

import argparse
import difflib
import json
import os

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def norm(text: str) -> str:
    """仅做重命名归一化，便于判断「除改名外是否改动」。"""
    return (
        text.replace("doclayout_engine_exception", "babeldoc_exception")
        .replace("engine_errors", "BabelDOCException")
        .replace("doclayout_engine", "babeldoc")
        .replace("docengine", "pdf2zh")
    )


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def compare_pair(up_file: str, local_file: str, rel: str) -> dict:
    up, lo = read(up_file), read(local_file)
    un, ln = norm(up), norm(lo)
    diff = list(difflib.unified_diff(un.splitlines(), ln.splitlines(), lineterm="", n=0))
    adds = sum(1 for x in diff if x.startswith("+") and not x.startswith("+++"))
    dels = sum(1 for x in diff if x.startswith("-") and not x.startswith("---"))
    return {
        "file": rel,
        "upstream_lines": up.count("\n"),
        "local_lines": lo.count("\n"),
        "identical_after_rename_normalization": un == ln,
        "added_lines": adds,
        "removed_lines": dels,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--babeldoc", required=True, help="解压后的 babeldoc 包目录")
    ap.add_argument("--pdf2zh", required=True, help="解压后的 pdf2zh 包目录")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    out: dict = {
        "normalization": "doclayout_engine->babeldoc, docengine->pdf2zh (及其异常类名)；仅用于判断是否除改名外无改动",
        "pdf2zh_vs_docengine": [],
        "babeldoc_vs_doclayout_engine": [],
    }

    for name in sorted(os.listdir(os.path.join(REPO, "engine", "docengine"))):
        if not name.endswith(".py"):
            continue
        up = os.path.join(args.pdf2zh, name)
        loc = os.path.join(REPO, "engine", "docengine", name)
        if not os.path.exists(up):
            out["pdf2zh_vs_docengine"].append({"file": name, "upstream_missing": True})
            continue
        out["pdf2zh_vs_docengine"].append(compare_pair(up, loc, f"docengine/{name}"))

    local_base = os.path.join(REPO, "engine", "doclayout_engine")
    for root, dirs, files in os.walk(local_base):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            loc = os.path.join(root, name)
            rel = os.path.relpath(loc, local_base).replace("\\", "/")
            up = os.path.join(args.babeldoc, rel)
            if not os.path.exists(up) and rel.endswith("doclayout_engine_exception/engine_errors.py"):
                up = os.path.join(args.babeldoc, rel.replace("doclayout_engine_exception/engine_errors.py",
                                                             "babeldoc_exception/BabelDOCException.py"))
            if not os.path.exists(up):
                out["babeldoc_vs_doclayout_engine"].append({"file": f"doclayout_engine/{rel}", "upstream_missing": True})
                continue
            out["babeldoc_vs_doclayout_engine"].append(compare_pair(up, loc, f"doclayout_engine/{rel}"))

    for key in ("pdf2zh_vs_docengine", "babeldoc_vs_doclayout_engine"):
        rows = out[key]
        matched = [r for r in rows if "upstream_missing" not in r]
        out[key + "_summary"] = {
            "local_files": len(rows),
            "matched_upstream": len(matched),
            "identical_after_rename_normalization": sum(1 for r in matched if r["identical_after_rename_normalization"]),
            "modified": [r["file"] for r in matched if not r["identical_after_rename_normalization"]],
            "only_local": [r["file"] for r in rows if r.get("upstream_missing")],
            "added_lines_total": sum(r["added_lines"] for r in matched),
            "removed_lines_total": sum(r["removed_lines"] for r in matched),
        }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: out[k] for k in ("pdf2zh_vs_docengine_summary", "babeldoc_vs_doclayout_engine_summary")},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
