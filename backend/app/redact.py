"""日志/文本脱敏（D3，契约 §9）。

纯函数 + 日志 Filter，统一覆盖应用日志、异常堆栈、uvicorn/httpx 日志：
- `redact_text(text)`：密钥/Token/Authorization/URL 凭据/本地用户名路径 → 占位符；
- `redact_structure(obj)`：对 dict/list 里的敏感键值脱敏；
- `SecretRedactingFilter`：挂在 handler 上，对 msg/args、异常栈、stack_info 统一脱敏；
  开关 `DOCWISE_STAGE1_LOG_REDACT`（默认 true）关闭时原样放行；
- `secret_values()`：进程内读取当前已配置的密钥值做**精确替换**，绝不输出/落盘。

原则：只替换敏感片段，保留诊断所需的字段（模型名、状态码、耗时、重试次数、
降级标记等）不变。
"""

from __future__ import annotations

import logging
import re
import traceback
from typing import Any

from .config import settings

REDACTED = "***"
USER_PLACEHOLDER = "<USER>"

# 日志里出现这些词的值视为占位符/示例，不当作泄漏（扫描脚本共用）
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
    "换成",
    "replace",
    "change",
)

# ---- 文本脱敏规则（顺序敏感：先处理带前缀/结构的，再处理通用 kv） ----

_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_AUTH_HEADER_RE = re.compile(
    r"(?i)\b(Authorization|Proxy-Authorization|X-Api-Key|X-Auth-Token|Api-Key)"
    r"\s*[:=]\s*([^\s,;\"']+)"
)
_SK_TOKEN_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}")
_URL_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|ticket|api_key|apikey|access_token|auth|signature|sig|key)=)"
    r"([^&#\s]+)"
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b((?:[A-Z0-9_]*_)?(?:API[_-]?KEY|ACCESS[_-]?TOKEN|SECRET|PASSWORD|PASSWD|"
    r"TOKEN|TICKET))\s*([:=])\s*(\"[^\"]*\"|'[^']*'|[^\s,;&\"']+)"
)
_JSON_SECRET_RE = re.compile(
    r'(?i)"(api_key|apikey|access_token|refresh_token|secret|password|authorization)"'
    r'\s*:\s*"([^"]+)"'
)
_WIN_USER_RE = re.compile(r"(?i)\b([A-Z]):\\Users\\([^\\\s\"'<>]+)")
_WIN_USER_FWD_RE = re.compile(r"(?i)\b([A-Z]):/Users/([^/\s\"'<>]+)")
_UNIX_HOME_RE = re.compile(r"(/home/)([^/\s\"'<>]+)")
_MAC_USERS_RE = re.compile(r"(/Users/)([^/\s\"'<>]+)")

_SECRET_SETTING_NAMES = (
    "deepseek_api_key",
    "siliconflow_api_key",
    "zhipu_api_key",
    "zotero_api_key",
    "docwise_secret",
)


def secret_values() -> tuple[str, ...]:
    """当前进程已配置的密钥值（仅供进程内精确替换；**不得打印/落盘**）。"""
    values: list[str] = []
    for name in _SECRET_SETTING_NAMES:
        raw = getattr(settings, name, None)
        if not raw:
            continue
        value = str(raw).strip()
        # 太短的值容易误伤正常文本（如 "1"），不参与精确替换
        if len(value) >= 8:
            values.append(value)
    return tuple(sorted(set(values), key=len, reverse=True))


def is_redaction_enabled() -> bool:
    return bool(getattr(settings, "docwise_stage1_log_redact", True))


def _replace_known_secrets(text: str) -> str:
    for secret in secret_values():
        if secret in text:
            text = text.replace(secret, REDACTED)
    return text


def redact_text(text: str) -> str:
    """把文本里的密钥/Token/Authorization/URL 凭据/用户名路径替换成占位符。"""
    if not text:
        return text
    out = str(text)
    out = _replace_known_secrets(out)
    out = _BEARER_RE.sub(f"Bearer {REDACTED}", out)
    out = _AUTH_HEADER_RE.sub(lambda m: f"{m.group(1)}: {REDACTED}", out)
    out = _SK_TOKEN_RE.sub(f"sk-{REDACTED}", out)
    out = _URL_SECRET_RE.sub(lambda m: f"{m.group(1)}{REDACTED}", out)
    out = _JSON_SECRET_RE.sub(
        lambda m: f'"{m.group(1)}": "{REDACTED}"', out
    )
    out = _KV_SECRET_RE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", out
    )
    out = _WIN_USER_RE.sub(lambda m: f"{m.group(1)}:\\Users\\{USER_PLACEHOLDER}", out)
    out = _WIN_USER_FWD_RE.sub(
        lambda m: f"{m.group(1)}:/Users/{USER_PLACEHOLDER}", out
    )
    out = _UNIX_HOME_RE.sub(lambda m: f"{m.group(1)}{USER_PLACEHOLDER}", out)
    out = _MAC_USERS_RE.sub(lambda m: f"{m.group(1)}{USER_PLACEHOLDER}", out)
    return out


def redact_structure(value: Any, *, key: str = "") -> Any:
    """递归脱敏 dict/list 中的敏感键（api_key/token/secret/password/authorization）。"""
    lowered = key.lower()
    if lowered and (
        "secret" in lowered
        or "password" in lowered
        or "token" in lowered
        or "authorization" in lowered
        or lowered in {"api_key", "apikey", "key_cipher"}
    ):
        return REDACTED if value not in (None, "") else value
    if isinstance(value, dict):
        return {k: redact_structure(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_structure(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_structure(item) for item in value)
    if isinstance(value, str):
        return redact_text(value)
    return value


class SecretRedactingFilter(logging.Filter):
    """挂到 handler 上的脱敏 Filter（开关关闭时原样放行）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        if not is_redaction_enabled():
            return True
        try:
            record.msg = redact_text(record.getMessage())
            record.args = None
            if record.exc_info:
                if not record.exc_text:
                    record.exc_text = redact_text(
                        "".join(traceback.format_exception(*record.exc_info))
                    )
                else:
                    record.exc_text = redact_text(record.exc_text)
            if record.stack_info:
                record.stack_info = redact_text(record.stack_info)
        except Exception:  # noqa: BLE001 —— 脱敏失败也不能让日志本身炸掉
            record.msg = "[日志脱敏失败，已隐藏原文]"
            record.args = None
        return True
