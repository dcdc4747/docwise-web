"""C 组 W3-C1：C1 结构化解析 / C2 视觉补读 → `EvidenceDraft`。

边界（契约 §6 / §10）：
- 只产出**草稿对象**（`EvidenceDraft` / `Table`），不写任何数据库表（不写
  `task_blocks` / `evidence_items` / `tables` / `parse_artifacts`），不依赖翻译结果；
- C1（`ParseArtifact` + `Table`）→ 文本/表题/表格 `EvidenceDraft`：来源与状态如实
  映射（文字层 `unverified`、OCR `ocr_unverified`）；**永不**把解析文本标成
  `visual_only` / `verified_*`；表体/表题带 `table_key`/`table_number`/`header_rows`
  （续表表头沿 `parent_table_key` 继承根表，不编造）；
- C2（视觉补读结果）→ 视觉 `EvidenceDraft`（`source_channel="vision"`，
  `evidence_status` 只允许 `visual_only` / `verified_cross_modal` / `conflict`；
  未通过交叉核验的 `verified_cross_modal` 降级为 `visual_only`）；视觉返回结构化
  表格时可另产出 `visual_only` / `conflict` 的 `Table` 草稿（永不自动 verified）；
- 视觉失败/不可用（`disabled` / `unavailable` / `budget_exceeded` / `timeout` /
  `rate_limited` / `invalid_response` / `no_region` / `invalid_request` / 空结果）
  → 如实降级：`degraded=True`、`failure_state="visual_unavailable"`、`drafts=[]`、
  `table=None`，不伪造任何证据，不阻塞文本链路。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from ...services import structured_parser as sp
from ...services import vision_read as vr
from ..contracts import (
    SCHEMA_VERSIONS,
    SOURCE_CHANNELS,
    EntityStatus,
    Evidence,
    EvidenceStatus,
    ParseArtifact,
    SourceChannel,
    SourceLocator,
    Table,
)
from . import markdown_builder, table_extractor

_VISION_EVIDENCE_STATUSES = ("visual_only", "verified_cross_modal", "conflict")


def _jsonable(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {k: _jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _cell_str(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _tget(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _iso_now() -> str:
    from .stage1_adapter import iso_now

    return iso_now()


@dataclass
class EvidenceDraft:
    """契约 `Evidence` 字段 + 少量草稿专用字段（`draft_kind` / `vision` 等）。"""

    document_id: int
    parse_artifact_id: int
    evidence_key: str
    text: str
    schema_version: str = SCHEMA_VERSIONS["evidence"]
    legacy_block_id: str | None = None
    version: int = 1
    supersedes_id: int | None = None
    page: int | None = None
    block_id: str | None = None
    source_channel: str = SourceChannel.TEXT_LAYER.value
    evidence_status: str = EvidenceStatus.UNVERIFIED.value
    translated_text: str | None = None
    table_key: str | None = None
    table_number: str | None = None
    parent_evidence_key: str | None = None
    heading_path: list[str] = field(default_factory=list)
    source_locator: SourceLocator | dict[str, Any] | None = None
    ordinal: int = 0
    status: str = EntityStatus.ACTIVE.value
    created_at: str | None = None
    updated_at: str | None = None
    # ---- 草稿专用（不写进 Evidence 表；供调用方/B 消费）----
    draft_kind: str = "text"  # text | table_caption | table | vision
    block_type: str | None = None
    table_label: str | None = None
    header_rows: list[list[str]] = field(default_factory=list)
    parent_table_key: str | None = None
    vision: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)

    def to_evidence(self) -> Evidence:
        """转成契约 `Evidence` 对象（只保留契约字段，不写库）。"""
        locator = self.source_locator
        if isinstance(locator, SourceLocator):
            locator = locator.to_dict()
        return Evidence(
            document_id=self.document_id,
            parse_artifact_id=self.parse_artifact_id,
            evidence_key=self.evidence_key,
            text=self.text,
            schema_version=self.schema_version,
            legacy_block_id=self.legacy_block_id,
            version=self.version,
            supersedes_id=self.supersedes_id,
            page=self.page,
            block_id=self.block_id,
            source_channel=self.source_channel,
            evidence_status=self.evidence_status,
            translated_text=self.translated_text,
            table_key=self.table_key,
            table_number=self.table_number,
            parent_evidence_key=self.parent_evidence_key,
            heading_path=list(self.heading_path),
            source_locator=locator,
            ordinal=self.ordinal,
            status=self.status,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )


@dataclass
class VisionDraftResult:
    """视觉补读 → 草稿的批次结果（失败/不可用时如实降级、无草稿）。"""

    drafts: list[EvidenceDraft] = field(default_factory=list)
    table: Table | None = None
    degraded: bool = False
    failure_state: str | None = None
    status: str = ""
    warnings: list[str] = field(default_factory=list)
    vision: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


def _default_channel(artifact: ParseArtifact) -> str:
    mode = str(artifact.mode or "")
    parser = str(artifact.parser or "")
    if mode == "ocr" or parser == "ocr":
        return SourceChannel.OCR.value
    if parser == "docling":
        return SourceChannel.DOCLING.value
    if parser == "mineru":
        return SourceChannel.MINERU.value
    return SourceChannel.TEXT_LAYER.value


def _parsed_status(channel: str) -> str:
    if channel == SourceChannel.OCR.value:
        return EvidenceStatus.OCR_UNVERIFIED.value
    return EvidenceStatus.UNVERIFIED.value


def drafts_from_artifact(
    artifact: ParseArtifact,
    *,
    parse_artifact_id: int | None = None,
    tables: list[Table] | list[dict[str, Any]] | None = None,
) -> list[EvidenceDraft]:
    """C1：`ParseArtifact` + `Table` → 文本/表题/表格 `EvidenceDraft` 列表。

    - 不写库、不依赖翻译；解析失败（`unavailable`/`error`）返回 `[]`；
    - `evidence_key`/`ordinal` 口径与 B 的 `EvidenceBuilder` 对齐
      （`ev:{doc}:{block_id}`，无 block_id 用 `ev:{doc}:p{page}:{ordinal}`）；
    - 表格草稿的 `header_rows` 为**有效表头**（续表沿 `parent_table_key` 继承根表；
      无表头保持 `[]`，不编造）；`parent_evidence_key` 优先指向表题证据，其次续表
      根表证据，再次当前章节标题证据；
    - 解析文本状态只有 `unverified` / `ocr_unverified`，**不会**出现
      `visual_only` / `verified_*` / `conflict`。
    """
    pid = (
        parse_artifact_id
        if parse_artifact_id is not None
        else artifact.parse_artifact_id
    )
    pid = int(pid or 0)
    status = str(artifact.status or "")
    if status in ("unavailable", "error"):
        return []
    table_list: list[Any] = (
        list(tables)
        if tables is not None
        else table_extractor.extract_tables(artifact, parse_artifact_id=pid)
    )
    tables_by_key: dict[str, Any] = {}
    caption_to_table: dict[str, Any] = {}
    for table in table_list:
        key = str(_tget(table, "table_key") or "").strip()
        if key:
            tables_by_key[key] = table
        cap_id = str(_tget(table, "caption_block_id") or "").strip()
        if cap_id and cap_id not in caption_to_table:
            caption_to_table[cap_id] = table

    default_channel = _default_channel(artifact)
    blocks: list[dict[str, Any]] = []
    for page in artifact.pages:
        page_no = int(page.page or 1)
        for block in page.blocks:
            text = str(block.get("text") or "")
            if not text.strip():
                continue
            block_id = str(block.get("block_id") or "").strip() or None
            blocks.append(
                {
                    "page": page_no,
                    "block": block,
                    "text": text,
                    "block_id": block_id,
                }
            )
    if not blocks:
        return []

    used_keys: set[str] = set()
    for ordinal, item in enumerate(blocks, start=1):
        item["ordinal"] = ordinal
        block_id = item["block_id"]
        if block_id:
            key = f"ev:{artifact.document_id}:{block_id}"
        else:
            key = f"ev:{artifact.document_id}:p{item['page']}:{ordinal}"
        if key in used_keys:
            key = f"{key}:{ordinal}"
        used_keys.add(key)
        item["evidence_key"] = key

    by_block_id = {
        item["block_id"]: item for item in blocks if item["block_id"]
    }
    now = _iso_now()
    heading_stack: list[tuple[int, str]] = []
    drafts: list[EvidenceDraft] = []

    for item in blocks:
        block = item["block"]
        page_no = item["page"]
        block_id = item["block_id"]
        evidence_key = item["evidence_key"]
        text = item["text"]
        block_type = str(block.get("block_type") or "body")
        channel = str(block.get("source_channel") or default_channel)
        if channel not in SOURCE_CHANNELS:
            channel = default_channel
        if channel == SourceChannel.VISION.value:
            # 解析产物不冒充视觉来源
            channel = default_channel

        table_key = str(block.get("table_key") or "").strip() or None
        table_number = block.get("table_number")
        table_obj = tables_by_key.get(table_key) if table_key else None
        caption_table = (
            caption_to_table.get(block_id) if block_id and not table_obj else None
        )
        if caption_table is not None:
            table_obj = caption_table
            table_key = str(_tget(table_obj, "table_key") or "") or table_key
            table_number = _tget(table_obj, "table_number") or table_number
        if table_obj is not None:
            table_key = str(_tget(table_obj, "table_key") or "") or table_key
            table_number = _tget(table_obj, "table_number") or table_number

        header_rows: list[list[str]] = []
        table_label = block.get("table_label")
        parent_table_key = block.get("parent_table_key")
        if table_obj is not None:
            if block_type == "table":
                header_rows = table_extractor.resolve_header_rows(
                    table_obj, tables_by_key
                )
            table_label = _tget(table_obj, "table_label") or table_label
            parent_table_key = (
                _tget(table_obj, "parent_table_key") or parent_table_key
            )
        elif block_type == "table":
            header_rows = [
                [_cell_str(c) for c in row]
                for row in (block.get("header_rows") or [])
                if isinstance(row, (list, tuple))
            ]

        # 标题栈（与 B 的 EvidenceBuilder 口径一致：title=0 级，heading 用 level）
        heading_parent: str | None = None
        if block_type in ("title", "heading"):
            if block_type == "title":
                level = 0
            else:
                raw_level = block.get("level")
                try:
                    level = int(raw_level) if raw_level is not None else 0
                except (TypeError, ValueError):
                    level = 0
                if level <= 0:
                    level = markdown_builder.heading_level(text, "heading")
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_parent = heading_stack[-1][1] if heading_stack else None
            heading_stack.append((level, evidence_key))
        else:
            heading_parent = heading_stack[-1][1] if heading_stack else None

        parent_key = heading_parent
        if block_type == "table":
            caption_key = None
            if table_obj is not None:
                cap_block_id = str(
                    _tget(table_obj, "caption_block_id") or ""
                ).strip()
                cap_item = by_block_id.get(cap_block_id) if cap_block_id else None
                if cap_item is not None:
                    caption_key = cap_item["evidence_key"]
            parent_table_key_str = str(parent_table_key or "").strip()
            parent_table_item = (
                by_block_id.get(parent_table_key_str)
                if parent_table_key_str
                else None
            )
            if parent_table_item is not None:
                parent_table_evidence = parent_table_item["evidence_key"]
            elif parent_table_key_str:
                # 父表 key 形如 tbl:{doc}:{number}，对应表块 block_id 可能不同
                parent_table_evidence = None
                for other in blocks:
                    other_block = other["block"]
                    if (
                        str(other_block.get("block_type") or "") == "table"
                        and str(other_block.get("table_key") or "")
                        == parent_table_key_str
                    ):
                        parent_table_evidence = other["evidence_key"]
                        break
            else:
                parent_table_evidence = None
            parent_key = caption_key or parent_table_evidence or heading_parent

        if block_type == "table":
            draft_kind = "table"
        elif block_type == "caption" and table_key:
            draft_kind = "table_caption"
        else:
            draft_kind = "text"

        locator = SourceLocator(
            document_id=artifact.document_id,
            parse_artifact_id=pid,
            page=page_no,
            bbox=block.get("bbox"),
            block_id=block_id,
            table_key=table_key,
            table_number=table_number,
            markdown_anchor=block.get("markdown_anchor"),
        )
        heading_path = [
            str(x) for x in (block.get("heading_path") or []) if str(x).strip()
        ]
        drafts.append(
            EvidenceDraft(
                document_id=artifact.document_id,
                parse_artifact_id=pid,
                evidence_key=evidence_key,
                text=text,
                legacy_block_id=block_id,
                page=page_no,
                block_id=block_id,
                source_channel=channel,
                evidence_status=_parsed_status(channel),
                translated_text=None,
                table_key=table_key,
                table_number=table_number,
                parent_evidence_key=parent_key,
                heading_path=heading_path,
                source_locator=locator,
                ordinal=item["ordinal"],
                status=EntityStatus.ACTIVE.value,
                created_at=now,
                updated_at=now,
                draft_kind=draft_kind,
                block_type=block_type,
                table_label=table_label,
                header_rows=header_rows,
                parent_table_key=parent_table_key,
                vision=None,
            )
        )
    return drafts


def artifact_text_layer(artifact: ParseArtifact, page: int) -> str:
    """取 ParseArtifact 某页的文字层文本（用于视觉交叉核验）。

    - OCR 产物整篇返回空串（不把 OCR 当原文升级为 `verified_cross_modal`）；
    - 跳过 `source_channel="ocr"` 的块；
    - 不读翻译、不读旧 `task_blocks`。
    """
    if str(artifact.mode or "") == "ocr":
        return ""
    texts: list[str] = []
    for p in artifact.pages:
        if int(p.page or 0) != int(page):
            continue
        for block in p.blocks:
            if block.get("source_channel") == SourceChannel.OCR.value:
                continue
            text = str(block.get("text") or "").strip()
            if text:
                texts.append(text)
    return "\n".join(texts)


def _degraded_vision(
    *, status: str, warnings: list[str]
) -> VisionDraftResult:
    return VisionDraftResult(
        drafts=[],
        table=None,
        degraded=True,
        failure_state="visual_unavailable",
        status=status,
        warnings=warnings,
        vision=None,
    )


def vision_drafts_from_result(
    result: dict[str, Any] | None,
    *,
    document_id: int,
    parse_artifact_id: int,
    page: int | None = None,
    ordinal: int = 0,
    block_id: str | None = None,
    table_key: str | None = None,
    table_number: str | None = None,
    table_label: str | None = None,
    heading_path: list[str] | None = None,
    bbox: list[float] | None = None,
) -> VisionDraftResult:
    """C2：视觉补读结果 → 视觉 `EvidenceDraft`（+ 可选视觉 `Table` 草稿）。

    失败/不可用/空结果一律返回降级结果（`degraded=True`、`visual_unavailable`、
    无草稿、无表），不伪造证据；成功时 `evidence_status` 只可能是
    `visual_only` / `verified_cross_modal` / `conflict`（未交叉核验的
    `verified_cross_modal` 降级为 `visual_only`）。
    """
    if not isinstance(result, dict):
        return _degraded_vision(
            status="unavailable",
            warnings=["视觉补读未返回有效结果，未生成视觉证据（不伪造）"],
        )
    status = str(result.get("status") or "unavailable")
    if status != "ok":
        error = str(result.get("error") or "视觉补读不可用")
        return _degraded_vision(
            status=status,
            warnings=[
                f"视觉补读不可用（{status}）：{error}；未生成视觉证据（不伪造）"
            ],
        )
    text = str(result.get("text") or "").strip()
    if not text:
        return _degraded_vision(
            status=status,
            warnings=["视觉补读结果为空，未生成视觉证据（不伪造）"],
        )
    try:
        page_no = int(result.get("page") or page or 1)
    except (TypeError, ValueError):
        page_no = int(page or 1)
    checks = result.get("checks") if isinstance(result.get("checks"), dict) else {}
    warnings: list[str] = []
    ev_status = str(result.get("evidence_status") or "visual_only")
    if ev_status == "verified_cross_modal" and not checks.get("cross_verified"):
        ev_status = "visual_only"
        warnings.append("视觉结果未通过交叉核验，已降级为 visual_only")
    if ev_status not in _VISION_EVIDENCE_STATUSES:
        ev_status = "visual_only"
    if ev_status == "conflict":
        warnings.append("视觉结果存在冲突（conflict），已如实标注，不伪造证据")

    result_bbox = result.get("bbox") if isinstance(result.get("bbox"), list) else bbox
    structured = (
        result.get("structured")
        if isinstance(result.get("structured"), dict)
        else None
    )
    header_rows: list[list[str]] = []
    table: Table | None = None
    tkey = table_key
    tlabel = table_label
    if structured and isinstance(structured.get("rows"), list):
        raw_rows = [
            [_cell_str(c) for c in row]
            for row in structured["rows"]
            if isinstance(row, (list, tuple))
        ]
        raw_rows = [row for row in raw_rows if any(c for c in row)]
        raw_header = structured.get("header_rows")
        explicit_header: list[list[str]] = []
        if isinstance(raw_header, list):
            explicit_header = [
                [_cell_str(c) for c in row]
                for row in raw_header
                if isinstance(row, (list, tuple))
            ]
            explicit_header = [r for r in explicit_header if any(c for c in r)]
        if explicit_header:
            header_rows = explicit_header
            rows = raw_rows
            # 模型常把表头也放进 rows：去掉与显式表头重复的起始行
            if rows[: len(header_rows)] == header_rows:
                rows = rows[len(header_rows) :]
            elif rows and rows[0] == header_rows[-1]:
                rows = rows[1:]
        elif raw_rows:
            header_rows, rows = sp.detect_table_header_rows(raw_rows)
        else:
            header_rows, rows = [], []
        if rows or header_rows:
            n_cols = max([len(r) for r in header_rows + rows] or [0])
            if n_cols > 0:
                header_rows = [
                    r + [""] * (n_cols - len(r)) for r in header_rows
                ]
                rows = [r + [""] * (n_cols - len(r)) for r in rows]
                if not tkey:
                    tkey = f"tbl:{document_id}:p{page_no}:v{max(1, ordinal)}"
                if not tlabel and table_number:
                    tlabel = f"Table {table_number}"
                quality = sp.table_quality(header_rows, rows)
                table = Table(
                    document_id=document_id,
                    parse_artifact_id=int(parse_artifact_id or 0),
                    table_key=tkey,
                    page=page_no,
                    table_number=table_number,
                    table_label=tlabel,
                    caption=None,
                    caption_block_id=None,
                    bbox=result_bbox,
                    header_rows=header_rows,
                    rows=rows,
                    raw_text=None,
                    markdown=sp.table_markdown_from_rows(header_rows, rows),
                    n_rows=len(rows),
                    n_cols=n_cols,
                    source_channel=SourceChannel.VISION.value,
                    evidence_status=(
                        EvidenceStatus.CONFLICT.value
                        if ev_status == EvidenceStatus.CONFLICT.value
                        else EvidenceStatus.VISUAL_ONLY.value
                    ),
                    quality=quality,
                    parent_table_key=None,
                )

    bid = str(block_id or "").strip() or f"p{page_no - 1}_v{max(1, ordinal)}"
    evidence_key = f"ev:{document_id}:{bid}"
    draft_table_key = table.table_key if table is not None else table_key
    draft_header_rows = table.header_rows if table is not None else header_rows
    vision_meta: dict[str, Any] = {
        "model": str(result.get("model") or ""),
        "cached": bool(result.get("cached")),
        "status": status,
        "evidence_status": ev_status,
        "checks": checks or None,
        "bbox": result_bbox,
        "structured": structured,
    }
    locator = SourceLocator(
        document_id=document_id,
        parse_artifact_id=int(parse_artifact_id or 0),
        page=page_no,
        bbox=result_bbox,
        block_id=bid,
        table_key=draft_table_key,
        table_number=table_number,
        markdown_anchor=None,
    )
    draft = EvidenceDraft(
        document_id=document_id,
        parse_artifact_id=int(parse_artifact_id or 0),
        evidence_key=evidence_key,
        text=text,
        legacy_block_id=bid,
        page=page_no,
        block_id=bid,
        source_channel=SourceChannel.VISION.value,
        evidence_status=ev_status,
        translated_text=None,
        table_key=draft_table_key,
        table_number=table_number,
        parent_evidence_key=None,
        heading_path=[str(x) for x in (heading_path or []) if str(x).strip()],
        source_locator=locator,
        ordinal=ordinal,
        status=EntityStatus.ACTIVE.value,
        created_at=_iso_now(),
        updated_at=_iso_now(),
        draft_kind="vision",
        block_type="vision",
        table_label=table.table_label if table is not None else table_label,
        header_rows=[list(r) for r in draft_header_rows],
        parent_table_key=None,
        vision=vision_meta,
    )
    return VisionDraftResult(
        drafts=[draft],
        table=table,
        degraded=False,
        failure_state=None,
        status=status,
        warnings=warnings,
        vision=vision_meta,
    )


def read_vision_drafts(
    artifact: ParseArtifact,
    *,
    source_path: str | None,
    page: int,
    bbox: list[float] | None,
    question: str,
    reason: str | None = None,
    parse_artifact_id: int | None = None,
    ordinal: int = 0,
    block_id: str | None = None,
    table_key: str | None = None,
    table_number: str | None = None,
    table_label: str | None = None,
    heading_path: list[str] | None = None,
) -> VisionDraftResult:
    """C2 解耦入口：按 ParseArtifact + 源文件做单区域视觉补读并转草稿。

    走 `vision_read.read_region_for_document`（不读/不写 `task_blocks`，无 Task 行
    也可用），保留 C2 的开关/预算/缓存；`text_layer` 取自 ParseArtifact（OCR 产物
    为空串，不升级为 cross_modal）；失败/不可用如实降级为 `visual_unavailable`。
    """
    pid = (
        parse_artifact_id
        if parse_artifact_id is not None
        else artifact.parse_artifact_id
    )
    text_layer = artifact_text_layer(artifact, page)
    result = vr.read_region_for_document(
        document_id=artifact.document_id,
        source_path=source_path,
        page=page,
        bbox=bbox,
        question=question,
        reason=reason,
        text_layer=text_layer,
    )
    return vision_drafts_from_result(
        result,
        document_id=artifact.document_id,
        parse_artifact_id=int(pid or 0),
        page=page,
        ordinal=ordinal,
        block_id=block_id,
        table_key=table_key,
        table_number=table_number,
        table_label=table_label,
        heading_path=heading_path,
        bbox=bbox,
    )


__all__ = [
    "EvidenceDraft",
    "VisionDraftResult",
    "artifact_text_layer",
    "drafts_from_artifact",
    "read_vision_drafts",
    "vision_drafts_from_result",
]
