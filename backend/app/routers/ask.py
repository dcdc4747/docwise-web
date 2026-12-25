"""论文问答（M4）：全量入上下文 + 超阈值检索兜底。

主路径：整篇译文（带 block_id 标记）塞给 DeepSeek，回答按 block_id 引用出处；
长度/噪声超阈值（`docwise_ask_full_context_max_chars`）时：
- 默认走 FTS5 词法召回 Top-N 块再答（现网行为不变）；
- `docwise_stage1_hybrid_retrieval` 开启时走混合检索（FTS5 + Dense + RRF + Rerank，
  见 `services/retrieval.py`），失败按契约降级回 FTS5；
FTS 也召不回 → 诚实兜底（不调 LLM，不编造）。不建向量库。
"""

from __future__ import annotations

import logging
import re
import time
from copy import copy
from dataclasses import replace as dataclass_replace
from sqlite3 import OperationalError
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..decouple import answer_validation, citation_check, qa_trace
from ..decouple import query_analysis as query_analysis_lib
from ..decouple.adapters import api_adapter
from ..decouple.context_packer import (
    ContextPacker,
    DbRelationResolver,
    NullRelationResolver,
    duplicate_candidate_count,
    missing_explicit_refs,
)
from ..deps import get_current_user, get_db, load_owned_task, settings
from ..ledger import record_ask
from ..llm import answer_question
from ..memory import enrich, resolve_active
from ..models import TaskBlock, User
from ..providers import ProviderError
from ..services import retrieval as retrieval_service
from ..services.evidence_coverage import parse_table_caption

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tasks", tags=["ask"])

_FTS_LIMIT = 8
_FTS_MAX_TOKENS = 16
# CJK 常用虚词/代词：检索时滤掉，避免命中噪声
_CJK_STOPWORDS = set("的了吗呢么吧啊呀这那我你他她它在是有和与或就不都也很")

_HONEST_NO_HIT = "抱歉，在这篇论文的文本里没有找到与这个问题相关的内容。"


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    # 提问锚点：用户在阅读区划词选中的段落（形态：提问锚点与出处是同一个坐标系）。
    # 只接受本任务里真实存在的块——块编号跨任务会重名，不校验就会拿别篇文献的段当锚点。
    focus_block_ids: list[str] = Field(default_factory=list, max_length=20)
    # W4.6：为 true 时响应内联 qa_trace（仅所有者；诊断用，不改变旧字段）
    debug: bool = False


