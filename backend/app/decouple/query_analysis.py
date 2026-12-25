"""W4.6 查询理解（契约 §19.1）：纯函数、确定性、无模型调用。

只做规则抽取（意图/表号/图号/公式号/数字/单位/词项/续问线索），供 ContextPacker
的关系补充、引用支持校验与（可选）检索 hints 使用；不改写用户问题。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from .citation_check import requested_table_ids

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9]{3,}")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_FIGURE_RE = re.compile(
    r"(?:图|figure|fig\.?)\s*([0-9]+(?:[.\-][0-9]+)*)", re.IGNORECASE
)
_FORMULA_RE = re.compile(
    r"(?:eq\.?|equation|公式|式)\s*\(?([0-9]+(?:[.\-][0-9]+)*)\)?",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    r"(?:\d+(?:[.,]\d+)?(?:\s*[×xX*]\s*10\s*\^?\s*[-−]?\d+)?(?:\s*%)?)"
)
_UNIT_RE = re.compile(
    r"(?:dB|kpc|Mpc|Gpc|pc|AU|km/s|m/s|M⊙|L⊙|M☉|L☉|Myr|Gyr|GHz|MHz|kHz|Hz|"
    r"μm|um|nm|mm|cm|km|kg|ms|Ks|K|Å|%|°C)",
    re.IGNORECASE,
)
_CONTINUATION_RE = re.compile(
    r"(上述|如下|上式|上表|上图|该图|该表|这个|这段|这条|它|其|此|"
    r"this|above|following|former|latter|respectively)",
    re.IGNORECASE,
)
_STOP_CHARS = set("的了吗呢么吧啊呀这那我你他她它在是有和与或就不都也很")

_INTENT_KEYWORDS: list[tuple[str, tuple[str, ...]]] = [
    ("table", ("表格", "表 ", "表中", "table", "tab.", "行", "列", "单元格")),
    ("figure", ("图", "figure", "fig.", "照片", "示意图", "图注")),
    ("formula", ("公式", "方程", "表达式", "equation", "eq.", "符号", "定义式")),
    (
        "numeric",
        (
            "多少", "数值", "计算", "比值", "几个", "多大", "多高",
            "百分比", "how many", "value",
        ),
    ),
    (
        "compare",
        ("对比", "比较", "区别", "差异", "不同", "compare", "difference", "vs"),
    ),
    ("summary", ("总结", "概括", "综述", "主要结论", "摘要", "summary", "overview")),
    (
        "definition",
        ("定义", "是什么", "含义", "指什么", "meaning", "definition", "define"),
    ),
]


def _normalize(question: str) -> str:
    text = unicodedata.normalize("NFKC", str(question or ""))
    return " ".join(text.split())


def _language(text: str) -> str:
    cjk = len(_CJK_RE.findall(text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk and latin:
        return "mixed"
    if cjk:
        return "zh"
    return "en"


def _terms(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for word in _ASCII_WORD_RE.findall(text):
        low = word.lower()
        if low not in seen:
            seen.add(low)
            out.append(low)
    for run in _CJK_RUN_RE.findall(text):
        cleaned = "".join(ch for ch in run if ch not in _STOP_CHARS)
        for idx in range(0, max(0, len(cleaned) - 2)):
            gram = cleaned[idx : idx + 3]
            if gram and gram not in seen:
                seen.add(gram)
                out.append(gram)
    return out[:80]


def _numbers(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in _NUMBER_RE.findall(text):
        token = raw.replace(",", "").replace(" ", "").replace("−", "-")
        if token and token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _units(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in _UNIT_RE.findall(text):
        token = raw.lower()
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _intent(
    text: str,
    *,
    table_refs: list[str],
    figure_refs: list[str],
    formula_refs: list[str],
    numbers: list[str],
) -> str:
    if table_refs:
        return "table"
    if figure_refs:
        return "figure"
    if formula_refs:
        return "formula"
    low = text.lower()
    for name, keywords in _INTENT_KEYWORDS:
        table_words = ("表格", "表中", "table", "tab.")
        if name == "table" and not any(k in low for k in table_words):
            continue
        if any(k in low for k in keywords):
            return name
    if numbers and any(k in text for k in ("多少", "几", "比值", "值", "计算", "?")):
        return "numeric"
    return "fact"


def analyze_query(
    question: str, *, focus_block_ids: list[str] | None = None
) -> dict[str, Any]:
    """确定性查询理解（契约 §19.1）；相同输入恒返回相同 dict。"""
    normalized = _normalize(question)
    table_refs = sorted(requested_table_ids(normalized))
    figure_refs: list[str] = []
    for raw in _FIGURE_RE.findall(normalized):
        token = raw.replace(" ", "")
        if token and token not in figure_refs:
            figure_refs.append(token)
    formula_refs: list[str] = []
    for raw in _FORMULA_RE.findall(normalized):
        token = raw.replace(" ", "")
        if token and token not in formula_refs:
            formula_refs.append(token)
    numbers = _numbers(normalized)
    units = _units(normalized)
    intent = _intent(
        normalized,
        table_refs=table_refs,
        figure_refs=figure_refs,
        formula_refs=formula_refs,
        numbers=numbers,
    )
    focus = [str(item) for item in (focus_block_ids or []) if str(item)]
    return {
        "normalized": normalized,
        "language": _language(normalized),
        "intent": intent,
        "table_refs": table_refs,
        "figure_refs": figure_refs,
        "formula_refs": formula_refs,
        "numbers": numbers,
        "units": units,
        "terms": _terms(normalized),
        "focus_block_ids": focus,
        "is_continuation": bool(_CONTINUATION_RE.search(normalized)),
    }
