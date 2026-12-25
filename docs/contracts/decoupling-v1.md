# 解耦重构契约 v1.1（decoupling-v1）

- **契约版本**：`decoupling-v1.1`（文件路径：`docs/contracts/decoupling-v1.md`）
- **冻结日期**：2026-12-25（v1.0 波次0；v1.1 记录负责人 §13 拍板）
- **基线**：`stage1-implementation` @ `2d6c641`
- **集成分支**：`refactor/decouple-integration`
- **契约管理者**：A（总集成与调度）；B/C/D 只能提变更提案，不能自行改本文件
- **变更流程**：提案写 `docs/decoupling/proposals/<组>-to-A-<日期>.md` → A 裁决 → 升版本号（v1.1、v1.2…）→ A 通知并更新代码类型/测试；口头/聊天不算数

---

## 0. 目标、范围与硬约束

### 0.1 目标

把当前「`tasks`/`task_blocks` 一表多用、翻译 worker 直接生产证据、问答/Agent/素材/视觉直读 `task_blocks`」的耦合，拆成四个独立边界 + 统一检索入口：

```
Document
  ├─ ParseArtifact（不可变、版本化解析产物；可含结构化 Markdown）
  │    ├─ Table（独立表格对象：表号/表题/表头/行/单元格）
  │    └─ Evidence（可引用证据：来源、定位、状态、表绑定）
  │          └─ RetrievalChunk（可检索块：父子、面包屑、表保护、可编辑/回滚）
  └─ TranslationJob / TranslationArtifact / TranslationBinding（旁路，退出证据生命周期）

所有问答/Agent/MCP/素材取证据 → 统一 RetrievalService
```

### 0.2 硬约束

1. **不合并 `main`**；不删除/重写阶段0/阶段1证据。
2. **两处未提交改动**（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）原样保留，不 reset/checkout/stash/格式化/提交。
3. **翻译线 OCR 绝对不砍不换**：`engine/**`（BabelDOC / PDFMathTranslate / `run_translation.py` / OCR）冻结，不修改；问答线独立 OCR 可移除/替换。
4. **模型**：DeepSeek 固定 `deepseek-flash`（唯一付费；批量调用先报数等批准）；SiliconFlow `BAAI/bge-m3`、`BAAI/bge-reranker-v2-m3` 与智谱 `glm-4v-flash` 免费（不审预算，但仍限速/隔离/记录调用量）。
5. **Key 只在本地 `.env`**，不进仓库/日志/测试夹具/提示词；日志脱敏保持开启。
6. **AGPL**：负责人已拍板不用管；本契约不处置、不阻塞。
7. **全局子 Agent ≤4**（B≤2、C≤1、D≤1；A 不启子 Agent）；多主对话不互通，契约/开工令/集成通知由助手逐个传达确认。
8. **只根据知识库回答、无依据拒答、数字不得编造**；引用校验不得放宽。
9. **默认兼容**：迁移期新链路默认关闭/旧链路兜底，任一阶段可回退。

### 0.3 非目标（本契约不承诺）

- 不引入向量数据库/图数据库；检索仍用 SQLite FTS5 + 外部免费向量/重排 + 进程内/外部缓存。
- 不在波次0改业务代码；不替换翻译引擎；不改前端 `style.css`。
- 不承诺外部服务 SLA；所有外部失败按降级矩阵处理。

---

## 1. 版本与兼容规则

| 项 | 规则 |
|---|---|
| 契约版本 | `decoupling-v1.0`（`contract_version` 字段出现在新 API/结果中） |
| 实体 schema 版本 | `document.v1` / `parse_artifact.v1` / `table.v1` / `evidence.v1` / `retrieval_chunk.v1` / `translation.v1` / `retrieval_result.v1` |
| 组件版本 | `parser_version`、`builder_version`、`indexer_version` 用 semver 字符串（如 `pymupdf-parser-1.0.0`） |
| 追加字段 | 允许只追加、不改名/不改类型/不删字段；消费方必须容忍未知字段 |
| 破坏性变更 | 升 `v2` + 迁移脚本 + 双读窗口；不得原地改 v1 语义 |
| 版本化实体 | `ParseArtifact.version` 每文档单调递增；`Evidence.version`/`RetrievalChunk.revision` 单调递增；历史版本保留 |
| 幂等键 | 解析 `(document_id, parser, parser_version, source_sha256, options_hash)`；证据 `(document_id, parse_artifact_id, evidence_key, builder_version)`；索引 `(document_id, parse_artifact_id, indexer_version, chunk_key)` |

---

## 2. 公共类型与来源定位

### 2.1 枚举

```ts
type SourceChannel =
  | "text-layer" | "ocr" | "engine" | "text-layer-backfill"
  | "vision" | "docling" | "mineru" | "legacy-task-blocks";

type EvidenceStatus =
  | "verified_text" | "verified_cross_modal" | "visual_only"
  | "ocr_unverified" | "conflict" | "unverified";

type ChunkType = "section" | "paragraph" | "table" | "table_row" | "formula" | "caption" | "child";
type ChunkLevel = "document" | "section" | "paragraph" | "table" | "row" | "sentence";
type EntityStatus = "active" | "archived" | "deleted";
type ParseStatus = "ok" | "partial" | "unavailable" | "error";
```

### 2.2 SourceLocator（**来源定位统一结构，所有实体引用它**）

