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

---

## 15. W1 裁决增补（2026-12-25，A，经负责人授权裁决，冻结修订）

> 本节是 W1 对 B `P1–P10` / 6 项高风险异议、D 开放问题、C 提案的逐条裁决；**与正文冲突处以本节为准**，未提及处沿用正文。配套代码已在集成分支落地（`SourceChannel.DOCX`、`RetrievalChunkRevision.generation`、`IndexOptions` 尺寸参数、facade 可选管理方法、异常类型、`ChunkListPage`、`chunk_key` 索引）。

### 15.1 解析 / C 侧裁决

1. **`SourceChannel.DOCX = "docx"` 追加（批准）**：加在 `SourceChannel` 末尾，`SOURCE_CHANNELS` 末尾追加 `"docx"`。旧值顺序不变。B 在 `evidence_builder` 的 parser→channel 映射补 `"docx" → "docx"`；C 在 `docx_parser` 的表格草稿与块写出 `source_channel="docx"`（W2 小修）。在此之前兜底 `text-layer` 不得冒充 `docx`。
2. **顶层字段同步（A-W1-0 后已生效，无需 C 改实现）**：`ParseArtifact.markdown_doc` / `parser_supports` 与 `Table` v2 字段已落地，C 的 `dataclass_field_names` 探测会自动写顶层；`structure` 镜像继续保留。A 集成时修正 C 一处测试断言（优先顶层字段）并在 W1 集成记录留痕。
3. **偏移口径**：`char_start`/`char_end` 与保护区 `start`/`end` 一律为 Python `str` **码点**下标（Unicode code point，非 UTF-8 字节/UTF-16 单元），恒有 `markdown[start:end] == text`。C 在 W2 提供最小样例 `docs/weknora/fixtures/parse_artifact_v2_sample.json`（1 页：标题 2、段落含行内公式、代码块、GFM 表、HTML 合并单元格表、链接；带 `markdown_doc`、`nodes`、`protected_regions`、`tables`），供 B 联调与 fixture 测试。

### 15.2 B · P1–P10 裁决

| 编号 | 裁决 | 落地要求（执行方） |
|---|---|---|
| P1 | **批准** | `retrieval_chunk_revisions` 新增 `generation VARCHAR(32) NULL`（A 已落 models.py；D 迁移脚本列数含此项）；新建/编辑/回滚/carry 写入对应 generation；旧行保持 NULL。 |
| P2 | **批准** | B 新增 `backend/app/decouple/chunker.py`、`backend/app/decouple/generation.py`、`backend/app/decouple/embedding_cache.py`；可改 `indexer.py` / `retrieval_backend.py` / `chunk_store.py` / `chunk_edit.py` / `services/embeddings.py`（仅追加缓存适配，不破坏现有 `embed_texts`/`rerank` 公共签名与降级矩阵）。`retrieval_service.py` 仍 A 独占（facade 已扩展，见 §15.6）。 |
| P3 | **批准（口径见 §15.3）** | 按 §15.3 公式生成 `logical_key`；无稳定标识时允许 `NULL` 并仅按 chunk_key 匹配。 |
| P4 | **批准（口径见 §15.4）** | 按 §15.4 固定 `embedding_cache` 六键、多文档语义、`context_expanded`、flags。 |
| P5 | **批准** | A 已给 `IndexOptions` 追加 `chunk_size_max=900 / chunk_size_min=120 / overlap_chars=80 / breadcrumb_separator=" > "`；B 直接读取，v1 路径不读新字段。 |
| P6 | **批准（签名见 §15.6）** | A 已扩展 facade 与 `ChunkAdminService` 可选协议；B 在 `ChunksRetrievalService` 实现同名方法、`DualRetrievalService` 转发到 chunks；legacy 不实现 → facade 抛 `ChunkAdminUnavailableError`。 |
| P7 | **批准（映射表见 §15.6）** | B 在服务层抛契约异常；D 在路由统一映射为 HTTP 状态与 `error_code`。 |
| P8 | **批准** | 表格父块/受保护块（`editable=false` 或 `table_protected=true`）的 edit/rollback/archive 一律 `409 chunk_not_editable`；`lock` 允许（锁定只影响 carry 保护）；`expected_revision` 仅显式传入时校验，缺省不校验（显式 `null` 等同未传）；不匹配 → `409 revision_conflict`。 |
| P9 | **批准（见 §15.5）** | `chunk_generations.stats` 固定 10 键（§15.5）；激活/回滚只改代状态、时间戳与 `documents.active_generation`，**不改写旧代 `retrieval_chunks.status`**；检索按 `generation=当前代 AND status='active'` 过滤。 |
| P10 | **批准** | 迁移建：部分唯一索引 `uq_chunk_generations_doc_active(document_id) WHERE status='active'`（A models.py 已有，D 迁移脚本必须同构创建）；索引 `ix_retrieval_chunks_doc_generation(document_id, generation, status)`、`ix_retrieval_chunks_logical_key(document_id, logical_key)`、`ix_retrieval_chunks_chunk_key(chunk_key)`（后两者 A models.py 已追加）。所有新增 NOT NULL 列 ALTER 必须带显式 `DEFAULT`（见 §15.8）。 |

