# W1 开工令草案（待负责人确认后由负责人转发）

- 状态：**草案，未发出**；负责人确认后按此全文转发（可拆给对应组）。
- 波次：W1 结构化 Markdown 与表格 v2、DOCX Parser（全局运行子 Agent ≤4）。
- 基线：`81fffcd8a015c708ac2360756e2bba28170ce571`（`refactor/decouple-integration`）
- 前置：v2 契约已冻结（`docs/contracts/weknora-agent-v2.md`）、所有权表已冻结（`docs/weknora/ownership_v2.md`）。

## 0. 各组本波范围一览

| 组 | 任务 | 写入代码 | 子 Agent 配额 | 说明 |
|---|---|---|---|---|
| A | A-W1-0：契约代码落地（models/contracts/config 追加字段与表） + 集成分支准备 | 是（仅共享文件） | 0 | 在集成分支直接提交 |
| A | A-W1-1：C 交付集成 + 全量回归 + 契约闸 + 泄漏扫描 | 是（合入/记录） | 0 | 波末执行 |
| C | C-W1-1：Markdown v2 结构化节点 + 保护区（`parse_artifact.v2`） | 是 | ≤2（含后台未结束） | `docwise_worktrees/parser` |
| C | C-W1-2：Table v2（GFM/HTML 双表示 + `cell_spans` + 判定规则） | 是 | （与 C-W1-1 合计 ≤2） | 同上 |
| C | C-W1-3：DOCX Parser（统一 ParseArtifact v2 契约） | 是 | 同上 | 同上 |
| B | B-W1-R：只读评审 v2 契约（chunker v2 + embedding cache + generation 搬运算法），交字段/接口 proposal | **否** | 0 | 不建分支、不改代码 |
| D | D-W1-R：只读评审新 API/迁移脚本范围，交端点清单草案与迁移表结构核对 | **否** | 0 | 不建分支、不改代码 |

> 全局同时运行子 Agent ≤4：本波 C 最多 2 个，其余为 0。B/D 评审不启动子 Agent。

## 1. A-W1-0（A 自己做，W1 第一件事）

- 修改 `backend/app/decouple/contracts.py`：`CONTRACT_VERSION="weknora-v2.0"`；追加 `SCHEMA_VERSIONS` 新键；追加枚举 `StructureNodeType/ProtectedRegionKind/TableRenderFormat/ChunkGenerationStatus/VisionJobStatus`；新增 dataclass `StructureNode/ProtectedRegion/TableCellSpan/ChunkGeneration/EmbeddingCacheKey/VisionIngestJob`；对 `ParseArtifact/Table/RetrievalChunk/RetrievalChunkRevision/RetrievalQuery/RetrievalHit/RetrievalResult/IndexOptions/IndexReport` **只追加带默认值的字段**。
- 修改 `backend/app/models.py`：新增表 `chunk_generations`、`embedding_cache`、`vision_ingest_jobs`；为 `documents/parse_artifacts/tables/retrieval_chunks` 追加契约 §11 列（全部 nullable 或带默认值）。
- 修改 `backend/app/config.py`：追加 §10.1 配置项（默认全关/默认值见契约）。
- 修改 `backend/tests/test_decouple_contract.py`（或新增 `test_weknora_contract.py`）断言新字段/新表存在、旧字段未变。
- 通过：`ruff check .`、`tests/test_decouple_*.py`、全量 `pytest`（提交前置，1278+ 全过）、`check_contract.py` 仍 90=90=90（本步不加路由）。
- **不迁移主库、不切默认开关、不改 v1 行为**。

## 2. C-W1 开工令正文（转发给 C）

**范围**：只做解析层（C 独占文件）；不碰 `models.py/contracts.py/config.py/main.py`、不挂路由、不接 worker、不碰检索/前端/翻译线 OCR/`engine/**`。

1. **分支/worktree**
   - `git worktree add ../.weknora_worktrees/parser -b refactor/weknora-parser 81fffcd`（在 `docwise-web` 主仓执行；worktree 路径 `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`）。
   - 任务分提交：Markdown v2 / Table v2 / DOCX 三个逻辑提交（可再拆子提交），每任务一个交付单 `docs/weknora/C_W1_<任务>_delivery.md`。

2. **C-W1-1 Markdown v2 与结构节点**（`parsers/markdown_builder.py` 及新增模块，纯函数）
   - 输入：现有各 parser 产出的块/页结构（保持 v1 兼容路径不改默认行为）；输出 `ParseArtifact v2` 的 `markdown_doc` + `structure.nodes` + `protected_regions`，字段严格按契约 §1。
   - 必做：
     - `StructureNode` 全字段，`node_id=n:{doc}:p{page}:{seq}` 稳定；`anchor` 写入 Markdown（`<a id="..."></a>`）；`char_start/char_end` 指向文档 Markdown；
     - 标题层级沿用 `heading_level()` 口径；`heading_path` 栈；`title` 不进章节栈；
     - 保护区识别：fenced/inline code、公式（`$$…$$`、`\[…\]`、`\begin{env}…\end{env}`、行内 `$…$`）、链接（`[t](url)`、裸 URL）、表格（GFM 管道表 / HTML 表）→ `ProtectedRegion{kind,start,end,...}`；
     - 表格区域与 `Table` v2 的 `table_key` 关联；推不出的定位字段一律 `null`，不编造。
   - 单测（新增 `tests/test_decouple_parser_v2_markdown.py`）：节点顺序/id 稳定/锚点存在、保护区偏移可用（切出片段 == `region.text`）、公式/代码不被改写、无标题时不瞎造层级、`title` 不在 heading_path。