```json
{
  "document_id": 50,
  "parse_artifact_id": 501,
  "page": 22,
  "bbox": [72.0, 79.6, 520.0, 188.7],
  "block_id": "p21_b9001",
  "table_key": "tbl:50:E.5",
  "table_number": "E.5",
  "char_start": null,
  "char_end": null,
  "markdown_anchor": "page-22-table-E.5"
}
```

- `page` **1 起**（人读页码）；`bbox` 为 PDF point、**左上原点** `[x0,y0,x1,y1]`；未知一律 `null`，**绝不编造**。
- 旧 `block_id` 约定 `p{页序从0起}_b{块序}` → 页码 = 页序+1；解析不出为 `null`。
- `char_start/char_end` 仅在 Markdown/文本偏移可确定时给出；`markdown_anchor` 用于结构化 Markdown 定位。
- `table_key` 稳定逻辑键：`tbl:{document_id}:{table_number}`（有表号）或 `tbl:{document_id}:p{page}:{seq}`（无表号）。

### 2.3 稳定键与内部 ID

- 内部主键：`document_id`、`parse_artifact_id`、`table_uid`、`evidence_id`、`chunk_id`、`translation_job_id`、`translation_artifact_id`（整数自增）。
- 稳定逻辑键（跨版本/跨 API 引用）：
  - `document_key`：`doc:{document_id}`（兼容旧 `task_id` 时另给 `legacy_task_id`）
  - `artifact_key`：`art:{document_id}:v{version}`
  - `table_key`：`tbl:{document_id}:{table_number|p{page}:{seq}}`
  - `evidence_key`：`ev:{document_id}:{legacy_block_id|p{page}:{ordinal}}`
  - `chunk_key`：`chk:{document_id}:{chunk_type}:{page|na}:{ordinal}:{short_hash}`
- **兼容别名**：所有对外读取接口在迁移期同时返回 `legacy_block_id`（=旧 `block_id`）与 `legacy_task_id`（=旧 `tasks.id`），供前端/Agent/素材平滑迁移。

---

## 3. Document（文档边界）

**职责**：内容身份与归属；**不承载翻译状态**（翻译状态在 TranslationJob）。

```ts
interface Document {
  document_id: number;            // PK
  legacy_task_id: number | null;  // 迁移期映射旧 tasks.id（unique）
  user_id: number;                // 归属；所有检索/删除按此收口
  filename: string;
  source_path: string;            // 本地原件路径
  source_sha256: string;
  mime: string;                   // 默认 application/pdf
  source_lang: string;
  target_lang: string;
  page_count: number | null;
  status: "active" | "archived" | "trashed";
  archived_at: string | null;     // UTC ISO
  deleted_at: string | null;      // 软删/回收站
  created_at: string;
  updated_at: string;
}
```

- 文档身份 = 用户的一篇文献；归档/回收站与旧 `tasks.archived_at/deleted_at` 语义一致（藏≠删）。
- 删除：软删进回收站（可恢复）；硬删（purge）只允许显式 purge 操作，且不删素材快照（见 §10）。
- `source_sha256` 用于解析幂等与版本比对；同一文档可存在多个 `ParseArtifact`。

---

## 4. ParseArtifact（解析产物边界）

**职责**：一次解析的**不可变**结果（文字层/OCR/Docling/MinerU/视觉/旧 task_blocks 迁移），版本化；**不写 Evidence/Chunk**。

```ts
interface ParseArtifact {
  parse_artifact_id: number;      // PK
  document_id: number;
  version: number;                // 每文档从 1 单调递增
  is_current: boolean;            // 同一文档仅一个 current
  parent_artifact_id: number | null; // 重解析/修复的上一个版本
  schema_version: "parse_artifact.v1";
  parser: "pymupdf" | "ocr" | "docling" | "mineru" | "vision" | "legacy-task-blocks";
  parser_version: string;         // 如 "pymupdf-parser-1.0.0"
  mode: "text-layer" | "ocr" | "structured" | "legacy";
  status: ParseStatus;
  page_count: number;
  source_sha256: string | null;
  markdown: string | null;        // 结构化 Markdown（WeKnora 扩展点）
  pages: ParsePage[];
  structure: {
    headings: { block_id: string | null; level: number | null; text: string; heading_path: string[] }[];
    references: { count: number; entries: { index: number; text: string }[] } | null;
  } | null;
  warnings: string[];
  created_at: string;
  superseded_at: string | null;
}

interface ParsePage {
  page: number;                   // 1 起
  width: number | null;
  height: number | null;
  markdown: string | null;        // 页级 Markdown
  blocks: {
    block_id: string;             // 解析器块号（沿用 p{page-1}_b{n} 或 p{page-1}_t{n}/_f{n}）
    text: string;
    bbox: [number, number, number, number] | null;
    block_type: "title" | "heading" | "caption" | "body" | "table" | "formula" | "figure";
    source_channel: SourceChannel;
    table_key: string | null;
    heading_path: string[];
  }[];
  tables: string[];               // table_key 列表（Table 独立表）
  formulas: { block_id: string; latex: string | null; bbox: number[] | null; quality?: object }[];
  headings: { block_id: string | null; level: number | null; text: string }[];
}
```

