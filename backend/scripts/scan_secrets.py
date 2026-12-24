"""密钥/凭据泄漏扫描（D3，契约 §9）。

口径：`git ls-files -z`（已跟踪文件；可选 `--include-untracked`
一并扫未跟踪且未忽略的文件）。
- 中文/空格文件名按 `-z` 输出原样解析（不被转义骗过）；
- 二进制文件（前 4KB 含 NUL）跳过；>2MB 文件跳过并计数；
- 命中只输出规则名、文件、行号与掩码（`*** (len=N)`），**绝不输出密钥原文**；
- 占位符/示例（placeholder/example/dummy/fake/mock/xxxx/*** 等）不报；
- 退出码：0 干净，1 有发现，2 用法/环境错误（如不是 git 仓库）。

用法：
    python backend/scripts/scan_secrets.py [--repo PATH] [--json] [--include-untracked]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

MAX_FILE_BYTES = 2 * 1024 * 1024

_PLACEHOLDER_MARKERS = (
    "placeholder",
    "example",
    "dummy",
    "fake",
    "mock",
    "redacted",
    "changeme",
    "your_",
    "your-",
    "yourkey",
    "***",
    "xxxx",
    "<",
    ">",
    "换成",
    "replace",
    "change",
)

# 本地测试脚本里的弱口令（e2e- / test- / demo- / local- 开头）不算密钥泄漏
_LOCAL_TEST_VALUE_RE = re.compile(r"^(?:e2e|test|demo|local)[-_]", re.I)

_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("secret.sk_token", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")),
    ("secret.bearer", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}")),
    ("secret.aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("secret.github_pat", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("secret.google_api", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    (
        "secret.auth_header",
        re.compile(r"(?i)\bAuthorization\s*[:=]\s*(?:Bearer\s+)?([A-Za-z0-9._~+/=-]{16,})"),
    ),
    (
        "secret.assignment",
        re.compile(
            r"(?i)\b(?:DEEPSEEK|SILICONFLOW|ZHIPU|ZOTERO|OPENAI|ANTHROPIC|DASHSCOPE|"
            r"MOONSHOT)_API_KEY\s*=\s*([^\s#]+)"
        ),
    ),
    ("secret.docwise_secret", re.compile(r"(?i)\bDOCWISE_SECRET\s*=\s*([^\s#]+)")),
    (
        "secret.json_key",
        re.compile(
            r'(?i)"(?:api_key|apikey|access_token|refresh_token|secret|password)"'
            r'\s*:\s*"([^"]{12,})"'
        ),
    ),
]


def _is_placeholder(value: str) -> bool:
    # 去掉引号与紧邻标点（代码里传变量名 / None 不是字面量密钥）
    text = value.strip().strip("\"'").strip(",;)]}").lower()
    if not text:
        return True
    if text in {"null", "none", "true", "false", "***", "...", "…"}:
        return True
    if any(marker in text for marker in _PLACEHOLDER_MARKERS):
        return True
    if _LOCAL_TEST_VALUE_RE.match(text):
        return True
    # 纯小写标识符（变量名 / None / secret 等，无数字与符号）不是字面量密钥
    if re.fullmatch(r"[a-z_][a-z0-9_]*", text) and not re.search(r"\d", text):
        return True
    # 全同字符（如 xxxxxxxx）视为占位
    return len(set(text)) <= 2 and len(text) >= 8


def _mask(value: str) -> str:
    return f"*** (len={len(value)})"


def _git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=False,
    )


def list_tracked_files(repo: Path, *, include_untracked: bool = False) -> list[str]:
    """按 `git ls-files -z` 口径列出文件（含中文名，不转义）。"""
    args = ["ls-files", "-z"]
    if include_untracked:
        args = ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    top = _git(repo, ["rev-parse", "--show-toplevel"])
    if top.returncode != 0:
        raise RuntimeError("不是 git 仓库或 git 命令失败")
    toplevel = Path(top.stdout.decode("utf-8", errors="replace").strip()).resolve()
    if toplevel != Path(repo).resolve():
        raise RuntimeError("--repo 必须指向 git 仓库根目录")
    proc = _git(repo, args)
    if proc.returncode != 0:
        raise RuntimeError("不是 git 仓库或 git 命令失败")
    raw = proc.stdout.decode("utf-8", errors="replace")
    seen: set[str] = set()
    files: list[str] = []
    for name in raw.split("\0"):
        if not name or name in seen:
            continue
        seen.add(name)
        files.append(name)
    return files


def _is_env_file(path: str) -> bool:
    name = Path(path).name
    if name in {".env.example", ".env.sample", ".env.template"}:
        return False
    return name == ".env" or (name.startswith(".env.") and not name.endswith(".md"))


def _scan_text(path: str, text: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule, pattern in _RULES:
            for match in pattern.finditer(line):
                value = match.group(1) if match.lastindex else match.group(0)
                if _is_placeholder(value):
                    continue
                findings.append(
                    {
                        "rule": rule,
                        "file": path,
                        "line": lineno,
                        "match": _mask(value),
                    }
                )
    return findings


def scan_repo(repo: Path, *, include_untracked: bool = False) -> dict[str, Any]:
    """扫描仓库已跟踪文件。

    返回 `{findings, scanned_files, skipped_binary, skipped_large}`。
    """
    root = Path(repo).resolve()
    files = list_tracked_files(root, include_untracked=include_untracked)
    findings: list[dict[str, Any]] = []
    scanned = 0
    skipped_binary = 0
    skipped_large = 0
    for rel in files:
        if _is_env_file(rel):
            findings.append(
                {
                    "rule": "file.env_tracked",
                    "file": rel,
                    "line": 0,
                    "match": "环境配置文件不应被版本控制跟踪",
                }
            )
        full = root / rel
        try:
            if not full.is_file():
                continue
            size = full.stat().st_size
        except OSError:
            continue
        if size > MAX_FILE_BYTES:
            skipped_large += 1
            continue
        try:
            raw = full.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:4096]:
            skipped_binary += 1
            continue
        text = raw.decode("utf-8", errors="replace")
        scanned += 1
        findings.extend(_scan_text(rel, text))
    return {
        "repo": str(root),
        "findings": findings,
        "finding_count": len(findings),
        "scanned_files": scanned,
        "skipped_binary": skipped_binary,
        "skipped_large": skipped_large,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DocWise 密钥/凭据泄漏扫描（git ls-files -z）"
    )
    parser.add_argument("--repo", default=".", help="仓库路径（默认当前目录）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--include-untracked",
        action="store_true",
        help="同时扫描未跟踪且未被 .gitignore 忽略的文件",
    )
    args = parser.parse_args(argv)
    try:
        report = scan_repo(Path(args.repo), include_untracked=args.include_untracked)
    except RuntimeError as exc:
        print(f"扫描失败：{exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"扫描文件 {report['scanned_files']} 个"
            f"（跳过二进制 {report['skipped_binary']}、"
            f"超大 {report['skipped_large']}）；发现 {report['finding_count']} 处"
        )
        for item in report["findings"]:
            print(
                f"  [{item['rule']}] {item['file']}:{item['line']} "
                f"{item['match']}"
            )
    return 1 if report["finding_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
