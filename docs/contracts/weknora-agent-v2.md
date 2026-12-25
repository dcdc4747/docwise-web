# 契约：WeKnora-style Agent/Q&A v2（`weknora-agent-v2`）

- 状态：**已冻结（2026-12-25，A，W0）；共享类型/模型/配置增量已落地（A-W1-0）**（`contracts.py` / `models.py` / `config.py` / `.env.example`）。
- 继承：在 `decoupling-v1.1`（`docs/contracts/decoupling-v1.md`）之上**只追加**。v1 的 `Document / ParseArtifact / Table / Evidence / RetrievalChunk / RetrievalService` 字段与语义不改名、不删除；破坏性变更必须升新 `schema_version` 并由 A 审批。
- `CONTRACT_VERSION = "weknora-v2.0"`；`SCHEMA_VERSIONS` **保留 v1 键与原值**（`parse_artifact.v1` / `table.v1` / `retrieval_chunk.v1` / `retrieval_result.v1` 仍是 v1 生产者的默认值），v2 以追加键提供（W1-A0 落地口径）：
  - `markdown_doc`: `markdown.v2`
  - `parse_artifact_v2`: `parse_artifact.v2`（`markdown_doc` / `structure.nodes`）
  - `table_v2`: `table.v2`（GFM/HTML 双表示 + spans）
  - `retrieval_chunk_v2`: `retrieval_chunk.v2`（generation / chunker_version / logical_key / protected spans / table row 范围）
  - `retrieval_result_v2`: `retrieval_result.v2`（generation / embedding_cache / parent 上下文；成为 `RetrievalResult` 默认）
  - `chunk_generation`: `chunk_generation.v2`、`embedding_cache`: `embedding_cache.v2`、`vision_ingest_job`: `vision_ingest_job.v2`
  - `document` / `evidence` / `translation` 保持 v1。
- 常量：`WEKNORA_CONTRACT_VERSION="weknora-v2.0"`、`EMBEDDING_INPUT_VERSION="embed-input-v2"`、`CHUNKER_VERSION_V1="chunk-indexer-1.0.0"`、`CHUNKER_VERSION_V2="weknora-chunker-2.0.0"`、`DEFAULT_GENERATION_V1="g1"`。
- 兼容原则：所有新增字段必须有默认值（旧数据/legacy 后端返回 `None`/空）；任何 v2 功能受开关控制，默认关闭；v1 行在迁移后 `generation = "g1"`、`chunker_version = "chunk-indexer-1.0.0"`。
- 硬红线（全程）：翻译线 OCR（BabelDOC/PDFMathTranslate 结构保留翻译）不砍不改不替换；`engine/**` 不动；不合并 `main`；主库迁移与默认开关切换需负责人单独批准；Key 不入库/日志/报告；DeepSeek 仅 `deepseek-flash` 且批量调用先报批；免费模型（bge-m3 / bge-reranker-v2-m3 / glm-4v-flash）不审预算但记录调用量。

---

## 1. 结构化 Markdown 与可追溯结构节点（`parse_artifact.v2`）

### 1.1 ParseArtifact 追加字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `markdown_doc` | `dict \| None` | `None` | `{schema_version:"markdown.v2", markdown:str, anchors:[{anchor,node_id,page,char_start,char_end}], protected_regions:[...], node_count:int}`；`markdown` 为全文结构化 Markdown（GFM 表格 / HTML 表格 / LaTeX / fenced code / 链接原样保留） |
| `parser_supports` | `list[str]` | `[]` | 如 `["markdown_v2","table_v2","docx"]`；诚实声明能力，界面不得据此夸大 |
| `structure.nodes` | `list[dict]` | `[]` | `StructureNode` 扁平列表（阅读顺序），父引用为 `parent_node_id` |

`ParseArtifact.markdown` 仍为全文 Markdown 字符串（v2 时等于 `markdown_doc.markdown`）；`ParseArtifact.pages[*].markdown` 保持逐页视图。

### 1.2 StructureNode（可追溯结构节点）

```jsonc
{
  "node_id": "n:{document_id}:p{page}:{seq}",   // 文档内稳定；同 artifact 重建同序号同 id
  "node_type": "title|heading|paragraph|list|list_item|code|formula|table|figure|caption|footnote|reference|other",
  "level": 0,            // title=1, heading 1..6, 其他=0
  "text": "纯文本（折行）",
  "markdown": "该节点对应的 Markdown 片段",
  "page": 3,
  "bbox": [x0, y0, x1, y1] | null,
  "anchor": "n:...",     // 文档 Markdown 中 <a id="{anchor}"></a>；非空
  "heading_path": ["1 Introduction", "1.2 ..."],
  "parent_node_id": "n:... | null",
  "table_key": "tbl:... | null",
  "evidence_key": "ev:... | null",
  "protected_kinds": ["table"],   // 见 §2
  "char_start": 120, "char_end": 456   // 在 markdown_doc.markdown 中的字符区间
}
```

