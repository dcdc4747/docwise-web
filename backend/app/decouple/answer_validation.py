"""W4.6 结构化答案与确定性引用支持校验（契约 §19.3）：无模型调用。

- 存在校验：claim/source 的 source_block_ids 必须在本任务上下文包 `source_ids` 内；
- 支持校验：数字/量级/单位一致 + 词项/引号重合 + 表号三态（复用 citation_check）；
- `answer_status` 确定性推导：answered / partial / insufficient_evidence /
  no_hit / error。
"""

from __future__ import annotations

import re
from typing import Any

_NUMBER_RE = re.compile(
    r"(?:\d+(?:[.,]\d+)?(?:\s*[×xX*]\s*10\s*\^?\s*[-−]?\d+)?(?:\s*%)?)"
)
_ASCII_TERM_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{2,}")
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_QUOTE_RE = re.compile(
    r"[\"“”'‘’「」『』《》]([^\"“”'‘’「」『』《》]{2,80})"
    r"[\"“”'‘’「」『』《》]"
)
_REFUSAL_RE = re.compile(
    r"(没有找到|未找到|没有相关|未提供|无法确定|无法回答|无法作答|原文没有|文本没有|"
    r"没有提及|未提及|不足|无法给出|无法提供|没有给出|不存在相关|not found|"
    r"no relevant|cannot answer|insufficient)",
    re.IGNORECASE,
)

_STATUSES = ("answered", "partial", "insufficient_evidence", "no_hit", "error")
_SUPPORTS = ("supported", "weak", "unsupported")


def _norm_number(token: str) -> str:
    return (
        str(token)
        .replace(",", "")
        .replace(" ", "")
        .replace("−", "-")
        .replace("×", "x")
        .replace("*", "x")
        .replace("X", "x")
        .lower()
    )


