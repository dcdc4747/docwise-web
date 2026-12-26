from __future__ import annotations

import contextvars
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
    '  "research_question": {"text": "研究问题", "source_block_ids": ["p0_b3"]},\n'
    '  "method": {"text": "研究方法", "source_block_ids": ["p2_b27"]},\n'
    '  "conclusion": {"text": "主要结论", "source_block_ids": ["p7_b86"]},\n'
    '  "innovation": {"text": "创新点", "source_block_ids": ["p1_b18"]},\n'
    '  "contribution": {"text": "核心贡献", "source_block_ids": ["p9_b105"]},\n'
    '  "terms": [{"term": "术语原文", "cn": "规范名称", "definition": "释义"}]\n'
    "}\n"
    "要点：source_block_ids 必须确实支撑该结论；**必须原样抄录每段开头的 [block_id]"
    "（形如 p0_b12），不得简写成 b12 或自行编号**；对不上任何一段就留空数组。"
    "导读忠实原文，用中文表述；"
    "terms 只取关键术语——原文是外文时给统一中文译名，原文是中文时给规范术语名与释义。\n"
    "**输出长度有上限**：五个字段每个 ≤120 字；terms ≤15 条，每条释义 ≤60 字。"
    "宁可少写几条，也必须把 JSON 写完整（截断的输出等于没有）。"
)

_QA_SYSTEM_PROMPT = (
    "你是一个学术文献问答助手。你会收到文献的分段文字，每段以 [block_id] 开头标记。"
    "请仅依据给定文本回答用户的问题，不要编造文本中没有的内容。"
    "只输出一个 JSON 对象，不要任何额外文字。JSON 结构：\n"
    '{"answer": "回答（中文，简洁准确）", "source_block_ids": ["b1", "b5"], '
    '"claims": [{"text": "可独立核验的断言", "source_block_ids": ["b1"]}], '
    '"supporting_excerpt": "支撑答案的原文摘录（≤180字，必须逐字来自给定文本）", '
    '"unresolved_parts": ["未能回答的问题部分"], '
    '"question_parts": [{"part": "问题的一个子问题", '
    '"status": "answered|partial|unresolved", "source_block_ids": ["b1"]}], '
    '"insufficient_evidence": false}\n'
    "作答方法（按顺序执行）：\n"
    "0. 回答正文里不要出现 p0_b4 这类块编号，也不要写「见 p2_b27、p3_b35」这类出处列举；"
    "块编号只放进 source_block_ids 字段。\n"
    "1. 逐项找证据：先把问题拆成若干要点/子问题（填 question_parts），"
    "逐项到给定文本中找直接证据（原文数值、定义、原句、明确事实）或间接证据"
    "（跨块拼接、简单换算、同义表述、上下文指代）。\n"
    "2. 强证据直接答：原文直接给出的事实、数值、公式含义、定义，"
    "直接陈述并引用对应块。\n"
    "3. 弱证据有限归纳：只能间接推断或部分吻合时，可以做有限归纳，"
    "但必须写明是推断（如“由此可推断”），不得把推断写成原文直接事实。\n"
    "4. 部分回答优先：只要有一个要点/子问题有证据，就先回答有证据的部分，"
    "其余部分放进 unresolved_parts；不得因为个别符号/局部缺失就整题拒答。\n"
    "5. 只有所有核心要点在给定文本中都找不到任何证据时，才整体拒答："
    "insufficient_evidence 置 true，answer 里诚实说明文本中没有相关信息，"
    "source_block_ids 为空数组。\n"
    "6. 保留已答来源：只要 answer 里有已答内容，source_block_ids 必须保留"
    "支撑这些内容的块标记，不得清空；claims 逐条给支撑块标记"
    "（数值/单位/符号必须与原文一致，不得改写或编造）。\n"
    "7. 拒答前自检：在把 insufficient_evidence 置 true 之前，逐项核对给定文本是否真的"
    "没有直接或间接证据；只要任一部分有证据，就改为部分回答并把 "
    "insufficient_evidence 置 false。\n"
    "8. 英文原词保留：问题或给定文本中出现的英文术语、专名、缩写须原样保留"
    "（可附中文解释）；问题明确要求保留英文原词时，不得只给中文译名。\n"
    "输出长度限制（必须完整输出合法 JSON）：answer 不超过 600 字；"
    "claims 最多 8 条、每条 text 不超过 160 字；"
    "supporting_excerpt 不超过 180 字；unresolved_parts 最多 6 条；"
    "question_parts 最多 8 条；整个 JSON 控制在 2000 字以内。"
)