- **不可变**：创建后 `pages/markdown/structure/parser*` 不可改；仅 `is_current`/`superseded_at` 可因新版本切换而变。
- **版本切换**：新解析生成 `version+1`，旧版本 `is_current=false, superseded_at=now`；保留旧版本供引用回溯。
- **Parser 失败**：`status ∈ {unavailable, error}`，如实写入 `warnings`，不产生半成品 Evidence；调用方回退旧 artifact（或旧 `task_blocks`）。
- **不依赖翻译**：`ParseArtifact` 只读源 PDF/图片/OCR；翻译结果不写入 ParseArtifact。
- **结构化 Markdown（WeKnora 预留）**：`markdown` 按页/标题/表格生成；锚点 `markdown_anchor` 可定位；允许为 `null`（旧迁移/解析器不支持）。
- **W1-C1 追加字段（A 已确认，只追加，不改既有字段语义）**：`structure.tables`（表格草稿，可用 `parsers.extract_tables(artifact)` 转契约 `Table`）、`structure.headings[].page/anchor`、块上 `markdown_anchor/level`、表格块字段（`table_number/table_label/caption/caption_block_id/markdown/header_rows/rows/n_rows/n_cols/quality`）、公式块 `latex/quality`、`pages[].formulas[].quality`。

---

## 5. Table（独立表格边界）

**职责**：表格是独立一等对象（不塞在 Evidence 的 layout JSON 里）；表题/表号/表头/行/单元格/质量状态独立管理。

```ts
interface Table {
  table_uid: number;              // PK
  document_id: number;
  parse_artifact_id: number;
  schema_version: "table.v1";
  table_key: string;              // 稳定逻辑键 tbl:{document_id}:{table_number|p{page}:{seq}}
  table_number: string | null;    // "E.5" / "1"（问题按表号筛选的键）
  table_label: string | null;     // "Table E.5"
  caption: string | null;         // 表题原文
  caption_block_id: string | null;
  caption_evidence_key: string | null;
  page: number;                   // 1 起
  bbox: [number, number, number, number] | null;
  header_rows: string[][];        // 表头行（可多行）；缺表头时为 []，不得编造
  rows: string[][];               // 数据行；旧迁移无法还原时为 []
  raw_text: string | null;        // 原始表体文本（旧迁移/未结构化时保留，不假装 rows 已还原）
  markdown: string | null;        // 表格 Markdown
  n_rows: number;                 // rows.length（无结构时为 0）
  n_cols: number;                 // 最大列数（无结构时为 0）
  source_channel: SourceChannel;
  evidence_status: EvidenceStatus; // 默认 unverified；结构化结果不自动 verified
  quality: { trust: "structured" | "structured_unverified" | "legacy_unstructured" | "suspect"; issues: string[] } | null;
  parent_table_key: string | null; // 跨页续表/拆分表的父表
  created_at: string;
  updated_at: string;
}
```

- **表号绑定**：`table_number` 来自表题（`Table E.5` / `Tab. 2` / `表 1`）；同页多表以表题 y 坐标最近绑定（沿用 B1 `compute_page_table_bindings` 口径）。
- **表头补齐（WeKnora 预留）**：`header_rows` 由解析器/表题绑定提供；索引器在 table chunk 文本前补齐表头（`header_context`），不把表头当数据行；缺表头时不编造，`header_rows=[]`。
- **表格保护**：`RetrievalChunk` 中表格默认整表为一个 `chunk_type="table"` 块，禁止按字数硬切；必要时按行拆 `table_row` 子块并挂 `parent_chunk_key`，子块必须继承表头上下文。
- **独立生命周期**：Table 属于 ParseArtifact 版本；修正表格通过新 ParseArtifact/新 Table 版本，不原地改历史；删除随 ParseArtifact/Document（见 §10）。
- **证据状态**：结构化解析（Docling/MinerU）产出默认 `unverified`；视觉补读可标 `visual_only`/`conflict`；只有显式核验才升 `verified_*`。
- **W2-C1 追加形状（A 已确认，只追加，不改既有字段语义）**：跨页续表 `table_key = tbl:{document_id}:{table_number}:p{page}`（根表仍 `tbl:{document_id}:{table_number}`），续表 `parent_table_key` 指向根表；表格块追加 `parent_table_key`；续表 `header_rows=[]` 表示本页无表头，消费方（B）应沿 `parent_table_key` 用 `parsers.resolve_header_rows` 继承根表表头，**不得从表体文本/Markdown 反推表头**。
- **W3-C1 追加形状与口径（A 已确认，只追加，不改既有字段语义）**：
  - 视觉表自动键：视觉补读未传入既有 `table_key` 时，视觉 Table 使用 `table_key = tbl:{document_id}:p{page}:v{seq}`（`seq` 从 1 起，`v` 前缀与文字层自动键 `tbl:{document_id}:p{page}:{seq}` 区分）；`table_number` 保持 NULL，**不得把 `p{page}:v{seq}` 当表号**（`table_number_from_key` / `_is_auto_table_key` 已同步识别该形状）；已有表格区域补读应传入既有 `table_key`/`table_number`。
  - 视觉表状态：`source_channel="vision"`，`evidence_status` 封顶 `visual_only` / `conflict`（即使对应草稿为 `verified_cross_modal`，Table 也不升级为 `verified_*`）。
  - `EvidenceDraft`（`parsers/evidence_draft.py`）是 **C 侧草稿形状，不入契约类型**（`contracts.py` 不新增）；入契约只经 `EvidenceDraft.to_evidence()`（契约 `Evidence`）与 `VisionDraftResult.table`（契约 `Table`）。草稿专用字段（`draft_kind/block_type/table_label/header_rows/parent_table_key/vision`）不写入 `evidence_items`。
  - 视觉草稿/表格落库由写入路径（W3-B1 或后续）按 `(document_id, evidence_key)` 幂等实现：`source_channel="vision"`、保留草稿 `evidence_status`（不得降为 `unverified`、不得升为 `verified_*`）、视觉表沿 `parent_table_key` 继承表头且索引时不升级状态；视觉草稿不写 `task_blocks`。