规则：
- `node_id` 在**同一 ParseArtifact 版本内**唯一且稳定；新 parse 版本就是新节点集合（旧 artifact 不变）。
- `anchor` 写入文档 Markdown：`<a id="{anchor}"></a>` 紧邻节点开头；`SourceLocator.markdown_anchor` / `Chunk.markdown_anchor` 引用它。旧块无锚点时退回 `page-{page}`。
- 标题层级判据沿用 `parsers/markdown_builder.py`（能判的才给，判不出按保守值，不编造更深层级）；`title` 不进章节栈。
- 结构节点必须能回溯来源：`page`/`bbox`/`source_locator` 至少一项非空；推不出填 `null`，不编造。
- `structure.outline` 可选：`[{node_id, level, text, children:[...]}]` 树视图，由 `nodes` 派生，不独立存储事实。

### 1.3 `ProtectedRegion`（切块保护区，统一结构）

```jsonc
{
  "kind": "code|formula|link|table",
  "region_id": "pr:{node_id}:{seq}",
  "node_id": "n:...",
  "start": 100, "end": 240,          // markdown_doc.markdown 字符偏移，[start,end)
  "page": 2,
  "table_key": null,                  // kind=table 时必填
  "text": "原文片段",
  "inline": false
}
```

保护区规则（B/C 共同遵守）：
- **不切**：Chunker 不得在任一 `ProtectedRegion` 内部切断；若单元超出 `max_chars` 且整个区域是保护区，则把该区域作为单独 chunk（可超上限）并在 `protected_kinds` 标注。
- **不改**：代码（fenced/inline code）、公式（`$$…$$`、`\[…\]`、`\begin{env}…\end{env}`、行内 `$…$`）、链接（`[text](url)`、裸 URL）、表格（GFM 管道表 / HTML `<table>`）的文本原样进入 `Chunk.text` / `markdown`，不做空白折叠或转义改写（GFM 单元格内 `|` 用 `\|`、换行 `<br>` 的转义属于渲染本身）。
- **识别兜底**：无法可靠识别的公式/代码宁可标 `paragraph`，不得误切。
- 表格区域额外要求：`table_key` 指向 Table v2，整表进 `table` 父块（`table_protected=true`）。

### 1.4 DOCX Parser（W1 新增，C）

- 统一走 `Parser` 协议：`pymupdf` / `ocr` / `docling` / `mineru` / `vision` 之外新增 `source_type="docx"`（`docx_parser.py`），输出同一 `ParseArtifact` v2 契约（`parser="docx"`, `parser_version` 必填）。
- 必须产出：标题/段落/列表/代码/公式（OMML→LaTeX 能转则转，不能转保留纯文本并 warning）/表格（Table v2）/图片占位（不内嵌二进制，仅记录引用与 bbox 或空）。
- DOCX 解析不调用任何模型（纯本地库，如 python-docx），不依赖 OCR；入库 `source_path` 仍只存路径/哈希，不存原件内容。
- 扫描件/加密/损坏 DOCX：诚实 `status="unavailable"|"error"` + `warnings`，不伪造内容。

---

## 2. Table v2（`table.v2`，GFM / HTML 双表示 + cell span）

### 2.1 追加字段（`tables` 表 + `Table` 契约）

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `has_spans` | `bool` | `false` | 是否存在 `rowspan>1` 或 `colspan>1` |
| `render_format` | `"gfm"\|"html"` | `"gfm"` | 该表的权威渲染格式（`markdown` 字段与之相等） |
| `gfm_markdown` | `str \| None` | `None` | GFM 管道表；`has_spans=true` 时 **必须为 `None`**（GFM 无法表达合并单元格，不许降级伪造） |
| `html_markdown` | `str \| None` | `None` | 完整 `<table>…</table>`（含 `<thead>/<tbody>`、`rowspan`/`colspan`、文本 HTML 转义） |
| `cell_spans` | `list[dict]` | `[]` | 仅记录跨度 >1 的锚点单元格：`{section:"header"\|"body", row:int, col:int, rowspan:int, colspan:int, text:str}`；0 基，`row` 相对各自 section 网格 |
| `header_row_count` | `int` | `0` | 表头行数（= `len(header_rows)`） |
| `caption_text` | `str \| None` | `None` | 表题纯文本（与 `caption` 同义，供 v2 消费者统一读取） |

既有字段语义不变：`header_rows` / `rows` 仍为**矩形网格**（每行长度 = `n_cols`）；被合并覆盖的从属单元格填空字符串 `""`，不重复锚点文本。`markdown` 字段 = 权威渲染（`render_format="gfm"` 时为 `gfm_markdown`，`"html"` 时为 `html_markdown`），旧消费者零改动可用。

### 2.2 渲染判定规则（确定性，C 实现、B 单测校验）

