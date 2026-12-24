from __future__ import annotations

import json
import logging
import math
import re

from .config import settings
from .netenv import sanitize_proxy_env
from .providers import (
    ProviderBadResponseError,
    parse_json_object,
)
from .providers import (
    chat as provider_chat,
)

logger = logging.getLogger(__name__)

# 在**创建任何 httpx 客户端之前**把出网环境洗一遍：`NO_PROXY` 里带方括号的 IPv6
# （`[::1]`）会让 httpx 建 `URLPattern` 时抛 `ValueError`，表现为**提问直接 500**
# （实测 2026-10-08；同一个坑还让翻译引擎在导入期就崩，见 app/netenv.py）。
# 放这里是因为它是本进程**唯一**发 HTTP 的地方，导入即生效、早于任何请求。
_changed_proxy_keys = sanitize_proxy_env()
if _changed_proxy_keys:
    logger.info(
        "已规范出网环境：%s 里的 IPv6 去掉了方括号", "、".join(_changed_proxy_keys)
    )

# 导读的五个字段（也是"JSON 被截断时按字段抢救"的键顺序）
_GUIDE_KEYS = (
    "research_question",
    "method",
    "conclusion",
    "innovation",
    "contribution",
)

_SYSTEM_PROMPT = (
    "你是一个学术文献理解助手。给你一份文献的分段文字（可能是中文，也可能是外文），"
    "每段以 [block_id] 开头标记。"
    "请提取结构导读与术语表。只输出一个 JSON 对象，不要任何额外文字。JSON 结构：\n"
    "{\n"
    '  "research_question": {"text": "研究问题", "source_block_ids": ["b1"]},\n'
    '  "method": {"text": "研究方法", "source_block_ids": ["b5"]},\n'
    '  "conclusion": {"text": "主要结论", "source_block_ids": ["b9"]},\n'
    '  "innovation": {"text": "创新点", "source_block_ids": ["b3"]},\n'
    '  "contribution": {"text": "核心贡献", "source_block_ids": ["b9"]},\n'
    '  "terms": [{"term": "术语原文", "cn": "规范名称", "definition": "释义"}]\n'
    "}\n"
    "要点：source_block_ids 必须确实支撑该结论；导读忠实原文，用中文表述；"
    "terms 只取关键术语——原文是外文时给统一中文译名，原文是中文时给规范术语名与释义。\n"
    "**输出长度有上限**：五个字段每个 ≤120 字；terms ≤15 条，每条释义 ≤60 字。"
    "宁可少写几条，也必须把 JSON 写完整（截断的输出等于没有）。"
)

_QA_SYSTEM_PROMPT = (
    "你是一个学术文献问答助手。你会收到文献的分段文字，每段以 [block_id] 开头标记。"
    "请仅依据给定文本回答用户的问题，不要编造文本中没有的内容。"
    "只输出一个 JSON 对象，不要任何额外文字。JSON 结构：\n"
    '{"answer": "回答（中文，简洁准确）", "source_block_ids": ["b1", "b5"]}\n'
    "要点：source_block_ids 必须是确实支撑该回答的段标记；"
    "如果给定文本不足以回答，answer 里诚实说明文本中没有相关信息，"
    "source_block_ids 为空数组。"
)


def _chat(
    messages: list[dict],
    max_tokens: int = 2000,
    temperature: float = 0.2,
) -> str:
    """调用 DeepSeek（经 providers 统一层：超时/有限重试/统一异常）。"""
    response = provider_chat(
        messages,
        model=settings.deepseek_model or "deepseek-chat",
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=180.0,
        retry=2,
    )
    return response.content


def _unescape(raw: str) -> str:
    """把正则抓到的 JSON 字符串体还原成真实文本（走 json 自己的转义规则）。"""
    try:
        return json.loads(f'"{raw}"')
    except json.JSONDecodeError:
        return raw