def _query_tokens(question: str) -> list[str]:
    """把问题转成 trigram 兼容的检索词：

    - ASCII 词（≥3 字符）原样（trigram 下即子串匹配）；
    - CJK 连续段去掉虚词后滑窗取 3 字（trigram 最少 3 字符，2 字查不到）。
    全部去重、限量；token 只含 [A-Za-z0-9] 与汉字，无注入风险。
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for word in re.findall(r"[A-Za-z0-9]{3,}", question):
        low = word.lower()
        if low not in seen:
            seen.add(low)
            tokens.append(low)
    for run in re.findall(r"[\u4e00-\u9fff]+", question):
        cleaned = "".join(c for c in run if c not in _CJK_STOPWORDS)
        for i in range(len(cleaned) - 2):
            window = cleaned[i : i + 3]
            if window not in seen:
                seen.add(window)
                tokens.append(window)
    return tokens[:_FTS_MAX_TOKENS]


def _short_cjk_terms(question: str) -> list[str]:
    """CJK 二字滑窗（去虚词、去重、限量）——trigram 查不了 2 字词，
    用它做 LIKE 词法扫描兜底（如"方法"也能召回）。"""
    terms: list[str] = []
    seen: set[str] = set()
    for run in re.findall(r"[\u4e00-\u9fff]+", question):
        cleaned = "".join(c for c in run if c not in _CJK_STOPWORDS)
        for i in range(len(cleaned) - 1):
            term = cleaned[i : i + 2]
            if term not in seen:
                seen.add(term)
                terms.append(term)
    return terms[:_FTS_MAX_TOKENS]


def _fts_search(db: Session, task_id: int, question: str) -> list[tuple[str, str]]:
    """FTS5（trigram）词法召回 (block_id, text)，**限定在本任务内**。

    FTS 表是外部内容表（rowid = task_blocks.id），因此 join task_blocks 即可按任务过滤；
    不做过滤会把别的论文的块当成本论文的出处（block_id 跨任务还会重名）。
    索引未就绪时安全降级为空。
    """
    tokens = _query_tokens(question)
    if tokens:
        match = " OR ".join(f'"{token}"' for token in tokens)
        try:
            rows = db.execute(
                text(
                    "SELECT f.block_id, f.text, f.translated FROM task_blocks_fts f "
                    "JOIN task_blocks tb ON tb.id = f.rowid "
                    "WHERE task_blocks_fts MATCH :q AND tb.task_id = :task_id "
                    "ORDER BY bm25(task_blocks_fts) LIMIT :limit"
                ),
                {"q": match, "task_id": task_id, "limit": _FTS_LIMIT},
            ).all()
        except OperationalError:
            rows = []
        hits = [(row[0], row[2] or row[1]) for row in rows]
        if hits:
            return hits

    # trigram 最少 3 字符：对短词（2 字滑窗）做 LIKE 词法扫描兜底（同样限定本任务）
    terms = _short_cjk_terms(question)
    if not terms:
        return []
    clauses = []
    params: dict = {"limit": _FTS_LIMIT, "task_id": task_id}
    for idx, term in enumerate(terms):
        key = f"p{idx}"
        params[key] = f"%{term}%"
        clauses.append(f"(translated LIKE :{key} OR text LIKE :{key})")
    rows = db.execute(
        text(
            "SELECT block_id, text, translated FROM task_blocks "
            f"WHERE task_id = :task_id AND ({' OR '.join(clauses)}) LIMIT :limit"
        ),
        params,
    ).all()
    return [(row[0], row[2] or row[1]) for row in rows]


def _keep_known_sources(ids: list[str], known: set[str]) -> list[str]:
    """只保留本任务真实存在的 block_id（LLM 可能编造出处）。"""
    seen: set[str] = set()
    kept: list[str] = []
    for block_id in ids:
        if block_id in known and block_id not in seen:
            seen.add(block_id)
            kept.append(block_id)
    return kept


def _annotate_text(text: str, layout) -> str:
    """表体块在上下文里显式标注表号/表题/表头（防同页多表串表）。"""
    if not isinstance(layout, dict):
        return text
    table_id = layout.get("table_id")
    if not table_id:
        return text
    label = layout.get("table_label") or f"Table {table_id}"
    parts = [f"【{label} 表体】"]
    if layout.get("table_caption"):
        parts.append(f"表题: {layout['table_caption']}")
    if layout.get("table_header"):
        parts.append(f"表头: {layout['table_header']}")
    return " ".join(parts) + "\n" + text


def _annotate_candidate(candidate) -> str:
    text = candidate.translated or candidate.text
    if not candidate.table_id or not candidate.is_table_body:
        return text
    label = candidate.table_label or f"Table {candidate.table_id}"
    parts = [f"【{label} 表体】"]
    if candidate.table_caption:
        parts.append(f"表题: {candidate.table_caption}")
    if candidate.table_header:
        parts.append(f"表头: {candidate.table_header}")
    return " ".join(parts) + "\n" + text


def _block_table_info(blocks) -> dict[str, tuple[str | None, bool]]:
    """block_id → (table_id, is_table_body)；表题块从文字识别，表体从 layout 读。"""
    info: dict[str, tuple[str | None, bool]] = {}
    for block in blocks:
        layout = block.layout if isinstance(block.layout, dict) else {}
        raw_id = layout.get("table_id")
        if raw_id:
            info[block.block_id] = (str(raw_id).strip().upper(), True)
            continue
        parsed = parse_table_caption(block.text) or parse_table_caption(
            block.translated
        )
        if parsed:
            info[block.block_id] = (parsed[0], False)
    return info


def _verify_table_citations(
    question: str,
    answer: str,
    source_ids: list[str],
    block_info: dict[str, tuple[str | None, bool]],
) -> tuple[dict | None, str, list[str]]:
    """问题点名单张表时校验引用：委托冻结模块 ``decouple.citation_check``。

    与阶段1 同签名/同口径（三态、文案、``source_ids`` 处理不变）；旧链路与
    解耦链路共用这一处委托，避免两套判据漂移。
    """
    return citation_check.verify_table_citations(
        question, answer, source_ids, block_info
    )


def _call_answer_question(
    items: list[tuple[str, str]],
    question: str,
    *,
    memory_hint: str = "",
    return_meta: bool = False,
    **focus_kwargs,
) -> dict:
    """调 DeepSeek 问答；Provider 失败统一映射为中文 503，不把异常栈/Key 抛给前端。"""
    try:
        return answer_question(
            items,
            question,
            memory_hint=memory_hint,
            return_meta=return_meta,
            **focus_kwargs,
        )
    except ProviderError as exc:
        logger.warning(
            "问答模型调用失败：code=%s provider=%s status=%s",
            exc.code,
            exc.provider,
            exc.status,
        )
        raise HTTPException(status_code=503, detail=exc.user_message) from exc


def _finish_ask(
    *,
    user: User,
    task_id: int,
    question: str,
    answer: str,
    source_ids: list[str],
    mode: str,
    called_model: bool = True,
    retrieval: dict | None = None,
    block_info: dict | None = None,
    append: dict | None = None,
    structured: dict | None = None,
    qa_trace_obj: dict | None = None,
    debug: bool = False,
) -> dict:
    """问答收尾：**落一条台账**（N15 的服务端写入路径），再按契约形状返回。

    ⚠️ 台账写失败**不影响回答**：`record_ask` 自己容错（内部单开会话、异常只记日志），
    所以这里连返回值都不用判——用户照样拿到答案。

    `append` 是解耦期**只追加**的可选字段（`evidence[]` / `chunks[]`）；旧字段
    `answer/source_block_ids/mode/retrieval/verification` 语义与形状不变。
    """
    verification = None
    if block_info is not None:
        verification, answer, source_ids = _verify_table_citations(
            question, answer, source_ids, block_info
        )
    record_ask(
        user_id=user.id,
        task_id=task_id,
        question=question,
        answer=answer,
        source_block_ids=source_ids,
        called_model=called_model,
    )
    payload = {"answer": answer, "source_block_ids": source_ids, "mode": mode}
    if retrieval is not None:
        payload["retrieval"] = retrieval
    if verification is not None:
        payload["verification"] = verification
    if append:
        payload.update(append)
    if structured is not None:
        structured = answer_validation.apply_table_verification(
            structured, verification
        )
        payload.update(structured)
    if debug and qa_trace_obj is not None:
        payload["qa_trace"] = qa_trace_obj
    return payload


def _answer_direct_text(hit, block_by_id: dict | None) -> str:
    """直接证据文本：legacy 旧块沿用 `translated or text` + 布局标注；
    v2 命中用 hit.text。"""
    if not str(getattr(hit, "parent_text", "") or "").strip():
        block = None
        legacy_id = getattr(hit, "legacy_block_id", None)
        if legacy_id and block_by_id:
            block = block_by_id.get(legacy_id)
        if block is not None:
            raw = getattr(block, "translated", None) or getattr(block, "text", None)
            text = str(raw or "").strip() or str(
                getattr(hit, "text", None) or ""
            ).strip()
            return _annotate_text(text, getattr(block, "layout", None))
        text = str(getattr(hit, "text", None) or "").strip()
        if getattr(hit, "chunk_type", None) == "table" and getattr(
            hit, "table_number", None
        ):
            return f"【Table {hit.table_number} 表体】\n{text}"
        return text
    return str(getattr(hit, "text", None) or "").strip()


def _pack_from_items(
    items: list[tuple[str, str]],
    question: str,
    qa: dict,
    focus_ids: list[str],
    *,
    budget_chars: int | None = None,
):
    """把已选定的 (block_id, text) 列表装进 ContextPack（保持顺序与文本不变）。"""
    hits = [
        SimpleNamespace(
            legacy_block_id=bid,
            chunk_key=bid,
            text=text,
            page=None,
            chunk_type="paragraph",
            chunk_level="paragraph",
            parent_text=None,
            parent_chunk_key=None,
            protected_kinds=[],
            table_key=None,
        )
        for bid, text in items
    ]
    budget = int(
        budget_chars
        if budget_chars is not None
        else getattr(settings, "docwise_qa_context_max_chars", 12000)
    )
    return ContextPacker().pack(
        question=question,
        hits=hits,
        query_analysis=qa,
        relation_resolver=NullRelationResolver(),
        focus_block_ids=focus_ids,
        known_source_ids={bid for bid, _ in items},
        budget_chars=budget,
        max_item_chars=int(
            getattr(settings, "docwise_qa_context_item_max_chars", 4000)
        ),
        max_relations=0,
    )


def _pack_from_decoupled(
    *,
    db: Session,
    task_id: int,
    question: str,
    qa: dict,
    result,
    focus_ids: list[str],
    items: list[tuple[str, str]],
    block_by_id: dict | None,
):
    document_id = None
    try:
        document_id = api_adapter.resolve_document_id(db, task_id)
    except Exception:  # noqa: BLE001 - 无文档映射时退回空关系解析
        document_id = None
    resolver = (
        DbRelationResolver(db, document_id)
        if document_id is not None
        else NullRelationResolver()
    )
    focus_set = {str(item) for item in (focus_ids or []) if str(item)}
    focus_texts = {bid: txt for bid, txt in items if bid in focus_set}
    known: set[str] = {bid for bid, _ in items}
    pack_hits: list[Any] = []
    for hit in result.items or []:
        sid = api_adapter.source_id_of(hit)
        parent_text = str(getattr(hit, "parent_text", None) or "").strip()
        text = _answer_direct_text(hit, block_by_id)
        if parent_text:
            # 兼容 §16.2：父块上下文已按规则并入该证据文本（不重复再加父块），
            # 出处 id 仍为原 hit；避免父块重复淹没子块并保持 source_id 可引用。
            composed = api_adapter.compose_hit_context(hit).strip()
            if composed:
                text = composed
        if sid:
            known.add(sid)
        chunk_key = getattr(hit, "chunk_key", None)
        if chunk_key:
            known.add(str(chunk_key))
        parent_key = getattr(hit, "parent_chunk_key", None)
        if parent_key:
            known.add(str(parent_key))
        pack_hits.append(
            SimpleNamespace(
                legacy_block_id=getattr(hit, "legacy_block_id", None),
                chunk_key=chunk_key,
                text=text,
                markdown=getattr(hit, "markdown", None),
                page=getattr(hit, "page", None),
                chunk_type=getattr(hit, "chunk_type", None),
                chunk_level=getattr(hit, "chunk_level", None),
                parent_text=None,
                parent_chunk_key=parent_key,
                protected_kinds=list(getattr(hit, "protected_kinds", None) or []),
                table_key=getattr(hit, "table_key", None),
            )
        )
    return ContextPacker().pack(
        question=question,
        hits=pack_hits,
        query_analysis=qa,
        relation_resolver=resolver,
        focus_block_ids=focus_ids,
        focus_texts=focus_texts,
        known_source_ids=known,
        budget_chars=int(getattr(settings, "docwise_qa_context_max_chars", 12000)),
        max_item_chars=int(
            getattr(settings, "docwise_qa_context_item_max_chars", 4000)
        ),
        max_relations=int(
            getattr(settings, "docwise_qa_context_max_relations", 6)
        ),
    )


def _retrieval_trace_dict(result) -> dict:
    candidates = []
    for rank, hit in enumerate(list(getattr(result, "items", None) or []), start=1):
        candidates.append(
            {
                "rank": rank,
                "source_id": api_adapter.source_id_of(hit),
                "chunk_key": getattr(hit, "chunk_key", None),
                "page": getattr(hit, "page", None),
                "chunk_type": getattr(hit, "chunk_type", None),
                "chunk_level": getattr(hit, "chunk_level", None),
                "scores": dict(getattr(hit, "scores", None) or {}),
                "ranks": dict(getattr(hit, "ranks", None) or {}),
                "flags": list(getattr(hit, "flags", None) or []),
                "evidence_key": getattr(hit, "evidence_key", None),
                "table_key": getattr(hit, "table_key", None),
            }
        )
    return {
        "requested": getattr(result, "requested", None),
        "used": getattr(result, "used", None),
        "degraded": bool(getattr(result, "degraded", False)),
        "fallback_reason": getattr(result, "fallback_reason", None),
        "generation": getattr(result, "generation", None),
        "chunker_version": getattr(result, "chunker_version", None),
        "stages": list(getattr(result, "stages", None) or []),
        "candidates": candidates,
        "error": getattr(result, "error", None),
    }


def _supplementary_recall_plan(qa: dict, result, pack) -> dict | None:
    """W4.7：判断是否需要一次受限补召回（表/图/公式证据缺失或重复块挤占）。

    只返回计划，不执行检索；确定性判断，不递归。
    """
    items = list(getattr(result, "items", None) or [])
    missing = missing_explicit_refs(qa, [block.text for block in pack.blocks])
    duplicate_extra = duplicate_candidate_count(items)
    reasons: list[str] = []
    if missing:
        reasons.append("missing_explicit_refs")
    if duplicate_extra >= 2 or int((pack.stats or {}).get("n_dedup", 0) or 0) >= 2:
        reasons.append("duplicate_crowding")
    if not reasons:
        return None
    ref_tokens: list[str] = []
    for label in missing:
        kind, _, ref = label.partition(":")
        if kind == "table":
            ref_tokens.append(f"Table {ref}")
        elif kind == "figure":
            ref_tokens.append(f"Figure {ref}")
        elif kind == "formula":
            ref_tokens.append(f"Equation ({ref})")
    terms = [str(item) for item in (qa.get("terms") or []) if str(item)]
    normalized = str(qa.get("normalized") or "").strip()
    if ref_tokens:
        query = " ".join(ref_tokens + terms[:8]).strip()
    else:
        query = " ".join([normalized] + terms[:8]).strip()
    return {
        "reasons": reasons,
        "missing_refs": missing,
        "duplicate_extra": duplicate_extra,
        "query": query or normalized,
    }


def _merge_retrieval_items(base_items: list, extra_items: list) -> tuple[list, list]:
    """合并补召回命中：按 source_id/chunk_key/规范化文本去重，只追加新命中。"""
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    seen_texts: set[str] = set()
    for hit in base_items:
        sid = str(api_adapter.source_id_of(hit) or "")
        if sid:
            seen_ids.add(sid)
        chunk_key = str(getattr(hit, "chunk_key", None) or "")
        if chunk_key:
            seen_keys.add(chunk_key)
        text = " ".join(str(getattr(hit, "text", None) or "").split())
        if text:
            seen_texts.add(text)
    added: list = []
    for hit in extra_items:
        sid = str(api_adapter.source_id_of(hit) or "")
        chunk_key = str(getattr(hit, "chunk_key", None) or "")
        text = " ".join(str(getattr(hit, "text", None) or "").split())
        if (sid and sid in seen_ids) or (chunk_key and chunk_key in seen_keys):
            continue
        if text and text in seen_texts:
            continue
        added.append(hit)
        if sid:
            seen_ids.add(sid)
        if chunk_key:
            seen_keys.add(chunk_key)
        if text:
            seen_texts.add(text)
    return list(base_items) + added, added


def _with_items(result, items: list):
    try:
        return dataclass_replace(result, items=items)
    except Exception:  # noqa: BLE001 - 非 dataclass 结果时浅拷贝兜底
        cloned = copy(result)
        cloned.items = items
        return cloned


def _no_hit_structured() -> dict:
    return {
        "answer_status": "no_hit",
        "refusal_reason": "no_hit",
        "claims": [],
        "claims_available": True,
        "valid_claim_ids": [],
        "evidence_level": "none",
        "inference_only": False,
        "supporting_excerpt": "",
        "unresolved_parts": [],
        "question_parts": [],
        "unresolved": [],
        "context_roles": [],
        "context_role_summary": {
            "focus": 0,
            "direct": 0,
            "relation": 0,
            "parent": 0,
            "neighbor": 0,
        },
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
            "reason": "no_hit",
        },
        "citation_check": {
            "status": "no_claim",
            "claims": [],
            "table_verification": None,
            "dropped_source_ids": [],
            "dropped": [],
        },
        "json_status": None,
        "request_count": 0,
        "qa_trace_id": None,
    }


def _run_answer(
    *,
    user: User,
    task_id: int,
    question: str,
    mode: str,
    pack,
    retrieval_info: dict | None,
    hint: str,
    focus_kwargs: dict,
    block_info: dict | None,
    focus_ids: list[str],
    debug: bool,
    retrieval_trace: dict | None = None,
    append: dict | None = None,
    known_ids: set[str] | None = None,
    memory_hint_chars: int = 0,
    supplementary_recall: dict | None = None,
) -> dict:
    """统一问答收口：调模型（结构化 meta）→ 引用支持校验 → trace → 旧字段兼容。"""
    started = time.perf_counter()
    qa = query_analysis_lib.analyze_query(question, focus_block_ids=focus_ids)
    items = pack.items()
    result = _call_answer_question(
        items, question, memory_hint=hint, return_meta=True, **focus_kwargs
    )
    is_structured = isinstance(result, dict) and (
        "json_status" in result or "answer_status" in result
    )
    if not is_structured:
        known = known_ids if known_ids is not None else {bid for bid, _ in items}
        return _finish_ask(
            user=user,
            task_id=task_id,
            question=question,
            answer=result["answer"],
            source_ids=_keep_known_sources(
                list(result.get("source_block_ids") or []), known
            ),
            mode=mode,
            retrieval=retrieval_info,
            block_info=block_info,
            append=append,
        )
    json_status = str(result.get("json_status") or "ok")
    request_count = int(result.get("request_count", 0) or 0)
    repair_attempts = int(result.get("repair_attempts", 0) or 0)
    raw_output = str(result.get("raw_output") or "")
    json_mode = bool(result.get("json_mode", True))
    validation = answer_validation.build_structured_payload(
        question=question,
        result=result,
        context_sources=pack.text_by_source(),
        json_status=json_status,
        request_count=request_count,
        repair_attempts=repair_attempts,
        raw_output=raw_output,
        json_mode=json_mode,
    )
    answer_text = str(result.get("answer") or validation.get("answer") or "")
    source_ids = list(validation.get("source_ids") or [])
    if known_ids is not None:
        # 旧 API 语义：source_block_ids 只保留本任务真实块（补充块/父块键不进顶层出处）
        source_ids = _keep_known_sources(source_ids, known_ids)
    claims = list(validation.get("claims") or [])
    citation = dict(validation.get("citation_check") or {})
    answer_status = str(validation.get("answer_status") or "answered")
    refusal_reason = str(validation.get("refusal_reason") or "none")
    supp = dict(supplementary_recall or {})
    if (
        answer_status == "insufficient_evidence"
        and supp.get("attempted")
        and supp.get("outcome") in ("no_change", "failed")
        and refusal_reason
        in ("model_insufficient", "no_valid_claim", "claims_unsupported")
    ):
        refusal_reason = "recall_exhausted"
    unresolved: list[dict] = []
    for label in missing_explicit_refs(qa, [block.text for block in pack.blocks]):
        kind, _, value = label.partition(":")
        unresolved.append(
            {"kind": kind, "value": value[:160], "reason": "ref_not_in_context"}
        )
    for item in validation.get("unresolved_parts") or []:
        unresolved.append(
            {
                "kind": "subquestion",
                "value": str(item)[:160],
                "reason": "model_unresolved",
            }
        )
    context_roles = [
        {
            "source_id": block.source_id,
            "role": block.role,
            "relation": block.relation,
            "chars": block.chars,
            "truncated": bool(block.truncated),
            "reasons": list(block.reasons or []),
        }
        for block in pack.blocks
    ]
    role_summary = {
        name: 0 for name in ("focus", "direct", "relation", "parent", "neighbor")
    }
    for item in context_roles:
        role = str(item.get("role") or "")
        if role in role_summary:
            role_summary[role] += 1
    latency_ms = int((time.perf_counter() - started) * 1000)
    trace = qa_trace.build_trace(
        task_id=task_id,
        question=question,
        mode=mode,
        query_analysis=qa,
        retrieval=retrieval_trace if retrieval_trace is not None else retrieval_info,
        context_pack=pack.to_dict(),
        context_text=pack.labeled_context(),
        source_ids=list(pack.source_ids),
        model_meta={
            "answer_model": settings.deepseek_model or "deepseek-flash",
            "json_mode": json_mode,
            "repair_attempts": repair_attempts,
            "request_count": request_count,
            "http_posts": request_count,
            "tokens": result.get("usage"),
            "json_status": json_status,
            "raw_output": raw_output,
            "provider_error": result.get("error_code"),
        },
        answer=answer_text,
        answer_status=answer_status,
        claims=claims,
        citation_check=citation,
        latency_ms=latency_ms,
        error_code=result.get("error_code"),
        memory_hint_chars=memory_hint_chars,
        evidence_level=validation.get("evidence_level"),
        inference_only=bool(validation.get("inference_only", False)),
        supporting_excerpt=str(validation.get("supporting_excerpt") or ""),
        unresolved_parts=list(validation.get("unresolved_parts") or []),
        question_parts=list(validation.get("question_parts") or []),
        supplementary_recall=supplementary_recall,
        refusal_reason=refusal_reason,
        valid_claim_ids=list(validation.get("valid_claim_ids") or []),
        unresolved=unresolved,
        context_roles=context_roles,
    )
    qa_trace.record_trace(trace)
    structured = {
        "answer_status": answer_status,
        "refusal_reason": refusal_reason,
        "claims": claims,
        "claims_available": True,
        "valid_claim_ids": list(validation.get("valid_claim_ids") or []),
        "evidence_level": validation.get("evidence_level"),
        "inference_only": bool(validation.get("inference_only", False)),
        "supporting_excerpt": str(validation.get("supporting_excerpt") or ""),
        "unresolved_parts": list(validation.get("unresolved_parts") or []),
        "question_parts": list(validation.get("question_parts") or []),
        "unresolved": unresolved,
        "context_roles": context_roles,
        "context_role_summary": role_summary,
        "supplementary_recall": supplementary_recall,
        "citation_check": citation,
        "json_status": json_status,
        "request_count": request_count,
        **qa_trace.trace_response_fields(trace, debug=debug),
    }
    return _finish_ask(
        user=user,
        task_id=task_id,
        question=question,
        answer=answer_text,
        source_ids=source_ids,
        mode=mode,
        retrieval=retrieval_info,
        block_info=block_info,
        append=append,
        structured=structured,
        qa_trace_obj=trace,
        debug=debug,
    )


def _hybrid_retrieval_info(
    *,
    used: str,
    degraded: bool,
    fallback_reason: str | None,
    stages: list[dict],
    error: str | None,
) -> dict:
    return {
        "requested": "auto",
        "used": used,
        "degraded": degraded,
        "fallback_reason": fallback_reason,
        "stages": stages,
        "error": error,
    }


def _ask_hybrid_fallback(
    *,
    db: Session,
    user: User,
    task_id: int,
    question: str,
    items: list[tuple[str, str]],
    focus_ids: list[str],
    focus_kwargs: dict,
    hint: str,
    reason: str,
    block_by_id: dict | None = None,
    block_info: dict | None = None,
    debug: bool = False,
) -> dict:
    """混合检索内部异常 → 降级走旧 FTS5 路径；FTS 也异常 → 诚实无命中。"""
    started = time.perf_counter()
    try:
        hits = _fts_search(db, task_id, question)
    except Exception:  # noqa: BLE001 - 检索异常不得让问答 500
        logger.warning("混合检索与 FTS5 均异常，如实无命中", exc_info=False)
        elapsed = round((time.perf_counter() - started) * 1000.0, 2)
        return _finish_ask(
            user=user,
            task_id=task_id,
            question=question,
            answer=_HONEST_NO_HIT,
            source_ids=[],
            mode="fts",
            called_model=False,
            retrieval=_hybrid_retrieval_info(
                used="fts",
                degraded=True,
                fallback_reason="fts_unavailable",
                stages=[
                    {
                        "name": "fts",
                        "ok": False,
                        "n_in": 0,
                        "n_out": 0,
                        "ms": elapsed,
                    }
                ],
                error="fts_unavailable",
            ),
            structured=_no_hit_structured(),
        )
    elapsed = round((time.perf_counter() - started) * 1000.0, 2)
    retrieval_info = _hybrid_retrieval_info(
        used="fts",
        degraded=True,
        fallback_reason=reason,
        stages=[
            {"name": "fts", "ok": True, "n_in": 0, "n_out": len(hits), "ms": elapsed}
        ],
        error=reason,
    )
    if not hits:
        return _finish_ask(
            user=user,
            task_id=task_id,
            question=question,
            answer=_HONEST_NO_HIT,
            source_ids=[],
            mode="fts",
            called_model=False,
            retrieval=retrieval_info,
            structured=_no_hit_structured(),
        )
    if block_by_id:
        hits = [
            (
                block_id,
                _annotate_text(
                    text, getattr(block_by_id.get(block_id), "layout", None)
                ),
            )
            for block_id, text in hits
        ]
    hit_ids = {block_id for block_id, _ in hits}
    anchor_rows = [
        row for row in items if row[0] in focus_ids and row[0] not in hit_ids
    ]
    hits = anchor_rows + hits
    qa = query_analysis_lib.analyze_query(question, focus_block_ids=focus_ids)
    pack = _pack_from_items(hits, question, qa, focus_ids)
    return _run_answer(
        user=user,
        task_id=task_id,
        question=question,
        mode="fts",
        pack=pack,
        retrieval_info=retrieval_info,
        hint=hint,
        focus_kwargs=focus_kwargs,
        block_info=block_info,
        focus_ids=focus_ids,
        debug=debug,
        retrieval_trace=retrieval_info,
        known_ids={block_id for block_id, _ in hits},
        memory_hint_chars=len(hint or ""),
    )


def _ask_hybrid(
    *,
    db: Session,
    user: User,
    task_id: int,
    question: str,
    items: list[tuple[str, str]],
    focus_ids: list[str],
    focus_kwargs: dict,
    hint: str,
    block_by_id: dict | None = None,
    block_info: dict | None = None,
    debug: bool = False,
) -> dict:
    """混合检索问答路径（开关开启时，超全量阈值走这里）。"""
    try:
        result = retrieval_service.retrieve(
            db,
            user_id=user.id,
            task_id=task_id,
            query=question,
            requested="auto",
        )
    except Exception:  # noqa: BLE001 - 检索异常不得让问答 500
        logger.warning("混合检索异常，降级 FTS5", exc_info=False)
        return _ask_hybrid_fallback(
            db=db,
            user=user,
            task_id=task_id,
            question=question,
            items=items,
            focus_ids=focus_ids,
            focus_kwargs=focus_kwargs,
            hint=hint,
            reason="hybrid_unavailable",
            block_by_id=block_by_id,
            block_info=block_info,
            debug=debug,
        )

    retrieval_info = result.public_dict()
    hits = [
        (candidate.block_id, _annotate_candidate(candidate))
        for candidate in result.items
        if (candidate.translated or candidate.text)
    ]
    if not hits:
        return _finish_ask(
            user=user,
            task_id=task_id,
            question=question,
            answer=_HONEST_NO_HIT,
            source_ids=[],
            mode="fts",
            called_model=False,
            retrieval=retrieval_info,
            structured=_no_hit_structured(),
        )
    # 锚点必须真的进上下文（与旧 FTS 路径同一口径）
    hit_ids = {block_id for block_id, _ in hits}
    anchor_rows = [
        row for row in items if row[0] in focus_ids and row[0] not in hit_ids
    ]
    hits = anchor_rows + hits
    qa = query_analysis_lib.analyze_query(question, focus_block_ids=focus_ids)
    pack = _pack_from_items(hits, question, qa, focus_ids)
    mode = "hybrid" if result.used in {"hybrid_rerank", "hybrid_rrf"} else "fts"
    return _run_answer(
        user=user,
        task_id=task_id,
        question=question,
        mode=mode,
        pack=pack,
        retrieval_info=retrieval_info,
        hint=hint,
        focus_kwargs=focus_kwargs,
        block_info=block_info,
        focus_ids=focus_ids,
        debug=debug,
        retrieval_trace=retrieval_info,
        known_ids={block_id for block_id, _ in hits},
        memory_hint_chars=len(hint or ""),
    )


def _ask_fts_legacy(
    *,
    db: Session,
    user: User,
    task_id: int,
    question: str,
    items: list[tuple[str, str]],
    focus_ids: list[str],
    focus_kwargs: dict,
    hint: str,
    block_by_id: dict | None = None,
    block_info: dict | None = None,
    debug: bool = False,
) -> dict:
    """旧 FTS5 路径（默认现网行为；解耦路径异常时也回落到这里）。"""
    hits = _fts_search(db, task_id, question)
    if hits:
        hits = [
            (
                block_id,
                _annotate_text(
                    text, getattr(block_by_id.get(block_id), "layout", None)
                ),
            )
            for block_id, text in hits
        ]
    if not hits:
        # 检索没召回 → **一次模型都没调**，如实兜底（台账也照这个事实记）
        return _finish_ask(
            user=user,
            task_id=task_id,
            question=question,
            answer=_HONEST_NO_HIT,
            source_ids=[],
            mode="fts",
            called_model=False,
            structured=_no_hit_structured(),
        )
    # 锚点必须真的进上下文：用户明确指着这一段问，检索没召回就补进来
    # （否则"锚点"只是一句空话）
    hit_ids = {block_id for block_id, _ in hits}
    anchor_rows = [
        row for row in items if row[0] in focus_ids and row[0] not in hit_ids
    ]
    hits = anchor_rows + hits
    qa = query_analysis_lib.analyze_query(question, focus_block_ids=focus_ids)
    pack = _pack_from_items(hits, question, qa, focus_ids)
    return _run_answer(
        user=user,
        task_id=task_id,
        question=question,
        mode="fts",
        pack=pack,
        retrieval_info=None,
        hint=hint,
        focus_kwargs=focus_kwargs,
        block_info=block_info,
        focus_ids=focus_ids,
        debug=debug,
        known_ids={block_id for block_id, _ in hits},
        memory_hint_chars=len(hint or ""),
    )


def _ask_decoupled(
    *,
    db: Session,
    user: User,
    task_id: int,
    question: str,
    items: list[tuple[str, str]],
    focus_ids: list[str],
    focus_kwargs: dict,
    hint: str,
    block_by_id: dict | None = None,
    block_info: dict | None = None,
    debug: bool = False,
) -> dict:
    """解耦开关开启后的检索路径：经 `RetrievalService` facade（默认 legacy）。

    - 旧字段 `answer/source_block_ids/mode/retrieval/verification` 语义不变；
    - 只追加可选 `evidence[]` / `chunks[]`（映射自 `RetrievalResult`，保留
      `legacy_block_id`）；
    - `dual` 后端的影子对比在 `retrieval.stages` 里多一条 `dual_compare`；
    - 检索异常/降级不 500：回落旧 FTS；引用/表号校验照旧走 `_finish_ask`。
    """
    from ..decouple.adapters import api_adapter
    from ..decouple.contracts import RetrievalQuery
    from ..decouple.retrieval_service import get_retrieval_service

    hybrid_enabled = bool(settings.docwise_stage1_hybrid_retrieval)
    requested_mode = "auto" if hybrid_enabled else "fts"
    try:
        service = get_retrieval_service()
        document_id = api_adapter.resolve_document_id(db, task_id)
        result = service.retrieve(
            RetrievalQuery(
                user_id=user.id,
                query=question,
                document_ids=[document_id],
                mode=requested_mode,
                top_k=_FTS_LIMIT,
                include_parent=True,
                max_parent_chars=4000,
            )
        )
    except Exception:  # noqa: BLE001 - 检索异常不得让问答 500
        logger.warning("解耦检索服务异常，降级旧 FTS5", exc_info=False)
        if hybrid_enabled:
            return _ask_hybrid_fallback(
                db=db,
                user=user,
                task_id=task_id,
                question=question,
                items=items,
                focus_ids=focus_ids,
                focus_kwargs=focus_kwargs,
                hint=hint,
                reason="decouple_retrieval_unavailable",
                block_by_id=block_by_id,
                block_info=block_info,
                debug=debug,
            )
        return _ask_fts_legacy(
            db=db,
            user=user,
            task_id=task_id,
            question=question,
            items=items,
            focus_ids=focus_ids,
            focus_kwargs=focus_kwargs,
            hint=hint,
            block_by_id=block_by_id,
            block_info=block_info,
            debug=debug,
        )

    # 适配器把异常收敛成 degraded 空结果：混合路径按旧口径再降级一次 FTS
    if not result.items and result.degraded and result.error and hybrid_enabled:
        return _ask_hybrid_fallback(
            db=db,
            user=user,
            task_id=task_id,
            question=question,
            items=items,
            focus_ids=focus_ids,
            focus_kwargs=focus_kwargs,
            hint=hint,
            reason=result.fallback_reason or "hybrid_unavailable",
            block_by_id=block_by_id,
            block_info=block_info,
            debug=debug,
        )

    retrieval_info = (
        api_adapter.result_to_ask_retrieval(result) if hybrid_enabled else None
    )
    qa = query_analysis_lib.analyze_query(question, focus_block_ids=focus_ids)
    pack = _pack_from_decoupled(
        db=db,
        task_id=task_id,
        question=question,
        qa=qa,
        result=result,
        focus_ids=focus_ids,
        items=items,
        block_by_id=block_by_id,
    )
    def _snapshot(res, pack_obj) -> dict:
        sids = [
            str(api_adapter.source_id_of(hit) or "")
            for hit in (getattr(res, "items", None) or [])
        ]
        return {
            "hits": len(getattr(res, "items", None) or []),
            "source_ids": [sid for sid in sids if sid][:20],
            "context_chars": len(pack_obj.labeled_context()),
        }

    supplementary: dict[str, Any] = {
        "attempted": False,
        "trigger": None,
        "before": _snapshot(result, pack),
        "after": _snapshot(result, pack),
        "outcome": "skipped",
        "reason": None,
    }
    plan = _supplementary_recall_plan(qa, result, pack)
    if plan is not None:
        supplementary["attempted"] = True
        supplementary["trigger"] = "+".join(plan["reasons"])
        try:
            supp_result = service.retrieve(
                RetrievalQuery(
                    user_id=user.id,
                    query=str(plan["query"]),
                    document_ids=[document_id],
                    mode=requested_mode,
                    top_k=_FTS_LIMIT,
                    include_parent=True,
                    max_parent_chars=4000,
                )
            )
            supp_items = list(getattr(supp_result, "items", None) or [])
            merged_items, added = _merge_retrieval_items(
                list(getattr(result, "items", None) or []), supp_items
            )
            if added:
                result = _with_items(result, merged_items)
                pack = _pack_from_decoupled(
                    db=db,
                    task_id=task_id,
                    question=question,
                    qa=qa,
                    result=result,
                    focus_ids=focus_ids,
                    items=items,
                    block_by_id=block_by_id,
                )
                supplementary["after"] = _snapshot(result, pack)
                supplementary["after"]["added_source_ids"] = [
                    str(api_adapter.source_id_of(hit) or "") for hit in added[:10]
                ]
                supplementary["outcome"] = "added"
            else:
                supplementary["outcome"] = "no_change"
        except Exception as exc:  # noqa: BLE001 - 补召回失败不影响主链路
            supplementary["outcome"] = "failed"
            supplementary["reason"] = f"{type(exc).__name__}: {str(exc)[:80]}"
            logger.warning("补召回失败（不影响问答）：%s", type(exc).__name__)
    if not pack.items():
        return _finish_ask(
            user=user,
            task_id=task_id,
            question=question,
            answer=_HONEST_NO_HIT,
            source_ids=[],
            mode="fts",
            called_model=False,
            retrieval=retrieval_info,
            structured=_no_hit_structured(),
        )
    # 命中侧表号/表体口径由冻结模块 citation_check 提供（含 table_row/续表/自动键）；
    # 既有 block_info 最后合并（命中映射不覆盖既有 block_info）。
    merged_block_info = citation_check.block_info_from_hits(result.items)
    merged_block_info.update(block_info or {})
    mode = api_adapter.ask_mode(result) if hybrid_enabled else "fts"
    known_ids = {
        block.source_id
        for block in pack.blocks
        if block.role in ("focus", "direct")
    }
    return _run_answer(
        user=user,
        task_id=task_id,
        question=question,
        mode=mode,
        pack=pack,
        retrieval_info=retrieval_info,
        hint=hint,
        focus_kwargs=focus_kwargs,
        block_info=merged_block_info,
        focus_ids=focus_ids,
        debug=debug,
        retrieval_trace=_retrieval_trace_dict(result),
        append=api_adapter.ask_append_payload(result),
        known_ids=known_ids,
        memory_hint_chars=len(hint or ""),
        supplementary_recall=supplementary,
    )


@router.post("/{task_id}/ask")
def ask_paper(
    task_id: int,
    body: AskRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """回答论文问题：全量入上下文（超阈值则 FTS 兜底），回答带 block_id 出处。

    鉴权与归属：只能问自己的论文；非本人一律 404（不暴露"存在但无权限"）。
    """
    load_owned_task(db, user, task_id)

    blocks = db.scalars(
        select(TaskBlock).where(TaskBlock.task_id == task_id).order_by(TaskBlock.id)
    ).all()
    block_by_id = {b.block_id: b for b in blocks}
    block_info = _block_table_info(blocks)
    items = [
        (b.block_id, _annotate_text(b.translated or b.text, b.layout))
        for b in blocks
        if (b.translated or b.text)
    ]
    if not items:
        raise HTTPException(status_code=400, detail="该任务没有可提问的文本")

    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")

    known_ids = {block_id for block_id, _ in items}
    # 锚点只保留本任务里真实存在的块（与出处校验同一把尺子）
    focus_ids = [bid for bid in body.focus_block_ids if bid in known_ids]
    focus_kwargs: dict = {"focus_block_ids": focus_ids} if focus_ids else {}
    total_chars = sum(len(text) for _, text in items)
    # M7 记忆的「请求前注入」：把这个人固定的译名/引用格式带上（没有记忆时为空串，
    # 行为与之前一字不差）。⚠️ 只影响用词，不改出处口径——见 app/memory.py 的护栏。
    mem = resolve_active(db, user.id)
    hint = enrich(mem["terms"], mem["cite"], "\n".join(text for _, text in items))
    if total_chars <= settings.docwise_ask_full_context_max_chars:
        qa = query_analysis_lib.analyze_query(question, focus_block_ids=focus_ids)
        pack = _pack_from_items(
            items,
            question,
            qa,
            focus_ids,
            budget_chars=max(
                total_chars,
                int(getattr(settings, "docwise_qa_context_max_chars", 12000)),
            ),
        )
        return _run_answer(
            user=user,
            task_id=task_id,
            question=question,
            mode="full_context",
            pack=pack,
            retrieval_info=None,
            hint=hint,
            focus_kwargs=focus_kwargs,
            block_info=block_info,
            focus_ids=focus_ids,
            debug=body.debug,
            known_ids=known_ids,
            memory_hint_chars=len(hint or ""),
        )

    if settings.docwise_decouple_enabled:
        return _ask_decoupled(
            db=db,
            user=user,
            task_id=task_id,
            question=question,
            items=items,
            focus_ids=focus_ids,
            focus_kwargs=focus_kwargs,
            hint=hint,
            block_by_id=block_by_id,
            block_info=block_info,
            debug=body.debug,
        )

    if settings.docwise_stage1_hybrid_retrieval:
        return _ask_hybrid(
            db=db,
            user=user,
            task_id=task_id,
            question=question,
            items=items,
            focus_ids=focus_ids,
            focus_kwargs=focus_kwargs,
            hint=hint,
            block_by_id=block_by_id,
            block_info=block_info,
            debug=body.debug,
        )

    return _ask_fts_legacy(
        db=db,
        user=user,
        task_id=task_id,
        question=question,
        items=items,
        focus_ids=focus_ids,
        focus_kwargs=focus_kwargs,
        hint=hint,
        block_by_id=block_by_id,
        block_info=block_info,
        debug=body.debug,
    )