- `render_format = "html"` 当且仅当满足任一：
  1. 任一单元格 `rowspan>1` 或 `colspan>1`；
  2. 单元格内含块级内容：多段落（≥2 段）、列表、嵌套表、块级公式；
  3. 表头跨行（表头自身含 rowspan 合并）。
- 否则 `render_format = "gfm"`：输出 GFM 管道表；单元格内 `|` 转义为 `\|`，换行用 `<br>`，行首尾 `|`，表头分隔行 `---`。
- 表头/表体跨度规则：
  - 允许表头内部、表体内部的 `rowspan`/`colspan`；
  - 禁止跨 header→body 的合并；解析时若遇跨区合并，拆成独立单元格并写 warning（`span_split`），不静默吞并。
  - 网格坐标以完整矩形网格为准；拼网格时按「左上锚点 + 向右下覆盖」展开，重叠冲突写 warning（`cell_overlap`）并保留先到者。
- HTML 要求：语义化 `<thead>`/`<tbody>`；列头 `<th scope="col">`，行头 `<th scope="row">`；不输出内联样式/脚本/事件属性/外链资源；所有文本 HTML 转义。
- `table.markdown` 缺失时（旧数据/仅 raw_text）允许 `render_format="gfm"` 且 `gfm_markdown=None`，视为未升级 v2；不得臆造。
- `cell_spans` 与网格必须一致（锚点文本 == 网格对应格文本；从属格 == `""`）；不一致则 `quality.trust="suspect"` 并写 warning。

### 2.3 长表与切块（与 §4 联动）

- 整表 **1 个 `table` 父块**：`chunk_type="table"`, `chunk_level="table"`, `table_protected=true`, `editable=false`；`chunk.text = header_context + "\n" + table.markdown`（表头前缀只加一次，避免重复）；`chunk.markdown = table.markdown`。
- 行子块：`chunk_type="table_row"`, `chunk_level="row"`, `parent_chunk_key=<table chunk_key>`, `table_row_start/row_end`（0 基闭开区间，相对 `rows` 表体行）；
  - 分组参数：`table_row_group_max_rows=8`、`table_row_group_max_chars=600`（先到先切，至少 1 行）；每行渲染为 `" | ".join(cells)`（合并从属格为 `""`）；
  - 每个行子块 `text = header_context + "\n" + 行组文本`，`header_context` 为表头各行（`header_rows` 非空取表头；空表头时祖先表头 `parent_table_key` 继承，仍为空则 `None`，不编造）；
  - 行子块不可编辑（`editable=false`）；修表走 ParseArtifact 新版本 + 新 generation。
- 表格题保护：任何切块路径都不得把两张表的行混进同一个 `table_row` 子块；跨页续表用 `parent_table_key` 关联，各自独立父块，不串表。

---

## 3. Chunk generation / chunker_version（新旧并存、原子激活、可回滚、编辑保护）

### 3.1 新表 `chunk_generations`（`chunk_generation.v2`）

| 列 | 类型 | 说明 |
|---|---|---|
| `generation_id` | INTEGER PK | 自增 |
| `document_id` | INTEGER FK documents | 必填，索引 |
| `parse_artifact_id` | INTEGER FK parse_artifacts | 本次切块所用解析产物 |
| `generation` | TEXT | 文档内代号：`g1`（迁移 v1 行）、`g2`…；唯一 `(document_id, generation)` |
| `chunker_version` | TEXT | 如 `chunk-indexer-1.0.0` / `weknora-chunker-2.0.0` |
| `status` | TEXT | `building \| active \| superseded \| failed`；同一文档**至多一个 `active`**（服务层事务 + 部分唯一索引保证） |
| `parent_generation` | TEXT \| NULL | 从哪一代切出（编辑/锁定搬迁来源） |
| `stats` | JSON | `{chunk_count, table_count, row_chunk_count, carried_edits, archived_old}` |
| `warnings` | JSON list | 构建告警（如 `protected_region_oversize`） |
| `created_at` / `activated_at` / `superseded_at` | DateTime/ISO | UTC |
| `created_by` | TEXT | `system` / `user:<id>` / `migration` |

### 3.2 `documents` 追加字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `active_generation` | TEXT \| NULL | `NULL` | 当前对外服务的 generation；`NULL` 时检索后端回退到旧行为（v1 兼容 / legacy） |

### 3.3 `retrieval_chunks` 追加字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `generation` | TEXT | `"g1"` | 所属 generation（新索引一律显式写入） |
| `chunker_version` | TEXT | `"chunk-indexer-1.0.0"` | 产出该块的切块器版本 |
| `logical_key` | TEXT \| NULL | `NULL` | 跨 generation 的稳定身份（编辑搬迁匹配用） |
| `node_ids` | JSON list | `[]` | 来源结构节点（§1） |
| `protected_kinds` | JSON list | `[]` | 本块承载的保护区类型（`code/formula/link/table`） |
| `table_row_start` / `table_row_end` | INTEGER \| NULL | `NULL` | 行子块覆盖的表体行闭开区间 |
| `carried_from_generation` | TEXT \| NULL | `NULL` | 非空表示本块是从旧 generation 搬运的编辑/锁定块 |
| `upstream_changed` | BOOL | `false` | 搬运时上游生成内容与编辑基线不一致（需人工复核） |
| `source_orphaned` | BOOL | `false` | 搬运块在新 generation 已无对应上游块（保留用户成果，不丢弃） |