---

## 6. Evidence（证据边界）

**职责**：**可被引用/核验的证据单元**；来源可追溯、状态明确；不依赖翻译；是答案引用的唯一单位（旧 `block_id` 为兼容别名）。

```ts
interface Evidence {
  evidence_id: number;            // PK
  document_id: number;
  parse_artifact_id: number;
  schema_version: "evidence.v1";
  evidence_key: string;           // 稳定逻辑键 ev:{document_id}:{block_id|p{page}:{ordinal}}
  legacy_block_id: string | null; // 兼容旧 block_id
  version: number;                // 同 evidence_key 的修订号（从 1 起）
  supersedes_id: number | null;
  page: number | null;            // 1 起；推不出 null
  block_id: string | null;
  source_channel: SourceChannel;
  evidence_status: EvidenceStatus; // 默认 unverified；ocr→ocr_unverified
  text: string;                   // 规范原文/解析文本（引用与检索的权威文本）
  translated_text: string | null; // 可选展示译文（来自 TranslationBinding/旧 task_blocks，不是权威文本）
  table_key: string | null;
  table_number: string | null;
  parent_evidence_key: string | null; // 父子关系（如表格行→表体/段落→章节）
  heading_path: string[];         // 标题面包屑（WeKnora 预留）
  source_locator: SourceLocator;
  ordinal: number;                // 文档内阅读顺序
  status: EntityStatus;           // active / archived / deleted
  created_at: string;
  updated_at: string;
}
```

- **来源追踪**：每条 Evidence 必须能回溯 `document_id + parse_artifact_id + source_locator`；`source_channel` 按契约 §2.1 枚举，不猜。
- **翻译不参与生命周期**：`translated_text` 只是可选展示视图；翻译失败/删除不改变 Evidence 的 `text/status`；Evidence 可无译文独立存在。
- **表号**：表体 Evidence 必须带 `table_key/table_number`；表题 Evidence 也带 `table_number`（用于表号引用校验）。
- **父子关系**：表格行 Evidence 可挂 `parent_evidence_key`（表体）；段落可挂章节父证据（可选，按解析器能力）。
- **状态规则**：OCR 来源默认 `ocr_unverified`；其余默认 `unverified`；`verified_*`/`visual_only`/`conflict` 必须由明确核验/视觉流程写入，不得默认升级。
- **不可静默改写**：重解析生成新 ParseArtifact 后，Evidence 以新版本/新行产生；旧证据保留供历史引用；不得原地把旧证据文本改成新内容。

---

## 7. RetrievalChunk（检索块边界）

**职责**：**可索引/可检索/可编辑/可回滚**的块；由 Evidence/Table 构建；支持父子块、标题面包屑、表格保护与表头补齐。

```ts
interface RetrievalChunk {
  chunk_id: number;               // PK
  document_id: number;
  parse_artifact_id: number;
  schema_version: "retrieval_chunk.v1";
  chunk_key: string;              // 稳定逻辑键 chk:{document_id}:{chunk_type}:{page|na}:{ordinal}:{hash8}
  chunk_type: ChunkType;
  chunk_level: ChunkLevel;
  parent_chunk_key: string | null; // 父子块（WeKnora 预留）
  child_chunk_keys: string[];      // 由索引器维护（可计算）
  evidence_key: string | null;     // 主证据
  evidence_keys: string[];         // 合并父块/多证据块
  table_key: string | null;
  table_number: string | null;
  ordinal: number;                 // 文档内顺序
  page: number | null;             // 1 起
  text: string;                    // 检索/嵌入/重排文本（可含标题面包屑/表头）
  markdown: string | null;         // 结构化 Markdown 视图
  heading_path: string[];          // 标题面包屑（WeKnora 预留）
  header_context: string | null;   // 表格表头补齐（表头行文本）
  table_protected: boolean;        // true=整表保护，不按字数硬切
  source_locator: SourceLocator;
  source_channel: SourceChannel;
  evidence_status: EvidenceStatus;
  editable: boolean;               // 默认 true（用户可编辑文本）
  locked: boolean;                 // true=用户锁定，重建索引不得覆盖
  revision: number;                // 从 1 起；每次编辑/回滚 +1
  content_hash: string;            // sha256(text)
  index_state: "fresh" | "stale" | "error"; // 重建后是否需重索引
  status: EntityStatus;
  created_at: string;
  updated_at: string;
}

interface RetrievalChunkRevision {
  revision_id: number;
  chunk_key: string;
  revision: number;                // 1,2,3...
  action: "create" | "edit" | "rollback" | "rebuild";
  before_json: object | null;      // 变更前快照（create 为 null）
  after_json: object;              // 变更后快照（text/markdown/heading_path/header_context 等）
  actor: "system" | "user";
  actor_user_id: number | null;
  note: string | null;
  created_at: string;
}
```

### 7.1 父子块与标题面包屑（WeKnora 预留）

