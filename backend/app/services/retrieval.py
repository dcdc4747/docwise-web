"""混合检索服务（阶段1 B2）：FTS5 + Dense(bge-m3) + RRF + Rerank(bge-reranker-v2-m3)。

契约见 ``docs/stage1/stage1_contract.md`` §3。入口：

    retrieve(db, *, user_id, task_id, query, limit=None, requested="auto")
        -> RetrievalResult

作用域：按 ``user_id`` 收口（join tasks 校验归属），排除回收站（``deleted_at`` 非空）
与归档（``archived_at`` 非空）；只在本篇 ``task_id`` 内检索。

降级矩阵：
- 开关关闭 / ``requested="fts"`` → FTS5-only（``used="fts"``，``degraded=False``）；
- embedding 失败 → FTS5-only（``used="fts"``，``degraded=True``，
  ``fallback_reason="embedding_*"``）；
- rerank 失败 → 回退 RRF 顺序（``used="hybrid_rrf"``，``degraded=True``，
  ``fallback_reason="rerank_*"``）；
- 任何内部异常都收敛为 FTS5 降级，不向上抛栈。

候选文本口径与阶段0 0.5 一致：``combined = text + "\\n" + translated``
（空值跳过）；rerank 单块截断 ≤ ``RERANK_DOC_MAX_CHARS``（1200）字符。
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..engine import is_native_pair
from ..models import Task, TaskBlock
from . import embeddings
from .evidence_coverage import normalize_table_id, parse_table_caption
from .search import fts_hits_for_task

logger = logging.getLogger(__name__)

_PAGE_RE = re.compile(r"^p(\d+)_b\d+$")
RERANK_DOC_MAX_CHARS = 1200
MAX_LIMIT = 20
DEFAULT_LIMIT = 8
_HAS_TRASH = hasattr(Task, "deleted_at")
_CLOCK = time.perf_counter


@dataclass
class Candidate:
    """内部候选结构（不进公共响应；公共响应只给 block_id 引用）。"""

    task_id: int
    block_id: str
    page: int | None
    text: str
    translated: str
    source_channel: str
    scores: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    # 表格绑定元数据（内部使用；不进 to_dict/public 响应）
    table_id: str | None = None
    table_label: str = ""
    table_caption: str = ""
    table_header: str = ""
    is_table_body: bool = False
    is_table_caption: bool = False

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "block_id": self.block_id,
            "page": self.page,
            "text": self.text,
            "translated": self.translated,
            "source_channel": self.source_channel,
            "scores": dict(self.scores),
            "ranks": dict(self.ranks),
            "flags": list(self.flags),
        }


@dataclass
class RetrievalResult:
    """检索结果（``used ∈ {hybrid_rerank, hybrid_rrf, fts}``）。"""

    requested: str
    used: str
    degraded: bool
    fallback_reason: str | None
    stages: list[dict]
    items: list[Candidate]
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "requested": self.requested,
            "used": self.used,
            "degraded": self.degraded,
            "fallback_reason": self.fallback_reason,
            "stages": [dict(stage) for stage in self.stages],
            "items": [item.to_dict() for item in self.items],
            "error": self.error,
        }

    def public_dict(self) -> dict:
        """对外（``POST /ask`` 的 ``retrieval`` 字段）形状：不暴露内部原始分。"""
        return {
            "requested": self.requested,
            "used": self.used,
            "degraded": self.degraded,
            "fallback_reason": self.fallback_reason,
            "stages": [dict(stage) for stage in self.stages],
            "error": self.error,
        }


@dataclass
class _Block:
    task_id: int
    block_id: str
    text: str
    translated: str
    combined: str
    layout: dict | None


# ---- 纯函数工具 ----

def page_of(block_id: str) -> int | None:
    """``p{0 起页序}_b{n}`` → 人读页码（1 起）；解析不出返回 ``None``。"""
    match = _PAGE_RE.match(block_id or "")
    if not match:
        return None
    return int(match.group(1)) + 1


def combined_text(text: str | None, translated: str | None) -> str:
    """嵌入 / 重排用组合文本：``text + "\\n" + translated``（空值跳过）。"""
    raw = (text or "").strip()
    tr = (translated or "").strip()
    return (raw + ("\n" + tr if tr else "")).strip()


def source_channel_of(layout: dict | None, task: Task) -> str:
    """按契约 §1.4 推导来源渠道（不落库）。"""
    if isinstance(layout, dict):
        source = layout.get("source")
        if isinstance(source, str) and source.strip():
            return source.strip()
    if (task.text_source or "").strip().lower() == "ocr":
        return "ocr"
    if is_native_pair(task.source_lang, task.target_lang):
        return "text-layer"
    return "engine"


def rrf_fuse(
    rank_lists: Sequence[Sequence[str]], k: int = 60
) -> dict[str, float]:
    """RRF 融合：``score(d) = Σ 1 / (k + rank_i(d))``（rank 从 1 起）。"""
    scores: dict[str, float] = {}
    for ranked in rank_lists:
        for pos, block_id in enumerate(ranked, start=1):
            scores[block_id] = scores.get(block_id, 0.0) + 1.0 / (k + pos)
    return scores


def _dedup(block_ids: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for block_id in block_ids:
        if block_id not in seen:
            seen.add(block_id)
            out.append(block_id)
    return out


_TABLE_QUERY_RE = re.compile(
    r"(?:\btable\b|\btab\.?\b|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def requested_table_ids(query: str | None) -> set[str]:
    """从问题中抽取表号（Table E.5 / Tab. 2 / 表 1）→ {"E.5"}。"""
    out: set[str] = set()
    for match in _TABLE_QUERY_RE.finditer(query or ""):
        table_id = normalize_table_id(match.group(1))
        if table_id:
            out.add(table_id)
    return out


def _table_meta_of(block: _Block) -> dict:
    """读取块的表格绑定：表体来自 layout.table_id；表题从文字识别。"""
    layout = block.layout if isinstance(block.layout, dict) else {}
    raw_id = layout.get("table_id")
    if raw_id:
        table_id = normalize_table_id(str(raw_id))
        return {
            "table_id": table_id,
            "table_label": str(layout.get("table_label") or f"Table {table_id}"),
            "table_caption": str(layout.get("table_caption") or ""),
            "table_header": str(layout.get("table_header") or ""),
            "is_table_body": True,
            "is_table_caption": False,
        }
    for value in (block.text, block.translated):
        parsed = parse_table_caption(value)
        if parsed:
            table_id, caption = parsed
            return {
                "table_id": table_id,
                "table_label": f"Table {table_id}",
                "table_caption": caption[:300],
                "table_header": "",
                "is_table_body": False,
                "is_table_caption": True,
            }
    return {
        "table_id": None,
        "table_label": "",
        "table_caption": "",
        "table_header": "",
        "is_table_body": False,
        "is_table_caption": False,
    }


def _rerank_text(block: _Block, meta: dict) -> str:
    """重排文本：表体前置表号/表题/表头，帮助模型/重排区分同页多表。"""
    if meta.get("table_id") and meta.get("is_table_body"):
        prefix = f"[{meta['table_label']} 表体]"
        if meta.get("table_caption"):
            prefix += f" {meta['table_caption']}"
        if meta.get("table_header"):
            prefix += f" 表头: {meta['table_header']}"
        return (prefix + "\n" + block.combined).strip()[:RERANK_DOC_MAX_CHARS]
    return block.combined[:RERANK_DOC_MAX_CHARS]


def _top_n() -> int:
    try:
        value = int(settings.docwise_stage1_hybrid_top_n or DEFAULT_LIMIT)
    except (TypeError, ValueError):
        value = DEFAULT_LIMIT
    return max(1, min(value, MAX_LIMIT))


def _rrf_k() -> int:
    try:
        value = int(settings.docwise_stage1_hybrid_rrf_k or 60)
    except (TypeError, ValueError):
        value = 60
    return max(1, value)


def _ms(started: float) -> float:
    return round((_CLOCK() - started) * 1000.0, 2)


def _stage(name: str, *, ok: bool, n_in: int, n_out: int, started: float) -> dict:
    return {
        "name": name,
        "ok": ok,
        "n_in": int(n_in),
        "n_out": int(n_out),
        "ms": _ms(started),
    }


def _load_owned_task(db: Session, *, user_id: int, task_id: int) -> Task | None:
    """本人 + 未删除 + 未归档的任务；不满足返回 ``None``（不泄露存在性）。"""
    conditions = [Task.id == task_id, Task.user_id == user_id]
    if _HAS_TRASH:
        conditions.append(Task.deleted_at.is_(None))
    conditions.append(Task.archived_at.is_(None))
    return db.scalar(select(Task).where(*conditions))


def _load_blocks(db: Session, task_id: int) -> dict[str, _Block]:
    rows = db.scalars(
        select(TaskBlock).where(TaskBlock.task_id == task_id).order_by(TaskBlock.id)
    ).all()
    blocks: dict[str, _Block] = {}
    for row in rows:
        combined = combined_text(row.text, row.translated)
        if not combined:
            continue
        blocks[row.block_id] = _Block(
            task_id=task_id,
            block_id=row.block_id,
            text=row.text or "",
            translated=row.translated or "",
            combined=combined,
            layout=row.layout,
        )
    return blocks


def _empty_fts(requested: str, started: float) -> RetrievalResult:
    return RetrievalResult(
        requested=requested,
        used="fts",
        degraded=False,
        fallback_reason=None,
        stages=[_stage("fts", ok=True, n_in=0, n_out=0, started=started)],
        items=[],
        error=None,
    )


def retrieve(
    db: Session,
    *,
    user_id: int,
    task_id: int,
    query: str,
    limit: int | None = None,
    requested: str = "auto",
) -> RetrievalResult:
    """任务内混合检索（详见模块文档与契约 §3）。"""
    requested = (requested or "auto").strip().lower()
    if requested not in {"auto", "hybrid", "fts"}:
        raise ValueError("requested 只能是 auto / hybrid / fts")

    top_n = _top_n()
    if limit is None:
        limit = top_n
    limit = max(1, min(int(limit), MAX_LIMIT))
    query_text = (query or "").strip()

    fts_only = requested == "fts" or not settings.docwise_stage1_hybrid_retrieval
    fts_limit = limit if fts_only else top_n

    started = _CLOCK()
    task = _load_owned_task(db, user_id=user_id, task_id=task_id)
    if task is None or not query_text:
        return _empty_fts(requested, started)

    # ---- 1. FTS5 阶段（词法口径与 ask._fts_search 一致） ----
    t0 = _CLOCK()
    try:
        fts_hits = fts_hits_for_task(
            db,
            user_id=user_id,
            task_id=task_id,
            query=query_text,
            limit=fts_limit,
        )
        fts_ok = True
    except Exception:  # noqa: BLE001 - 检索失败不阻断问答
        logger.warning("FTS5 阶段异常（按无命中处理）", exc_info=False)
        fts_hits = []
        fts_ok = False
    stages: list[dict] = [
        _stage("fts", ok=fts_ok, n_in=0, n_out=len(fts_hits), started=t0)
    ]

    blocks = _load_blocks(db, task_id)
    requested_tables = requested_table_ids(query_text)
    block_meta = {bid: _table_meta_of(block) for bid, block in blocks.items()}
    matching_table_ids = [
        bid
        for bid, meta in block_meta.items()
        if requested_tables and meta.get("table_id") in requested_tables
    ]
    table_scope_active = bool(requested_tables and matching_table_ids)

    def allowed_by_table(block_id: str) -> bool:
        if not table_scope_active:
            return True
        table_id = block_meta.get(block_id, {}).get("table_id")
        return table_id is None or table_id in requested_tables

    candidates: dict[str, Candidate] = {}

    def candidate_of(block_id: str) -> Candidate:
        cand = candidates.get(block_id)
        if cand is None:
            block = blocks[block_id]
            meta = block_meta.get(block_id) or _table_meta_of(block)
            cand = Candidate(
                task_id=task_id,
                block_id=block.block_id,
                page=page_of(block.block_id),
                text=block.text,
                translated=block.translated,
                source_channel=source_channel_of(block.layout, task),
                table_id=meta.get("table_id"),
                table_label=str(meta.get("table_label") or ""),
                table_caption=str(meta.get("table_caption") or ""),
                table_header=str(meta.get("table_header") or ""),
                is_table_body=bool(meta.get("is_table_body")),
                is_table_caption=bool(meta.get("is_table_caption")),
            )
            if cand.is_table_body:
                cand.flags.append("table_body")
            if cand.is_table_caption:
                cand.flags.append("table_caption")
            candidates[block_id] = cand
        return cand

    fts_order: list[str] = []
    for rank, hit in enumerate(fts_hits, start=1):
        block_id = hit["block_id"]
        if block_id not in blocks or block_id in candidates:
            continue
        cand = candidate_of(block_id)
        cand.scores["fts"] = float(hit.get("score", 0.0))
        cand.ranks["fts"] = rank
        fts_order.append(block_id)

    if table_scope_active:
        fts_order = [bid for bid in fts_order if allowed_by_table(bid)]
        for bid in matching_table_ids:
            candidate_of(bid)
        fts_order = _dedup(matching_table_ids + fts_order)

    if fts_only:
        return RetrievalResult(
            requested=requested,
            used="fts",
            degraded=False,
            fallback_reason=None,
            stages=stages,
            items=[candidates[bid] for bid in fts_order[:limit]],
            error=None,
        )

    # ---- 2. Dense 阶段（bge-m3 余弦；失败 → FTS-only 降级） ----
    t0 = _CLOCK()
    dense_order: list[str] = []
    dense_ok = True
    dense_reason: str | None = None
    try:
        if blocks:
            all_ids = list(blocks.keys())
            inputs = [query_text] + [blocks[bid].combined for bid in all_ids]
            vectors = embeddings.embed_texts(inputs)
            if len(vectors) != len(inputs):
                raise embeddings.ProviderCallError(
                    "embedding_unavailable", "嵌入返回数量不符"
                )
            q_vec = embeddings.l2_normalize(vectors[0])
            scored: list[tuple[str, float]] = []
            for bid, raw_vec in zip(all_ids, vectors[1:]):
                vec = embeddings.l2_normalize(raw_vec)
                if len(vec) != len(q_vec):
                    raise embeddings.ProviderCallError(
                        "embedding_unavailable", "嵌入向量维度不一致"
                    )
                score = sum(x * y for x, y in zip(q_vec, vec))
                scored.append((bid, float(score)))
            scored.sort(key=lambda item: (-item[1], task_id, item[0]))
            if table_scope_active:
                scored = [item for item in scored if allowed_by_table(item[0])]
            dense_order = [bid for bid, _ in scored[:top_n]]
            for rank, (bid, score) in enumerate(scored[:top_n], start=1):
                cand = candidate_of(bid)
                cand.scores["dense"] = float(score)
                cand.ranks["dense"] = rank
    except embeddings.ProviderCallError as exc:
        dense_ok = False
        dense_reason = exc.code
    except Exception:  # noqa: BLE001 - 内部异常收敛为不可用
        logger.warning("Dense 阶段异常（降级 FTS-only）", exc_info=False)
        dense_ok = False
        dense_reason = "embedding_unavailable"
    stages.append(
        _stage(
            "dense",
            ok=dense_ok,
            n_in=len(blocks),
            n_out=len(dense_order),
            started=t0,
        )
    )

    if not dense_ok:
        reason = dense_reason or "embedding_unavailable"
        return RetrievalResult(
            requested=requested,
            used="fts",
            degraded=True,
            fallback_reason=reason,
            stages=stages,
            items=[candidates[bid] for bid in fts_order[:limit]],
            error=reason,
        )

    # ---- 3. RRF 阶段（k=60；融合 FTS top_n 与 Dense top_n） ----
    t0 = _CLOCK()
    fusion = rrf_fuse([fts_order, dense_order], k=_rrf_k())
    union_ids = _dedup(fts_order + dense_order)
    if table_scope_active:
        union_ids = _dedup(
            matching_table_ids + [bid for bid in union_ids if allowed_by_table(bid)]
        )
    rrf_order = sorted(
        union_ids, key=lambda bid: (-fusion.get(bid, 0.0), task_id, bid)
    )
    if table_scope_active:
        rrf_order = _dedup(
            matching_table_ids
            + [bid for bid in rrf_order if bid not in matching_table_ids]
        )
    for rank, bid in enumerate(rrf_order, start=1):
        cand = candidate_of(bid)
        cand.scores["rrf"] = float(fusion.get(bid, 0.0))
        cand.ranks["rrf"] = rank
    stages.append(
        _stage(
            "rrf",
            ok=True,
            n_in=len(union_ids),
            n_out=min(limit, len(rrf_order)),
            started=t0,
        )
    )

    # ---- 4. Rerank 阶段（union 去重 ≤2*top_n；失败 → RRF 顺序） ----
    t0 = _CLOCK()
    rerank_ok = True
    rerank_reason: str | None = None
    final_ids: list[str] = []
    if union_ids:
        docs = [
            _rerank_text(blocks[bid], block_meta.get(bid, {}))
            for bid in union_ids
        ]
        try:
            scores = embeddings.rerank(query_text, docs)
            if len(scores) != len(docs):
                raise embeddings.ProviderCallError(
                    "rerank_unavailable", "重排返回数量不符"
                )
        except embeddings.ProviderCallError as exc:
            rerank_ok = False
            rerank_reason = exc.code
        except Exception:  # noqa: BLE001 - 内部异常收敛为不可用
            logger.warning("Rerank 阶段异常（回退 RRF 顺序）", exc_info=False)
            rerank_ok = False
            rerank_reason = "rerank_unavailable"
        else:
            score_map = {
                bid: float(score) for bid, score in zip(union_ids, scores)
            }
            rerank_order = sorted(
                union_ids, key=lambda bid: (-score_map[bid], task_id, bid)
            )
            for rank, bid in enumerate(rerank_order, start=1):
                cand = candidate_of(bid)
                cand.scores["rerank"] = score_map[bid]
                cand.ranks["rerank"] = rank
            if table_scope_active:
                final_ids = _dedup(
                    matching_table_ids
                    + [bid for bid in rerank_order if bid not in matching_table_ids]
                )[:limit]
            else:
                final_ids = rerank_order[:limit]

    if union_ids and not rerank_ok:
        reason = rerank_reason or "rerank_unavailable"
        stages.append(
            _stage("rerank", ok=False, n_in=len(union_ids), n_out=0, started=t0)
        )
        return RetrievalResult(
            requested=requested,
            used="hybrid_rrf",
            degraded=True,
            fallback_reason=reason,
            stages=stages,
            items=[candidates[bid] for bid in rrf_order[:limit]],
            error=reason,
        )

    stages.append(
        _stage(
            "rerank",
            ok=True,
            n_in=len(union_ids),
            n_out=len(final_ids),
            started=t0,
        )
    )
    return RetrievalResult(
        requested=requested,
        used="hybrid_rerank",
        degraded=False,
        fallback_reason=None,
        stages=stages,
        items=[candidates[bid] for bid in final_ids],
        error=None,
    )