_JSON_MODE_CTX: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "docwise_llm_json_mode", default=False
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
        json_mode=bool(_JSON_MODE_CTX.get()),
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
    "上一次输出不是合法 JSON 或缺少必要字段（可能被长度截断）。请大幅压缩重写："
    "只输出一个 JSON 对象，必须包含 answer 与 source_block_ids；"
    "answer 不超过 400 字、claims 不超过 4 条且每条不超过 100 字、"
    "supporting_excerpt 不超过 120 字；unresolved_parts/question_parts 可精简或省略；"
    "不要复述原文、不要解释、不要代码块或额外文字。"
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
    claims = data.get("claims")
    if claims is not None:
        if not isinstance(claims, list):
            raise ProviderBadResponseError(
                "claims 必须是数组。", code="schema_invalid", detail="bad claims"
            )
        normalized_claims: list[dict] = []
        for item in claims:
            if not isinstance(item, dict):
                raise ProviderBadResponseError(
                    "claims 元素必须是对象。",
                    code="schema_invalid",
                    detail="bad claim item",
                )
            text_value = item.get("text")
            sids = item.get("source_block_ids")
            if not isinstance(text_value, str) or not isinstance(sids, list):
                raise ProviderBadResponseError(
                    "claim 缺少 text/source_block_ids。",
                    code="schema_invalid",
                    detail="bad claim fields",
                )
            normalized_claims.append(
                {
                    "text": text_value,
                    "source_block_ids": [str(x) for x in sids],
                }
            )
        data["claims"] = normalized_claims
    if "insufficient_evidence" in data and not isinstance(
        data.get("insufficient_evidence"), bool
    ):
        raise ProviderBadResponseError(
            "insufficient_evidence 必须是布尔值。",
            code="schema_invalid",
            detail="bad insufficient_evidence",
        )
    excerpt = data.get("supporting_excerpt")
    if excerpt is not None and not isinstance(excerpt, str):
        raise ProviderBadResponseError(
            "supporting_excerpt 必须是字符串。",
            code="schema_invalid",
            detail="bad supporting_excerpt",
        )
    data["supporting_excerpt"] = str(excerpt or "").strip()
    unresolved = data.get("unresolved_parts")
    if unresolved is not None:
        if not isinstance(unresolved, list):
            raise ProviderBadResponseError(
                "unresolved_parts 必须是数组。",
                code="schema_invalid",
                detail="bad unresolved_parts",
            )
        normalized_unresolved: list[str] = []
        for item in unresolved:
            if isinstance(item, str):
                value = item.strip()
            elif isinstance(item, dict):
                value = str(item.get("text") or item.get("part") or "").strip()
            else:
                value = ""
            if value:
                normalized_unresolved.append(value)
        data["unresolved_parts"] = normalized_unresolved
    else:
        data["unresolved_parts"] = []
    parts = data.get("question_parts")
    if parts is not None:
        if not isinstance(parts, list):
            raise ProviderBadResponseError(
                "question_parts 必须是数组。",
                code="schema_invalid",
                detail="bad question_parts",
            )
        normalized_parts: list[dict] = []
        for item in parts:
            if isinstance(item, str):
                part_text = item.strip()
                status = "unresolved"
                part_sids: list[str] = []
            elif isinstance(item, dict):
                part_text = str(item.get("part") or item.get("text") or "").strip()
                status = str(item.get("status") or "unresolved").lower().strip()
                if status not in ("answered", "partial", "unresolved"):
                    status = "unresolved"
                raw_sids = item.get("source_block_ids")
                part_sids = (
                    [str(x) for x in raw_sids] if isinstance(raw_sids, list) else []
                )
            else:
                continue
            if part_text:
                normalized_parts.append(
                    {
                        "part": part_text,
                        "status": status,
                        "source_block_ids": part_sids,
                    }
                )
        data["question_parts"] = normalized_parts
    else:
        data["question_parts"] = []
    return data