索引：`(document_id, generation, status)`；保留既有 `(parse_artifact_id, chunk_key)` 唯一约束。

### 3.4 `chunk_key` v2 与 `logical_key`

- v2 chunk_key：`chk2:{document_id}:{generation}:{chunk_type}:{page|na}:{ordinal}:{short_hash}`，其中 `short_hash = sha256("{document_id}|{logical_key}")[:8]`；generation 进 key → 新旧代并存无碰撞。
- `logical_key` 规则（不含 generation）：
  - 段落/标题/图注/公式：`lk:{document_id}:{chunk_type}:{node_id|evidence_key|legacy_block_id}`；
  - 表格父块：`lk:{document_id}:table:{table_key}`；
  - 行子块：`lk:{document_id}:table_row:{table_key}:{row_start}-{row_end}`；
  - 兜底（无以上标识）：`lk:{document_id}:{chunk_type}:{ordinal}`（此时搬运匹配不可靠，只接受 chunk_key 精确匹配）。
- legacy/v1 行 `logical_key = NULL`，不参与 v2 搬运匹配（v1→v2 首次建代时可回填，由迁移脚本负责，B 提供算法）。

### 3.5 构建、原子激活、回滚、搬运不覆盖

1. **构建**：`build_generation(db, user_id, document_id, artifact_id, chunker_version, options)` 在**单事务**内：登记 `chunk_generations(status="building")` → 生成并写入全部 chunks（带 generation/chunker_version/logical_key/node_ids 等）→ 写入修订历史（`action="create"`/`"rebuild"`，带 generation）→ **宣告激活**。
2. **原子激活**：同一事务里把旧 `active` 置 `superseded`（记 `superseded_at`）、新置 `active`（记 `activated_at`）、更新 `documents.active_generation` → commit。任何一步失败整事务回滚，旧 active 不变，新代残留标 `failed` 由清理脚本处理（不自动删）。
3. **回滚**：`rollback_generation(document_id, target_generation)` 仅事务内翻转状态与 `documents.active_generation`；**不删任何代的行**，历史修订不丢；目标代不存在/不属于该文档 → `GenerationNotFoundError`。
4. **编辑保护（搬运）**：构建新 generation 时，对上一 active generation 中 `locked=true` 或存在用户编辑修订（`actor="user"` / `action="edit"|"rollback"`）的块：
   - 先按 `logical_key` 匹配新代对应块（无 `logical_key` 时按 chunk_key 精确匹配）；
   - 命中：新块继承 `text/markdown/heading_path/header_context/locked`；修订号续接（新修订 `action="carry"`，`before_json` 为新代生成内容，`after_json` 为继承后的块）；若上游生成内容 hash 与旧代基线不同 → `upstream_changed=true`、`index_state="stale"`（**保留用户编辑文本，不覆盖**）；
   - 未命中（上游节点消失/行边界变化）：把该编辑/锁定块作为搬运块写入新代，`source_orphaned=true`、`carried_from_generation=<旧代>`、`index_state="stale"`、`revision` 续接；检索仍可见但带 flag；不丢用户成果；
   - 未编辑且未锁定的旧块：不迁移，随旧代保留（可被 `superseded` 或后续显式 GC 脚本清理）；**不做自动物理删除**。
5. **v1 兼容**：`Indexer.index()`（v1）行为不变；v2 走 `Chunker v2`；`rebuild_index()` 在 `weknora_v2_enabled=false` 时保持 v1 语义；开启后按新 generation 构建，不直接改旧代行。
6. **检索范围**：`ChunksRetrievalService` 在文档 `active_generation IS NOT NULL` 时只查该代 `status="active"` 块；`IS NULL` 时回退 v1 行（`generation="g1"` 或迁移前数据）。legacy 后端完全不看 generation。

---

## 4. Chunker v2（WeKnora-style）

- `chunker_version = "weknora-chunker-2.0.0"`；纯函数核心 + 落库分离；不调模型、不写旧表。
- 输入：`ParseArtifact` v2（nodes / markdown_doc / protected_regions）+ `Evidence[]` + `Table[]` v2 + `ChunkerOptions`。
- `ChunkerOptions`（新增，`IndexOptions` 保留兼容）：
  - `chunk_size_max=900` / `chunk_size_min=120`（字符，按正文计，表头前缀/面包屑不计入）；
  - `overlap_chars=80`（仅在超长段落的句/行边界处允许；保护区不重叠切）；
  - `parent_child=true`（父块=章节 / 表格；子块=段落窗口 / 表行组）；
  - `table_protection=true`，`table_row_group_max_rows=8`，`table_row_group_max_chars=600`；
  - `heading_breadcrumb=true`，`breadcrumb_separator=" > "`；
  - `protect_code=true`、`protect_formula=true`、`protect_link=true`、`protect_table=true`；
  - `min_paragraph_merge=true`（相邻超短段落在同一章节且非保护区时合并，≥`chunk_size_min` 即止）。