def extract_numbers(text: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in _NUMBER_RE.findall(str(text or "")):
        token = _norm_number(raw)
        if token and token not in seen:
            seen.add(token)
            out.append(token)
    return out


def _numbers_in_source(source_text: str) -> set[str]:
    tokens = set(extract_numbers(source_text))
    compact = _norm_number(source_text)
    return tokens | {compact}


def _number_present(token: str, source_text: str) -> bool:
    norm_token = _norm_number(token)
    if not norm_token:
        return True
    if norm_token in set(extract_numbers(source_text)):
        return True
    compact = _norm_number(source_text)
    return norm_token in compact


def _terms(text: str) -> set[str]:
    raw = str(text or "")
    terms: set[str] = set()
    for word in _ASCII_TERM_RE.findall(raw):
        terms.add(word.lower())
    for run in _CJK_RUN_RE.findall(raw):
        cleaned = re.sub(
            r"[的了吗呢么吧啊呀这那我你他她它在是有和与或就不都也很]", "", run
        )
        for idx in range(0, max(0, len(cleaned) - 1)):
            gram = cleaned[idx : idx + 2]
            if len(gram) == 2:
                terms.add(gram)
    for quoted in _QUOTE_RE.findall(raw):
        cleaned = " ".join(quoted.split())
        if cleaned:
            terms.add(f'"{cleaned}"')
    return terms


def _quoted_phrases(text: str) -> list[str]:
    return [
        " ".join(item.split())
        for item in _QUOTE_RE.findall(str(text or ""))
        if item.strip()
    ]


def validate_claim_support(
    claim_text: str, source_texts: list[str]
) -> dict[str, Any]:
    """单条 claim 的确定性支持判定（§19.3.3）。"""
    claim = str(claim_text or "").strip()
    sources = [str(text or "") for text in source_texts if str(text or "").strip()]
    if not sources:
        return {
            "support": "unsupported",
            "reason": "no_valid_source",
            "matched_numbers": [],
            "missing_numbers": extract_numbers(claim),
            "matched_terms": [],
        }
    joined = "\n".join(sources)
    claim_numbers = extract_numbers(claim)
    missing_numbers = [n for n in claim_numbers if not _number_present(n, joined)]
    matched_numbers = [n for n in claim_numbers if n not in missing_numbers]

    claim_terms = _terms(claim)
    source_terms = _terms(joined)
    matched_terms = sorted(claim_terms & source_terms)
    quoted = _quoted_phrases(claim)
    quoted_ok = bool(quoted) and all(q.lower() in joined.lower() for q in quoted)
    if quoted:
        # 引号内容必须原样出现在来源中，否则视为关键引文不实
        if not quoted_ok:
            return {
                "support": "unsupported",
                "reason": "quoted_text_not_in_source",
                "matched_numbers": matched_numbers,
                "missing_numbers": missing_numbers,
                "matched_terms": matched_terms,
            }
    if not matched_terms and not quoted_ok:
        return {
            "support": "unsupported",
            "reason": "no_term_overlap",
            "matched_numbers": matched_numbers,
            "missing_numbers": missing_numbers,
            "matched_terms": [],
        }
    if missing_numbers:
        return {
            "support": "weak",
            "reason": "number_not_in_source",
            "matched_numbers": matched_numbers,
            "missing_numbers": missing_numbers,
            "matched_terms": matched_terms,
        }
    return {
        "support": "supported",
        "reason": "supported",
        "matched_numbers": matched_numbers,
        "missing_numbers": [],
        "matched_terms": matched_terms,
    }


def _is_refusal_like(text: str) -> bool:
    return bool(_REFUSAL_RE.search(str(text or "")))


def validate_answer(
    *,
    question: str,
    answer: str,
    source_ids: list[str] | None,
    context_sources: dict[str, str],
    raw_claims: list[dict[str, Any]] | None = None,
    insufficient_evidence: bool = False,
    json_status: str = "ok",
) -> dict[str, Any]:
    """存在校验 + 支持校验 + answer_status 推导（契约 §19.3.2/§19.3.3）。"""
    source_map = {
        str(k): str(v)
        for k, v in (context_sources or {}).items()
        if str(k) and str(v or "").strip()
    }
    answer_text = str(answer or "").strip()
    raw_sources = [str(item) for item in (source_ids or []) if str(item)]
    filtered_top: list[str] = []
    dropped: list[str] = []
    for sid in raw_sources:
        if sid in source_map:
            if sid not in filtered_top:
                filtered_top.append(sid)
        elif sid not in dropped:
            dropped.append(sid)

    claims_in = list(raw_claims or [])
    if not claims_in and (answer_text or raw_sources):
        claims_in = [{"text": answer_text, "source_block_ids": raw_sources}]

    claims_out: list[dict[str, Any]] = []
    for index, item in enumerate(claims_in, start=1):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        claim_sids_raw = [
            str(sid) for sid in (item.get("source_block_ids") or []) if str(sid)
        ]
        valid_sids: list[str] = []
        for sid in claim_sids_raw:
            if sid in source_map:
                if sid not in valid_sids:
                    valid_sids.append(sid)
            elif sid not in dropped:
                dropped.append(sid)
        check = validate_claim_support(
            text, [source_map[sid] for sid in valid_sids]
        )
        claims_out.append(
            {
                "claim_id": f"c{index}",
                "text": text,
                "source_block_ids": valid_sids,
                "support": check["support"],
                "reason": check["reason"],
                "matched_numbers": check["matched_numbers"],
                "missing_numbers": check["missing_numbers"],
                "matched_terms": check["matched_terms"][:20],
            }
        )

    if not claims_out:
        status = "no_claim"
    elif any(c["support"] == "unsupported" for c in claims_out):
        status = "unsupported"
    elif any(c["support"] == "weak" for c in claims_out):
        status = "partial"
    else:
        status = "supported"

    if json_status == "failed":
        answer_status = "error"
    elif insufficient_evidence:
        answer_status = "insufficient_evidence"
    elif not answer_text:
        answer_status = "error"
    elif not claims_out:
        answer_status = "insufficient_evidence"
    elif status == "supported" and filtered_top:
        answer_status = "answered"
    elif status == "supported" and not filtered_top and _is_refusal_like(answer_text):
        answer_status = "insufficient_evidence"
    elif status == "supported" and not filtered_top:
        answer_status = "partial"
    elif _is_refusal_like(answer_text) and not filtered_top and status == "unsupported":
        answer_status = "insufficient_evidence"
    else:
        answer_status = "partial"

    return {
        "answer": answer_text,
        "source_ids": filtered_top,
        "dropped_source_ids": dropped,
        "claims": claims_out,
        "citation_check": {
            "status": status,
            "claims": claims_out,
            "table_verification": None,
            "dropped_source_ids": dropped,
        },
        "answer_status": answer_status,
    }


def apply_table_verification(
    structured: dict[str, Any], verification: dict[str, Any] | None
) -> dict[str, Any]:
    """把既有表号三态并入 citation_check；table_mismatch 保持旧语义并降级状态。"""
    if not isinstance(structured, dict):
        return structured
    citation = structured.setdefault("citation_check", {})
    if verification is None:
        return structured
    citation["table_verification"] = verification
    status = str(verification.get("status") or "")
    if status == "table_mismatch":
        citation["status"] = "unsupported"
        structured["answer_status"] = "partial"
        for claim in citation.get("claims") or []:
            if isinstance(claim, dict):
                claim["support"] = "unsupported"
                claim["reason"] = "table_mismatch"
    return structured


def build_structured_payload(
    *,
    question: str,
    result: dict[str, Any],
    context_sources: dict[str, str],
    json_status: str,
    request_count: int,
    repair_attempts: int = 0,
    raw_output: str | None = None,
    json_mode: bool = True,
) -> dict[str, Any]:
    """从 `answer_question(return_meta=True)` 结果构建结构化响应字段。"""
    validation = validate_answer(
        question=question,
        answer=str(result.get("answer") or ""),
        source_ids=list(result.get("source_block_ids") or []),
        context_sources=context_sources,
        raw_claims=list(result.get("claims") or []),
        insufficient_evidence=bool(result.get("insufficient_evidence", False)),
        json_status=json_status,
    )
    validation["json_status"] = json_status
    validation["request_count"] = int(request_count)
    validation["repair_attempts"] = int(repair_attempts)
    validation["json_mode"] = bool(json_mode)
    validation["raw_output"] = raw_output or ""
    return validation
