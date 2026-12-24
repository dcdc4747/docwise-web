"""解耦重构契约 v1 的共享类型（`decoupling-v1.0`）。

纯 stdlib dataclass / Enum，不依赖 ORM / FastAPI / pydantic-ai，方便 B/C/D 各自
实现与单测。字段语义见 `docs/contracts/decoupling-v1.md`。

约定：
- 时间字段统一为 UTC ISO 字符串（`iso_utc` 输出）或 None；
- 未知/推不出的定位字段一律 None，**不编造**；
- 只追加字段，不改名/不改语义；破坏性变更升 `v2`。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

CONTRACT_VERSION = "decoupling-v1.1"

SCHEMA_VERSIONS: dict[str, str] = {
    "document": "document.v1",
    "parse_artifact": "parse_artifact.v1",
    "table": "table.v1",
    "evidence": "evidence.v1",
    "retrieval_chunk": "retrieval_chunk.v1",
    "translation": "translation.v1",
    "retrieval_result": "retrieval_result.v1",
}


class SourceChannel(StrEnum):
    TEXT_LAYER = "text-layer"
    OCR = "ocr"
    ENGINE = "engine"
    TEXT_LAYER_BACKFILL = "text-layer-backfill"
    VISION = "vision"
    DOCLING = "docling"
    MINERU = "mineru"
    LEGACY_TASK_BLOCKS = "legacy-task-blocks"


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


SOURCE_CHANNELS = tuple(item.value for item in SourceChannel)
EVIDENCE_STATUSES = tuple(item.value for item in EvidenceStatus)
CHUNK_TYPES = tuple(item.value for item in ChunkType)
CHUNK_LEVELS = tuple(item.value for item in ChunkLevel)
PARSE_STATUSES = tuple(item.value for item in ParseStatus)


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
    schema_version: str = SCHEMA_VERSIONS["retrieval_result"]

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

    def to_dict(self) -> dict[str, Any]:
        return _jsonable(self)
