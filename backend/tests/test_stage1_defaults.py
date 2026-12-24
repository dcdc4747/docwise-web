"""阶段1 默认开关回归：负责人 2026-12-25 拍板全部启用（仅日志脱敏保持开）。"""

from __future__ import annotations

from app.config import Settings


def test_stage1_module_defaults_enabled() -> None:
    fields = Settings.model_fields
    enabled = (
        "docwise_stage1_evidence_backfill",
        "docwise_stage1_hybrid_retrieval",
        "docwise_stage1_vision_read",
        "docwise_stage1_structured_parser",
        "docwise_stage1_mcp",
        "docwise_stage1_zotero",
        "docwise_stage1_provider_resilience",
        "docwise_stage1_deepseek_json_repair",
        "docwise_stage1_log_redact",
    )
    for name in enabled:
        assert fields[name].default is True, name


def test_structured_parser_default_engine_stays_pymupdf() -> None:
    field = Settings.model_fields["docwise_stage1_structured_parser_engine"]
    assert field.default == "pymupdf"


def test_zotero_default_mode_local_api() -> None:
    assert Settings.model_fields["docwise_stage1_zotero_mode"].default == "local_api"