def _salvage_fields(candidate: str) -> dict:
    """JSON 被截断时的抢救：整体解析不了，但**单个字段完整**的话还能用。

    实测场景：一份 56 页中文文献的文字整篇喂进去后，模型把五个字段写完了、
    在 terms 中途被 max_tokens 截断——这时整体 json.loads 失败，五个字段其实都是好的。
    """
    out: dict = {}
    # 用字符串拼接而不是 % 格式化：模式里本来就有一堆 {}，可读性更好也更不容易写错
    body_pat = (
        r'[^{}]*?"text"\s*:\s*"((?:[^"\\]|\\.)*)"'
        r'[^{}]*?"source_block_ids"\s*:\s*\[([^\]]*)\]'
    )
    for key in _GUIDE_KEYS:
        pattern = r'"' + re.escape(key) + r'"\s*:\s*\{' + body_pat
        match = re.search(pattern, candidate, re.S)
        if not match:
            continue
        ids = [s.strip().strip('"') for s in match.group(2).split(",") if s.strip()]
        out[key] = {"text": _unescape(match.group(1)), "source_block_ids": ids}

    terms = [
        {
            "term": _unescape(m.group(1)),
            "cn": _unescape(m.group(2)),
            "definition": _unescape(m.group(3)),
        }
        for m in re.finditer(
            r'\{\s*"term"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*"cn"\s*:\s*"((?:[^"\\]|\\.)*)"'
            r'\s*,\s*"definition"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}',
            candidate,
            re.S,
        )
    ]
    if terms:
        out["terms"] = terms
    return out


def _extract_json(text: str) -> dict:
    """健壮地从一个可能带 ``` 围栏/多余文字/被截断的响应里解析出 JSON 对象。

    统一走 `providers.json_contract.parse_json_object`
    （围栏/前后文字/尾逗号/按字段抢救）；
    解析失败抛 `ProviderBadResponseError`（ValueError 子类），**不返回空壳**。
    """
    try:
        return parse_json_object(text, salvage=_salvage_fields)
    except ProviderBadResponseError as exc:
        logger.error(
            "LLM 返回的 JSON 无法解析也无法抢救：%s（响应 %s 字）",
            exc.detail or exc,
            len(text or ""),
        )
        raise


def _json_repair_enabled() -> bool:
    """`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR`（默认 false）：坏 JSON 是否重试一次。"""
    return bool(getattr(settings, "docwise_stage1_deepseek_json_repair", False))


_JSON_REPAIR_PROMPT = (
    "上一次输出不是合法 JSON 或缺少必要字段。请只输出一个 JSON 对象，"
    "不要任何额外文字或代码块。"
)


def _parse_answer_json(text: str) -> dict:
    """问答 JSON 结构校验：`{"answer": str, "source_block_ids": [str]}`。

    缺字段/类型错/空答案都按坏 JSON 处理，绝不静默返回空答案。
    """
    data = parse_json_object(
        text,
        required=("answer", "source_block_ids"),
        types={"answer": str, "source_block_ids": list},
    )
    if not data["answer"].strip():
        raise ProviderBadResponseError(
            "模型返回了空答案。", code="schema_invalid", detail="empty answer"
        )
    return data


def _chat_json(
    messages: list[dict],
    *,
    max_tokens: int,
    temperature: float,
    parser: object | None = None,
) -> dict:
    """调模型 + 解析 JSON；坏 JSON 仅在 `DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR=true`
    时重试一次（有限、不无限重试），仍失败则明确抛出。"""
    parse = parser or _extract_json
    try:
        return parse(_chat(messages, max_tokens=max_tokens, temperature=temperature))
    except ProviderBadResponseError as exc:
        if not _json_repair_enabled():
            raise
        logger.warning("LLM JSON 解析失败（%s），按开关重试一次", exc.code)
    repair_messages = list(messages) + [
        {"role": "user", "content": _JSON_REPAIR_PROMPT}
    ]
    content = _chat(repair_messages, max_tokens=max_tokens, temperature=temperature)
    return parse(content)


def _sample_blocks(
    blocks: list[tuple[str, str]], max_chars: int
) -> tuple[list[tuple[str, str]], bool]:
    """整篇超预算时按"均匀抽样"压缩：等间隔取块，首尾必留。

    选均匀抽样而不是"只取前 N 段"：文档的结论/方法往往在末尾，截断式取样会让导读
    只看到开头（实测那篇中文文献开头恰好是审稿回复，噪声最大）。
    """
    total = sum(len(text or "") for _, text in blocks)
    if total <= max_chars or len(blocks) <= 1:
        return list(blocks), False
    keep_every = max(2, math.ceil(total / max_chars))
    selected = [item for index, item in enumerate(blocks) if index % keep_every == 0]
    if selected[-1] != blocks[-1]:
        selected.append(blocks[-1])
    return selected, True