### 15.3 `logical_key` 补充口径（P3）

`logical_key` 跨代稳定、不含 generation；同一 generation 内不得重复。优先级：`node_id > evidence_key > legacy_block_id`。

| 块类型 | 公式 |
|---|---|
| paragraph / heading / caption / formula / section（未切窗） | `lk:{doc_id}:{chunk_type}:{node_id or evidence_key or legacy_block_id}` |
| 合并短段落（多 Evidence 合块） | `lk:{doc_id}:paragraph:{首块 evidence_key}`（`evidence_keys` 保留全部来源；合并边界变化时以首块为锚，`upstream_changed` 如实置位） |
| code 块 | `lk:{doc_id}:code:{node_id or first_evidence_key}` |
| 长段落切窗子块 `chunk_level="child"` | `lk:{doc_id}:child:{父块逻辑键去前缀}:w{window_index}`，`window_index` 从 0 起按文本偏移顺序分配，父块逻辑键 = 父段落 `paragraph:{node_id or evidence_key...}` 的片段 |
| 表格父块 `table` | `lk:{doc_id}:table:{table_key}` |
| 表行组子块 `table_row` | `lk:{doc_id}:table_row:{table_key}:{row_start}-{row_end}`（`row_start/end` 0 基、相对表体 `rows`、闭开区间） |
| 兜底（以上标识皆无） | `lk:{doc_id}:ordinal:{chunk_type}:{ordinal}`；carry 只接受 chunk_key 精确匹配，不保证搬运 |

说明：`g1` 旧行保持 `logical_key=NULL`；v2 新代行一律写 `logical_key`（除兜底外不得 NULL）。

### 15.4 RetrievalResult / embedding 统计 / flags（P4）

1. **`embedding_cache` 固定六键**（无额外键；legacy/未走 dense 时为 `{}`）：
   `{"persisted": bool, "query_embed_calls": int, "candidate_total": int, "cache_hits": int, "cache_misses": int, "embedded_texts": int}`。
   - `persisted`：本次是否使用 DB `embedding_cache` 表（表缺失/查询异常 → false，退化进程内 LRU）。
   - `query_embed_calls`：本 retrieve 为 **query 文本**发起的嵌入调用次数；正常 dense 路径必须 `== 1`（`mode=fts` 跳过 dense 为 0；调用失败也计 1）。
   - `candidate_total`：进入 dense 评分的候选块数（去重后 chunk_id）；`cache_hits + cache_misses == candidate_total`。
   - `cache_hits`：按 `(model, model_version, text_sha256)` 在 DB 命中（含坏行校验失败计 miss）。
   - `cache_misses`：未命中候选数；`embedded_texts`：实际送入 `embed_texts` 的候选文本条数（去重后，不含 query；全命中为 0；`persisted=false` 时按是否真的调用 provider 计数）。
   - 多文档混合检索：各字段求和聚合（`persisted` 统一）；`query_embed_calls` 仍为 1。
