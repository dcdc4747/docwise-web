"""解耦重构契约共享类型（v1.1 → `weknora-v2.0`，只追加兼容）。

纯 stdlib dataclass / Enum，不依赖 ORM / FastAPI / pydantic-ai，方便 B/C/D 各自
实现与单测。v1 字段语义见 `docs/contracts/decoupling-v1.md`；v2 增量见
`docs/contracts/weknora-agent-v2.md`。

约定：
- 时间字段统一为 UTC ISO 字符串（`iso_utc` 输出）或 None；
- 未知/推不出的定位字段一律 None，**不编造**；
- 只追加字段（带默认值），不改名/不改语义；破坏性变更升新 `schema_version`。
"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

WEKNORA_CONTRACT_VERSION = "weknora-v2.0"
CONTRACT_VERSION = WEKNORA_CONTRACT_VERSION

# v1 键保持原值（旧默认行为不变）；v2 以追加键提供，v2 生产者显式使用。
SCHEMA_VERSIONS: dict[str, str] = {
    "document": "document.v1",
    "parse_artifact": "parse_artifact.v1",
    "table": "table.v1",
    "evidence": "evidence.v1",
    "retrieval_chunk": "retrieval_chunk.v1",
    "translation": "translation.v1",
    "retrieval_result": "retrieval_result.v1",
    # ---- weknora-agent-v2 追加 ----
    "markdown_doc": "markdown.v2",
    "parse_artifact_v2": "parse_artifact.v2",
    "table_v2": "table.v2",
    "retrieval_chunk_v2": "retrieval_chunk.v2",
    "retrieval_result_v2": "retrieval_result.v2",
    "chunk_generation": "chunk_generation.v2",
    "embedding_cache": "embedding_cache.v2",
    "vision_ingest_job": "vision_ingest_job.v2",
}

EMBEDDING_INPUT_VERSION = "embed-input-v2"
CHUNKER_VERSION_V1 = "chunk-indexer-1.0.0"
CHUNKER_VERSION_V2 = "weknora-chunker-2.0.0"
DEFAULT_GENERATION_V1 = "g1"


class SourceChannel(StrEnum):
    TEXT_LAYER = "text-layer"
    OCR = "ocr"
    ENGINE = "engine"
    TEXT_LAYER_BACKFILL = "text-layer-backfill"
    VISION = "vision"
    DOCLING = "docling"
    MINERU = "mineru"
    LEGACY_TASK_BLOCKS = "legacy-task-blocks"
    DOCX = "docx"


class EvidenceStatus(StrEnum):
    VERIFIED_TEXT = "verified_text"
    VERIFIED_CROSS_MODAL = "verified_cross_modal"
    VISUAL_ONLY = "visual_only"
    OCR_UNVERIFIED = "ocr_unverified"
    CONFLICT = "conflict"
    UNVERIFIED = "unverified"


class ChunkType(StrEnum):
    SECTION = "section"
    PARAGRAPH = "paragraph"
    TABLE = "table"
    TABLE_ROW = "table_row"
    FORMULA = "formula"
    CAPTION = "caption"
    CHILD = "child"


class ChunkLevel(StrEnum):
    DOCUMENT = "document"
    SECTION = "section"
    PARAGRAPH = "paragraph"
    TABLE = "table"
    ROW = "row"
    SENTENCE = "sentence"


class EntityStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETED = "deleted"


class ParseStatus(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    ERROR = "error"


# ---- weknora-agent-v2 枚举（只追加） ----


class StructureNodeType(StrEnum):
    TITLE = "title"
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST = "list"
    LIST_ITEM = "list_item"
    CODE = "code"
    FORMULA = "formula"
    TABLE = "table"
    FIGURE = "figure"
    CAPTION = "caption"
    FOOTNOTE = "footnote"
    REFERENCE = "reference"
    OTHER = "other"


class ProtectedRegionKind(StrEnum):
    CODE = "code"
    FORMULA = "formula"
    LINK = "link"
    TABLE = "table"


class TableRenderFormat(StrEnum):
    GFM = "gfm"
    HTML = "html"


class ChunkGenerationStatus(StrEnum):
    BUILDING = "building"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    FAILED = "failed"


class IndexState(StrEnum):
    FRESH = "fresh"
    STALE = "stale"


class ChunkRevisionAction(StrEnum):
    CREATE = "create"
    EDIT = "edit"
    ROLLBACK = "rollback"
    REBUILD = "rebuild"
    CARRY = "carry"


class VisionJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class VisionErrorCode(StrEnum):
    VISION_DISABLED = "vision_disabled"
    INVALID_REQUEST = "invalid_request"
    ARTIFACT_MISSING = "artifact_missing"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_TIMEOUT = "provider_timeout"
    RATE_LIMITED = "rate_limited"
    PARSE_FAILED = "parse_failed"
    BUDGET_EXCEEDED = "budget_exceeded"
    WORKER_ABANDONED = "worker_abandoned"
    CANCELLED = "cancelled"


SOURCE_CHANNELS = tuple(item.value for item in SourceChannel)
EVIDENCE_STATUSES = tuple(item.value for item in EvidenceStatus)
CHUNK_TYPES = tuple(item.value for item in ChunkType)
CHUNK_LEVELS = tuple(item.value for item in ChunkLevel)
PARSE_STATUSES = tuple(item.value for item in ParseStatus)
STRUCTURE_NODE_TYPES = tuple(item.value for item in StructureNodeType)
PROTECTED_REGION_KINDS = tuple(item.value for item in ProtectedRegionKind)
TABLE_RENDER_FORMATS = tuple(item.value for item in TableRenderFormat)
CHUNK_GENERATION_STATUSES = tuple(item.value for item in ChunkGenerationStatus)
CHUNK_REVISION_ACTIONS = tuple(item.value for item in ChunkRevisionAction)
VISION_JOB_STATUSES = tuple(item.value for item in VisionJobStatus)
VISION_ERROR_CODES = tuple(item.value for item in VisionErrorCode)


def _jsonable(value: Any) -> Any:
    """Enum / dataclass / list / dict → JSON 友好结构（不改变字段名）。"""
    if isinstance(value, StrEnum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {k: _jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


# ---- weknora-agent-v2 共享类型（只追加；字段语义见 weknora-agent-v2.md） ----


@dataclass
class StructureNode:
    """可追溯结构节点（`parse_artifact.v2`）。推不出的定位字段为 None。"""

    node_id: str
    node_type: str = StructureNodeType.PARAGRAPH.value
    level: int = 0
    text: str = ""
    markdown: str = ""
    page: int | None = None
    bbox: list[float] | None = None
    anchor: str = ""
    heading_path: list[str] = field(default_factory=list)
    parent_node_id: str | None = None
    table_key: str | None = None
    evidence_key: str | None = None
    protected_kinds: list[str] = field(default_factory=list)
    char_start: int | None = None
    char_end: int | None = None
    # W4.6 已批 JSON 级可选字段（默认 None，向后兼容；不改 DB schema）
    block_id: str | None = None
    caption_of_node_id: str | None = None
    column: int | None = None
    schema_version: str = SCHEMA_VERSIONS["parse_artifact_v2"]

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class ProtectedRegion:
    """切块保护区（代码/公式/链接/表格）；`[start, end)` 为 Markdown 字符偏移。"""

    kind: str
    region_id: str
    node_id: str
    start: int
    end: int
    text: str = ""
    page: int | None = None
    table_key: str | None = None
    inline: bool = False
    schema_version: str = SCHEMA_VERSIONS["parse_artifact_v2"]

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class MarkdownDoc:
    """结构化 Markdown 文档视图（`markdown.v2`）。"""

    markdown: str = ""
    anchors: list[dict[str, Any]] = field(default_factory=list)
    protected_regions: list[ProtectedRegion] = field(default_factory=list)
    node_count: int = 0
    schema_version: str = SCHEMA_VERSIONS["markdown_doc"]

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class TableCellSpan:
    """Table v2 合并单元格锚点（仅记录跨度 >1 的锚点格）。"""

    section: str = "body"  # "header" | "body"
    row: int = 0
    col: int = 0
    rowspan: int = 1
    colspan: int = 1
    text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class ChunkGeneration:
    """切块代（`chunk_generation.v2`）；同一文档至多一个 active。"""

    document_id: int
    parse_artifact_id: int
    generation: str
    chunker_version: str = CHUNKER_VERSION_V2
    generation_id: int | None = None
    schema_version: str = SCHEMA_VERSIONS["chunk_generation"]
    status: str = ChunkGenerationStatus.BUILDING.value
    parent_generation: str | None = None
    stats: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    created_by: str = "system"
    created_at: str | None = None
    activated_at: str | None = None
    superseded_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


def embedding_model_version(
    model: str, embedding_input_version: str = EMBEDDING_INPUT_VERSION
) -> str:
    """缓存隔离用的模型版本串：`{model}@{embedding_input_version}`。"""
    return f"{model}@{embedding_input_version}"


def embedding_cache_key(model: str, model_version: str, text_sha256: str) -> str:
    """embedding 缓存主键：sha256(model \\x1f model_version \\x1f text_sha256)。"""
    raw = f"{model}\x1f{model_version}\x1f{text_sha256}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class EmbeddingCacheEntry:
    """持久化向量缓存条目（`embedding_cache.v2`）；不存原文/Key。"""

    cache_key: str
    model: str
    model_version: str
    text_sha256: str
    dim: int = 0
    created_at: str | None = None
    last_used_at: str | None = None
    hit_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class VisionRegion:
    """视觉补读请求区域；bbox 为 None 表示整页。"""

    page: int
    bbox: list[float] | None = None
    kind: str = "auto"

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class VisionIngestJob:
    """视觉补读任务（`vision_ingest_job.v2`）。"""

    document_id: int
    user_id: int
    job_id: int | None = None
    parse_artifact_id: int | None = None
    idempotency_key: str | None = None
    schema_version: str = SCHEMA_VERSIONS["vision_ingest_job"]
    status: str = VisionJobStatus.QUEUED.value
    regions: list[VisionRegion] = field(default_factory=list)
    provider: str = "zhipu"
    model: str = "glm-4v-flash"
    attempts: int = 0
    max_attempts: int = 3
    error_code: str | None = None
    error_message: str | None = None
    result: dict[str, Any] | None = None
    lease_until: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


class DecoupleContractError(RuntimeError):
    """v2 契约级错误基类（供服务层抛出、D 路由统一映射为 HTTP）。"""


class ChunkAdminUnavailableError(DecoupleContractError):
    """当前检索后端/开关不提供该管理能力（路由映射 409 not_migrated）。"""


class ChunkMigrationRequiredError(DecoupleContractError):
    """v2 表/列尚未迁移（路由映射 409 not_migrated）。"""


class FeatureDisabledError(DecoupleContractError):
    """功能开关未开启（路由映射 409 feature_disabled / vision_disabled）。"""


class ChunkInvalidRequestError(DecoupleContractError):
    """请求参数非法（路由映射 422）。"""


class ChunkRevisionConflictError(DecoupleContractError):
    """expected_revision 与当前修订不一致（路由映射 409 revision_conflict）。"""


class ChunkGenerationNotFoundError(DecoupleContractError):
    """generation 不存在或不属于当前文档（路由映射 404 / 409 invalid_generation）。"""


@dataclass
class ChunkListPage:
    """GET /api/chunks 分页结果（cursor 不透明：base64url("{ordinal}:{chunk_id}")）。"""

    items: list[RetrievalChunk] = field(default_factory=list)
    next_cursor: str | None = None
    generation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class SourceLocator:
    document_id: int
    parse_artifact_id: int | None = None
    page: int | None = None
    bbox: list[float] | None = None
    block_id: str | None = None
    table_key: str | None = None
    table_number: str | None = None
    char_start: int | None = None
    char_end: int | None = None
    markdown_anchor: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class Document:
    document_id: int
    user_id: int
    filename: str
    legacy_task_id: int | None = None
    source_path: str | None = None
    source_sha256: str | None = None
    mime: str = "application/pdf"
    source_lang: str = "en"
    target_lang: str = "zh"
    page_count: int | None = None
    status: str = "active"
    archived_at: str | None = None
    deleted_at: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class ParseOptions:
    pages: list[int] | None = None
    markdown: bool = True
    tables: bool = True
    ocr: bool = False
    engine: str = "pymupdf"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsePage:
    page: int
    width: float | None = None
    height: float | None = None
    markdown: str | None = None
    blocks: list[dict[str, Any]] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    formulas: list[dict[str, Any]] = field(default_factory=list)
    headings: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ParseArtifact:
    document_id: int
    parser: str
    parser_version: str = ""
    version: int = 1
    is_current: bool = True
    parent_artifact_id: int | None = None
    parse_artifact_id: int | None = None
    schema_version: str = SCHEMA_VERSIONS["parse_artifact"]
    mode: str = "legacy"
    status: str = ParseStatus.OK.value
    page_count: int = 0
    source_sha256: str | None = None
    markdown: str | None = None
    pages: list[ParsePage] = field(default_factory=list)
    structure: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    created_at: str | None = None
    superseded_at: str | None = None
    # ---- weknora-agent-v2 追加 ----
    markdown_doc: dict[str, Any] | None = None
    parser_supports: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class Table:
    document_id: int
    parse_artifact_id: int
    table_key: str
    page: int
    table_uid: int | None = None
    schema_version: str = SCHEMA_VERSIONS["table"]
    table_number: str | None = None
    table_label: str | None = None
    caption: str | None = None
    caption_block_id: str | None = None
    caption_evidence_key: str | None = None
    bbox: list[float] | None = None
    header_rows: list[list[str]] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    raw_text: str | None = None
    markdown: str | None = None
    n_rows: int = 0
    n_cols: int = 0
    source_channel: str = SourceChannel.LEGACY_TASK_BLOCKS.value
    evidence_status: str = EvidenceStatus.UNVERIFIED.value
    quality: dict[str, Any] | None = None
    parent_table_key: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    # ---- weknora-agent-v2 追加（Table v2）----
    has_spans: bool = False
    render_format: str = TableRenderFormat.GFM.value
    gfm_markdown: str | None = None
    html_markdown: str | None = None
    cell_spans: list[dict[str, Any]] = field(default_factory=list)
    header_row_count: int = 0
    caption_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class Evidence:
    document_id: int
    parse_artifact_id: int
    evidence_key: str
    text: str
    evidence_id: int | None = None
    schema_version: str = SCHEMA_VERSIONS["evidence"]
    legacy_block_id: str | None = None
    version: int = 1
    supersedes_id: int | None = None
    page: int | None = None
    block_id: str | None = None
    source_channel: str = SourceChannel.LEGACY_TASK_BLOCKS.value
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

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class RetrievalChunk:
    document_id: int
    parse_artifact_id: int
    chunk_key: str
    text: str
    chunk_id: int | None = None
    schema_version: str = SCHEMA_VERSIONS["retrieval_chunk"]
    chunk_type: str = ChunkType.PARAGRAPH.value
    chunk_level: str = ChunkLevel.PARAGRAPH.value
    parent_chunk_key: str | None = None
    child_chunk_keys: list[str] = field(default_factory=list)
    evidence_key: str | None = None
    evidence_keys: list[str] = field(default_factory=list)
    table_key: str | None = None
    table_number: str | None = None
    ordinal: int = 0
    page: int | None = None
    markdown: str | None = None
    heading_path: list[str] = field(default_factory=list)
    header_context: str | None = None
    table_protected: bool = False
    source_locator: SourceLocator | dict[str, Any] | None = None
    source_channel: str = SourceChannel.LEGACY_TASK_BLOCKS.value
    evidence_status: str = EvidenceStatus.UNVERIFIED.value
    editable: bool = True
    locked: bool = False
    revision: int = 1
    content_hash: str = ""
    index_state: str = "fresh"
    status: str = EntityStatus.ACTIVE.value
    created_at: str | None = None
    updated_at: str | None = None
    # ---- weknora-agent-v2 追加（generation / 保护区 / 表行范围）----
    generation: str = DEFAULT_GENERATION_V1
    chunker_version: str = CHUNKER_VERSION_V1
    logical_key: str | None = None
    node_ids: list[str] = field(default_factory=list)
    protected_kinds: list[str] = field(default_factory=list)
    table_row_start: int | None = None
    table_row_end: int | None = None
    carried_from_generation: str | None = None
    upstream_changed: bool = False
    source_orphaned: bool = False

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class RetrievalChunkRevision:
    chunk_key: str
    revision: int
    action: str
    after_json: dict[str, Any]
    revision_id: int | None = None
    before_json: dict[str, Any] | None = None
    actor: str = "system"
    actor_user_id: int | None = None
    note: str | None = None
    created_at: str | None = None
    # ---- weknora-agent-v2 追加（修订所属代；旧数据为 None）----
    generation: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class TranslationJob:
    document_id: int
    translation_job_id: int | None = None
    legacy_task_id: int | None = None
    schema_version: str = SCHEMA_VERSIONS["translation"]
    tier: str = "fast"
    source_lang: str = "en"
    target_lang: str = "zh"
    engine: str = ""
    status: str = "pending"
    progress: float = 0.0
    error: str | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class TranslationArtifact:
    translation_job_id: int
    document_id: int
    translation_artifact_id: int | None = None
    parse_artifact_id: int | None = None
    translated_path: str | None = None
    dual_path: str | None = None
    translated_markdown: str | None = None
    source_sha256: str | None = None
    created_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class TranslationBinding:
    translation_artifact_id: int
    evidence_key: str
    translated_text: str
    binding_id: int | None = None
    status: str = "ok"
    created_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class RetrievalQuery:
    user_id: int
    query: str
    document_ids: list[int] = field(default_factory=list)
    mode: str = "auto"
    top_k: int = 8
    table_numbers: list[str] = field(default_factory=list)
    chunk_levels: list[str] = field(default_factory=list)
    include_parent: bool = False
    include_markdown: bool = False
    filters: dict[str, Any] = field(default_factory=dict)
    trace: bool = False
    # ---- weknora-agent-v2 追加（父子上下文 / 代选择）----
    max_parent_chars: int = 4000
    generation: str | None = None
    allow_legacy_fallback: bool = True

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class RetrievalHit:
    chunk_key: str
    document_id: int
    text: str
    chunk_id: int | None = None
    legacy_task_id: int | None = None
    evidence_key: str | None = None
    legacy_block_id: str | None = None
    table_key: str | None = None
    table_number: str | None = None
    page: int | None = None
    markdown: str | None = None
    heading_path: list[str] = field(default_factory=list)
    chunk_type: str = ChunkType.PARAGRAPH.value
    chunk_level: str = ChunkLevel.PARAGRAPH.value
    parent_chunk_key: str | None = None
    source_locator: SourceLocator | dict[str, Any] | None = None
    source_channel: str = SourceChannel.LEGACY_TASK_BLOCKS.value
    evidence_status: str = EvidenceStatus.UNVERIFIED.value
    revision: int = 1
    scores: dict[str, float] = field(default_factory=dict)
    ranks: dict[str, int] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    # ---- weknora-agent-v2 追加（代信息 / 父块上下文）----
    generation: str | None = None
    chunker_version: str | None = None
    logical_key: str | None = None
    node_id: str | None = None
    protected_kinds: list[str] = field(default_factory=list)
    parent_text: str | None = None
    parent_heading_path: list[str] = field(default_factory=list)
    parent_page: int | None = None
    parent_truncated: bool = False
    # ---- W4.6 已批只读输出字段（默认 None/空，向后兼容）----
    header_context: str | None = None
    caption: str | None = None
    caption_of_node_id: str | None = None
    evidence_keys: list[str] = field(default_factory=list)
    node_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class RetrievalResult:
    requested: str
    used: str
    degraded: bool = False
    fallback_reason: str | None = None
    stages: list[dict[str, Any]] = field(default_factory=list)
    items: list[RetrievalHit] = field(default_factory=list)
    error: str | None = None
    trace_id: str = ""
    contract_version: str = CONTRACT_VERSION
    schema_version: str = SCHEMA_VERSIONS["retrieval_result_v2"]
    # ---- weknora-agent-v2 追加（代 / 嵌入缓存统计 / 父块展开）----
    generation: str | None = None
    chunker_version: str | None = None
    embedding_cache: dict[str, Any] = field(default_factory=dict)
    context_expanded: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)



@dataclass
class IndexOptions:
    preserve_edits: bool = True
    rebuild_fts: bool = True
    table_protection: bool = True
    header_completion: bool = True
    parent_child: bool = True
    heading_breadcrumbs: bool = True
    extra: dict[str, Any] = field(default_factory=dict)
    # ---- weknora-agent-v2 追加（默认值保持 v1 行为）----
    chunker_version: str = CHUNKER_VERSION_V1
    table_row_group_max_rows: int = 8
    table_row_group_max_chars: int = 600
    protect_spans: bool = False
    embedding_input_version: str = EMBEDDING_INPUT_VERSION
    chunk_size_max: int = 900
    chunk_size_min: int = 120
    overlap_chars: int = 80
    breadcrumb_separator: str = " > "


@dataclass
class EvidenceBuildResult:
    evidence: list[Evidence] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)


@dataclass
class IndexReport:
    created: int = 0
    updated: int = 0
    skipped_locked: int = 0
    skipped_unchanged: int = 0
    errors: list[str] = field(default_factory=list)
    chunks: list[RetrievalChunk] = field(default_factory=list)
    # ---- weknora-agent-v2 追加 ----
    generation: str | None = None
    carried_edits: int = 0
    carried_orphaned: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)