- 结构：
  - 章节标题块 `chunk_type="section"`（`chunk_level="document"` 题名 / `"section"` 章节）成为父块；其下段落/图注/公式/表块 `parent_chunk_key` 指向所在章节；
  - 超长段落按句末（`.`/`。`/`!`/`?`/`；`）+ 保护区边界切为子块：`chunk_level="child"`、`chunk_type="paragraph"`、`parent_chunk_key` 指向该段落父块（父块 text=全文段落，子块 text=窗口）；窗口不得切进保护区；
  - 表格：`table` 父块 + `table_row` 行组子块（§2.3）；
- `content_hash = sha256(chunk.text)`；`embedding_input` 见 §5.1（面包屑进 embedding，不改 `text`）。
- `embedding_text` 约定：`" > ".join(heading_path) + "\n" + chunk.text (+ "\n" + translation)`；无 `heading_path` 时不加前缀；表格块/行块保留 `[Table {number}]` 前缀只用于 rerank，不进 embedding（沿用 v1 `_embed_text` 口径，版本号 `embed-input-v2` 锁定）。

---

## 5. Embedding 持久化缓存（`embedding_cache.v2`）

### 5.1 唯一键与归一化

- `canonical_text(text)`：Unicode **NFC** → `\r\n`/`\r` 统一为 `\n` → **去掉首尾空白**（`strip()`）；内部空白不动。
- `text_sha256 = sha256(utf8(canonical_text))`。
- `model_version = f"{model}@{embedding_input_version}"`，当前 `embedding_input_version = "embed-input-v2"`（覆盖面包屑拼接 + 译文拼接 + 表格前缀规则；任何输入拼法改变必须升版本，禁止原地改）。
- **唯一键 = `(model, model_version, text_sha256)`**；`cache_key = sha256(f"{model}\x1f{model_version}\x1f{text_sha256}")`（表主键，便于 O(1) 查）。

### 5.2 表结构 `embedding_cache`

| 列 | 类型 | 说明 |
|---|---|---|
| `cache_key` | TEXT PK（64 hex） | 上式计算；不存明文文本 |
| `model` | TEXT | 如 `BAAI/bge-m3` |
| `model_version` | TEXT | 如 `BAAI/bge-m3@embed-input-v2` |
| `text_sha256` | TEXT | 内容 hash |
| `dim` | INTEGER | 向量维度 |
| `vector` | BLOB | **float32 小端**连续内存，`len(vector) == dim*4` |
| `created_at` / `last_used_at` | DateTime | UTC |
| `hit_count` | INTEGER | 命中计数（best-effort 更新，允许批量自增） |

索引：`UNIQUE(model, model_version, text_sha256)`。

### 5.3 失效与一致性

- **内容寻址**：块文本/面包屑/译文任一变化 → 输入文本变化 → `text_sha256` 变化 → 自然新键；旧条目不再被该块引用。**不在编辑时删旧行**。
- **模型/版本隔离**：换模型或升 `embedding_input_version` → 新键空间，旧行永不误用；共存，不要求清表。
- **不缓存失败/空文本/异常向量**；读取时校验 `len==dim*4` 与 `dim>0`，坏行按 miss 处理并记数。
- **清理**：仅显式脚本（`purge_embedding_cache.py --model --older-than`，D 提供，默认只打印计划，`--apply` 才删）；不在请求路径删表/清空。
- **敏感**：只存向量与 hash，不存原文、不存 Key。

### 5.4 查询时嵌入规则（硬性）

1. **query 只嵌入一次**：每次 `retrieve` 的 dense 阶段，`query_embed_calls == 1`（`mode=fts` 时为 0）；不得在 rerank/回退/重试循环里重复嵌入 query（失败按降级矩阵处理，不重试换 key）。
2. **候选块向量只从缓存取或批量补算**：对每个候选 `embed_text` 先按 `(model, model_version, text_sha256)` 查 `embedding_cache`；miss 的去重后汇总为**一次**批量 `embed_texts(miss_texts)` 调用并写回缓存（写失败只记 warn，不影响本次结果）；命中时不发任何 HTTP。
3. 统计写入 `RetrievalResult.embedding_cache` 与 `stages[dense]`：`candidate_total / cache_hits / cache_misses / query_embed_calls / embedded_texts / embedded_tokens(若可用)`。
4. 表缺失（未迁移 v2 库）→ 自动退化为进程内 LRU + 原 `embeddings.embed_texts` 路径，不报错；响应里 `embedding_cache.persisted=false`。
5. 测试必须能证明：同一批文本二次检索 **HTTP 调用 0 次**、`cache_hits == candidate_total`、`query_embed_calls == 1`。

