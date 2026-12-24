"""DeepSeek JSON 稳定性测试（D4，契约 §8.3）。

盯四件事：
1. 统一入口 `parse_json_object` 支持围栏/前后文字/尾逗号/按字段抢救/结构校验；
2. 坏 JSON、缺字段、类型错、空答案 → 抛 `ProviderBadResponseError`，**不静默变空答案**；
3. `answer_question` 问答 schema 严格校验；`extract_understanding` 保留截断抢救；
4. `DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR` 开启时坏 JSON 只重试一次（有限），
   关闭时不重试。
"""

from __future__ import annotations

import json

import pytest

from app import llm
from app.config import settings
from app.providers import ProviderBadResponseError, parse_json_object

TRUNCATED_GUIDE = """{
  "research_question": {"text": "问题", "source_block_ids": ["p0_b1"]},
  "method": {"text": "方法", "source_block_ids": ["p0_b2"]},
  "conclusion": {"text": "结论", "source_block_ids": ["p0_b3"]},
  "innovation": {"text": "创新", "source_block_ids": ["p0_b4"]},
  "contribution": {"text": "贡献", "source_block_ids": ["p0_b5"]},
  "terms": [{"term": "术语", "cn": "术语", "definition": "释义"},
            {"term": "半截"""


# ---- parse_json_object ----


def test_parse_plain_fenced_and_prose_wrapped_json() -> None:
    payload = {"answer": "答", "source_block_ids": ["p0_b1"]}
    raw = json.dumps(payload, ensure_ascii=False)
    assert parse_json_object(raw) == payload
    assert parse_json_object(f"```json\n{raw}\n```") == payload
    assert parse_json_object(f"说明文字 {raw} 结尾说明") == payload


def test_parse_handles_trailing_comma() -> None:
    data = parse_json_object('{"answer": "答", "source_block_ids": ["b1",],}')
    assert data["answer"] == "答"


def test_parse_rejects_missing_required_and_bad_types() -> None:
    with pytest.raises(ProviderBadResponseError) as excinfo:
        parse_json_object(
            '{"answer": "答"}',
            required=("answer", "source_block_ids"),
            types={"answer": str, "source_block_ids": list},
        )
    assert excinfo.value.code == "schema_invalid"
    assert "source_block_ids" in str(excinfo.value)

    with pytest.raises(ProviderBadResponseError):
        parse_json_object(
            '{"answer": 123, "source_block_ids": []}',
            required=("answer", "source_block_ids"),
            types={"answer": str, "source_block_ids": list},
        )


def test_parse_rejects_non_json_and_non_object() -> None:
    with pytest.raises(ProviderBadResponseError) as excinfo:
        parse_json_object("这不是 JSON")
    assert excinfo.value.code == "bad_json"
    assert isinstance(excinfo.value, ValueError)

    with pytest.raises(ProviderBadResponseError):
        parse_json_object("[1, 2, 3]")


def test_parse_uses_salvage_callback_for_truncated_payload() -> None:
    data = parse_json_object(TRUNCATED_GUIDE, salvage=llm._salvage_fields)
    assert data["conclusion"]["source_block_ids"] == ["p0_b3"]
    assert [t["term"] for t in data.get("terms") or []] == ["术语"]


# ---- llm.answer_question：坏 JSON 不再变空答案 ----


def _fake_chat(monkeypatch, replies: list[str]) -> list[dict]:
    sent: list[dict] = []

    def fake(messages, max_tokens=2000, temperature=0.2):
        sent.append({"messages": messages, "max_tokens": max_tokens})
        index = min(len(sent) - 1, len(replies) - 1)
        return replies[index]

    monkeypatch.setattr(llm, "_chat", fake)
    return sent


def test_answer_question_raises_on_bad_json_instead_of_empty_answer(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", False)
    _fake_chat(monkeypatch, ["模型今天不想输出 JSON"])
    with pytest.raises(ProviderBadResponseError):
        llm.answer_question([("p0_b1", "原文")], "问题")


def test_answer_question_rejects_missing_or_empty_or_wrong_typed_fields(
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", False)
    bad_replies = [
        '{"answer": "答"}',  # 缺 source_block_ids
        '{"answer": "", "source_block_ids": []}',  # 空答案
        '{"answer": "答", "source_block_ids": "p0_b1"}',  # 类型错
        '{"source_block_ids": []}',  # 缺 answer
    ]
    for reply in bad_replies:
        _fake_chat(monkeypatch, [reply])
        with pytest.raises(ProviderBadResponseError):
            llm.answer_question([("p0_b1", "原文")], "问题")


def test_answer_question_valid_schema_still_works(monkeypatch) -> None:
    _fake_chat(
        monkeypatch,
        ['{"answer": "答案", "source_block_ids": ["p0_b1"]}'],
    )
    result = llm.answer_question([("p0_b1", "原文")], "问题")
    assert result == {"answer": "答案", "source_block_ids": ["p0_b1"]}


def test_json_repair_switch_off_does_not_retry(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", False)
    sent = _fake_chat(
        monkeypatch,
        ["坏 JSON", '{"answer": "好", "source_block_ids": []}'],
    )
    with pytest.raises(ProviderBadResponseError):
        llm.answer_question([("p0_b1", "原文")], "问题")
    assert len(sent) == 1


def test_json_repair_switch_on_retries_once_and_succeeds(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", True)
    sent = _fake_chat(
        monkeypatch,
        ["坏 JSON", '{"answer": "好", "source_block_ids": ["p0_b1"]}'],
    )
    result = llm.answer_question([("p0_b1", "原文")], "问题")
    assert result["answer"] == "好"
    assert len(sent) == 2
    assert "JSON" in sent[1]["messages"][-1]["content"]


def test_json_repair_switch_on_is_still_finite(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", True)
    sent = _fake_chat(monkeypatch, ["坏 JSON 1", "坏 JSON 2", "坏 JSON 3"])
    with pytest.raises(ProviderBadResponseError):
        llm.answer_question([("p0_b1", "原文")], "问题")
    assert len(sent) == 2  # 只重试一次，不会无限重试


def test_extract_understanding_still_salvages_and_uses_repair(monkeypatch) -> None:
    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", False)
    _fake_chat(monkeypatch, [TRUNCATED_GUIDE])
    data = llm.extract_understanding([("p0_b1", "原文")])
    assert data["method"]["text"] == "方法"

    monkeypatch.setattr(settings, "docwise_stage1_deepseek_json_repair", True)
    sent = _fake_chat(
        monkeypatch,
        ["完全不是 JSON", json.dumps({"conclusion": {"text": "结论"}})],
    )
    data2 = llm.extract_understanding([("p0_b1", "原文")])
    assert data2["conclusion"]["text"] == "结论"
    assert len(sent) == 2


def test_chat_delegates_to_provider_layer(monkeypatch) -> None:
    captured: dict = {}

    def fake_provider_chat(messages, **kwargs):
        captured["messages"] = messages
        captured.update(kwargs)

        class _Resp:
            content = '{"answer": "好", "source_block_ids": []}'

        return _Resp()

    monkeypatch.setattr(llm, "provider_chat", fake_provider_chat)
    content = llm._chat([{"role": "user", "content": "hi"}], max_tokens=123)
    assert content == '{"answer": "好", "source_block_ids": []}'
    assert captured["max_tokens"] == 123
    assert captured["timeout"] == 180.0
    assert captured["model"]
