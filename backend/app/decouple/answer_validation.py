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
    """单条 claim 的确定性支持判定（§19.3.3 + W4.7 证据分级）。

    证据分级（确定性，无模型）：
    - strong：引号原文逐字在来源中 / 断言中的数字全部在来源中 / 非数字断言与来源
      词项覆盖率高（≥0.75 且至少 2 个词项）——即“有原文锚点”；
    - weak：仅有零散词项重合、数字缺失或只能算间接吻合（词项重合本身不算强）；
    - none：无有效来源、引文不实或无任何词项重合。
    `support` 三态保持旧语义（strong→supported / weak→weak / none→unsupported）。
    """
    claim = str(claim_text or "").strip()
    sources = [str(text or "") for text in source_texts if str(text or "").strip()]
    if not sources:
        return {
            "support": "unsupported",
            "evidence_level": "none",
            "reason": "no_valid_source",
            "matched_numbers": [],
            "missing_numbers": extract_numbers(claim),
            "matched_terms": [],
            "term_coverage": 0.0,
        }
    joined = "\n".join(sources)
    claim_numbers = extract_numbers(claim)
    missing_numbers = [n for n in claim_numbers if not _number_present(n, joined)]
    matched_numbers = [n for n in claim_numbers if n not in missing_numbers]

    claim_terms = _terms(claim)
    source_terms = _terms(joined)
    matched_terms = sorted(claim_terms & source_terms)
    coverage = round(len(matched_terms) / len(claim_terms), 4) if claim_terms else 0.0
    quoted = _quoted_phrases(claim)
    quoted_ok = bool(quoted) and all(q.lower() in joined.lower() for q in quoted)
    if quoted:
        # 引号内容必须原样出现在来源中，否则视为关键引文不实
        if not quoted_ok:
            return {
                "support": "unsupported",
                "evidence_level": "none",
                "reason": "quoted_text_not_in_source",
                "matched_numbers": matched_numbers,
                "missing_numbers": missing_numbers,
                "matched_terms": matched_terms,
                "term_coverage": coverage,
            }
    if not matched_terms and not quoted_ok:
        return {
            "support": "unsupported",
            "evidence_level": "none",
            "reason": "no_term_overlap",
            "matched_numbers": matched_numbers,
            "missing_numbers": missing_numbers,
            "matched_terms": [],
            "term_coverage": 0.0,
        }
    if missing_numbers:
        return {
            "support": "weak",
            "evidence_level": "weak",
            "reason": "number_not_in_source",
            "matched_numbers": matched_numbers,
            "missing_numbers": missing_numbers,
            "matched_terms": matched_terms,
            "term_coverage": coverage,
        }
    strong = bool(quoted_ok) or bool(claim_numbers and matched_numbers)
    if not strong and len(matched_terms) >= 2 and coverage >= 0.75:
        strong = True
    if strong:
        return {
            "support": "supported",
            "evidence_level": "strong",
            "reason": "supported",
            "matched_numbers": matched_numbers,
            "missing_numbers": [],
            "matched_terms": matched_terms,
            "term_coverage": coverage,
        }
    return {
        "support": "weak",
        "evidence_level": "weak",
        "reason": "term_overlap_only",
        "matched_numbers": matched_numbers,
        "missing_numbers": [],
        "matched_terms": matched_terms,
        "term_coverage": coverage,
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
    supporting_excerpt: str = "",
    unresolved_parts: list[Any] | None = None,
    question_parts: list[Any] | None = None,
) -> dict[str, Any]:
    """存在校验 + 支持校验 + answer_status 推导（§19.3.2/§19.3.3 + W4.7 仲裁）。

    W4.7 仲裁规则（确定性）：
    - `insufficient_evidence` 不再一票否决有效 claims：有强支持 claim 时仍保留已答内容，
      状态为 partial（有弱/无支持 claim 或模型标记不足时）；
    - 只有弱支持 claim：partial，并标 `inference_only=True`（推断标注）；
    - 无任何有效支持 claim：insufficient_evidence（模型给了答案但无有效来源，
      也不虚报 answered）；
    - 顶层 `source_block_ids` 不因模型给空而清空：从有效 claims 的支撑块回填。
    """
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
    if not claims_in and not insufficient_evidence and (answer_text or raw_sources):
        claims_in = [{"text": answer_text, "source_block_ids": raw_sources}]

    dropped_details: list[dict[str, Any]] = []
    seen_dropped_top: set[str] = set()
    for sid in raw_sources:
        if sid in source_map or sid in seen_dropped_top:
            continue
        seen_dropped_top.add(sid)
        dropped_details.append(
            {"source_id": sid, "reason": "not_in_context", "from": "top"}
        )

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
            else:
                if sid not in dropped:
                    dropped.append(sid)
                dropped_details.append(
                    {
                        "source_id": sid,
                        "reason": "not_in_context",
                        "from": f"claim:c{index}",
                    }
                )
        check = validate_claim_support(
            text, [source_map[sid] for sid in valid_sids]
        )
        claims_out.append(
            {
                "claim_id": f"c{index}",
                "text": text,
                "source_block_ids": valid_sids,
                "support": check["support"],
                "evidence_level": check["evidence_level"],
                "reason": check["reason"],
                "matched_numbers": check["matched_numbers"],
                "missing_numbers": check["missing_numbers"],
                "matched_terms": check["matched_terms"][:20],
                "term_coverage": check["term_coverage"],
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

    strong_claims = [
        c
        for c in claims_out
        if c["evidence_level"] == "strong" and c["source_block_ids"]
    ]
    weak_claims = [
        c
        for c in claims_out
        if c["evidence_level"] == "weak" and c["source_block_ids"]
    ]
    # 保留已答来源：模型顶层 source_block_ids 为空时，从有效 claims 回填
    if not filtered_top:
        for claim in claims_out:
            for sid in claim["source_block_ids"]:
                if sid not in filtered_top:
                    filtered_top.append(sid)

    inference_only = False
    if json_status == "failed":
        answer_status = "error"
    elif not answer_text:
        answer_status = "error"
    elif insufficient_evidence:
        if strong_claims or weak_claims:
            answer_status = "partial"
            inference_only = not strong_claims
        else:
            answer_status = "insufficient_evidence"
    elif not claims_out:
        answer_status = "insufficient_evidence"
    elif strong_claims:
        if weak_claims or status != "supported" or not filtered_top:
            answer_status = "partial"
        else:
            answer_status = "answered"
    elif weak_claims:
        answer_status = "partial"
        inference_only = True
    else:
        answer_status = "insufficient_evidence"

    if answer_status in ("insufficient_evidence", "error"):
        evidence_level = "none"
    elif strong_claims and not weak_claims and status == "supported":
        evidence_level = "strong"
    elif strong_claims or weak_claims:
        evidence_level = "weak"
    else:
        evidence_level = "none"

    valid_claim_ids = [
        c["claim_id"]
        for c in claims_out
        if c["evidence_level"] in ("strong", "weak") and c["source_block_ids"]
    ]
    if answer_status == "error":
        refusal_reason = "structured_error"
    elif answer_status in ("answered", "partial"):
        refusal_reason = "none"
    elif insufficient_evidence and not claims_out:
        refusal_reason = "model_insufficient"
    elif claims_out and all(c["support"] == "unsupported" for c in claims_out):
        refusal_reason = "claims_unsupported"
    else:
        refusal_reason = "no_valid_claim"

    return {
        "answer": answer_text,
        "source_ids": filtered_top,
        "dropped_source_ids": dropped,
        "claims": claims_out,
        "claims_available": True,
        "valid_claim_ids": valid_claim_ids,
        "refusal_reason": refusal_reason,
        "evidence_level": evidence_level,
        "inference_only": bool(inference_only),
        "supporting_excerpt": str(supporting_excerpt or "").strip(),
        "unresolved_parts": [
            str(item) for item in (unresolved_parts or []) if str(item).strip()
        ],
        "question_parts": [
            item for item in (question_parts or []) if isinstance(item, dict)
        ],
        "citation_check": {
            "status": status,
            "claims": claims_out,
            "table_verification": None,
            "dropped_source_ids": dropped,
            "dropped": dropped_details,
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
        structured["refusal_reason"] = "table_mismatch"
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
        supporting_excerpt=str(result.get("supporting_excerpt") or ""),
        unresolved_parts=list(result.get("unresolved_parts") or []),
        question_parts=list(result.get("question_parts") or []),
    )
    validation["json_status"] = json_status
    validation["request_count"] = int(request_count)
    validation["repair_attempts"] = int(repair_attempts)
    validation["json_mode"] = bool(json_mode)
    validation["raw_output"] = raw_output or ""
    return validation


def _agent_context_texts(collected: dict[str, Any] | None) -> list[str]:
    """从 Agent 链路收集到的块视图里取正文文本（只读，用于缺失引用判定）。"""
    texts: list[str] = []
    for chunk in (collected or {}).get("chunks") or []:
        text = str(getattr(chunk, "text", None) or "").strip()
        if text:
            texts.append(text)
    return texts


def build_agent_diagnostics(
    *,
    answer: str,
    sources: list[str],
    dropped_sources: list[str],
    question: str = "",
    usage: dict[str, Any] | None = None,
    collected: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """W4.7 P0：Agent 链路（/api/agent/chat*）的确定性结构化诊断投影。

    Agent 链路是工具调用式 pydantic_ai 运行，不产出 claims/上下文包；这里只做
    **如实投影**：`claims=[]` 且 `claims_available=false`，`citation_check=no_claim`，
    `evidence_level=null`，`context_roles=null`，`qa_trace_id=null`，
    `supplementary_recall` 为 skipped（该链路未实现补召回）。不伪造 claims/分级。
    """
    answer_text = str(answer or "").strip()
    verified = [str(sid) for sid in (sources or []) if str(sid)]
    dropped = [str(sid) for sid in (dropped_sources or []) if str(sid)]
    if not answer_text:
        answer_status = "error"
        refusal_reason = "structured_error"
    elif verified:
        answer_status = "answered"
        refusal_reason = "none"
    else:
        answer_status = "insufficient_evidence"
        texts = _agent_context_texts(collected)
        refusal_reason = "model_insufficient" if texts else "no_hit"

    unresolved: list[dict[str, Any]] = []
    if question:
        try:
            from .context_packer import missing_explicit_refs
            from .query_analysis import analyze_query

            qa = analyze_query(question)
            for label in missing_explicit_refs(qa, _agent_context_texts(collected)):
                kind, _, value = label.partition(":")
                unresolved.append(
                    {"kind": kind, "value": value[:160], "reason": "ref_not_in_context"}
                )
        except Exception:  # noqa: BLE001 - 诊断投影失败不影响回答
            unresolved = []

    requests = int((usage or {}).get("requests") or 0)
    return {
        "answer_status": answer_status,
        "refusal_reason": refusal_reason,
        "claims": [],
        "claims_available": False,
        "valid_claim_ids": [],
        "citation_check": {
            "status": "no_claim",
            "claims": [],
            "table_verification": None,
            "dropped_source_ids": dropped,
            "dropped": [
                {"source_id": sid, "reason": "not_in_context", "from": "top"}
                for sid in dropped
            ],
        },
        "json_status": "ok",
        "request_count": requests,
        "qa_trace_id": None,
        "evidence_level": None,
        "inference_only": False,
        "supporting_excerpt": "",
        "unresolved_parts": [],
        "question_parts": [],
        "unresolved": unresolved[:10],
        "context_roles": None,
        "context_role_summary": None,
        "supplementary_recall": {
            "attempted": False,
            "trigger": None,
            "before": {"hits": 0, "source_ids": [], "context_chars": 0},
            "after": {
                "hits": 0,
                "source_ids": [],
                "added_source_ids": [],
                "context_chars": 0,
            },
            "outcome": "skipped",
            "reason": "not_supported_in_agent_chain",
        },
    }