---

## 6. 父子块上下文请求（`RetrievalQuery` / `RetrievalHit`）

### 6.1 RetrievalQuery 追加字段

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `include_parent` | `bool` | `false` | 已有字段；true 时命中 hit 带父块上下文 |
| `max_parent_chars` | `int` | `4000` | 父文本上限；超出按句末截断并 `parent_truncated=true` |
| `generation` | `str \| None` | `None` | 显式指定 generation（仅调试/验收；默认取文档 active_generation） |
| `allow_legacy_fallback` | `bool` | `true` | active_generation 为空/无块时是否允许回退 v1 行 |

### 6.2 命中结构追加字段（`RetrievalHit`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `generation` | `str \| None` | 命中块所属代 |
| `chunker_version` | `str \| None` | |
| `logical_key` | `str \| None` | |
| `node_id` | `str \| None` | 首结构节点 |
| `protected_kinds` | `list[str]` | |
| `parent_text` | `str \| None` | `include_parent=true` 时父块文本（截断后） |
| `parent_heading_path` | `list[str]` | 父块面包屑 |
| `parent_page` | `int \| None` | 父块页码 |
| `parent_truncated` | `bool` | |
| `flags` | `list[str]` | 追加 tag：`parent_expanded`、`carried_edit`、`orphaned_edit`、`upstream_changed`、`degraded_*` |

规则：
- `get_chunks(..., include_parent=true)`：返回子块 + 父块（父块 `chunk_level` 为 section/table/document 等；按 `parent_chunk_key` 查，缺失则无父不报错）。
- 表格：行子块命中 → 父块为整表 `table` 块；父块文本超限截断，但 `table_number/table_key` 始终保留（不许丢表号）。
- 同一父块的多个子块命中：每条 hit 独立保留（不去重重排顺序）；是否折叠由调用方决定。
- 不引入新的检索通道：仍 FTS5 + bge-m3 余弦 + RRF(k=60) + rerank，仅作用于 v2 chunks；不改降级矩阵。

---

## 7. RetrievalResult v2

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `contract_version` | `str` | `"weknora-v2.0"` | 已有字段，升级值 |
| `schema_version` | `str` | `"retrieval_result.v2"` | 已有字段 |
| `generation` | `str \| None` | `None` | 本次实际使用的 generation（legacy 为 null） |
| `chunker_version` | `str \| None` | `None` | |
| `embedding_cache` | `dict` | `{}` | `{persisted, candidate_total, cache_hits, cache_misses, query_embed_calls, embedded_texts}` |
| `context_expanded` | `int` | `0` | 本次附加的父块数量 |

`stages` 新增/规范：`scope`、`fts`、`dense`、`rrf`、`rerank`、`parent_expand`（无则省略）；dense 阶段带 `cache_hits/cache_misses/query_embed_calls`。`used` 取值保持 v1 集合（`legacy_fts/legacy_hybrid_rrf/legacy_hybrid_rerank/chunk_fts/chunk_hybrid_rrf/chunk_hybrid_rerank`）；对 v2 仍用同一 `used` 集合，generation 信息放独立字段，避免下游口径漂移。

旧接口兼容：`result_to_legacy_ask` 输出形状不变，新字段只在新增键里出现（`generation` / `embedding_cache`）。

---

## 8. VisionIngestJob（视觉补读任务）

### 8.1 表 `vision_ingest_jobs`（`vision_ingest_job.v2`）

| 列 | 类型 | 说明 |
|---|---|---|
| `job_id` | INTEGER PK | |
| `document_id` | INTEGER FK documents | |
| `user_id` | INTEGER FK users | 所有者（鉴权用） |
| `parse_artifact_id` | INTEGER \| NULL | 目标解析产物；空=当前 current |
| `idempotency_key` | TEXT \| NULL | 唯一 `(document_id, idempotency_key)`；重复提交返回同一 job |
| `status` | TEXT | `queued \| running \| succeeded \| partial \| failed \| cancelled` |
| `regions` | JSON | `[{page:int, bbox:[x0,y0,x1,y1]? , kind:"auto"\|"figure"\|"table"\|"formula"\|"text"}]`（无 bbox 视为整页） |
| `provider` / `model` | TEXT | 固定 `zhipu / glm-4v-flash`（契约期写死，不开放任意模型） |
| `attempts` | INTEGER | 已尝试次数（含重试，≤3） |
| `max_attempts` | INTEGER | 默认 3（瞬时错误重试 ≤2） |
| `error_code` | TEXT \| NULL | `vision_disabled \| invalid_request \| artifact_missing \| provider_unavailable \| provider_timeout \| rate_limited \| parse_failed \| budget_exceeded \| cancelled` |
| `error_message` | TEXT \| NULL | 脱敏摘要（不含 Key/路径） |
| `result` | JSON \| NULL | `{drafts, evidence_keys, table_keys, warnings, degraded}` |
| `lease_until` | DateTime \| NULL | worker 租约（并发 claim 用） |
| `created_at` / `started_at` / `finished_at` | DateTime | UTC |