- 层级：`document` → `section`（按标题）→ `paragraph`/`table` → `table_row`/`child`。
- 检索默认返回子块；`include_parent=true` 时可展开父块上下文（父块 `text` 为子块集合，不重复计分）。
- `heading_path` 例：`["1 Introduction", "1.2 Method"]`；来自 ParseArtifact `structure.headings` 或解析器标题；未知为 `[]`，不编造。
- 嵌入/重排文本可前置 `heading_path` 与 `table_label`（由 Indexer 生成 `text` 时确定；保留原文字段 `markdown`/`text` 可回溯）。

### 7.2 表格保护与表头补齐（WeKnora 预留）

- 表格块 `chunk_type="table"`, `table_protected=true`；**不按长度切碎**；若必须拆行，生成 `chunk_type="table_row"` 子块，`parent_chunk_key` 指向整表块，且每个行块文本前置 `header_context`（表头行）。
- `header_context` 由 Table.header_rows 生成；缺失时为空串，不编造表头。
- 表号问题：检索层按问题表号（`Table E.5` / `表 E.5`）优先/过滤同页其他表（沿用阶段1修复口径），并在结果中保留 `table_key/table_number`。

### 7.3 可编辑与可回滚（WeKnora 预留）

- 用户可编辑自己文档的 `text`（`editable=true`）；编辑创建新 `revision` 并写 `RetrievalChunkRevision(action="edit")`，`content_hash` 更新、`index_state="stale"`。
- `locked=true` 的块：重建索引/重解析**不得覆盖其文本**；若上游 Evidence 变化，标记 `index_state="stale"` 并在 IndexReport 里报告冲突。
- 回滚：指定目标 `revision` → 生成新 `revision`（`action="rollback"`，内容取目标版本快照），**不删除历史**；`status` 不因此删除。
- 删除：用户可软删/归档块（`status="archived"`）；硬删仅随 Document purge；revision 表 append-only。

---

## 8. Translation（翻译边界，旁路）

**职责**：翻译任务与产物独立于证据生命周期；**翻译不得写 Evidence/RetrievalChunk/Table/ParseArtifact**。

```ts
interface TranslationJob {
  translation_job_id: number;
  document_id: number;
  legacy_task_id: number | null;  // 兼容旧 tasks.id（迁移期）
  schema_version: "translation.v1";
  tier: "fast" | "medium" | "precise";
  source_lang: string;
  target_lang: string;
  engine: string;                 // open-source / native / medium ...
  status: "pending" | "in_progress" | "completed" | "failed" | "cancelled";
  progress: number;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

interface TranslationArtifact {
  translation_artifact_id: number;
  translation_job_id: number;
  document_id: number;
  parse_artifact_id: number | null; // 可选：对齐用，不拥有 ParseArtifact
  translated_path: string | null;   // mono PDF
  dual_path: string | null;         // dual PDF
  translated_markdown: string | null; // 可选（按页/块对齐的译文文本）
  source_sha256: string | null;
  created_at: string;
}

interface TranslationBinding {      // 可选：译文视图绑定到 Evidence（只读展示）
  binding_id: number;
  translation_artifact_id: number;
  evidence_key: string;
  translated_text: string;
  status: "ok" | "missing" | "conflict";
  created_at: string;
}
```

- **翻译退出证据生命周期**：
  - 证据链路：`Document → ParseArtifact → Evidence/Table → RetrievalChunk`；**没有任何一步依赖 Translation**。
  - 翻译链路：`Document → TranslationJob → TranslationArtifact →（可选）TranslationBinding`；可读 ParseArtifact/Evidence 做对齐，但**只写自己的表与产物文件**。
  - 删除/失败翻译：只影响 TranslationJob/Artifact/Binding 与产物文件；**不级联删除** Document/ParseArtifact/Evidence/Table/RetrievalChunk。
  - 删除/重解析文档证据：不要求翻译任务存在；翻译绑定标记 `missing` 或随文档 purge 清理。
  - 旧 `task_blocks.translated` 作为兼容视图保留到切换完成；迁移后只读展示，不再作为检索权威文本。
- **翻译线 OCR 冻结**：`engine/**` 不改；Translation 适配器只包装 `TranslateRequest/TranslationResult` 与产物落盘。

---

## 9. RetrievalService（统一检索入口）

**职责**：问答、Agent、MCP、素材/图注/大纲等**唯一检索入口**；调用方不得再直读 `task_blocks`/`task_blocks_fts`。

```python
class RetrievalService(Protocol):
    def retrieve(self, query: RetrievalQuery) -> RetrievalResult: ...
    def get_chunks(self, *, user_id: int, chunk_keys: list[str],
                   include_parent: bool = False) -> list[RetrievalChunkView]: ...
    def rebuild_index(self, *, user_id: int, document_id: int,
                      parse_artifact_id: int | None = None,
                      preserve_edits: bool = True) -> IndexReport: ...
    def edit_chunk(self, *, user_id: int, chunk_key: str, text: str,
                   note: str | None = None) -> RetrievalChunkView: ...
    def rollback_chunk(self, *, user_id: int, chunk_key: str,
                       revision: int) -> RetrievalChunkView: ...
```