2. **检索范围与缓存门控**：embedding cache 不额外受 `docwise_weknora_v2_enabled` 门控；只要走 `chunks`/`dual` 的 dense 阶段且 `embedding_cache` 表存在即使用；表不存在 → 自动退化并 `persisted=false`（契约 §5.4 不变）。chunker v2 与 generation 才受 `docwise_weknora_v2_enabled` 门控。
3. **多文档混合的代信息**：`RetrievalResult.generation` / `chunker_version` —— 所有命中同代同版本时取该值；混合不同代/版本或含 legacy 命中时为 `None`；每条 `RetrievalHit.generation/chunker_version` 始终填自身值。
4. **`context_expanded`**：本次结果中因 `include_parent=true` 实际附上 `parent_text`（非空）的 hit 条数；未开启为 0；不按父块去重。
5. **`flags` 追加值（固定字符串）**：`parent_expanded`（有 `parent_text`）、`carried_edit`（`carried_from_generation` 非空且 `source_orphaned=false` 且非仅 locked）、`carried_locked`（仅锁定搬运）、`orphaned_edit`（`source_orphaned=true`）、`upstream_changed`（`upstream_changed=true`）。既有降级 flags 不改名。
6. **父块文本口径**：`include_parent=true` 时 `RetrievalHit.parent_text/parent_heading_path/parent_page/parent_truncated` 取直接父块（结构父子关系）；父块为章节时 `parent_text` 就是章节标题单行文本（不合成正文）；长段落切窗子块的父块 = 完整段落父块；表行子块父块 = 完整 `table` 块（截断仍保留 `table_key/table_number`）。`max_parent_chars=4000` 超出按句末截断并 `parent_truncated=true`。

### 15.5 Generation / carry / 保留（P8 / P9 与高风险项）

1. **`chunk_generations.stats` 固定 10 键**（整数）：`{"chunk_count", "section_count", "paragraph_count", "table_count", "table_row_count", "carried_edits", "carried_locked", "carried_orphaned", "archived_old", "warnings_count"}`。`warnings` 用独立列。`archived_old` 记录因新代构建而软归档的旧代块数（默认激活不归档旧代行，保持旧代可回滚）。
2. **激活/回滚只动代指针**：`supersede` 只把旧代 `status="superseded"`、写 `superseded_at`，并原子更新 `documents.active_generation`；**绝不把旧代 `retrieval_chunks.status` 改成 archived**。旧代行继续 `active` 但被检索按 generation 隔离。回滚 generation 只翻状态与指针，不删行、不改块修订。物理清理只允许显式运维脚本，不在 W2。
3. **carry 必须复制修订历史**：
   - 新代搬运命中旧代编辑/锁定块时，先复制来源块的全部修订历史到新 `chunk_key`：保持原 `revision/action/before_json/after_json/actor/actor_user_id/note/created_at`，仅把 `chunk_key` 改为新键、`generation` 写新代；快照 JSON 内若含 `chunk_key/generation` 同步改为新值；修订号不变。
   - 随后追加一条 `action="carry"` 新修订：`revision = max(来源最大修订号, 新代块起始修订号) + 1`（无历史时为 1）；`before_json` = 新代上游生成块快照，`after_json` = 搬运后块快照，`actor="system"`，`note="carried from {旧代}"`；新块 `revision` 设为该号。旧块修订历史原样保留。
   - 编辑/回滚/再回滚在新代块上沿用该编号连续递增，保证 `GET /revisions` 可查、rollback 可用。
4. **g1→v2 首次搬运来源（批准只读使用 g1）**：
   - `g1`（旧库块）允许作**只读来源**，不修改 g1 行、不要求回填 `logical_key`。候选来源 = g1 中 `locked=true` 或存在用户编辑/回滚修订（`actor="user"` 且 `action in ("edit","rollback")`）的块。
   - g1 匹配键按需计算：非表格块 `lk:{doc}:{chunk_type}:{evidence_key}`（与 v2 块 `evidence_key` 对齐）；表父块 `lk:{doc}:table:{table_key}`。g1 `table_row` 子块（`editable=false`）不搬运、不视为用户编辑。
   - 匹配 → 按 §15.5.3 复制（修订行 `generation` 写新代）；源为 g1 时旧行保留原样。未匹配 → 作为搬运孤块写入新代（`source_orphaned=true`、`carried_from_generation="g1"`、`index_state="stale"`）。g1 编辑不会被丢弃，切换回 g1 仍完整可用。
