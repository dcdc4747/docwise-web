"""解耦重构 v1（decoupling-v1.0）共享边界包。

只放**协议/共享类型**；实现分别在：
- parsers/：C（Parser → ParseArtifact）
- evidence_builder.py / indexer.py：B（Evidence / RetrievalChunk）
- translation.py：D（Translation 旁路）
- adapters/：D（legacy/API/Agent 适配）
契约见 docs/contracts/decoupling-v1.md。
"""

from .contracts import (
    CHUNK_LEVELS,
    CHUNK_TYPES,
    CONTRACT_VERSION,
    EVIDENCE_STATUSES,
    PARSE_STATUSES,
    SCHEMA_VERSIONS,
    SOURCE_CHANNELS,
    ChunkLevel,
    ChunkType,
    Document,
    EntityStatus,
    Evidence,
    EvidenceBuildResult,
    EvidenceStatus,
    IndexOptions,
    IndexReport,
    ParseArtifact,
    ParseOptions,
    ParsePage,
    ParseStatus,
    RetrievalChunk,
    RetrievalChunkRevision,
    RetrievalHit,
    RetrievalQuery,
    RetrievalResult,
    SourceChannel,
    SourceLocator,
    Table,
    TranslationArtifact,
    TranslationBinding,
    TranslationJob,
)

__all__ = [
    "CHUNK_LEVELS",
    "CHUNK_TYPES",
    "CONTRACT_VERSION",
    "EVIDENCE_STATUSES",
    "PARSE_STATUSES",
    "SCHEMA_VERSIONS",
    "SOURCE_CHANNELS",
    "ChunkLevel",
    "ChunkType",
    "Document",
    "EntityStatus",
    "Evidence",
    "EvidenceBuildResult",
    "EvidenceStatus",
    "IndexOptions",
    "IndexReport",
    "ParseArtifact",
    "ParseOptions",
    "ParsePage",
    "ParseStatus",
    "RetrievalChunk",
    "RetrievalChunkRevision",
    "RetrievalHit",
    "RetrievalQuery",
    "RetrievalResult",
    "SourceChannel",
    "SourceLocator",
    "Table",
    "TranslationArtifact",
    "TranslationBinding",
    "TranslationJob",
]