```ts
interface RetrievalQuery {
  user_id: number;
  document_ids?: number[];        // 空=该用户全库（按权限/归档/回收站过滤）
  query: string;
  mode?: "auto" | "hybrid" | "fts"; // 默认 auto
  top_k?: number;                 // 默认 8，上限 20
  table_numbers?: string[];       // 问题表号（可选；不传由服务抽取）
  chunk_levels?: ChunkLevel[];
  include_parent?: boolean;
  include_markdown?: boolean;
  filters?: { source_channel?: SourceChannel[]; evidence_status?: EvidenceStatus[] };
  trace?: boolean;
}

interface RetrievalResult {
  contract_version: "decoupling-v1.0";
  schema_version: "retrieval_result.v1";
  requested: "auto" | "hybrid" | "fts";
  used: "chunk_hybrid_rerank" | "chunk_hybrid_rrf" | "chunk_fts" | "legacy_fts" | "legacy_hybrid_rerank" | "legacy_hybrid_rrf";
  degraded: boolean;
  fallback_reason: string | null;
  stages: { name: string; ok: boolean; n_in: number; n_out: number; ms: number }[];
  items: RetrievalHit[];
  error: string | null;
  trace_id: string;
}

interface RetrievalHit {
  chunk_key: string;
  chunk_id: number | null;
  document_id: number;
  legacy_task_id: number | null;
  evidence_key: string | null;
  legacy_block_id: string | null; // 兼容旧 block_id（迁移期）
  table_key: string | null;
  table_number: string | null;
  page: number | null;
  text: string;                   // 返回给模型/用户的文本（含表头/面包屑补齐后的检索文本）
  markdown: string | null;
  heading_path: string[];
  chunk_type: ChunkType;
  chunk_level: ChunkLevel;
  parent_chunk_key: string | null;
  source_locator: SourceLocator;
  source_channel: SourceChannel;
  evidence_status: EvidenceStatus;
  revision: number;
  scores: { fts?: number; dense?: number; rrf?: number; rerank?: number };
  ranks: { fts?: number; dense?: number; rrf?: number; rerank?: number };
  flags: string[];                // 如 table_body/table_caption/table_protected/edited/legacy
}
```

- **作用域**：按 `user_id` 收口；默认排除 `archived/deleted` 文档与 `status != active` 块；与现网 `search_blocks`/`retrieve` 一致。
- **排序/分数语义**：沿用阶段1契约（FTS bm25 越小越好、Dense 余弦越大越好、RRF k=60、Rerank 越大越好；缺失键=未参与；平局 `(document_id, chunk_key)` 升序）。
- **降级矩阵**：embedding 失败→FTS-only；rerank 失败→RRF；无命中→诚实拒答（不调 LLM）；异常不 500；引用校验/表号校验不绕过。
- **兼容适配**：迁移期 `legacy` 后端把 `task_blocks` 映射为 `RetrievalChunk`/`Evidence` 视图；返回 `legacy_block_id`；旧接口 `POST /api/tasks/{id}/ask` 响应保持 `answer/source_block_ids/mode/retrieval`（+ 可选 `verification`），逐步追加 `evidence[]/chunks[]`（只追加）。
- **统一调用方**：`routers/ask.py`、`agent/packs/library.py`、`agent/packs/figures.py`、`agent/packs/materials.py`、`agent/packs/outline.py`、`agent/packs/cite.py`、`agent/packs/translate.py`、MCP `search_library/read_blocks` 均改走 `RetrievalService`；迁移完成前可保留旧实现作为 `legacy` 后端。
- **W3-B1 冻结接口：`app.decouple.citation_check`（A 集成确认；D 的 W3-D2 只调用，不得修改本模块）**：
  - `CitationCheckResult(status, verification, answer, source_ids)`，`ok` 属性（非 `table_mismatch` 即 True）、`to_dict()`；
  - `verify_table_citations(question, answer, source_ids, block_info) -> tuple[dict | None, str, list[str]]`：与阶段1 `routers/ask.py::_verify_table_citations` 同签名/同口径/同文案；问题未点名表号返回 `(None, answer, source_ids)`；
  - `check_table_citations(question, answer, source_ids, *, block_info=None, items=None) -> CitationCheckResult`；
  - `check_table_citations_from_hits(question, answer, hits, *, source_ids=None, block_info=None) -> CitationCheckResult`；
  - `block_info_from_items(items)` / `block_info_from_hits(hits)` / `block_info_from_evidence(evidence) -> dict[str, tuple[str | None, bool]]`；`effective_table_number(item, *, text=None, is_body=None, is_caption=None)`；`requested_table_ids(question)`；`source_id_of(item)`（优先 `legacy_block_id`，否则 `chunk_key`/`block_id`/`evidence_key`）；常量 `TABLE_MATCH/TABLE_UNVERIFIED/TABLE_MISMATCH`；
  - 三态：`table_mismatch`（引用其他表 → 答案替换为「【引用校验未通过】…」、`source_ids=[]`，不静默串表）/ `table_unverified`（未引用目标表体 → 答案末尾追加未核验提示、保留 `source_ids`）/ `table_match`（原样）；`verification` 形状 `{status, requested_tables, cited_tables, matched_body_tables}`；
  - 表号口径：归一化 `normalize_table_number`（大写去空白，自动键尾 `p{page}:{seq}` / `p{page}:v{seq}` 与含 `:` 脏值一律 `None`）；续表按根表表号；表题块有效表号从表题文本解析（正文不产生表号）；表体 `chunk_type in {"table","table_row"}` 或 `table_body/table_row` flag；
  - 接线约束（W3-D2）：`routers/ask.py` 的 `_verify_table_citations` 委托给 `verify_table_citations`（同签名替换）；解耦路径 `_ask_decoupled` 的 `merged_block_info` 用 `block_info_from_hits(result.items)` 合并既有 `block_info`（替代 `api_adapter.table_verification_info` 的旧口径）；旧 `/ask` 字段、旧链路与默认开关不变；`citation_check.py` 冻结，发现缺陷报 A 由 B 修订。

