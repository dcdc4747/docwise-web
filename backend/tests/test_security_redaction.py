"""安全加固测试（D3，契约 §9）：脱敏纯函数、日志 Filter、加密与配置视图。"""

from __future__ import annotations

import io
import logging

import pytest
from helpers import TEST_USER_ID

from app import redact
from app.agent import config_store, crypto
from app.config import settings
from app.db import SessionLocal
from app.logging_setup import setup_logging

FAKE_SK = "sk-fake1234567890abcdef"
FAKE_BEARER = "fake-token-1234567890"


def test_redact_bearer_and_auth_headers() -> None:
    out = redact.redact_text(
        f"Authorization: Bearer {FAKE_BEARER} X-Api-Key: {FAKE_SK} status=429"
    )
    assert FAKE_BEARER not in out
    assert FAKE_SK not in out
    assert "***" in out
    assert "status=429" in out


def test_redact_sk_token_and_assignments() -> None:
    text = (
        f"DEEPSEEK_API_KEY=fake-value-1234567890 "
        f"token={FAKE_SK} password: 'fake-password-123456'"
    )
    out = redact.redact_text(text)
    assert "fake-value-1234567890" not in out
    assert FAKE_SK not in out
    assert "fake-password-123456" not in out
    assert "DEEPSEEK_API_KEY=***" in out
    assert "password:***" in out


def test_redact_json_secret_fields() -> None:
    out = redact.redact_text('{"api_key": "fake-json-secret-123456", "model": "m"}')
    assert "fake-json-secret-123456" not in out
    assert '"api_key": "***"' in out
    assert '"model": "m"' in out


def test_redact_url_query_secrets() -> None:
    out = redact.redact_text(
        "GET https://api.example.org/v1/items?token=fake-token-value&limit=5"
    )
    assert "fake-token-value" not in out
    assert "token=***" in out
    assert "limit=5" in out


def test_redact_local_paths_usernames() -> None:
    out = redact.redact_text(r"File C:\Users\alice\docs\a.pdf")
    assert out == r"File C:\Users\<USER>\docs\a.pdf"

    out_fwd = redact.redact_text("C:/Users/alice/docs/a.pdf")
    assert out_fwd == "C:/Users/<USER>/docs/a.pdf"

    assert redact.redact_text("/home/bob/work/x.py") == "/home/<USER>/work/x.py"
    assert redact.redact_text("/Users/carol/work/x.py") == "/Users/<USER>/work/x.py"


def test_redact_known_secret_value_exactly(monkeypatch) -> None:
    fake = "sk-fakeknown1234567890abcdef"
    monkeypatch.setattr(settings, "deepseek_api_key", fake, raising=False)
    assert fake in redact.secret_values()
    out = redact.redact_text(f"oops leaked {fake} in message")
    assert fake not in out
    assert "***" in out


def test_redact_keeps_diagnostics_intact() -> None:
    line = (
        "provider=deepseek model=deepseek-chat status=429 retry=1 "
        "ms=12.3 fallback=fts degraded=true"
    )
    assert redact.redact_text(line) == line


def test_redact_structure_masks_sensitive_keys() -> None:
    data = {
        "provider": "deepseek",
        "api_key": "fake-key-value-123456",
        "nested": {
            "password": "fake-pass-123456",
            "Authorization": f"Bearer {FAKE_BEARER}",
            "note": "see C:\\Users\\alice\\x",
        },
        "items": [{"token": "fake-token-123456"}],
    }
    out = redact.redact_structure(data)
    assert out["provider"] == "deepseek"
    assert out["api_key"] == "***"
    assert out["nested"]["password"] == "***"
    assert out["nested"]["Authorization"] == "***"
    assert "alice" not in out["nested"]["note"]
    assert out["items"][0]["token"] == "***"


def test_redact_handles_empty_and_none() -> None:
    assert redact.redact_text("") == ""
    assert redact.redact_structure(None) is None


def _sink_logger(name: str) -> tuple[logging.Logger, io.StringIO]:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(redact.SecretRedactingFilter())
    logger = logging.getLogger(name)
    logger.handlers = [handler]
    logger.setLevel(logging.INFO)
    logger.propagate = False
    return logger, stream


def test_logging_filter_redacts_message_args_and_traceback() -> None:
    logger, stream = _sink_logger("test.redact.sink")
    try:
        logger.info("calling api key=%s", FAKE_SK)
        try:
            raise RuntimeError(
                f"boom Authorization: Bearer {FAKE_BEARER} at C:\\Users\\alice\\x"
            )
        except RuntimeError:
            logger.exception("failed with %s", "DEEPSEEK_API_KEY=fake-value-1234567890")
        out = stream.getvalue()
        assert FAKE_SK not in out
        assert FAKE_BEARER not in out
        assert "fake-value-1234567890" not in out
        assert "alice" not in out
        assert "calling api key=sk-***" in out
        assert "RuntimeError" in out
        assert "Traceback" in out
    finally:
        logger.handlers = []


def test_logging_filter_passthrough_when_switch_off(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_log_redact", False)
    logger, stream = _sink_logger("test.redact.off")
    try:
        logger.info("key=%s", FAKE_SK)
        out = stream.getvalue()
        assert FAKE_SK in out
    finally:
        logger.handlers = []


def test_setup_logging_installs_redaction_filter_idempotently() -> None:
    setup_logging()
    setup_logging()
    root = logging.getLogger()
    assert root.handlers
    our_handlers = [
        h
        for h in root.handlers
        if isinstance(h, logging.Handler)
        and not isinstance(h, logging.NullHandler)
        and not type(h).__module__.startswith("_pytest")
    ]
    assert our_handlers
    for handler in our_handlers:
        assert any(
            isinstance(f, redact.SecretRedactingFilter) for f in handler.filters
        ), f"handler {handler!r} 未挂脱敏 Filter"


def test_crypto_roundtrip_tamper_wrong_secret_and_hint() -> None:
    secret = "unit-test-docwise-secret-0123456789"
    plain = "fake-user-key-1234567890"
    blob = crypto.encrypt(plain, secret)
    assert plain not in blob
    assert crypto.decrypt(blob, secret) == plain
    assert crypto.decrypt(blob, "another-secret-0123456789") is None
    tampered = blob[:-2] + ("AA" if not blob.endswith("AA") else "BB")
    assert crypto.decrypt(tampered, secret) is None
    assert crypto.hint(plain) == "…7890"
    assert crypto.hint("short") == "…hort"


def test_resolved_config_repr_and_safe_dict_hide_api_key() -> None:
    key = "fake-user-key-9876"
    cfg = config_store.ResolvedConfig(
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        api_key=key,
        tier="standard",
        source="user",
    )
    assert key not in repr(cfg)
    safe = cfg.safe_dict()
    assert key not in str(safe)
    assert safe["api_key"] == "…9876"
    assert safe["model"] == "deepseek-chat"


def test_config_store_refuses_without_secret_and_never_echoes_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_secret", None, raising=False)
    key = "fake-user-key-1234567890"
    with SessionLocal() as session:
        with pytest.raises(RuntimeError) as excinfo:
            config_store.save(
                session,
                TEST_USER_ID,
                base_url="https://api.deepseek.com/v1",
                model="deepseek-chat",
                tier="standard",
                api_key=key,
            )
    message = str(excinfo.value)
    assert "DOCWISE_SECRET" in message
    assert key not in message
