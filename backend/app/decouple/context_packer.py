"""W4.6 上下文打包（契约 §19.2）：确定性、无模型调用、统一预算。

输入检索命中（`RetrievalHit` 序列）与可选的结构关系解析器，输出 `ContextPack`：
- 优先级 focus → direct → relation（图注/表题/表头/公式）→ parent → neighbor；
- 直接证据优先；父块不重复淹没子块（父文本包含子文本时只补前后缀 delta）；
- 去重（source_id / 规范化文本）；统一字符预算、按句末截断并记录原因；
- 记录被排除项与原因（契约冻结枚举），相同输入恒返回相同结果。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

_SENTENCE_ENDS = "。！？.!?；;"
_EXCLUDED_REASONS = (
    "duplicate_source",
    "duplicate_text",
    "parent_covered_by_child",
    "parent_limit",
    "relation_not_found",
    "relation_limit",
    "budget_exhausted",
    "budget_truncate",
    "source_not_in_task",
    "unknown_source",
)


def _norm_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _source_id_of(hit: Any) -> str:
    if isinstance(hit, dict):
        return str(hit.get("legacy_block_id") or hit.get("chunk_key") or "")
    return str(
        getattr(hit, "legacy_block_id", None)
        or getattr(hit, "chunk_key", "")
        or ""
    )


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _ref_present(kind: str, ref: str, text: str) -> bool:
    token = str(ref or "").strip()
    if not token:
        return True
    escaped = re.escape(token)
    if kind == "table":
        pattern = rf"(?:table|tab\.?|表)\s*{escaped}(?![0-9A-Za-z])"
    elif kind == "figure":
        pattern = rf"(?:figure|fig\.?|图)\s*{escaped}(?![0-9A-Za-z])"
    else:
        pattern = (
            rf"(?:eq\.?|equation|公式|式)\s*[\(（]?\s*{escaped}\s*[\)）]?"
            rf"|[\(（]\s*{escaped}\s*[\)）]"
        )
    return bool(re.search(pattern, text, re.IGNORECASE))


def missing_explicit_refs(
    query_analysis: dict[str, Any], texts: Sequence[str]
) -> list[str]:
    """表/图/公式被问题明确点名但上下文里找不到对应标记时，返回缺失标签列表。

    纯函数、确定性；标签形如 ``table:1`` / ``figure:4`` / ``formula:11``。
    """
    joined = "\n".join(str(item or "") for item in texts)
    missing: list[str] = []
    for kind, key in (
        ("table", "table_refs"),
        ("figure", "figure_refs"),
        ("formula", "formula_refs"),
    ):
        for ref in (query_analysis or {}).get(key) or []:
            token = str(ref or "").strip()
            if not token:
                continue
            if not _ref_present(kind, token, joined):
                missing.append(f"{kind}:{token}")
    return missing


def duplicate_candidate_count(hits: Sequence[Any]) -> int:
    """候选命中里重复文本的多余条数（去重后可腾出的名额）。"""
    counts: dict[str, int] = {}
    for hit in hits or []:
        text = _norm_text(_get(hit, "text", ""))
        if not text:
            continue
        counts[text] = counts.get(text, 0) + 1
    return sum(count - 1 for count in counts.values() if count > 1)


def truncate_at_sentence(text: str, max_chars: int) -> tuple[str, bool]:
    """按句末边界截断（保头）；返回 (截断后文本, 是否截断)。"""
    raw = str(text or "")
    if max_chars <= 0:
        return "", bool(raw)
    if len(raw) <= max_chars:
        return raw, False
    window = raw[:max_chars]
    floor = max(1, int(max_chars * 0.4))
    best = -1
    for idx in range(len(window) - 1, floor - 1, -1):
        if window[idx] in _SENTENCE_ENDS:
            best = idx
            break
    cut = best + 1 if best >= 0 else max_chars
    kept = raw[:cut].rstrip()
    if not kept:
        kept = window.rstrip() or window
    return kept, True


@dataclass
class ContextBlock:
    source_id: str
    text: str
    role: str
    relation: str | None = None
    priority: int = 1
    chars: int = 0
    original_chars: int = 0
    truncated: bool = False
    reasons: list[str] = field(default_factory=list)
    chunk_key: str | None = None
    page: int | None = None
    chunk_type: str | None = None

    def __post_init__(self) -> None:
        if not self.chars:
            self.chars = len(self.text or "")
        if not self.original_chars:
            self.original_chars = max(len(self.text or ""), self.chars)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "text": self.text,
            "role": self.role,
            "relation": self.relation,
            "priority": self.priority,
            "chars": self.chars,
            "original_chars": self.original_chars,
            "truncated": self.truncated,
            "reasons": list(self.reasons),
            "chunk_key": self.chunk_key,
            "page": self.page,
            "chunk_type": self.chunk_type,
        }


@dataclass
class ContextPack:
    blocks: list[ContextBlock] = field(default_factory=list)
    excluded: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    source_ids: list[str] = field(default_factory=list)

    def items(self) -> list[tuple[str, str]]:
        return [(block.source_id, block.text) for block in self.blocks]

    def text_by_source(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for block in self.blocks:
            out.setdefault(block.source_id, block.text)
        return out

    def labeled_context(self) -> str:
        return "\n\n".join(f"[{block.source_id}] {block.text}" for block in self.blocks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "blocks": [block.to_dict() for block in self.blocks],
            "excluded": [dict(item) for item in self.excluded],
            "stats": dict(self.stats),
            "source_ids": list(self.source_ids),
        }


class RelationResolver(Protocol):
    def table_caption(
        self, table_key: str | None, hit: Any
    ) -> list[dict[str, Any]]: ...

    def table_header(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]: ...

    def figure_caption(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]: ...

    def formula(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]: ...

    def neighbor(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]: ...


class NullRelationResolver:
    """默认空解析器：没有显式关系就不补（绝不编造）。"""

    def table_caption(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]:
        return []

    def table_header(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]:
        return []

    def figure_caption(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        return []

    def formula(self, hit: Any, query_analysis: dict[str, Any]) -> list[dict[str, Any]]:
        return []

    def neighbor(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        return []


class DictRelationResolver:
    """测试/外部预置数据的解析器：按 table_key / page / block_id 提供候选块。"""

    def __init__(
        self,
        *,
        table_captions: dict[str, list[dict[str, Any]]] | None = None,
        table_headers: dict[str, list[dict[str, Any]]] | None = None,
        figure_captions: dict[int, list[dict[str, Any]]] | None = None,
        formulas: dict[int, list[dict[str, Any]]] | None = None,
        neighbors: dict[str, list[dict[str, Any]]] | None = None,
    ) -> None:
        self._table_captions = table_captions or {}
        self._table_headers = table_headers or {}
        self._figure_captions = figure_captions or {}
        self._formulas = formulas or {}
        self._neighbors = neighbors or {}

    def table_caption(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]:
        return list(self._table_captions.get(str(table_key or ""), []))

    def table_header(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]:
        return list(self._table_headers.get(str(table_key or ""), []))

    def figure_caption(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        page = _get(hit, "page", None)
        if not isinstance(page, int):
            return []
        figure_wanted = bool(query_analysis.get("figure_refs")) or (
            query_analysis.get("intent") == "figure"
        )
        if not figure_wanted:
            return []
        return list(self._figure_captions.get(page, []))

    def formula(self, hit: Any, query_analysis: dict[str, Any]) -> list[dict[str, Any]]:
        page = _get(hit, "page", None)
        if not isinstance(page, int):
            return []
        kinds = list(_get(hit, "protected_kinds", None) or [])
        if "formula" not in kinds and query_analysis.get("intent") != "formula":
            return []
        return list(self._formulas.get(page, []))

    def neighbor(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        if not query_analysis.get("is_continuation"):
            return []
        block_id = _get(hit, "legacy_block_id", None) or ""
        return list(self._neighbors.get(str(block_id), []))


class DbRelationResolver:
    """从当前 ParseArtifact 的 `structure.nodes` 推导显式关系（只读；失败返回空）。

    确定性回退（C-W4.6-2 对齐）：
    - figure_caption：同页 caption 文本显式匹配 figure_refs
      （即使 caption_of_node_id=null），按编号过滤，不取同页第一个；
      无编号且多候选保持 unknown；
    - table_caption：节点 caption.table_key 缺失时回退 ParsedTable/EvidenceItem；
    - neighbor：node_id 索引 + legacy_block_id 空时经 evidence_key→EvidenceItem 回退；
    - 关系候选 source_id 经 Evidence legacy_block_id 映射
      （新解析路径对齐 task_blocks）。
    """

    _FIG_REF_IN_TEXT_RE = re.compile(
        r"(?:图|figure|fig\.?)\s*([0-9]+(?:[.\-][0-9]+)*)", re.IGNORECASE
    )

    def __init__(self, db: Any, document_id: int | None) -> None:
        self._db = db
        self._document_id = document_id
        self._loaded = False
        self._artifact_id: int | None = None
        self._nodes: list[dict[str, Any]] = []
        self._node_index_by_id: dict[str, int] = {}
        self._index_by_block: dict[str, int] = {}
        self._index_by_source: dict[str, int] = {}
        self._legacy_by_block: dict[str, str] = {}
        self._source_by_evidence: dict[str, str] = {}
        self._captions_by_table: dict[str, list[dict[str, Any]]] = {}
        self._captions_by_page: dict[int, list[dict[str, Any]]] = {}
        self._formulas_by_page: dict[int, list[dict[str, Any]]] = {}
        self._table_fallback_cache: dict[str, list[dict[str, Any]]] = {}

    def _resolve_source_id(self, node: dict[str, Any]) -> str:
        block_id = str(node.get("block_id") or "").strip()
        evidence_key = str(node.get("evidence_key") or "").strip()
        if block_id and block_id in self._legacy_by_block:
            return self._legacy_by_block[block_id]
        if evidence_key and evidence_key in self._source_by_evidence:
            return self._source_by_evidence[evidence_key]
        return block_id or str(node.get("node_id") or "")

    @staticmethod
    def _fig_refs_in_text(text: str) -> set[str]:
        out: set[str] = set()
        for raw in DbRelationResolver._FIG_REF_IN_TEXT_RE.findall(str(text or "")):
            token = str(raw or "").strip().lower()
            if token:
                out.add(token)
        return out

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if self._db is None or self._document_id is None:
            return
        try:
            from sqlalchemy import select

            from .. import models

            row = self._db.scalar(
                select(models.ParseArtifact)
                .where(
                    models.ParseArtifact.document_id == int(self._document_id),
                    models.ParseArtifact.is_current.is_(True),
                )
                .order_by(models.ParseArtifact.version.desc())
            )
            if row is None:
                return
            self._artifact_id = int(row.parse_artifact_id)
            structure = row.structure if isinstance(row.structure, dict) else {}
            nodes = structure.get("nodes")
            if not isinstance(nodes, list):
                md = row.markdown_doc if isinstance(row.markdown_doc, dict) else {}
                nodes = md.get("nodes") if isinstance(md.get("nodes"), list) else []
            self._nodes = [n for n in nodes if isinstance(n, dict)]
            ev_rows = self._db.execute(
                select(
                    models.EvidenceItem.evidence_key,
                    models.EvidenceItem.legacy_block_id,
                    models.EvidenceItem.block_id,
                ).where(
                    models.EvidenceItem.document_id == int(self._document_id),
                    models.EvidenceItem.parse_artifact_id == self._artifact_id,
                )
            ).all()
            for ev_key, legacy_id, block_id in ev_rows:
                mapped = str(legacy_id or block_id or "").strip()
                if ev_key and mapped:
                    self._source_by_evidence[str(ev_key)] = mapped
                if block_id and mapped:
                    self._legacy_by_block[str(block_id)] = mapped
            node_by_id = {
                str(n.get("node_id")): n for n in self._nodes if n.get("node_id")
            }
            for index, node in enumerate(self._nodes):
                node_id = str(node.get("node_id") or "")
                block_id = str(node.get("block_id") or "")
                source_id = self._resolve_source_id(node)
                if node_id:
                    self._node_index_by_id.setdefault(node_id, index)
                if block_id:
                    self._index_by_block.setdefault(block_id, index)
                if source_id:
                    self._index_by_source.setdefault(source_id, index)
                node_type = str(node.get("node_type") or "")
                text = str(node.get("text") or node.get("markdown") or "").strip()
                if not text:
                    continue
                entry = {
                    "source_id": source_id or block_id or node_id,
                    "text": text,
                    "page": node.get("page"),
                    "chunk_key": None,
                }
                page = node.get("page")
                if node_type == "caption":
                    table_key = str(node.get("table_key") or "").strip()
                    if table_key:
                        self._captions_by_table.setdefault(table_key, []).append(
                            {**entry, "relation": "table_caption"}
                        )
                    target = str(node.get("caption_of_node_id") or "").strip()
                    target_node = node_by_id.get(target) if target else None
                    figure_bound = bool(
                        target_node
                        and str(target_node.get("node_type") or "") == "figure"
                    )
                    if isinstance(page, int):
                        self._captions_by_page.setdefault(page, []).append(
                            {
                                **entry,
                                "relation": "figure_caption",
                                "caption_of_node_id": target or None,
                                "figure_bound": figure_bound,
                            }
                        )
                elif node_type == "formula" and isinstance(page, int):
                    self._formulas_by_page.setdefault(page, []).append(
                        {
                            **entry,
                            "relation": "formula",
                            "heading_path": list(node.get("heading_path") or []),
                        }
                    )
        except Exception:  # noqa: BLE001 - 关系查询失败按无关系处理
            self._nodes = []

    def table_caption(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]:
        self._load()
        key = str(table_key or "").strip()
        if not key:
            return []
        nodes = self._captions_by_table.get(key) or []
        if nodes:
            return list(nodes)[:1]
        if key in self._table_fallback_cache:
            return list(self._table_fallback_cache[key])
        result = self._table_caption_fallback(key, hit)
        self._table_fallback_cache[key] = result
        return list(result)

    def _table_caption_fallback(
        self, table_key: str, hit: Any
    ) -> list[dict[str, Any]]:
        if (
            self._db is None
            or self._document_id is None
            or self._artifact_id is None
        ):
            return []
        try:
            from sqlalchemy import select

            from .. import models

            table = self._db.scalar(
                select(models.ParsedTable).where(
                    models.ParsedTable.document_id == int(self._document_id),
                    models.ParsedTable.parse_artifact_id == int(self._artifact_id),
                    models.ParsedTable.table_key == table_key,
                )
            )
            if table is None:
                return []
            caption = str(table.caption or table.caption_text or "").strip()
            if not caption:
                return []
            source_id = ""
            caption_block_id = str(table.caption_block_id or "").strip()
            if caption_block_id:
                source_id = self._legacy_by_block.get(
                    caption_block_id, caption_block_id
                )
            if not source_id:
                caption_ev = str(table.caption_evidence_key or "").strip()
                if caption_ev:
                    source_id = self._source_by_evidence.get(caption_ev, "")
            if not source_id:
                return []
            return [
                {
                    "source_id": source_id,
                    "text": caption,
                    "page": table.page or _get(hit, "page", None),
                    "relation": "table_caption",
                }
            ]
        except Exception:  # noqa: BLE001 - 回退失败按无关系处理
            return []

    def table_header(self, table_key: str | None, hit: Any) -> list[dict[str, Any]]:
        # 表头补充需绑定到真实块来源；无独立表头块时返回空（不伪造 source_id）
        return []

    def figure_caption(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        self._load()
        page = _get(hit, "page", None)
        if not isinstance(page, int):
            return []
        figure_refs = [
            str(x).strip().lower()
            for x in (query_analysis.get("figure_refs") or [])
            if str(x).strip()
        ]
        intent_fig = query_analysis.get("intent") == "figure"
        if not figure_refs and not intent_fig:
            return []
        cands = list(self._captions_by_page.get(page, []))
        if not cands:
            return []
        if figure_refs:
            matched = [
                c
                for c in cands
                if self._fig_refs_in_text(c.get("text") or "")
                & set(figure_refs)
            ]
            if matched:
                return matched[:1]
            bound = [c for c in cands if c.get("figure_bound")]
            if len(bound) == 1 and not self._fig_refs_in_text(
                bound[0].get("text") or ""
            ):
                return bound[:1]
            return []
        bound = [c for c in cands if c.get("figure_bound")]
        if len(bound) == 1:
            return bound[:1]
        return []

    def formula(self, hit: Any, query_analysis: dict[str, Any]) -> list[dict[str, Any]]:
        self._load()
        page = _get(hit, "page", None)
        if not isinstance(page, int):
            return []
        kinds = list(_get(hit, "protected_kinds", None) or [])
        if "formula" not in kinds and query_analysis.get("intent") != "formula":
            return []
        hit_hp = [str(x) for x in (_get(hit, "heading_path", None) or []) if str(x)]
        cands = list(self._formulas_by_page.get(page, []))
        same = [c for c in cands if list(c.get("heading_path") or []) == hit_hp]
        return same[:2]

    def neighbor(
        self, hit: Any, query_analysis: dict[str, Any]
    ) -> list[dict[str, Any]]:
        self._load()
        if not query_analysis.get("is_continuation"):
            return []
        index: int | None = None
        node_id = str(_get(hit, "node_id", None) or "").strip()
        block_id = str(_get(hit, "legacy_block_id", None) or "").strip()
        ev_key = str(_get(hit, "evidence_key", None) or "").strip()
        if node_id and node_id in self._node_index_by_id:
            index = self._node_index_by_id[node_id]
        elif block_id and block_id in self._index_by_block:
            index = self._index_by_block[block_id]
        elif block_id and block_id in self._index_by_source:
            index = self._index_by_source[block_id]
        elif ev_key and ev_key in self._source_by_evidence:
            mapped = self._source_by_evidence[ev_key]
            if mapped in self._index_by_block:
                index = self._index_by_block[mapped]
            elif mapped in self._index_by_source:
                index = self._index_by_source[mapped]
        if index is None:
            return []
        node = self._nodes[index]
        out: list[dict[str, Any]] = []
        for offset in (-1, 1):
            pos = index + offset
            if pos < 0 or pos >= len(self._nodes):
                continue
            other = self._nodes[pos]
            if other.get("page") != node.get("page"):
                continue
            if other.get("heading_path") != node.get("heading_path"):
                continue
            text = str(other.get("text") or other.get("markdown") or "").strip()
            if not text:
                continue
            sid = self._resolve_source_id(other)
            if not sid:
                continue
            out.append(
                {
                    "source_id": sid,
                    "text": text,
                    "page": other.get("page"),
                    "relation": "neighbor",
                }
            )
        return out


class ContextPacker:
    """契约 §19.2：确定性上下文打包器。"""

    def pack(
        self,
        *,
        question: str,
        hits: Sequence[Any],
        query_analysis: dict[str, Any],
        relation_resolver: RelationResolver | None = None,
        focus_block_ids: Sequence[str] = (),
        focus_texts: dict[str, str] | None = None,
        direct_texts: dict[str, str] | None = None,
        known_source_ids: set[str] | None = None,
        budget_chars: int = 12000,
        max_item_chars: int = 4000,
        max_relations: int = 6,
        max_parents: int = 4,
    ) -> ContextPack:
        budget = max(0, int(budget_chars))
        item_cap = max(1, int(max_item_chars))
        relation_cap = max(0, int(max_relations))
        parent_cap = max(0, int(max_parents))
        resolver = relation_resolver or NullRelationResolver()
        focus_ids = {str(item) for item in (focus_block_ids or []) if str(item)}
        focus_map = {
            str(k): str(v)
            for k, v in (focus_texts or {}).items()
            if str(k) and str(v or "").strip()
        }

        blocks: list[ContextBlock] = []
        excluded: list[dict[str, Any]] = []
        seen_sids: set[str] = set()
        seen_texts: set[str] = set()
        used = 0
        counts = {
            "n_focus": 0,
            "n_direct": 0,
            "n_relation": 0,
            "n_parent": 0,
            "n_neighbor": 0,
            "n_dedup": 0,
            "n_truncated": 0,
        }

        def _exclude(source_id: str, reason: str, detail: str | None = None) -> None:
            entry: dict[str, Any] = {
                "source_id": str(source_id or ""),
                "reason": reason,
            }
            if detail:
                entry["detail"] = detail
            excluded.append(entry)

        def _add(
            *,
            source_id: str,
            text: str,
            role: str,
            priority: int,
            relation: str | None = None,
            reasons: list[str] | None = None,
            chunk_key: str | None = None,
            page: int | None = None,
            chunk_type: str | None = None,
        ) -> bool:
            nonlocal used
            sid = str(source_id or "").strip()
            raw = str(text or "")
            if not sid or not raw.strip():
                return False
            if known_source_ids is not None and sid not in known_source_ids:
                _exclude(sid, "unknown_source")
                return False
            if sid in seen_sids:
                _exclude(sid, "duplicate_source")
                counts["n_dedup"] += 1
                return False
            norm = _norm_text(raw)
            if norm in seen_texts:
                _exclude(sid, "duplicate_text")
                counts["n_dedup"] += 1
                return False
            remaining = budget - used
            if remaining <= 0:
                _exclude(sid, "budget_exhausted")
                return False
            cap = min(item_cap, remaining)
            original_chars = len(raw)
            truncated = False
            kept = raw.strip()
            reason_list = list(reasons or [])
            if len(kept) > cap:
                kept, truncated = truncate_at_sentence(kept, cap)
                if not kept:
                    _exclude(sid, "budget_exhausted")
                    return False
                truncated = True
                if "budget_truncate" not in reason_list:
                    reason_list.append("budget_truncate")
                counts["n_truncated"] += 1
            block = ContextBlock(
                source_id=sid,
                text=kept,
                role=role,
                relation=relation,
                priority=priority,
                chars=len(kept),
                original_chars=original_chars,
                truncated=truncated,
                reasons=reason_list,
                chunk_key=chunk_key,
                page=page if isinstance(page, int) else None,
                chunk_type=chunk_type,
            )
            blocks.append(block)
            seen_sids.add(sid)
            seen_texts.add(norm)
            used += len(kept)
            count_key = f"n_{role}"
            if count_key in counts:
                counts[count_key] += 1
            return True

        # 1) focus 锚点优先
        if focus_map:
            for sid, text in focus_map.items():
                _add(
                    source_id=sid,
                    text=text,
                    role="focus",
                    priority=0,
                    reasons=["focus_anchor"],
                )

        # 2) 直接证据（按检索顺序）
        direct_hits: list[Any] = []
        for hit in hits or []:
            sid = _source_id_of(hit)
            if not sid:
                continue
            if direct_texts is not None and sid in direct_texts:
                text = str(direct_texts.get(sid) or "")
            else:
                text = str(_get(hit, "text", None) or _get(hit, "markdown", None) or "")
            chunk_type = str(_get(hit, "chunk_type", None) or "")
            header_context = str(_get(hit, "header_context", None) or "").strip()
            if (
                header_context
                and chunk_type in ("table", "table_row")
                and header_context not in text
            ):
                text = f"{header_context}\n{text}"
            role = "focus" if sid in focus_ids else "direct"
            priority = 0 if role == "focus" else 1
            if _add(
                source_id=sid,
                text=text,
                role=role,
                priority=priority,
                chunk_key=str(_get(hit, "chunk_key", None) or "") or None,
                page=_get(hit, "page", None),
                chunk_type=_get(hit, "chunk_type", None),
            ):
                direct_hits.append(hit)

        # 3) 显式关系补充（图注/表题/表头/公式）
        relations_added = 0
        relation_seen: set[tuple[str, str]] = set()
        for hit in direct_hits:
            if relation_cap <= 0:
                break
            candidates: list[tuple[str, list[dict[str, Any]]]] = []
            table_key = _get(hit, "table_key", None)
            if table_key:
                candidates.append(
                    ("table_caption", resolver.table_caption(table_key, hit))
                )
                candidates.append(
                    ("table_header", resolver.table_header(table_key, hit))
                )
            candidates.append(
                ("figure_caption", resolver.figure_caption(hit, query_analysis))
            )
            candidates.append(("formula", resolver.formula(hit, query_analysis)))
            for relation_name, items in candidates:
                for item in items or []:
                    if not isinstance(item, dict):
                        continue
                    sid = str(item.get("source_id") or "").strip()
                    text = str(item.get("text") or "").strip()
                    if not sid or not text:
                        continue
                    rel = str(item.get("relation") or relation_name)
                    key = (sid, rel)
                    if key in relation_seen:
                        continue
                    relation_seen.add(key)
                    if relations_added >= relation_cap:
                        _exclude(sid, "relation_limit", detail=rel)
                        continue
                    if _add(
                        source_id=sid,
                        text=text,
                        role="relation",
                        priority=2,
                        relation=rel,
                        reasons=[f"relation:{rel}"],
                        page=item.get("page", _get(hit, "page", None)),
                        chunk_key=item.get("chunk_key"),
                    ):
                        relations_added += 1

        # 4) 父块上下文（同 parent 只入 1 次；包含子文本时只补 delta）
        parents_added = 0
        seen_parents: set[str] = set()
        for hit in direct_hits:
            parent_text = str(_get(hit, "parent_text", None) or "").strip()
            if not parent_text:
                continue
            parent_key = str(
                _get(hit, "parent_chunk_key", None)
                or f"parent:{_source_id_of(hit)}"
            )
            if parent_key in seen_parents:
                continue
            seen_parents.add(parent_key)
            if parents_added >= parent_cap:
                _exclude(parent_key, "parent_limit")
                continue
            child_text = str(_get(hit, "text", None) or "").strip()
            delta = parent_text
            reasons = ["parent_context"]
            if child_text and child_text in parent_text:
                pos = parent_text.find(child_text)
                before = parent_text[:pos].strip()
                after = parent_text[pos + len(child_text) :].strip()
                delta = "\n".join(part for part in (before, after) if part).strip()
                if not delta:
                    _exclude(parent_key, "parent_covered_by_child")
                    continue
                reasons = ["parent_delta"]
            if _add(
                source_id=parent_key,
                text=delta,
                role="parent",
                priority=3,
                reasons=reasons,
                page=_get(hit, "parent_page", None) or _get(hit, "page", None),
            ):
                parents_added += 1

        # 5) 必要邻居（仅续问线索）
        if query_analysis.get("is_continuation"):
            neighbor_added = 0
            for hit in direct_hits:
                if neighbor_added >= relation_cap:
                    break
                for item in resolver.neighbor(hit, query_analysis) or []:
                    if not isinstance(item, dict):
                        continue
                    sid = str(item.get("source_id") or "").strip()
                    text = str(item.get("text") or "").strip()
                    if not sid or not text:
                        continue
                    if _add(
                        source_id=sid,
                        text=text,
                        role="neighbor",
                        priority=4,
                        relation="neighbor",
                        reasons=["relation:neighbor"],
                        page=item.get("page"),
                        chunk_key=item.get("chunk_key"),
                    ):
                        neighbor_added += 1

        stats = {
            "budget_chars": budget,
            "used_chars": used,
            "n_blocks": len(blocks),
            **counts,
            "n_excluded": len(excluded),
        }
        source_ids = [block.source_id for block in blocks]
        return ContextPack(
            blocks=blocks,
            excluded=excluded,
            stats=stats,
            source_ids=source_ids,
        )