def _chat_json(
    messages: list[dict],
    *,
    max_tokens: int,
    temperature: float,
    parser: object | None = None,
    json_mode: bool = False,
    want_meta: bool = False,
) -> dict:
    """调模型 + 解析 JSON；坏 JSON 仅在 `DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR=true`
    时重试一次（有限、不无限重试），仍失败则明确抛出
    （want_meta 时返回 failed 元数据）。"""
    parse = parser or _extract_json
    token = _JSON_MODE_CTX.set(bool(json_mode))
    try:
        try:
            raw = _chat(messages, max_tokens=max_tokens, temperature=temperature)
            data = parse(raw)
            meta = {
                "json_mode": bool(json_mode),
                "repair_attempts": 0,
                "request_count": 1,
                "json_status": "ok",
                "raw_output": raw,
                "error_code": None,
            }
            return (data, meta) if want_meta else data
        except ProviderBadResponseError as exc:
            if not _json_repair_enabled():
                if want_meta:
                    return None, {
                        "json_mode": bool(json_mode),
                        "repair_attempts": 0,
                        "request_count": 1,
                        "json_status": "failed",
                        "raw_output": "",
                        "error_code": getattr(exc, "code", None) or "bad_json",
                    }
                raise
            logger.warning("LLM JSON 解析失败（%s），按开关重试一次", exc.code)
        repair_messages = list(messages) + [
            {"role": "user", "content": _JSON_REPAIR_PROMPT}
        ]
        raw2 = _chat(repair_messages, max_tokens=max_tokens, temperature=temperature)
        try:
            data2 = parse(raw2)
        except ProviderBadResponseError as exc2:
            if want_meta:
                return None, {
                    "json_mode": bool(json_mode),
                    "repair_attempts": 1,
                    "request_count": 2,
                    "json_status": "failed",
                    "raw_output": raw2,
                    "error_code": getattr(exc2, "code", None) or "bad_json",
                }
            raise
        meta2 = {
            "json_mode": bool(json_mode),
            "repair_attempts": 1,
            "request_count": 2,
            "json_status": "repaired",
            "raw_output": raw2,
            "error_code": None,
        }
        return (data2, meta2) if want_meta else data2
    finally:
        _JSON_MODE_CTX.reset(token)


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


_BLOCK_ID_RE = re.compile(r"^p\d+_b(\d+)$")
_SHORT_BLOCK_ID_RE = re.compile(r"^b(\d+)$")