### 8.2 状态机与 worker 规则（C 的独立 `VisionIngestWorker`）

- 合法转移：`queued → running → {succeeded | partial | failed | cancelled}`；`queued → cancelled`。终态不可变更（幂等）。
- `partial`：部分 region 成功、部分失败（有落库成果但非全部）；写 `warnings`，不伪装 `succeeded`。
- `succeeded` 且 0 草稿（如页面无可识别内容）→ 合法 `succeeded`，`result.warnings` 注明；不得补假内容。
- Worker claim：`UPDATE vision_ingest_jobs SET status='running', lease_until=?, attempts=attempts+1, started_at=? WHERE job_id=? AND status='queued'`（原子）；运行中心跳续租；进程崩溃后过期租约可被重新 claim（attempts 达上限 → `failed`）。
- 视觉预算：遵守进程/文件级计数；超出 → `failed/error_code=budget_exceeded`，不违规继续调。
- 落库：复用 `vision_ingest.ingest_vision_region` + `chunk_store.persist_vision_drafts`（保留 `evidence_status`、视觉表 `visual_only/conflict` 封顶、幂等）；不得改翻译线 OCR、不得覆盖用户编辑块（编辑保护走 §3.5）。
- 默认关闭：`docwise_weknora_vision_worker_enabled=false`；worker 未启用时任务停在 `queued`（API 如实显示），不得假装完成。

### 8.3 API（D 实现，A 挂载并更新 api.json）

| 方法与路径 | 请求 | 响应 |
|---|---|---|
| `POST /api/vision/ingest-jobs` | `{document_id, parse_artifact_id?, regions:[...], idempotency_key?}` | `202 {job_id, status:"queued", ...}`；重复 idempotency_key → `200` 原 job |
| `GET /api/vision/ingest-jobs/{job_id}` | — | `200 VisionIngestJob`；非所有者/不存在一律 `404` |
| `GET /api/vision/ingest-jobs` | `?document_id=&status=&limit=&cursor=` | `200 {items, next_cursor}` |
| `POST /api/vision/ingest-jobs/{job_id}/cancel` | — | `200`（queued/running 置 cancelled；终态 `409 job_terminal`） |

校验：`regions` 非空、≤20 项、page ∈ [1, page_count]、bbox 为合法矩形；`document` 必须属于当前用户且未归档删除；视觉总开关关闭时 `409 vision_disabled`（不建任务）。

---

## 9. 块编辑 / 修订 / 回滚 API

前缀 `/api/chunks`；鉴权：仅文档所有者，非所有者与不存在一律 `404 chunk_not_found`（不暴露存在性）。

| 方法与路径 | 请求/查询 | 成功响应 | 主要错误 |
|---|---|---|---|
| `GET /api/chunks` | `document_id`（必填）、`generation?`、`chunk_type?`、`status?`、`page?`、`limit?`(≤200)、`cursor?` | `200 {items:[RetrievalChunk], next_cursor, generation}` | `404 document_not_found`、`409 not_migrated` |
| `GET /api/chunks/{chunk_key}` | — | `200 RetrievalChunk`（含 `revision/index_state/locked/editable`） | `404` |
| `GET /api/chunks/{chunk_key}/revisions` | `limit?` | `200 {items:[RetrievalChunkRevision]}`（按 revision 倒序） | `404` |
| `PATCH /api/chunks/{chunk_key}` | `{text, note?, expected_revision?, reindex=true}` | `200 {chunk, reindex:{synced:bool, index_state, embedding_status:"ready"\|"deferred"\|"skipped"}}` | `404`、`409 chunk_not_editable`（表格块/归档块）、`409 revision_conflict`（expected_revision 不等于当前 revision）、`422 invalid_text` |
| `POST /api/chunks/{chunk_key}/rollback` | `{revision, expected_revision?}` | `200 {chunk, reindex:{...}}` | `404 revision_not_found`、`409 chunk_not_editable`、`409 invalid_rollback`（只能回滚到更早修订）、`409 revision_conflict` |
| `POST /api/chunks/{chunk_key}/lock` | `{locked:bool}` | `200 RetrievalChunk` | `404` |
| `POST /api/chunks/{chunk_key}/archive` | — | `200 RetrievalChunk`（`status="archived"`） | `404`；表格父块不可归档 `409` |
| `POST /api/chunks/{chunk_key}/restore` | — | `200 RetrievalChunk`（`status="active"`） | `404` |