5. **锁定语义**：`locked=true` 且从未编辑 → carry 保留文本并 `locked=true`；上游未变则 `index_state="fresh"`、计 `carried_locked`；上游变则 `upstream_changed=true`、`index_state="stale"`，文本仍保留旧值（锁定=冻结）。编辑过（无论是否锁定）→ 计 `carried_edits`（同时保留 `locked`）；`upstream_changed` 判定 = 新代上游文本 hash ≠ 来源块“最后编辑前的基线文本 hash”（=`action="edit"` 的 `before_json` 快照 text；无编辑记录则用锁定快照 text）。`carried_locked` 只计仅锁定未编辑；`carried_orphaned` 为搬运中未匹配的块数（可与其他计数重叠）。
6. **`is_current` 范围（高风险项）**：v2 块的读取/编辑/回滚/锁定/归档按 `documents.active_generation`（或显式 `generation`）+ 文档所有权定位，**不要求 `ParseArtifact.is_current=true`**；v1 旧块（`generation="g1"` 且无 active_generation 或显式 `generation="g1"`）沿用 `is_current=true` 过滤。`chunk_edit` 需据此移除/条件化 `is_current` 过滤，不能影响 v1 既有测试行为。
7. **表格行组默认值与评测门槛**：默认 `table_row_group_max_rows=8`、`table_row_group_max_chars=600` 先不改。B 在 W2 必须用同一评测语料（`eval_db_1399` / `eval_db_tables` 的 v2 迁移副本）复跑 300 题 R@5 与 26 表格题；硬门槛：26/26、串表 0、`chunks_auto` R@5 不低于 0.9472（同脚本同口径）；若行组导致回归，B 提交对照数据并可按选项/默认调整参数（改默认需在交付单列证据），不得静默放宽门槛。

### 15.6 服务层签名、异常与 HTTP 映射（P6 / P7 / D）

1. **facade 已冻结方法**（A 已实现转发；B 在 `ChunksRetrievalService` 实现、`DualRetrievalService` 转发；legacy 缺失时 facade 抛 `ChunkAdminUnavailableError`）：
   ```python
   # 既有（扩展可选参数，向后兼容）
   edit_chunk(*, user_id, chunk_key, text, note=None,
              expected_revision=None, reindex=True, generation=None) -> RetrievalChunk
   rollback_chunk(*, user_id, chunk_key, revision,
                  expected_revision=None, reindex=True, generation=None) -> RetrievalChunk
   # 新增可选能力
   list_chunks(*, user_id, document_id, generation=None, chunk_type=None,
               status=None, page=None, limit=50, cursor=None) -> ChunkListPage
   get_chunk(*, user_id, chunk_key, generation=None) -> RetrievalChunk
   list_chunk_revisions(*, user_id, chunk_key, limit=200) -> list[RetrievalChunkRevision]
   set_chunk_locked(*, user_id, chunk_key, locked, generation=None) -> RetrievalChunk
   archive_chunk(*, user_id, chunk_key, generation=None) -> RetrievalChunk
   restore_chunk(*, user_id, chunk_key, generation=None) -> RetrievalChunk
   list_generations(*, user_id, document_id) -> list[ChunkGeneration]
   build_generation(*, user_id, document_id, parse_artifact_id=None,
                    chunker_version=None) -> IndexReport
   rollback_generation(*, user_id, document_id, generation) -> ChunkGeneration
   ```
   `ChunkAdminService` 为 `@runtime_checkable` 可选协议，**不加入** `RetrievalService` 主协议（legacy/既有 fake 的 `isinstance` 不破坏）。
2. **异常与 HTTP 映射**（`chunk_edit.py` 既有异常 + `contracts.py` 新增异常）：

| 异常 | HTTP | `error_code` |
|---|---|---|
| `ChunkNotFoundError` / `RevisionNotFoundError` / `ChunkGenerationNotFoundError` | 404 | `chunk_not_found` / `revision_not_found` / `generation_not_found` |
| `ChunkNotEditableError` | 409 | `chunk_not_editable` |
| `RollbackError` | 409 | `invalid_rollback` |
| `ChunkRevisionConflictError` | 409 | `revision_conflict` |
| `ChunkInvalidRequestError`（含空 text、非法 limit/cursor/expected_revision<1） | 422 | `invalid_request`（空 text 用 `invalid_text`） |
| `FeatureDisabledError` | 409 | `feature_disabled`（视觉创建用 `vision_disabled`） |
| `ChunkMigrationRequiredError` / `ChunkAdminUnavailableError` | 409 | `not_migrated` |
| 文档不存在/非本人 | 404 | `document_not_found` |