def normalize_guide_sources(guide: dict | None, block_ids: list[str]) -> dict | None:
    """把模型简写的 `bN` 还原成真实块编号 `pX_bN`（N 为全文档块序）。

    背景（实测任务 5）：导读提示词示例曾写作 `["b1"]`，模型照抄成 `b11`、`b25` 这类简写，
    而真实块编号是 `p0_b11`、`p2_b25`。前端严格按块列表校验，对不上就全显示「位置待定」。
    这里按全局块序把 `bN` 映射回唯一的 `pX_bN`；对不上任何块的编号保持原样
    （前端仍会诚实显示「位置待定」，不假装能定位）。
    """
    if not isinstance(guide, dict):
        return guide
    valid = {str(bid) for bid in (block_ids or []) if str(bid)}
    by_index: dict[int, str] = {}
    for bid in valid:
        matched = _BLOCK_ID_RE.match(bid)
        if matched and int(matched.group(1)) not in by_index:
            by_index[int(matched.group(1))] = bid
    out = dict(guide)
    for key in _GUIDE_KEYS:
        field = out.get(key)
        if not isinstance(field, dict):
            continue
        raw = field.get("source_block_ids")
        if not isinstance(raw, list):
            continue
        fixed: list[str] = []
        for item in raw:
            sid = str(item).strip().strip("[]")
            if sid in valid:
                target = sid
            else:
                matched = _SHORT_BLOCK_ID_RE.match(sid)
                target = by_index.get(int(matched.group(1)), sid) if matched else sid
            if target and target not in fixed:
                fixed.append(target)
        out[key] = {**field, "source_block_ids": fixed}
    return out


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
    result = _chat_json(
        [
            {"role": "system", "content": _SYSTEM_PROMPT + memory_hint},
            {"role": "user", "content": user_msg},
        ],
        max_tokens=settings.docwise_understanding_max_tokens,
        temperature=0.2,
        parser=_extract_json,
    )
    return normalize_guide_sources(result, [bid for bid, _ in blocks])


def answer_question(
    blocks: list[tuple[str, str]],
    question: str,
    focus_block_ids: list[str] | None = None,
    memory_hint: str = "",
    return_meta: bool = False,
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
    json_mode = bool(getattr(settings, "docwise_qa_json_mode", True))
    answer_max_tokens = int(
        getattr(settings, "docwise_qa_answer_max_tokens", 2400) or 2400
    )
    data, meta = _chat_json(
        [
            {"role": "system", "content": _QA_SYSTEM_PROMPT + memory_hint},
            {"role": "user", "content": user_msg},
        ],
        max_tokens=answer_max_tokens,
        temperature=0.2,
        parser=_parse_answer_json,
        json_mode=json_mode,
        want_meta=True,
    )
    if data is None:
        if not return_meta:
            raise ProviderBadResponseError(
                "模型返回的内容不是合法 JSON（修复后仍失败）。",
                provider="deepseek",
                model=settings.deepseek_model or "deepseek-flash",
                code=str((meta or {}).get("error_code") or "bad_json"),
                detail="json_parse_failed",
            )
        return {
            "answer": "抱歉，模型返回格式异常，无法给出可靠答案。",
            "source_block_ids": [],
            "claims": [],
            "supporting_excerpt": "",
            "unresolved_parts": [],
            "question_parts": [],
            "insufficient_evidence": False,
            "answer_status": "error",
            "json_status": "failed",
            "repair_attempts": int((meta or {}).get("repair_attempts", 0) or 0),
            "request_count": int((meta or {}).get("request_count", 0) or 0),
            "raw_output": str((meta or {}).get("raw_output") or ""),
            "json_mode": bool((meta or {}).get("json_mode", json_mode)),
            "error_code": str((meta or {}).get("error_code") or "bad_json"),
        }
    base = {
        "answer": str(data.get("answer") or ""),
        "source_block_ids": [str(x) for x in data.get("source_block_ids") or []],
    }
    if not return_meta:
        return base
    return {
        **base,
        "claims": list(data.get("claims") or []),
        "supporting_excerpt": str(data.get("supporting_excerpt") or ""),
        "unresolved_parts": list(data.get("unresolved_parts") or []),
        "question_parts": list(data.get("question_parts") or []),
        "insufficient_evidence": bool(data.get("insufficient_evidence", False)),
        "json_status": str((meta or {}).get("json_status") or "ok"),
        "repair_attempts": int((meta or {}).get("repair_attempts", 0) or 0),
        "request_count": int((meta or {}).get("request_count", 0) or 0),
        "raw_output": str((meta or {}).get("raw_output") or ""),
        "json_mode": bool((meta or {}).get("json_mode", json_mode)),
        "error_code": None,
    }
