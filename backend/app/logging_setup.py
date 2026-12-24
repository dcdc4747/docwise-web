"""统一日志（保命基建）：落文件 + 控制台 + 脱敏。

出问题时能翻记录，而不是只能猜——此前全仓没有一行日志。
日志里的密钥/Token/Authorization/本地用户名路径由 `redact.SecretRedactingFilter`
在 handler 层统一脱敏（开关 `DOCWISE_STAGE1_LOG_REDACT`，默认 true，纯防御性）。
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import BASE_DIR
from .redact import SecretRedactingFilter

LOG_DIR = BASE_DIR / "data" / "logs"
LOG_FILE = LOG_DIR / "docwise.log"
_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"

_configured = False


def _install_redaction(handler: logging.Handler) -> None:
    """给 handler 挂脱敏 Filter（幂等）。

    是否生效由 `DOCWISE_STAGE1_LOG_REDACT` 控制（关闭时原样放行）。
    """
    if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
        handler.addFilter(SecretRedactingFilter())


def setup_logging(level: int = logging.INFO) -> None:
    """初始化根日志（幂等）：文件按 5MB 轮转、保留 3 份，同时输出到控制台。

    写不了日志文件时（只读文件系统等）自动降级为"仅控制台"，绝不因此启动失败。
    所有 handler 挂脱敏 Filter，覆盖应用/uvicorn/httpx 等经 root 传播的日志。
    """
    global _configured
    if _configured:
        return

    formatter = logging.Formatter(_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")

    root = logging.getLogger()
    root.setLevel(level)

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        _install_redaction(file_handler)
        root.addHandler(file_handler)
    except OSError:  # 只读/无权限：降级为控制台日志
        root.addHandler(logging.NullHandler())

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    _install_redaction(console)
    root.addHandler(console)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """取模块级 logger（各模块统一用 `get_logger(__name__)`）。"""
    return logging.getLogger(name)