3. **新端点错误体**：`{"detail": "<中文人话>", "error_code": "<上表 code>"}`（状态 404/409/422 业务错误）；FastAPI 默认 401/422 结构校验错误保持默认 `{"detail": ...}` 不改。`detail` 禁止英文栈/字段名。
4. **新端点重索引响应**：`PATCH` / `rollback` 返回 `{"chunk": RetrievalChunk, "reindex": {"synced": bool, "index_state": "fresh"|"stale", "embedding_status": "ready"|"deferred"|"skipped"}}`；映射：请求 `reindex=false` → `skipped`（`synced` 仍为 true 表示 FTS/修订已提交）；`reindex=true` 且返回块 `index_state=="fresh"` → `ready`；否则 `deferred`（`index_state="stale"`，`synced=true`，HTTP 仍 200）。

### 15.7 VisionIngestJob / API 裁决（D 开放问题）

1. **开关语义**：`docwise_weknora_v2_enabled=false` 时：`POST /api/vision/ingest-jobs` → `409 vision_disabled`；`/api/chunks*` 全部 → `409 feature_disabled`。**`GET /api/vision/ingest-jobs*` 与 `POST .../cancel` 对既有任务不受开关门控**（关闭开关后仍可查询/取消，便于清理）；`docwise_weknora_vision_worker_enabled` 只控制 worker 是否轮询 `queued`，不影响 API 受理。
2. **检查顺序（固定）**：认证 401 → 文档加载/所有权 404 `document_not_found` → 功能开关 409（`feature_disabled` / `vision_disabled`）→ 迁移就绪（表/列存在性）409 `not_migrated` → 载荷校验 422 → 业务（idempotency 返回原 job 200）。视觉 GET/cancel：401 → 任务加载+所有权 404 `job_not_found` → 终态冲突 409 `job_terminal`（cancel）。
3. **取消竞态**：`POST cancel` 仅允许 `queued|running`，立即置 `status="cancelled"`、`finished_at=now`、清 `lease_until`；终态再取消 → `409 job_terminal`。worker 在领取、每个 region 前、落库前与终结前检查当前状态；若已 `cancelled` → 停止后续、**不写 `result`、不改状态**（已落库的幂等草稿可保留但 job 仍 `cancelled` 且 `result` 仅在已写入时保留 warning 说明；默认实现应在落库前检查以尽量避免半成品）。终态 `succeeded|partial|failed|cancelled` 不可被 worker 覆盖；worker 终结用条件 UPDATE（`WHERE status='running' AND lease 有效`），影响 0 行则放弃覆盖。
4. **租约回收**：`attempts >= max_attempts(3)` 且租约过期的 `running` 任务 → 置 `failed`、`error_code="worker_abandoned"`（已加入 `VisionErrorCode`）；否则可被重新 claim。worker 崩溃不伪造成功。
5. **幂等**：同 `(document_id, idempotency_key)` 重复 POST 返回既有 job（200，不重置状态）；`idempotency_key` 为 NULL 时不去重。POST 载荷 `regions` 1–20 项、page 合法、bbox 矩形合法；空 `regions` → 422 `invalid_request`。
6. **已有 `routers/decouple.py`**：W3 挂载 `GET /api/decouple/status`，计入 `api.json` 端点总数（见 §15.8）。

### 15.8 D 开放问题裁决（迁移 / API / 计数）

