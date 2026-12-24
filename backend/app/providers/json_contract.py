"""DeepSeek JSON 统一解析与结构校验（D4，契约 §8.3）。

统一入口 `parse_json_object`：
- 支持 ``` 代码块围栏、前后说明文字、尾逗号、按字段抢救（可选 `salvage` 回调）；
- 结构校验：必填字段 / 字段类型；缺字段或类型错按坏 JSON 处理；
- 失败抛 `ProviderBadResponseError`（**不再静默返回空答案/空壳**），
  异常文本不含原文敏感内容。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .errors import ProviderBadResponseError

_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def strip_code_fences(text: str) -> str:
    """去掉 ```json ... ``` 围栏与首尾空白。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()
    return raw


def find_json_candidate(text: str) -> str | None:
    """从可能带前后说明文字的响应里截出第一个 `{` 到最后一个 `}`。"""
    raw = strip_code_fences(text)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    return raw[start : end + 1]


def validate_json_object(
    data: Any,
    *,
    required: Iterable[str] = (),
    types: Mapping[str, Any] | None = None,
    provider: str = "deepseek",
    model: str = "",
) -> dict:
    """校验解析结果：必须是对象、必填字段齐全、指定字段类型正确。"""
    if not isinstance(data, dict):
        raise ProviderBadResponseError(
            "模型返回内容不是 JSON 对象。",
            provider=provider,
            model=model,
            code="schema_invalid",
            detail="not a json object",
        )
    missing = [str(key) for key in required if key not in data]
    if missing:
        raise ProviderBadResponseError(
            f"模型返回内容缺少必要字段：{', '.join(missing)}。",
            provider=provider,
            model=model,
            code="schema_invalid",
            detail="missing: " + ",".join(missing),
        )
    for key, expected in (types or {}).items():
        if key not in data:
            continue
        if not isinstance(data[key], expected):
            raise ProviderBadResponseError(
                f"模型返回内容字段类型不符：{key}。",
                provider=provider,
                model=model,
                code="schema_invalid",
                detail=f"bad type: {key}",
            )
    return data


def parse_json_object(
    text: str,
    *,
    required: Iterable[str] = (),
    types: Mapping[str, Any] | None = None,
    salvage: Callable[[str], dict] | None = None,
    provider: str = "deepseek",
    model: str = "",
) -> dict:
    """解析模型输出为 JSON 对象并做结构校验；失败抛 `ProviderBadResponseError`。"""
    candidate = find_json_candidate(text)
    if candidate is None:
        raise ProviderBadResponseError(
            "模型返回的内容不是合法 JSON（未找到 JSON 对象）。",
            provider=provider,
            model=model,
            code="bad_json",
            detail="no json object",
        )
    data: Any = None
    parse_error = ""
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        parse_error = str(exc)
        try:
            data = json.loads(_TRAILING_COMMA_RE.sub(r"\1", candidate))
        except json.JSONDecodeError:
            if salvage is not None:
                salvaged = salvage(candidate)
                if isinstance(salvaged, dict) and salvaged:
                    data = salvaged
    if data is None:
        raise ProviderBadResponseError(
            "模型返回的内容不是合法 JSON，且无法按字段抢救。",
            provider=provider,
            model=model,
            code="bad_json",
            detail=parse_error,
        )
    return validate_json_object(
        data,
        required=required,
        types=types,
        provider=provider,
        model=model,
    )
