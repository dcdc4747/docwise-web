"""只读密钥/敏感信息扫描器（0.8 安全/许可审查用）。

原则：
- 只输出「文件 + 行号 + 命中类别 + 数量」，**绝不输出命中的值**（值一律 `<REDACTED>`）。
- 不读取 `.env` / `API_KEY.env` 内容（脚本显式跳过任何名为 .env 或 *API_KEY.env 的文件）。
- 不修改任何被扫描文件。

用法：
    python experiments/stage0/08_security/scan_sensitive.py log <path...>
    python experiments/stage0/08_security/scan_sensitive.py tracked
    python experiments/stage0/08_security/scan_sensitive.py paths <path...>
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
WORKSPACE = os.path.abspath(os.path.join(REPO, ".."))

SKIP_NAMES = {".env", "API_KEY.env", ".env.local", ".env.production"}
SKIP_DIR_PARTS = {"node_modules", ".venv", ".git", "__pycache__", "site-packages", "dist"}

PATTERNS = {
    # 形如 sk- 的长 token（DeepSeek/SiliconFlow/OpenAI 风格），排除测试占位串
    "sk_like_token": re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    "bearer_token": re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{16,}", re.I),
    "authorization_header": re.compile(r"Authorization\s*[:=]", re.I),
    "api_key_assignment": re.compile(
        r"(DEEPSEEK_API_KEY|SILICONFLOW_API_KEY|ZHIPU_API_KEY|DOCWISE_SECRET|OPENAI_API_KEY)"
        r"\s*[:=]\s*\S+"
    ),
    "ghp_or_aws": re.compile(r"(ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "win_user_path": re.compile(r"[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2}[^\\/\s\"']+"),
    "http_url": re.compile(r"https?://[^\s\"'<>]+"),
    "private_key_block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
}

# 占位/示例/测试用串：只用于分类标注，不输出原值
PLACEHOLDER = re.compile(r"(test|fake|dummy|placeholder|example|redact|xxx|mock|sample|unit|your|abc|1234)", re.I)


def _is_skipped(path: str) -> bool:
    name = os.path.basename(path)
    if name in SKIP_NAMES or name.startswith(".env"):
        return True
    parts = set(path.replace("\\", "/").split("/"))
    return bool(parts & SKIP_DIR_PARTS)


def scan_text(text: str, rel: str) -> dict:
    out: dict = {"file": rel, "hits": {}}
    for i, line in enumerate(text.splitlines(), 1):
        for cat, rx in PATTERNS.items():
            for m in rx.finditer(line):
                val = m.group(0)
                if cat == "sk_like_token" and PLACEHOLDER.search(val):
                    cat2 = "sk_like_placeholder"
                elif cat == "http_url":
                    # 只记 host，不记完整路径/查询串（可能含 token）
                    cat2 = "url_host"
                    val = re.sub(r"^(https?://[^/]+).*", r"\1", val)
                else:
                    cat2 = cat
                bucket = out["hits"].setdefault(cat2, {"count": 0, "locations": [], "meta": {}})
                bucket["count"] += 1
                if len(bucket["locations"]) < 12:
                    bucket["locations"].append(f"{rel}:{i}")
                if cat2 in ("sk_like_token", "sk_like_placeholder"):
                    bucket["meta"][f"len={len(m.group(0))}"] = bucket["meta"].get(f"len={len(m.group(0))}", 0) + 1
                if cat2 == "url_host":
                    bucket["meta"][val] = bucket["meta"].get(val, 0) + 1
    out["hits"] = {k: v for k, v in out["hits"].items() if v["count"]}
    return out


def scan_file(path: str, rel: str) -> dict:
    try:
        if os.path.getsize(path) > 20 * 1024 * 1024:
            return {"file": rel, "skipped": "size>20MB"}
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception as e:  # noqa: BLE001
        return {"file": rel, "error": type(e).__name__}
    return scan_text(text, rel)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    targets: list[tuple[str, str]] = []
    if mode == "tracked":
        raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=REPO)
        for b in raw.split(b"\0"):
            if not b:
                continue
            rel = b.decode("utf-8", errors="replace")
            p = os.path.join(REPO, rel)
            if not _is_skipped(p) and os.path.isfile(p):
                targets.append((p, rel))
    elif mode in ("log", "paths"):
        for arg in sys.argv[2:]:
            p = os.path.abspath(arg)
            if os.path.isdir(p):
                for root, dirs, files in os.walk(p):
                    dirs[:] = [d for d in dirs if d not in SKIP_DIR_PARTS]
                    for f in files:
                        fp = os.path.join(root, f)
                        if not _is_skipped(fp):
                            targets.append((fp, os.path.relpath(fp, WORKSPACE)))
            elif os.path.isfile(p) and not _is_skipped(p):
                targets.append((p, os.path.relpath(p, WORKSPACE)))
    else:
        print(__doc__)
        return

    results = []
    for p, rel in targets:
        # 文本类才扫描；二进制（zip/db/pdf/图片）跳过并计数
        with open(p, "rb") as f:
            head = f.read(4096)
        if b"\0" in head[:2048]:
            results.append({"file": rel, "binary_skipped": True})
            continue
        results.append(scan_file(p, rel))

    summary: dict = {"mode": mode, "files_scanned": 0, "binary_skipped": 0, "by_category": {}}
    for r in results:
        if r.get("binary_skipped"):
            summary["binary_skipped"] += 1
            continue
        summary["files_scanned"] += 1
        for cat, b in r.get("hits", {}).items():
            s = summary["by_category"].setdefault(cat, {"count": 0, "files": 0, "sample_locations": [], "meta": {}})
            s["count"] += b["count"]
            s["files"] += 1
            for loc in b["locations"][:3]:
                if len(s["sample_locations"]) < 25:
                    s["sample_locations"].append(loc)
            for k, v in b.get("meta", {}).items():
                s["meta"][k] = s["meta"].get(k, 0) + v

    print(json.dumps({"summary": summary, "files_with_hits": [r for r in results if r.get("hits")]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