1. **`logical_key` 回填**：**迁移脚本不回填**旧 g1 行（保持 NULL）；新代行由 B 在构建时计算；g1→v2 首次搬运按 §15.5.4 用 `evidence_key`/`table_key` 只读匹配。
2. **`chunk_key` 多代/多 artifact 定位**：v2 `chk2:` key 含 document_id + generation，全局唯一；查询先按 `chunk_key` 查且校验文档所有权。未给 `generation` 时：`chk2:` 精确定位后要求该块所属 generation 等于 `documents.active_generation`（否则 404 `chunk_not_found`）；显式 `?generation=` 时按该代定位（须属于该文档，否则 404 `chunk_not_found`；允许显式访问历史代以支持回滚后编辑，但检索仍只用 active_generation）。v1 `chk:` key 默认在 `generation='g1'` 且 `parse_artifact.is_current=true` 中定位（`is_current` 仅用于 v1），多行同 key 取 `chunk_id` 最大者；找不到 → 404。
3. **`GET /api/chunks` 默认代**：`generation` 参数优先；否则 `documents.active_generation`；若为 NULL 且存在 v1 chunks（`generation='g1'`）→ 返回 g1（`generation:"g1"`）；无块 → `{"items":[],"next_cursor":null,"generation":null}`。**排序与游标**：`ORDER BY ordinal ASC, chunk_id ASC`；cursor = base64url(`"{ordinal}:{chunk_id}"`)，不透明；非法 cursor → 422 `invalid_request`；`limit` 默认 50、范围 1–200。响应 `{items, next_cursor, generation}`。
4. **错误体**：见 §15.6.3（`detail` + `error_code`）。
5. **迁移 SQL 默认值**：所有新增 NOT NULL 列用 SQLite `ALTER TABLE ... ADD COLUMN ... DEFAULT ...` 显式默认值，且与 models.py 一致：`tables`: `has_spans 0`、`render_format 'gfm'`、`cell_spans '[]'`、`header_row_count 0`；`retrieval_chunks`: `generation 'g1'`、`chunker_version 'chunk-indexer-1.0.0'`、`node_ids '[]'`、`protected_kinds '[]'`、`upstream_changed 0`、`source_orphaned 0`；`parse_artifacts.parser_supports '[]'`；`retrieval_chunk_revisions.generation` 为 NULL。新列总数 = **21 列**（原 §11 的 20 列 + `retrieval_chunk_revisions.generation`），新表 3 张，新索引 4 个（`uq_chunk_generations_doc_active` 部分唯一索引 + `ix_retrieval_chunks_doc_generation` + `ix_retrieval_chunks_logical_key` + `ix_retrieval_chunks_chunk_key`；`chunk_generations` 另含 `uq_chunk_generations_doc_generation` 唯一约束与 `ix_chunk_generations_doc_status`）。迁移脚本 `migrate_weknora_v2.py` 必须 dry-run/apply/rollback/重迁幂等、写前备份、标记 `weknora_v2_20261225`、只增不删旧表数据；回滚删 3 表 + 21 列 + 4 索引。
6. **端点计数**：W3 新增 **12** 个端点（`/api/chunks*` 8 + `/api/vision/ingest-jobs*` 4）+ 挂载既有 `GET /api/decouple/status` 1 个 = **13 个 anchors**；`api.json` 由 A 在 W3 更新：`declared_endpoint_count 90 → 103`、`anchors` 追加 13 条。W1/W2 期间契约闸保持 90=90=90。D 在 W3 交付单给出 13 条端点表供 A 写入。
7. **DB 迁移脚本归属 D；W1 结束前只落表结构代码（A），脚本 W3 交付**。

### 15.9 未决/仍需负责人拍板项

- 主库迁移与默认开关切换：仍等负责人单独批准（W4 副本演练后申请）。
- 严格通过率评测若需批量 DeepSeek：W4 前另报请求数/token 等批准。
- 其余裁决均在本节授权范围内，无需再等。

---

## 16. W2 验收补记（2026-12-25，冻结口径澄清，不改前文）

1. **`embedding_cache` 统计口径定稿**（与 B-W2-2 实现对齐，澄清 §15.4.1 措辞）：
   - `query_embed_calls`：**dense 阶段的 query 解析步骤计数** —— 进入 dense（有候选且未在更早阶段降级）即计 `1`（即使 query/候选全部命中缓存、未发生 provider HTTP 调用；provider 调用失败也计 1）；`mode=fts` 跳过 dense 为 `0`。不是 HTTP 请求数。
   - `embedded_texts`：本次实际送入 `embed_texts` 的**去重候选**文本条数（不含 query；全部命中为 `0`）。query 与候选 miss 合并为一次批量调用，query 文本允许写入同一缓存表（内容寻址，模型/版本隔离）。
   - `cache_hits + cache_misses == candidate_total`；`persisted=false`（表缺失/不可用）时 `cache_hits=0`、`cache_misses=candidate_total`、`embedded_texts` 为实际补算条数；`legacy` 后端/legacy 结果 `embedding_cache={}`。
   - `stages[dense]` 同步带 `cache_hits/cache_misses/query_embed_calls`；`RetrievalResult.embedding_cache` 六键固定不变。