def extract_understanding(
    blocks: list[tuple[str, str]], memory_hint: str = ""
) -> dict:
    """从 (block_id, text) 列表抽取结构化导读 + 术语表，返回 dict。

    每个导字段为 {"text": str, "source_block_ids": [str]}，使"点结论→跳回原文块"可溯源。
    整篇超预算时按均匀抽样压缩（见 `_sample_blocks`），并在提示词里说明这是抽样。

    `memory_hint`：M7 记忆的「请求前注入」那一段（`app/memory.py::enrich` 的产物）。
    ⚠️ 它只影响**用词**（术语译名、引用格式），**不改出处口径**——
    `source_block_ids` 照样必须确实支撑结论。为空就是没有记忆（默认行为一字不变）。
    """
    selected, sampled = _sample_blocks(blocks, settings.docwise_understanding_max_chars)
    labeled = "\n\n".join(f"[{bid}] {txt}" for bid, txt in selected)
    note = ""
    if sampled:
        note = (
            f"（注意：这份文献很长，下面是从全篇**均匀抽样**出的 "
            f"{len(selected)}/{len(blocks)} 段；给出处时仍用这些段的 [block_id]）\n\n"
        )
        logger.info(
            "导读输入超预算：%s 段 → 抽样 %s 段（预算 %s 字）",
            len(blocks),
            len(selected),
            settings.docwise_understanding_max_chars,
        )
    user_msg = (
        "请分析下面这份文献的分段文字，输出导读与术语表 JSON"
        "（source_block_ids 用 [block_id]）：\n\n" + note + labeled
    )
    return _chat_json(
        [
            {"role": "system", "content": _SYSTEM_PROMPT + memory_hint},
            {"role": "user", "content": user_msg},
        ],
        max_tokens=settings.docwise_understanding_max_tokens,
        temperature=0.2,
        parser=_extract_json,
    )


def answer_question(
    blocks: list[tuple[str, str]],
    question: str,
    focus_block_ids: list[str] | None = None,
    memory_hint: str = "",
) -> dict:
    """基于 (block_id, text) 片段回答论文问题，返回 {answer, source_block_ids}。

    回答必须按 block_id 引用出处；文本不足时由提示词要求 LLM 诚实说明。

    focus_block_ids：用户在阅读区**划词提问**时选中的段落（提问锚点）。
    锚点与出处是同一个坐标系——带上它，模型才知道问题里的"这句话 / 这段"指哪一段，
    回答的出处也才能回到同一段（这是本产品对外那句"每条结论点得回原文那一句"的支撑）。

    `memory_hint`：M7 记忆的「请求前注入」那一段。⚠️ 只影响用词与引用格式，
    **不改出处口径**；为空就是没有记忆（默认行为一字不变）。
    """
    labeled = "\n\n".join(f"[{bid}] {txt}" for bid, txt in blocks)
    focus = [str(item) for item in (focus_block_ids or []) if str(item)]
    focus_hint = ""
    if focus:
        # 关键：**把锚点那段的原文贴出来**，而不是只给块编号。
        # 实测（2026-09-14 真接口冒烟）：只给编号时，问"这一段在讲什么？"模型会回
        # "文本中没有提供具体问题内容，无法作答"——它认不出 [p0_b1] 就是"这一段"。
        anchored = [(bid, txt) for bid, txt in blocks if bid in set(focus)]
        quoted = "\n".join(f"[{bid}] {txt}" for bid, txt in anchored)
        focus_hint = (
            "\n\n【提问锚点】用户是在下面这一段（或几段）里划词提问的，"
            "问题里的「这句话 / 这段」指的就是它：\n"
            f"{quoted}\n"
            "请直接针对上面这段内容回答（即使问题很短、很含糊，也要按这段来答），"
            "并让出处包含该段的块标记；确实与它无关时再引用其他段落。"
        )
    user_msg = f"文献分段文字：\n\n{labeled}{focus_hint}\n\n问题：{question}"
    data = _chat_json(
        [
            {"role": "system", "content": _QA_SYSTEM_PROMPT + memory_hint},
            {"role": "user", "content": user_msg},
        ],
        max_tokens=1500,
        temperature=0.2,
        parser=_parse_answer_json,
    )
    return {
        "answer": str(data.get("answer") or ""),
        "source_block_ids": [str(x) for x in data.get("source_block_ids") or []],
    }
