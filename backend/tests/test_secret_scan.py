"""密钥泄漏扫描测试（D3）：git ls-files -z 口径、占位符忽略、不输出原文。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.scan_secrets import list_tracked_files, scan_repo

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCAN_SCRIPT = BACKEND_DIR / "scripts" / "scan_secrets.py"

# 拼接构造，避免测试源码本身被扫描器误报为泄漏
FAKE_ASSIGN = "realvalue" + "1234567890abcdef"
FAKE_SK = "sk-" + "abcdef1234567890abcdefgh"
FAKE_BEARER = "abcdef" + "1234567890abcdef"
FAKE_JSON = "jsonsecret" + "1234567890"


def _git(repo: Path, *args: str) -> None:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(parents=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "tester@example.invalid")
    _git(repo, "config", "user.name", "tester")
    return repo


def _write(repo: Path, name: str, content: str | bytes) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def _leaky_repo(tmp_path: Path) -> Path:
    repo = _init_repo(tmp_path)
    _write(repo, "clean.md", "api_key=***\nsk-xxxxxxxxxxxxxxxxxxxx\n")
    _write(
        repo,
        "leak.txt",
        "DEEPSEEK_API_KEY=" + FAKE_ASSIGN + "\n"
        + "token " + FAKE_SK + "\n"
        + "Authorization: Bearer " + FAKE_BEARER + "\n"
        + '{"api_key": "' + FAKE_JSON + '"}\n',
    )
    _write(repo, ".env", "DEEPSEEK_API_KEY=" + "anything" + "\n")
    _write(repo, ".env.example", "DEEPSEEK_API_KEY=" + "\n")
    _write(repo, "blob.bin", b"\x00\x01" + FAKE_SK.encode("utf-8"))
    _write(repo, "中文 文档.md", "ZHIPU_API_KEY=" + FAKE_ASSIGN + "\n")
    _git(repo, "add", "-A")
    _write(repo, "untracked.txt", "SILICONFLOW_API_KEY=" + FAKE_ASSIGN + "\n")
    return repo


def test_list_tracked_files_handles_chinese_names_and_untracked(tmp_path) -> None:
    repo = _leaky_repo(tmp_path)
    files = list_tracked_files(repo)
    assert "中文 文档.md" in files
    assert "untracked.txt" not in files
    assert ".env" in files
    with_untracked = list_tracked_files(repo, include_untracked=True)
    assert "untracked.txt" in with_untracked


def test_scan_detects_tracked_leaks_and_never_echoes_values(tmp_path) -> None:
    repo = _leaky_repo(tmp_path)
    report = scan_repo(repo)
    rules = {(f["rule"], f["file"]) for f in report["findings"]}
    assert ("secret.assignment", "leak.txt") in rules
    assert ("secret.sk_token", "leak.txt") in rules
    assert ("secret.bearer", "leak.txt") in rules
    assert ("secret.json_key", "leak.txt") in rules
    assert ("file.env_tracked", ".env") in rules
    assert ("secret.assignment", "中文 文档.md") in rules
    # 占位符/示例文件与二进制不报
    assert not any(f["file"] == "clean.md" for f in report["findings"])
    assert not any(f["file"] == ".env.example" for f in report["findings"])
    assert not any(f["file"] == "blob.bin" for f in report["findings"])
    assert report["skipped_binary"] >= 1
    # 未跟踪文件默认不扫；显式开启才扫
    assert not any(f["file"] == "untracked.txt" for f in report["findings"])
    report2 = scan_repo(repo, include_untracked=True)
    assert any(
        f["file"] == "untracked.txt" and f["rule"] == "secret.assignment"
        for f in report2["findings"]
    )
    # 输出绝不含密钥原文
    serialized = json.dumps(report, ensure_ascii=False)
    for secret in (FAKE_ASSIGN, FAKE_SK, FAKE_BEARER, FAKE_JSON):
        assert secret not in serialized


def test_placeholder_values_are_not_flagged(tmp_path) -> None:
    repo = _init_repo(tmp_path)
    _write(
        repo,
        "doc.md",
        "DEEPSEEK_API_KEY=your-key-placeholder\n"
        "ZOTERO_API_KEY=fake-zotero-key-123456\n"
        "sk-xxxxxxxxxxxxxxxxxxxxxxxx\n"
        '{"api_key": "example-value-123456"}\n'
        "Authorization: Bearer <token>\n",
    )
    _git(repo, "add", "-A")
    report = scan_repo(repo)
    assert report["findings"] == []
    assert report["finding_count"] == 0


def test_cli_exit_codes_and_json_output(tmp_path) -> None:
    repo = _leaky_repo(tmp_path)
    leaky = subprocess.run(
        [sys.executable, str(SCAN_SCRIPT), "--repo", str(repo), "--json"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert leaky.returncode == 1, leaky.stderr
    data = json.loads(leaky.stdout)
    assert data["finding_count"] > 0
    for secret in (FAKE_ASSIGN, FAKE_SK, FAKE_BEARER, FAKE_JSON):
        assert secret not in leaky.stdout

    clean_repo = _init_repo(tmp_path / "clean")
    _write(clean_repo, "readme.md", "nothing secret here\n")
    _git(clean_repo, "add", "-A")
    clean = subprocess.run(
        [sys.executable, str(SCAN_SCRIPT), "--repo", str(clean_repo)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert clean.returncode == 0, clean.stdout
    assert "发现 0 处" in clean.stdout

    not_git = tmp_path / "notgit"
    not_git.mkdir()
    bad = subprocess.run(
        [sys.executable, str(SCAN_SCRIPT), "--repo", str(not_git)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert bad.returncode == 2