---

## 10. Parser / EvidenceBuilder / Indexer 边界

```python
class Parser(Protocol):
    name: str; version: str
    def parse(self, document: Document, source_path: str,
              options: ParseOptions | None = None) -> ParseArtifact: ...

class EvidenceBuilder(Protocol):
    name: str; version: str
    def build(self, artifact: ParseArtifact,
              tables: list[Table]) -> EvidenceBuildResult: ...  # {evidence, tables, warnings}

class Indexer(Protocol):
    name: str; version: str
    def index(self, document: Document, artifact: ParseArtifact,
              evidence: list[Evidence], tables: list[Table],
              options: IndexOptions | None = None) -> IndexReport: ...
```

| 边界 | 输入 | 输出 | 禁止 |
|---|---|---|---|
| Parser（C） | Document + 源 PDF/图片 + options | ParseArtifact（含 pages/markdown/headings/tables/formulas） | 写 Evidence/Chunk；改翻译线；依赖翻译结果 |
| Table 提取（C） | ParseArtifact 页面/表题/表体 | Table（table_key/表号/表题/表头/rows/markdown/quality） | 把未结构化文本伪装成 rows；编造表头 |
| EvidenceBuilder（B） | ParseArtifact + Table | Evidence[]（evidence_key/locator/status/table 绑定） | 依赖翻译；改 ParseArtifact；编造页码/状态 |
| Indexer（B） | Document + ParseArtifact + Evidence + Table | RetrievalChunk[] + revisions（父子/面包屑/表保护/表头补齐） | 覆盖 `locked`/用户编辑块；硬切表格；丢表头 |
| RetrievalService（A 接口 / B 后端 / D 适配） | RetrievalQuery | RetrievalResult（统一 hit） | 调用方直读 task_blocks；绕过用户/归档/回收站过滤 |
| Translation（D 适配） | Document + TranslateRequest | TranslationJob/Artifact/Binding | 写 Evidence/Chunk/Table/ParseArtifact；删除证据 |

- **幂等**：EvidenceBuilder 按 `(document_id, parse_artifact_id, builder_version)` 幂等；Indexer 按 `(document_id, parse_artifact_id, indexer_version, chunk_key)` 幂等，重复执行不产生重复块。
- **可重入**：解析失败不产生半成品；证据/索引失败保留旧 current 版本；IndexReport 记录 `created/updated/skipped_locked/errors`。
- **扩展点**：Markdown 解析产物、表格保护/表头补齐、标题面包屑、父子块、可编辑/回滚检索块必须作为一等字段/接口，不允许事后塞进 `layout` JSON 临时凑合。

---

## 11. 删除权限矩阵

> 原则：**内容资产（Document/ParseArtifact/Evidence/Table/Chunk）与翻译旁路互不级联误删**；素材快照永不随源文档删除；硬删仅显式 purge。

| 实体 | 文档所有者（用户） | 系统/索引器 | 管理员 | 级联/保留规则 |
|---|---|---|---|---|
| Document | 软删（回收站）/恢复；显式 purge（二次确认） | 更新状态/归档 | 同用户+可查 | 软删：级联软删 Artifact/Evidence/Table/Chunk/Translation；**不删素材快照**；purge：硬删子表+产物文件，素材保留快照 |
| ParseArtifact | 不可直接删当前版本；可请求重解析 | 生成新版本并切 current；保留旧版本；retention 可清非 current | 同系统 | 随 Document purge 硬删；旧版本保留供历史引用 |
| Table | 不可直接删（随版本） | 随 ParseArtifact 生成/替换；修正走新版本 | 同系统 | 随 ParseArtifact/Document purge；历史版本保留 |
| Evidence | 不可直接删（纠错走重解析/版本）；可隐藏（可选 `status=archived`） | 随新版本生成新 `version`；旧证据保留/归档 | 同系统 | 随 Document purge 硬删；被引用历史仍可解析旧版本；翻译删除不影响 Evidence |
| RetrievalChunk | 可编辑（写 revision）、锁定/解锁、软删/归档 | 构建/重建（保留 `locked` 与用户编辑）；标 `index_state` | 同系统 | 硬删仅随 Document purge；revision append-only |
| ChunkRevision | 不可删 | 追加写 | 不可删 | 随 Document purge |
| TranslationJob/Artifact | 可取消/删除（删产物文件与 Binding） | 运行/失败/完成 | 可清理 | **不得级联删除** Document/ParseArtifact/Evidence/Table/Chunk；失败不影响证据 |
| Material 快照 | 软删 7 天（既有规则） | — | — | 源 Document/Translation 删除后仍保留 `text_quote/translated_quote/page/source_name` |
| Citation | 随 Draft 删除 | — | — | 源 Evidence/素材被删时引用仍保留快照/标记“源文献已删除”，不做死链 |

- 权限校验：所有 RetrievalService/写操作按 `user_id` 校验归属（非本人 404，不暴露存在性）；管理员仅既有后台接口，不绕过内容删除规则。
- 审计：删除/编辑/回滚/重建写 `memory_events` 或专用审计（不含 Key/正文敏感信息）；`ChunkRevision` 保留变更历史。