**编辑后索引重生效（硬性）**：
1. `PATCH`/`rollback` 在同一事务内：更新 `text` / `content_hash` / `revision`（+1，append revision，action=`edit`/`rollback`，actor=`user`，note 脱敏截断 ≤500）→ 同步更新 FTS（`retrieval_chunks_fts`）→ 提交；修订历史与块行必须一致。
2. Embedding：内容变化 → `embedding_input` 变化 → 新 `text_sha256` → 缓存自动按新键重算（`index_state` 置 `stale` 后由 reindex 置回 `fresh`）。`reindex=true` 时同步尝试新向量并写缓存（成功 `embedding_status="ready"`、`index_state="fresh"`）；嵌入服务不可用/未配置 → 仍提交（FTS 已生效），`embedding_status="deferred"`、`index_state="stale"`，返回 `200` 不抛错（检索 dense 降级路径已覆盖）。`reindex=false` 只更新文本与 FTS，`embedding_status="skipped"`、`index_state="stale"`。
3. 表格块（`editable=false`、`table_protected=true`）编辑/回滚 → `409 chunk_not_editable`；修表走新 ParseArtifact + 新 generation（§3.5 搬运编辑）。
4. 编辑不被后续自动重建覆盖：见 §3.5；`locked=true` 的块在搬运时一并保留。
5. API 形状向后兼容：响应内 `chunk` 为标准 `RetrievalChunk` v2 序列化；新增字段只追加。
6. 路由实现归 D；底层仍调 B 的 `chunk_edit.py` / `chunk_store.py` 服务层，禁止在路由里直写 SQL。

---

## 10. 新旧 generation 与 legacy 共存 / 回退规则

### 10.1 开关（全部默认关闭；主库切流前不得改默认）

| 配置项 | 默认 | 作用 |
|---|---|---|
| `docwise_decouple_enabled` | `false` | 总开关；false → 恒 legacy（旧 `task_blocks` 链路） |
| `docwise_decouple_retrieval_backend` | `"legacy"` | `legacy \| dual \| chunks` |
| `docwise_weknora_v2_enabled` | `false` | v2 解析/切块/新 API 生效总闸；false 时保持 v1 行为 |
| `docwise_weknora_vision_worker_enabled` | `false` | 视觉任务 worker 是否轮询领取 |
| `docwise_weknora_chunker_version` | `"weknora-chunker-2.0.0"` | v2 切块器版本（写进 generation） |
| `docwise_embedding_input_version` | `"embed-input-v2"` | embedding 输入规范版本（进 cache 键） |

### 10.2 共存矩阵

| 开关组合 | 解析/切块 | 检索 | 编辑 API / 视觉 API |
|---|---|---|---|
| 默认（decouple=false） | v1 | legacy | `409 not_migrated`（表不存在时） |
| decouple=true + legacy | 按 `weknora_v2_enabled` 决定建不建新代 | legacy 适配器 | 可读已迁移数据；写操作按所有者校验 |
| decouple=true + chunks / dual | 同上 | chunks 后端读 active generation；`active_generation IS NULL` 回退 v1 行 | 可用 |

### 10.3 回退规则

- **开关回退 ≠ 数据库回滚**：质量下降/故障时先切 `docwise_decouple_retrieval_backend=legacy`（或 `decouple=false`）即恢复旧链路；**不删新表、不删新代**。
- **generation 回退**：将 `documents.active_generation` 切回上一代（§3.5.3），旧代行一直保留。
- **数据库回滚**：仅在负责人批准的迁移窗口内，用 `migrate_weknora_v2.py --rollback --apply`（先备份、只删 v2 新增表/列不改旧表数据）；回滚后旧链路不受影响。
- **观察期**：每次切换保持双写/双跑对照（dual 影子对比记录差异），达标后才另行申请切 `chunks`。

---

## 11. 迁移（D 提供脚本，A 审批执行）

- 新脚本 `backend/scripts/migrate_weknora_v2.py`：`--dry-run`（默认）| `--apply` | `--rollback`；兼容 `--database-url`；写前自动 `VACUUM INTO` 备份；幂等（标记 `weknora_v2_20261225`）；只新增表/列，不回写旧表数据。
- 新增表：`chunk_generations`、`embedding_cache`、`vision_ingest_jobs`；新增列：`documents.active_generation`、`tables.has_spans/render_format/gfm_markdown/html_markdown/cell_spans/header_row_count/caption_text`、`retrieval_chunks.generation/chunker_version/logical_key/node_ids/protected_kinds/table_row_start/table_row_end/carried_from_generation/upstream_changed/source_orphaned`、`parse_artifacts.markdown_doc/parser_supports`。
- v1 已迁移行默认：`generation='g1'`、`chunker_version='chunk-indexer-1.0.0'`、`documents.active_generation=NULL`（检索走 v1 兼容）。
- 验收：副本迁移/对账/回滚/重迁四步全过，主库在负责人批准前绝不执行 `--apply`。