2. **父块上下文进入 Q&A / Agent（W3 口径）**：`API`（`api_adapter`）与 Agent 适配器对 v2 命中（有 `parent_text`）按「若 `parent_text` 包含 `hit.text`（去空白规范化后子串）则用 `parent_text`；否则 `hit.text + "\n" + parent_text`」组装上下文；`source_id` 仍对应原 hit；旧 legacy 命中/旧响应字段不变。`routers/ask.py` 解耦分支传 `include_parent=True`。
3. **W2 遗留承接**：C 的 `docs/weknora/fixtures/parse_artifact_v2_sample.json` 端到端链路（fixture → Chunker v2 → generation → retrieve → edit/rollback/revisions）由 B-W3-1 补集成测试；真实 15 文档重建 v2 代在 W4 影子/验收阶段执行（W2 的 R@5 复核基于 g1 回退行 + v2 检索/缓存/父块链）。
4. **评测波动记录**：免费 rerank 服务（`bge-reranker-v2-m3`）存在逐次排序抖动；W2 三次同语料有效运行 `chunks_auto R@5` = 0.9472 / 0.9456 / 0.9472（中位 0.9472；差异仅 1 题 `S02-232` 的第 2 个金标页在 top5 边界翻转）；确定性链路（`chunks_fts` 0.8228、`legacy_fts` 0.7878、`chunks_auto_rrf` 0.9311）三次完全一致；26 表格题三次均 26/26、串表 0。W4 正式验收对 rerank 相关指标须采用**多次运行（≥3 次）中位数 + 报告区间**，并同轮报告 `legacy_auto` 对照；不得挑选单次最优或静默放宽阈值。

## 17. W3 验收补记（2026-12-25，冻结口径澄清，不改前文）

1. **W3 端点与契约**：新增 13 条路由（`/api/chunks*` 8 条、`/api/vision/ingest-jobs*` 4 条、既有 `GET /api/decouple/status` 1 条）已挂载并写入 `backend/.contract/api.json`（`declared_endpoint_count` 90→**103**）与 `docs/contracts/api.md` §2.13。检查顺序（认证 401 → 文档/块 404 → 开关 409 → 表/列缺失 409 `not_migrated` → 校验 422 → 业务）与错误体 `{"detail","error_code"}` 按 §15.6/§15.7 执行；视觉 GET/cancel 不受开关门控。4 个写路由采用 `request.body()` 手写 JSON 校验（OpenAPI 无 requestBody schema），属为满足"开关/迁移先于载荷校验"的实现选择，不改契约。视觉列表游标 `base64url("job:<job_id>")`、`ORDER BY job_id DESC`、`limit` 1–100（默认 20）由此冻结。
2. **视觉 worker 生命周期接线口径**：`backend/app/worker.py::VisionWorkerRuntime` 由 `main.py` lifespan 启停（先于翻译 worker 停止）；仅当 `docwise_weknora_v2_enabled=true` **且** `docwise_weknora_vision_worker_enabled=true` 时启动 daemon 轮询线程（不阻塞启动）；默认全 false 不建线程；重复 `start()` 返回 False；`stop()` 幂等（置 stop_event + join 5s）；启动失败只记日志不拖垮主服务。测试环境默认开关 false，不自动启动。
3. **W3 波末实测记录**：后端全量 **1531 passed**（W2 1419 + B 16 + D 38 + C 50 + A 8）；ruff 干净；前端 66 files/815 passed + `vite build` 成功；契约闸 103=103=103；泄漏扫描 0；两处受保护改动与主库 `docwise.db` sha256 `26faf405…` 未变；默认开关全关；DeepSeek 0、glm-4v-flash 0。检索指标（`.w2_a_verify` 副本，同语料同脚本）波末三次 `chunks_auto R@5` 均为 **0.9472**（中位 0.9472）；26 表格题三次均 26/26、串表 0、mean_rank 1.00；免费模型：bge-m3 HTTP 0（缓存命中 82,652/次）、rerank 3×652 次 / 4,519,692 tokens。
4. **W3 遗留**：D-W3-2 前端未交付 → W3 结论 `INTEGRATED_WITH_BLOCKERS`（唯一阻塞）。补齐 D-W3-2 或负责人书面豁免后转 `INTEGRATED` 并生效 W4 开工令。主库迁移与默认开关切换仍须负责人单独批准（W4 副本演练后申请）；W4 严格通过率评测如需批量 DeepSeek 调用，先报量等批准。
5. **D-W3-2 补齐与 W3 转正（2026-12-25 22:40）**：D-W3-2 前端（`weknoraApi.js`/`weknoraText.js`/`ChunkAdminPanel.vue`/`VisionJobsPanel.vue`/`WeKnoraView.vue` + 最小扩展 `App.vue`/`router.js`/`ReadView.vue`，25 vitest 用例）合入集成分支 `0b4ec8d`；前端全量 **67 files / 840 passed** + `vite build` 成功；后端仍 1531 passed；契约闸 103=103=103；泄漏 0；受保护文件与主库未变。W3 结论由 `INTEGRATED_WITH_BLOCKERS` 转 **`INTEGRATED`**，W4 开工令生效。前端已知限制（文档编号手输、视觉开关靠 409 `vision_disabled` 识别、块列表游标栈不跳页、未做真实浏览器 E2E 冒烟）不阻塞 W4。