3. **C-W1-2 Table v2**（`parsers/table_extractor.py` + 新增渲染模块）
   - 字段按契约 §2：`has_spans/render_format/gfm_markdown/html_markdown/cell_spans/header_row_count/caption_text`；`header_rows`/`rows` 矩形网格、从属格 `""`。
   - 判定规则确定性实现：
     - 有 span>1 / 块级单元格内容 / 表头跨行 → `html`（`gfm_markdown=None`，`html_markdown` 完整 `<table>`，HTML 转义，无样式/脚本）；
     - 否则 `gfm`（`|` 转 `\|`、换行 `<br>`、分隔行）；
     - 跨 header→body 合并拆格 + warning `span_split`；网格重叠 warning `cell_overlap`；网格与 `cell_spans` 不一致标 `quality.trust="suspect"`。
   - 保留 v1 行为可回退：v2 通过显式开关/选项启用（如 `ParseOptions.extra["table_v2"]=True` 或 `table_schema_version`），默认行为不破坏现有 288 解耦测试。
   - 单测（`tests/test_decouple_parser_v2_table.py`）：简单表 GFM；含 rowspan/colspan 表必须 HTML 且 `gfm_markdown is None`；跨区合并 warning；单元格转义；表头 0 行/多行；与 `markdown.v2` 的保护区 `table_key` 对齐；文本可被 HTML 解析器还原行列网格。

4. **C-W1-3 DOCX Parser**（新增 `parsers/docx_parser.py` + 注册到 parser 工厂）
   - 纯本地、不调模型；解析标题/段落/列表/代码/公式（OMML→LaTeX 能转则转，失败保留文本+warning）/表格（走 Table v2）/图片占位（只记录，不落二进制）；输出 `ParseArtifact` v2（`parser="docx"`，`parser_version` 必填），沿用 `pages` 结构（页号可用逻辑页或统一 1，需在交付单说明口径）。
   - 损坏/加密/空 DOCX → 诚实 `status="error"|"unavailable"` + warnings，不伪造内容。
   - 单测（`tests/test_decouple_parser_v2_docx.py`）：用测试内生成的最小 DOCX（不提交大文件/用户文档）覆盖标题/列表/表格/代码/公式/损坏文件；断言节点与 markdown 结构。
   - 依赖：若需新增 Python 依赖（如 `python-docx`），**先提给 A 审批**（写进 pyproject 只能由 A 做或 A 批准后加入），优先使用环境已有库。

5. **C 交付单要求**：commit SHA、改动文件、公开函数签名、真实测试输出（新测试 + `tests/test_decouple_parser*.py` + `ruff check .`）、限制/未覆盖、回退方式、样本验证（实际跑 1–2 份样本的节点/表格统计，不贴敏感原文）；推 origin + gitee（`refactor/weknora-parser`）；不强推。

## 3. B / D 本波动作（只读，不建分支）

- **B-W1-R**：只读评审 `docs/contracts/weknora-agent-v2.md` §3–§7、§10，提交 proposal（写进 `docs/weknora/B_W1_proposal.md`？**不写仓库**，直接在回复里交 A/负责人）：需确认的字段/接口清单、chunker v2 模块拆分、generation 搬运匹配算法细节、embedding cache 读写与批量补算流程、预计测试点。**不改任何代码、不建 worktree**。
- **D-W1-R**：只读评审契约 §8–§11，提交：新增端点清单草案（方法/路径/响应码/权限）、`api.json` 需追加条目数、迁移脚本新表/列与幂等检查点、验收工具需求清单。**不改任何代码、不建 worktree**。

## 4. W1 全局红线（重申）

- 不合并 `main`；主库不迁移不写入；默认开关保持 `false + legacy`。
- 两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）不触碰、不暂存、不提交。
- 不砍/不改/不替换翻译线 OCR（BabelDOC/PDFMathTranslate）；`engine/**` 不碰。
- Key 只在本地 `backend/.env`，不进仓库/日志/测试/报告；本波不需要 DeepSeek（0 次），需调用免费模型须记录量并限速。
- 子 Agent 全局同时 ≤4（C ≤2，其余 0）。

## 5. 波次完成判定（A 汇总后回报）

- C 交付已合入集成分支；`ruff check .` 干净；全量 `pytest` 全过（含新增测试）；契约闸 90=90=90（本波无新路由）；泄漏扫描 0 命中；v1 解析/检索行为零回归（288 解耦测试全过）；无主库改动；origin+gitee 已推。
- A 回报格式：`INTEGRATED` / `INTEGRATED_WITH_BLOCKERS` / `REJECTED` / `WAITING_OWNER_DECISION`；仅 `INTEGRATED` 才可进入 W2（Chunker v2 + generation + embedding cache + 父子上下文）。