---

## 12. 旧模型兼容映射（迁移期）

| 旧对象 | 新对象 | 映射规则 |
|---|---|---|
| `tasks` | `Document` | `documents.legacy_task_id = tasks.id`；`filename/source_path/source_lang/target_lang/archived_at/deleted_at` 直接映射；`source_sha256` 计算或空 |
| `tasks`（翻译字段） | `TranslationJob`/`TranslationArtifact` | `legacy_task_id` 关联；`tier/status/progress/error/translated_path/dual_path` 映射；不写 Evidence |
| `task_blocks` | `ParseArtifact`（v1, parser=`legacy-task-blocks`, mode=legacy/text-layer/ocr） | 每任务生成一个 artifact；`pages` 按 `block_id` 页序分组；`markdown=null`（旧数据不伪造）；`structure` 取 `tasks.structure` |
| `task_blocks` | `Evidence` | `evidence_key=ev:{document_id}:{block_id}`；`legacy_block_id=block_id`；`text=block.text`；`translated_text=block.translated`；`source_channel` 由 `layout.source`/`text_source` 推导；`table_key/table_number` 取 B1 绑定 |
| `task_blocks.layout.table_*` + 表题块 | `Table` | `table_key=tbl:{document_id}:{table_number}`；`raw_text` 保留表体原文；`rows=[]/header_rows` 从 B1 绑定 header 文本尽力拆（无法确定则空，不假装结构）；`quality.trust="legacy_unstructured"` |
| `task_blocks` | `RetrievalChunk` | 一证据一 `paragraph` 块；有表号的表体块另建 `table` 保护块（`table_protected=true`、`header_context` 取 table_header）；`heading_path` 取 `structure.headings` 可匹配项；`legacy_block_id` 保留 |
| `task_blocks_fts` | `retrieval_chunks_fts` | 新 FTS 外部内容表（content=`retrieval_chunks`, rowid=chunk_id, tokenize=trigram）；旧 FTS 保留回退 |
| `materials`/`citations`/`block_edits`/`block_exposures` | 兼容读取 | 迁移期通过 `legacy_block_id`/`legacy_task_id` 映射；不要求立即改表；`block_edits` 写回旧 `task_blocks.translated` 保持到切换完成 |
| 前端 `blocks[]` | `RetrievalChunkView` 兼容视图 | 保留 `block_id/source/evidence_status/layout/type` 字段别名；新增 `chunk_key/evidence_key/table_number/heading_path`（只追加） |

---

## 13. 已拍板事项（负责人 2026-12-25 授权代批，v1.1 生效）

1. **新表命名**：按推荐 —— `documents / parse_artifacts / tables / evidence_items / retrieval_chunks / retrieval_chunk_revisions / translation_jobs / translation_artifacts / translation_bindings`；`tasks / task_blocks` **仅作兼容层**，长期保留只读兼容、不删除。
2. **Evidence 隐藏**：允许 `status=archived` 隐藏；**不提供硬删**；硬删仅随 Document purge。
3. **RetrievalChunk 权限**：仅文档所有者可编辑文本 / 锁定 / 软删；**表格父块 `editable=false`**，表格修正走 ParseArtifact 新版本。
4. **译文视图**：保留 `translated_text` 只读展示视图；检索文本以 `text` 为主。
5. **开关默认**：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`；验收后逐级切 `dual` / `chunks`。
6. **main 策略**：**不合并、不推送 main**；`origin/main e455266` 与本地 `main 914b521` 差异留负责人本人决定。
7. **映射**：同意 `documents.legacy_task_id` 映射旧 `tasks`；旧 `tasks/task_blocks` 长期保留只读兼容、不删除。
8. **W1-A1 实现补充**：`documents.source_path/source_sha256` 为兼容旧任务允许 NULL（缺失不编造）；`tables.rows=[]` 且 `quality.trust="legacy_unstructured"` 表示旧迁移不伪装结构化；`translation_bindings` 仅由旧 `task_blocks.translated` 生成只读视图。


---

## 14. 变更记录

| 版本 | 日期 | 变更 | 批准 |
|---|---|---|---|
| v1.0 | 2026-12-25 | 波次0 初始冻结：四个独立边界 + 统一 RetrievalService + 翻译退出证据生命周期 + WeKnora 扩展点 + 删除权限 + 迁移策略 | A |
| v1.1 | 2026-12-25 | 记录负责人 §13 拍板（新表命名/Evidence 隐藏/Chunk 权限/译文视图/开关默认/main 策略/legacy 映射）；补充 `source_path/source_sha256` 兼容 NULL 与旧表结构化限制 | 负责人/助手代批 |
| v1.1（W3 集成补充） | 2026-12-25 | §5 追加 W3-C1 视觉表自动键 `tbl:{doc}:p{page}:v{seq}`（只追加扩展）、视觉表状态封顶与 `EvidenceDraft` 不入契约（仅经 `to_evidence()`/`VisionDraftResult.table` 入契约）、视觉草稿落库口径 | A（集成时确认） |
| v1.1（W3-B1 集成补充） | 2026-12-25 | §9 冻结 `app.decouple.citation_check` 引用/表号校验接口（三态/函数签名/表号与自动键口径/W3-D2 接线约束），D 只调用不改模块 | A（集成时确认） |