## 18. W4.5 裁决补记（2026-12-26，冻结口径，不改前文）

1. **查询期 active-only FTS（CI-1 终局，不改持久 schema）**：`ChunksRetrievalService._fts_search` 每次 FTS 查询在连接级临时表 `temp.retrieval_chunks_fts_scope`（FTS5 trigram，列 `chunk_key UNINDEXED, text, markdown`，rowid=chunk_id）装入**当前用户 + active 代（或显式 `generation=` 指定代）+ `status='active'` + 文档有效（active/未归档未删）+ v1 当前产物可见性**的语料（与 `_scope_sql` 的 `corpus_only` 同口径），并在该临时表上计算 `bm25()`；结果再按完整查询作用域（`document_ids`/filters/`chunk_levels`/切窗父块排除）过滤。**不删除/不改写历史代行、不改 `retrieval_chunks_fts` 持久 schema/触发器**；显式 `generation=` 查询语料=该用户该代，仍可用且结果可复现；`bm25` 不再受历史代/归档/他用户行影响。Schema 级常驻 active FTS 表（D 方案 A/B、迁移 `--fts-active`、`_migration_fts_snapshot`、强顺序保护）**本波不立项（预留/backlog）**，如未来生产规模需要再按迁移窗口立项。
2. **切窗父子检索口径（CI-3 冻结，B-W4-1 已实现）**：默认作用域下"有子窗的父段落"只作上下文（`include_parent` 仍返回完整父段落），不参与 FTS/短词兜底/dense/最终 top-k 召回；同一父段落的多个子窗在 FTS、dense 候选与最终 top-k 中只保留排序最优 1 个；显式 `chunk_levels` 过滤行为不变；表格父块/表行块不受影响。
3. **合并与表块规则（CI-4 冻结）**：短段合并必须**同页**且命中证据页与节点页一致（跨页不合并；合并块 `page` 与 `evidence_keys` 页一致）；同 `table_key` 多表节点只建 1 个表块（有/无 Table 对象两路径，无重复 logical_key）；合并块保留全量 `evidence_keys` 与首证据定位。
4. **结构化短块合并边界（W4.5 冻结，通用版面启发式）**：短块（< `chunk_size_min`=120 字）且 `markdown` 多行（≥2 非空行）、各行均不以句末标点收尾、最长行 ≤60 字的块（作者/单位/图注类）不参与短段合并（既不作合并起点也不被并入）；不按题目/文档特判。
5. **候选池默认（冻结）**：`top_n=8`（FTS 前 8 进 RRF、dense 取前 8、union ≤2×top_n 进 rerank）；放宽至 12/16 确定性候选召回更高但 RRF@5 不升且 rerank 成本增加，不采用；契约默认参数 `chunk_size_max=900` / `chunk_size_min=120` / `overlap_chars=80` / `parent_child=true` / `min_paragraph_merge=true` 不变。
6. **暂缓/backlog 项**：`Evidence.evidence_type` 落库（需 `evidence_items` 新列）暂缓；组合块"仅作派生视图"契约级方案不立项；运行时 `.md` 源解析器不立项；连接级 FTS 缓存列为可选性能优化。`StructureNode.block_id` / `caption_of_node_id` / `column` 为批准的 JSON 级可选字段（默认缺省/null，不改 DB schema）。
7. **验收口径**：干净副本=全新复制 `.w2_a_verify/eval_db_1399_a.db`/`eval_db_tables_a.db` → 集成分支代码重建一次（不叠加旧 v2 代）；`chunks_auto R@5` 3 次中位 ≥0.9472（报区间 + 同轮 `legacy_auto` 对照）、表格 26/26 串表 0、degraded 0；W4.5 候选实测 0.9506/0.9522/0.9522（中位 0.9522）。
