# 阶段0 · 0.1 仓库真实基线报告

| 项 | 值 |
|---|---|
| 分支 | `stage0-baseline`（独立分支，未改 `main`） |
| 起始提交（基线 SHA） | `914b521cf2ee9aff39892d7b6b3836de7752de44`（`origin/main`，PR #184） |
| 本报告产出时的提交 | `784b841`（前置 `stage0(0.8a)`：移除 `temp_backend.log` 跟踪 + `.gitignore` 补 `*.log`） |
| 基线日 | 2026-12-24 |
| 跟踪文件 | 基线 **480** 个 → 移除 1 个 0 字节日志后 **479** 个 |
| 性质 | 只读核对 + 实跑现有测试；**未修改任何生产代码、未调用付费 API、未读取 `.env` 的值** |

> ⚠️ **两条 OCR 线（负责人 2026-12-24 第一次纠正；第二次纠正补充边界 1–4，覆盖提示词与旧计划中一切冲突口径）**
> - **线①「结构保留型翻译链路的 OCR」= 冻结保留，不评估替换、不动依赖、不动实现**：`engine/` 内置的排版翻译引擎（`engine/pyproject.toml:37` 声明 `rapidocr-onnxruntime>=1.4`，`engine/docengine/ocr.py` 161 行）在扫描件上的 OCR 属于 BabelDOC/PDFMathTranslate 排版翻译链路；`backend/scripts/ocr_blocks.py` 同样归此线冻结。阶段0 **只读确认它存在、能跑、未被改动，不重新评估去留**。
> - **线②「问答/Agent 拆文档那条线的独立 OCR」= 唯一被评估、唯一可被替代的那条**：不引入 PaddleOCR/Tesseract；图表/表格/公式/扫描页由 `glm-4v-flash` 视觉直读；**0.6 只针对这条线**。
> - **边界 1（复用可，冒充不可）**：翻译线 OCR 产物允许被问答线**复用**，但必须经**证据适配**，**不得直接标 `verified_text`**；为此在四档证据之外**新增 `ocr_unverified` 证据状态**（即状态集为 `verified_text / verified_cross_modal / ocr_unverified / visual_only / conflict` 五档）。复用时必须核对「原始块 ↔ 合并块」映射关系与坐标系（旋转 / CropBox / DPI / 原点）。
> - **边界 2（两条线不得互为运行依赖）**：没跑翻译（没有翻译线产物）时，问答入库/检索/问答必须照常工作；视觉 API 不可用时不得影响翻译线。
> - **边界 3（视觉按需，不做默认全文 OCR）**：视觉模型只按需触发；普通扫描正文**优先复用已有 OCR 产物**，只有图表 / 复杂表格 / 公式等才上视觉。
> - **边界 4（0.6 拆四段）**：`0.6.1` 翻译线 OCR 只读确认（不重新评估去留）｜`0.6.2` 问答线：原生文本 + 视觉直读基线｜`0.6.3` OCR 产物复用验证（只验价值，收益不明显就两条线独立产出）｜`0.6.4` Docling/MinerU 对照。
> - **写作红线**：本报告与后续全部报告里，两条线**分开写**；**禁止**把「砍 OCR」写成全局结论，只能写「砍**问答/Agent 拆文档线的独立 OCR（线②）**」。

---

## 0. 结论摘要（10 条，均可回溯到文件:行号或实测命令）

1. **真实架构是一个模块化的 FastAPI 单体 + 内置引擎子进程**：65 条路径 / **86 个 HTTP 操作**（从 `app.openapi()` 实测），18 个 router 文件 + `main.py` 的 `/api/health`；**契约闸真实通过**（`backend/.contract/api.json` 声明 86、anchors 86、expected_new 0，`scripts/check_contract.py` 退出码 0）。所谓「86 个锚点、68 是旧口径」**已过时**——当前 86 与代码严格一致；漂移发生在**人读文档**里（见 §12）。
2. **数据模型是 23 张 ORM 表**（`backend/app/models.py`，逐类点数），不是契约文档写的「已有 7 张 + 新增 11 张 = 18」。本地真实库有 31 张表（含 FTS5 影子表等）。
3. **证据定位的真实实现**：`task_blocks` 一行 =（`task_id`, `block_id` 文本, `text`, `translated`, `status`, `error`, `layout` JSON）。`block_id` 形如 `p{页序}_b{块序}`，**页序从 0 起**；**没有** `page`、`bbox` 列——页号只能从 `block_id` 解析或在渲染层由 `layout.y0/page_h` 推；**没有** 独立的「出处表」或「引文证据表」。
4. **两条 OCR 线的真实位置（负责人 2026-12-24 两次纠正后的口径）**：**线①（冻结保留）**= 排版翻译链路里的 OCR，含 `engine/` 内 `rapidocr_onnxruntime`（`engine/pyproject.toml:37`、`engine/docengine/ocr.py`）以及引擎 Python 里跑的 `backend/scripts/ocr_blocks.py`（`ocr_blocks.py:303`），由 `engine/native.py` → `open_source.py` 在「无文字层」时兜底调用；**线②（阶段0 唯一评估对象）**= 问答/Agent 拆文档线的独立 OCR——**当前代码里并不存在**（`ask.py` 只读 `task_blocks`，没有任何 OCR 调用），所以 0.6 是「不引入 PaddleOCR/Tesseract、以 `glm-4v-flash` 视觉直读替代」的验证，而不是拆现有代码。
5. **检索与问答是「全量入上下文 + FTS5 trigram 兜底」，没有任何向量/rerank**：`routers/ask.py:164` → 总字符 ≤ `docwise_ask_full_context_max_chars`（默认 300,000，`config.py:47`）全量送 `llm.answer_question`；超阈值才走 `_fts_search`（`ask.py:80`，Top8）。**`services/search.py` 是第二份 FTS 实现**（供 Agent 用），与 `ask.py` 里的 `_query_tokens/_fts_search` **代码重复**（口径漂移隐患）。
6. **模型调用只有一个出口 `app/llm.py`**：`httpx.post` 同步、180s 超时、**无重试/无熔断/无流式**（`llm.py:69-87`）；**模型名兜底写死 `deepseek-chat`**（`llm.py:75`），与固定套装要求的 `deepseek-flash` **不一致**（是否被 `DEEPSEEK_MODEL` 覆盖，值未读、**未核实**）。
7. **Agent 是「自研 ToolSpec/Pack/Scene + pydantic-ai 运行时」，不是 MCP**：18 个 Pack、**32 个工具**、2 个 Scene（`read_ask` / `write_compose`，各挂 15 个工具），`app/agent/registry.py` 自动发现；只有 `agent/runtime.py` import `pydantic_ai`；**全仓无任何 MCP/fastmcp 代码**（grep 0 命中）。
8. **Worker 是单进程串行**（`worker.py:75` 文档串、`:134` 日志「单进程串行」）：`asyncio.Queue` + 启动恢复 + 行锁认领（`UPDATE ... WHERE status='pending'`，`_claim` 在 `worker.py:238`）+ 线程池跑引擎子进程；**一个任务跑的时候其余排队**。
9. **自研可逆加密确实存在且只用于「每用户自带模型 key」**：`agent/crypto.py:37/47`，HMAC-SHA256-CTR 流加密 + 16 字节 tag；**无 `DOCWISE_SECRET` 就拒绝落库**。本地 `backend/.env` 的键名只有 5 个：`DATABASE_URL / DEEPSEEK_API_KEY / DEEPSEEK_MODEL / DOCWISE_LEGACY_OWNER / DOCWISE_DEMO_AUTOLOGIN` → **缺 `DOCWISE_SECRET`、缺 `SILICONFLOW_API_KEY`、缺 `ZHIPU_API_KEY`**（`.env.example` 也没有后两者）。
10. **测试与 CI 实测全绿**：后端 `pytest` **755 passed**（73.38s）、`ruff check .` 干净、契约闸 86/86、前端 `vitest` **760 passed / 61 文件**（17.5s 一次 / 28.6s 一次）；CI 已是**两个 job**（`ci.yml` 后端 `backend-health` 9–53 行 + 前端 `frontend` 55–75 行），而 `docs/contracts/frontend.md:15` 仍写「CI 里没有前端任务」。

---

## 1. 阅读范围（实际读过的文件）

| 文件 | 读法 | 用途 |
|---|---|---|
| `backend/app/models.py` | **全文 615 行** | 23 张表、列、注释口径 |
| `backend/app/main.py` | **全文 356 行** | 启动顺序、`_ensure_schema`、路由挂载、健康检查、同源托管 |
| `backend/app/db.py` | **全文 93 行** | WAL/busy_timeout PRAGMA、`ensure_fts` FTS5 表与触发器 |
| `backend/app/services/search.py` | **全文 158 行** | Agent 侧 FTS 检索实现 |
| `backend/app/routers/ask.py` | **全文 240 行** | 问答主路径（全量 / FTS） |
| `backend/app/llm.py` | **全文 274 行** | DeepSeek 调用、提示词、JSON 抢救 |
| `backend/app/config.py` | **全文 96 行** | 配置项与默认值、`.env` 读取 |
| `backend/app/engine/base.py` | **全文 141 行** | `BlockState`/`TranslationResult`/`TranslateRequest` 契约 |
| `backend/app/engine/registry.py` | **全文 53 行** | 档位 → 引擎映射、语言对判定 |
| `backend/app/engine/native.py` | **全文 96 行** | 中文文献取字引擎（含扫描件 OCR 兜底） |
| `backend/app/agent/crypto.py` | **全文 67 行** | 自研加密实现 |
| `backend/app/agent/contracts.py` | **全文 89 行** | `ToolContext`/`ToolResult`/`ToolSpec`/`Pack`/`Scene` |
| `backend/app/agent/registry.py` | **全文 69 行** | 自动发现与白名单展开 |
| `backend/app/worker.py` | **片段**：74–203、260–519 + 全文函数索引（grep） | 循环、认领、进度、落库、取消 |
| `backend/app/engine/open_source.py` | **grep 结构**（函数/字段） | 子进程调用、`result.json` 收集字段 |
| `backend/app/agent/runtime.py` | **grep 结构 + 头部注释**（未逐行读 645 行） | 唯一 import pydantic_ai、工具装配 |
| `backend/app/routers/agent.py` | **grep 路由清单** | 6 个 agent 端点 |
| `backend/scripts/ocr_blocks.py` | **grep 头部 + 依赖 import** | 线① OCR 的入口与依赖（冻结，不评估） |
| `frontend/src/*` | 目录清单、`views/*.vue` 行数、`package.json`、测试文件数 | 前端真实形态 |
| `docs/contracts/{api,data-model,frontend}.md`、`docs/ARCHITECTURE.md`、仓内 `AGENTS.md` | 头部/关键断言 + grep | 找漂移 |
| `.github/workflows/ci.yml`、`.gitignore`、`engine/pyproject.toml`、`engine/THIRD_PARTY/NOTICE.md` | 全文/前 45 行/前 30 行 | CI、忽略规则、引擎依赖与许可 |

**未核实 / 未读（明确标注，不用推测代替）**
- 未打开 `backend/.env` 的值、未打开 `资料/API_KEY.env`（只看到文件名，见 §13）。
- 未逐行读 `worker.py` 520–625、`agent/runtime.py` 全文、`blocktypes.py`（601 行）、`routers/tasks.py`（930 行）、`routers/drafts.py`（526 行）、`routers/me.py`（790 行）——它们的对外路由数已由 OpenAPI 实测覆盖，内部细节留待相关任务（0.4/0.5/0.8）再读。
- 未比对 `engine/docengine/` 与上游 BabelDOC / PDFMathTranslate 的实际 diff（只在 `NOTICE.md` 读到版本：PDFMathTranslate 1.9.12、BabelDOC 0.2.33，均 AGPL-3.0）。
- 未跑端到端上传/翻译（会改本地库与写磁盘，0.1 只读）。
- 未核 `docs/design/product-form.html` 与前端实现是否一致。
- 未核 `frontend/dist` 是否与源码同步（`dist/` 被忽略，不入库）。
- 未核「本地库 55 任务 / 4482 块」的产生时间/归属，仅作现状量级。

---

## 2. 架构现状图（按代码实测）

```mermaid
flowchart TB
  subgraph FE["frontend/ (Vue3 + Vite，纯 JS 无 TS)"]
    V["views/*.vue ×11<br/>App.vue 906 行"]
    C["components/*.vue ×24"]
    S["stores/*.js ×10"]
    T["tests/*.test.js ×61 / 760 条"]
    V --> S --> C
  end

  subgraph BE["backend/app (FastAPI 单体)"]
    M["main.py：lifespan 建表→_ensure_schema→ensure_fts<br/>→注入引擎env→归属老任务→回收磁盘→起 worker"]
    R1["routers/tasks.py (13) · ask.py (1)"]
    R2["routers/drafts 11 · me 10 · auth 7 · agent 6<br/>admin 5 · memory 5 · collections 4 · ledger 4<br/>check 3 · materials 3 · smart_collections 3<br/>block_events 3 · tags 2 · draft_export 2<br/>bibliography 1 · + /api/health"]
    L["llm.py：httpx.post 同步 180s<br/>model 默认 deepseek-chat"]
    AG["agent/：pydantic_ai runtime<br/>18 Pack / 32 Tool / 2 Scene"]
    Q["services/search.py<br/>FTS5 trigram + LIKE 兜底"]
    Q2["ask.py 内自带一份 _fts_search"]
    W["worker.py：单进程串行<br/>asyncio.Queue + 行锁认领 + CancelToken"]
    E["engine/：Tier fast→OpenSourceEngine(子进程)<br/>medium→MediumEngine；中文对→NativeEngine"]
  end

  DB[("SQLite (WAL, busy_timeout=5000)<br/>23 ORM 表 + FTS5 虚表 + 影子表 = 31 表<br/>无 Alembic；迁移=create_all+手写 ALTER")]
  ENG["engine/.venv（独立 Python）<br/>内置排版翻译引擎（AGPL-3.0）<br/>★线① OCR rapidocr-onnxruntime 保留"]

  V -->|"Bearer token (api.js)"| R2
  R1 --> L
  R2 --> DB
  AG --> Q
  AG --> L
  R1 --> W
  W --> E
  E -->|"subprocess + engine.log 轮询"| ENG
  ENG -->|"result.json: blocks/mode/regions/structure"| W
  W -->|"落库 task_blocks / tasks"| DB
  Q --> DB
  Q2 --> DB
```

**启动顺序（`main.py:202-226`，实测顺序与注释一致）**：建目录 → `Base.metadata.create_all` → `_ensure_schema()`（`main.py:61-146`，手写 `ALTER TABLE tasks ADD COLUMN ...`）→ `ensure_fts()`（`db.py:42-93`，**每次启动 DROP 表重建 + rebuild**）→ `_inject_engine_env()` → 清理过期会话 → `_assign_legacy_tasks()` → `_reclaim_disk()` → 起 `TranslationWorker`。

---

## 3. 数据模型现状（23 张表，`models.py` 逐类核实）

| # | 表 | 行 | 关键列 / 口径 |
|---|---|---|---|
| 1 | `tasks` | 27 | `user_id, filename, original_path, source_lang, target_lang, tier, translated_path, dual_translated_path, status, progress, text_source, stage, eta_seconds, started_at, finished_at, error_message, last_read_page, regions(JSON), structure(JSON), archived_at, deleted_at, reading_status` |
| 2 | `task_history` | 104 | `task_id, action, detail` |
| 3 | `task_blocks` | 116 | `task_id, block_id, text, status(BlockState), translated, error, layout(JSON)` —— **证据定位的原子单位** |
| 4 | `task_understanding` | 142 | `task_id(unique), guide_json, terms_json, status` |
| 5 | `users` | 162 | `username(unique), password_hash(scrypt+盐), role, is_active` |
| 6 | `auth_sessions` | 177 | 只存令牌 sha256，可吊销 |
| 7 | `auth_tickets` | 195 | 60s 票据，绑定 user+task+scope（files/events） |
| 8 | `collections` | 216 | 自指 `parent_id`，`Unique(user_id,parent_id,name)` |
| 9 | `task_collections` | 238 | 多对多 |
| 10 | `tags` | 256 | `kind`：topic/method/status |
| 11 | `task_tags` | 269 | 多对多 |
| 12 | `smart_collections` | 293 | `query` JSON 规则即数据 |
| 13 | `materials` | 314 | 快照列：`text_quote/translated_quote/page/source_name`；`task_id` 可空 |
| 14 | `drafts` | 335 | `title, body_md, body_html, template_id` |
| 15 | `citations` | 361 | `draft_id, material_id, order, csl_json, anchor` |
| 16 | `check_runs` | 385 | `ruleset_version, report JSON` |
| 17 | `memory_events` | 410 | L0 台账：`layer, stage, actor(local/api/user), tool, summary, payload` |
| 18 | `block_edits` | 440 | `text_hash, before, after`（人改留痕） |
| 19 | `block_exposures` | 467 | 曝光分母，唯一约束含 `session_id` |
| 20 | `memory_items` | 502 | `kind(term/cite), source, target, hits, enabled` |
| 21 | `user_prefs` | 540 | 整包 JSON `payload` |
| 22 | `user_llm_configs` | 565 | `base_url, model, scene_models, tier, key_cipher, key_hint` |
| 23 | `draft_versions` | 605 | 整篇快照 `body_md/body_html/title/source`，仅留最近 50 版 |

**本地真实库（`backend/data/docwise.db`，只读查询，非仓库文件）**：31 张表；`tasks` 55 行；`task_blocks` **4482** 行；`translated` 非空 **2191** 行；`text_source` 分布：`NULL` 33 / `text-layer` 19 / `ocr` 3；`tasks` 实有 26 列（与模型列一一对上，含 `regions/structure/archived_at/deleted_at/reading_status`）。
→ **0.4/0.5 的检索基线可直接用这 4482 块做真实底数；但 0.2 的评测集仍需按 §0.2 要求新选样本（现有库缺图表/公式/表格标注与人工答案）。**

**迁移事实**：仓库**无 Alembic**（`git ls-files | grep -ic alembic` = 0）；迁移 = `main.py:_ensure_schema` 的手写 `ALTER TABLE`（`main.py:61-146`）+ `backend/scripts/` 下 13 个脚本（含 `migrate_v2_schema.py`、`fix_timestamps_utc.py`、`curate_demo_library.py`）。`docs/contracts/data-model.md:1` 明确「本仓库没有 alembic，迁移一律手写脚本」。**两套建表路径（新库 `create_all` / 老库迁移）靠测试锁一致性**（该文档 §0 第 8 条）。

---

## 4. 任务生命周期 / 证据链（`task_id` + `block_id`）

```mermaid
sequenceDiagram
  participant U as 前端
  participant R as routers/tasks.py
  participant W as TranslationWorker (单进程)
  participant E as 引擎子进程 (engine/.venv)
  participant D as SQLite

  U->>R: POST /api/tasks/upload
  R->>D: INSERT tasks(status=pending, user_id, original_path)
  R->>W: enqueue(task_id)
  W->>D: _claim: UPDATE tasks SET status='in_progress' WHERE id=? AND status='pending'
  W->>E: Popen(脚本 --input --output)
  loop 每 PROGRESS_POLL_SECONDS
    W->>D: 解析 engine.log → 更新 tasks.progress / eta_seconds / stage
    W-->>U: TaskEventBus → SSE/WS 推送
  end
  E-->>W: result.json {blocks[{block_id,text,translated,status,error,layout}], mode, regions, structure}
  W->>D: _persist_result: 写 task_blocks 若干行 + tasks 终态/路径
  W-->>U: 发布终态事件
  U->>R: POST /api/tasks/{id}/ask {question, focus_block_ids}
  R->>D: 读该任务全部 task_blocks
```

- **`block_id` 生成规则**：`p{页序}_b{块序}`（`docs/ARCHITECTURE.md:435` ⑥；`scripts/extract_blocks.py` 与引擎包装脚本口径一致），**页序从 0 起**，前端 `blockLabel` 统一 +1 显示页码。
- **`block_id` 只在「任务内」唯一**：代码多处专门防「跨任务重名」（`routers/ask.py:191-194`、`ask.py:87-95` 的 `AND tb.task_id = :task_id`、`services/search.py:76-81`）。→ 阶段0 的向量索引键必须是 `(task_id, block_id)` 复合，单用 `block_id` 必错。
- **`layout` JSON 契约**（`models.py:132-136`、`engine/base.py:89-92`）：`{unit_h, bold, y0, page_h}`；**只存原始量不存判定结果**；三条取字路各自能填多少填多少，摸不到为 `None`。
- **`mode` → `tasks.text_source`**：`result.mode ∈ {text-layer, ocr}` → `worker.py:472` 落库 → 任务详情接口带给前端做诚实提示。
- **证据能力边界（重要，0.6 映射设计的前提）**：当前**没有列级 bbox**，只有 `block_id` 的页序 + `layout.y0/page_h` + `tasks.regions`（每页类别矩形，`models.py:59-64`）。**要落「区域级 bbox 证据」必须新增字段或对象，不能假装已有。**

---

## 5. 文件解析与引擎（三条取字路 + 两条 OCR 线）

| 路 | 触发 | 实现 | 产出 |
|---|---|---|---|
| 外文翻译（快档） | `tier=fast`，非中文对 | `OpenSourceEngine`（`engine/open_source.py:60`），子进程跑 `engine/run_translation.py` | `result.json` 的 blocks（含 `layout`）、`mode`、`regions`、`structure`；产物 PDF |
| 中档 | `tier=medium` | `MediumEngine`（`engine/medium.py`，17 行，复用父类） | 同上 |
| 中文文献「取字」 | `is_native_pair(zh, zh)`（`engine/registry.py:26-47`） | `NativeEngine` → `scripts/extract_blocks.py`（PyMuPDF 文字层） | 块 `translated=null`、产物=原稿副本 |
| 线① OCR（**冻结保留，不评估**） | 引擎内部：排版翻译遇到无文字层 | `engine/docengine/ocr.py` + `rapidocr-onnxruntime`（`engine/pyproject.toml:37`）；引擎 Python 的 `scripts/ocr_blocks.py::ocr_blocks`（`ocr_blocks.py:291/303`）也归此线 | 供排版翻译与翻译线产物用；**0.6.1 只做只读确认** |
| 线② 问答/Agent 拆文档线 OCR（**唯一评估对象**） | 当前代码中**不存在**（`ask.py`/`services/search.py` 均无 OCR 调用） | 阶段0 不改代码；0.6.2 验证「原生文本 + 视觉直读」能否替代 | 视觉结果写独立 `VisualArtifact`，不伪造 `block_id` |

- 引擎版本与许可（`engine/THIRD_PARTY/NOTICE.md`）：PDFMathTranslate 1.9.12、BabelDOC 0.2.33，**均 AGPL-3.0**，许可证全文在 `engine/THIRD_PARTY/LICENSE-AGPL-3.0.txt`；该目录是仓库里**唯一保留上游信息**的地方（其余源码已改中性命名）。→ 0.8 许可证清单以它为起点。
- **引擎内嵌代码规模**：`engine/docengine/*.py` 共 11 文件约 4809 行（含 converter 534、translator 1205、high_level 540、pdfinterp 366、doclayout 223、ocr 161）。**这是修改过的上游代码（AGPL 衍生），不只是依赖包。**
- 取消与超时：`CancelToken`（`engine/base.py:32`），子进程轮询 + 超时强杀（`open_source.py:263-325`）。

---

## 6. 检索与问答（实测口径）

| 项 | 现状 | 证据 |
|---|---|---|
| 路由 | `POST /api/tasks/{task_id}/ask`，body `{question, focus_block_ids[]}` | `routers/ask.py:34-38, 163` |
| 归属 | `load_owned_task` → 非本人 404 | `ask.py:174` |
| 主路径 | 全量块文本（`translated or text`）拼 `[block_id] 文本` 送模型 | `ask.py:176-209` |
| 阈值 | `docwise_ask_full_context_max_chars = 300_000`（字符） | `config.py:47` |
| 超阈值 | FTS5 `MATCH` + `bm25()` Top8；无命中 → 2 字 CJK LIKE 兜底（同样限定 task） | `ask.py:80-123, 211` |
| 完全无命中 | **不调模型**，返回固定诚实文案 | `ask.py:31, 212-222` |
| 出处校验 | 只保留本任务真实存在的 block_id；`focus_block_ids` 同尺子过滤 | `ask.py:126-134, 191-194` |
| FTS 表 | `task_blocks_fts`（`content='task_blocks'`, `tokenize='trigram'`）+ 3 个同步触发器；**启动即 DROP + rebuild** | `db.py:42-93` |
| 分词限制 | trigram 最少 3 字符；中文先去虚词再 3 字滑窗；2 字词只能 LIKE | `ask.py:41-77`、`services/search.py:31-57` |
| Agent 检索 | `services/search.py::search_blocks`（Top-N 默认 8，上限 20；排除归档/回收站） | `search.py:60-123` |
| 重复实现 | `ask.py` 与 `services/search.py` **各有一份** `_query_tokens/_fts_search` | 两文件对照 |
| 向量 / rerank | **无**（无 embedding 依赖、无向量表、`docs/ARCHITECTURE.md:391,420` 明确「不建向量库」的老决定） | grep 0 命中 |
| 记忆注入 | `memory.py::resolve_active/enrich` 拼进 system prompt（只影响用词，不改出处） | `ask.py:198-199` |
| 模型调用 | `llm.answer_question`（`llm.py:228`），`temperature=0.2, max_tokens=1500`，`timeout=180` | `llm.py:69-87, 262-269` |

**问答是「一次性模型调用 + 结构化 JSON + 后端出处校验」，不是多步自主 Agent**（仓内 `AGENTS.md:9` 自己也是这么写的）。

---

## 7. Agent 体系现状（实测数字）

| 项 | 实测 |
|---|---|
| 契约类型 | `ToolContext / ToolResult / ToolSpec / Pack / Scene`（`agent/contracts.py:19-89`），`parameters` 是 JSON Schema |
| 发现机制 | `registry.py` 扫 `packs/*.py`、`scenes/*.py` 找 `PACK` / `SCENE`，`lru_cache` |
| Pack 数 | **18**（biblio, check, cite, collections, compare, figures, format, library, materials, matrix, memory, memory_write, outline, skills, tasks, terms, translate, writing） |
| Tool 数 | **32**（运行时枚举） |
| Scene 数 | **2**：`read_ask`（9 packs / 15 tools）、`write_compose`（9 packs / 15 tools），`status=ready` |
| 运行时 | `agent/runtime.py`（645 行）**唯一 import `pydantic_ai`**；`build_agent` 用 `OpenAIChatModel` + `OpenAIProvider`（`runtime.py:176-191`） |
| 端点 | 6 个：`GET /api/agent/scenes`、`GET/PUT/DELETE /api/agent/config`、`POST /api/agent/chat`、`POST /api/agent/chat/stream`（`routers/agent.py`） |
| 凭据 | `user_llm_configs.key_cipher`，`agent/crypto.py` 自研 HMAC-CTR；无 `DOCWISE_SECRET` 返回 409（`models.py:553-563` 注释 + `crypto.py:1-9`） |
| **MCP** | **没有**。`grep -rln "fastmcp\|mcp" backend/app` = 0 命中 → 0.7 是从零做 PoC + 接口设计 |
| 写操作护栏 | `runtime.py:_persist_ops_to_draft`（`runtime.py:63`）、`verify_read.py`、`_unbacked_claim`（`runtime.py:281`）——已有「没写却说写了」类校验 |

---

## 8. Worker 现状

- **单进程串行**（`worker.py:75`、`:134`），`asyncio.Queue`；空闲周期扫表兜底（`_periodic_sweep`，`:184`）。
- 认领幂等：`UPDATE ... WHERE status='pending'`（`_claim`，`worker.py:238-264`，同时在认领前清理旧 `task_blocks`，`:260`）。
- 启动恢复：`_startup_pass` → `_recover_interrupted`（把 `in_progress` 拉回 `pending`）→ `_enqueue_pending`（`worker.py:176-182, 204-236`）。
- 取消：接口线程 `request_cancel` 只置 `CancelToken`（`:113-125`）；真正落库由 worker 在引擎退出后写 `cancelled`（`:357-358`）。
- 进度：`_watch_progress` 解析 `data/outputs/{task_id}/engine.log`，**进度只增不减**，`_persist_progress` 只在 `status=='in_progress'` 时写（`:392-446`）。
- 落库：`_persist_result`（`:448-506`）一次写全部块 + 任务终态；随后 `_record_pipeline_events` 写 L0 台账。
- 单任务异常不杀循环（`:146-174` 的 try/except + `_fail_safely`）。
- **现状影响**：一次翻译/OCR 任务期间，其它上传任务排队；**问答（ask）不走 worker**，同步直调。

---

## 9. 部署与运行现状

- 进程模型：单 uvicorn 进程托管 API + 前端静态产物；`webapp.mount_frontend(app)` 必须在路由之后（`main.py:353-356`，含结构性测试 `test_same_origin.py`）。
- 同源部署默认开（`config.py:41 docwise_serve_frontend=True`）。
- CORS 白名单默认本地 5173/4173（`main.py:232-251`）。
- `.env` 读取：`pydantic-settings`，`env_file=".env"`（`config.py:75`），相对 cwd（`backend/`）。
- 启动注入：`_inject_engine_env()` 把 `DOCWISE_ENGINE_* / DEEPSEEK_*` 写进 `os.environ` 供子进程读（`main.py:51-58`、`config.py:81-96`）。
- 无容器化/编排文件（无 Dockerfile / compose / systemd unit）——部署靠 README 手动步骤。
- 依赖清单：`backend/pyproject.toml`（uv）+ `frontend/package.json`（bun/vite/vitest）+ `engine/pyproject.toml`（独立 venv）。
- CI：`ci.yml` 两个 job（后端 Python 3.12 + uv：ruff → `check_contract.py` → pytest → 起 uvicorn 探活；前端 bun 1.3.14：vitest → vite build）。**本地 Python 3.13.14 / Node 22.23.4 / `backend/.venv`，与 CI 的 3.12 有版本差（未验证是否导致行为差异）。**

---

## 10. 前端现状

| 项 | 实测 |
|---|---|
| 语言 | **纯 JS，无 TypeScript**（`find frontend/src -name "*.ts*"` 为空，无 tsconfig） |
| 视图 | `src/views/` **11 个** `.vue`；`App.vue` **906 行**（不是 2509 行）；`WriteView.vue` 最大 **1954 行**，`ReadView.vue` 931，`MeView.vue` 675，`CollectionsView.vue` 539 |
| 组件 | `src/components/` **24 个**（含 AdminView.vue / LoginView.vue 也放在 components 里） |
| 状态 | `src/stores/` **10 个**（useAgent/useAsk/useKnowledge/useLibrary/useMaterials/usePrefs/useReader/useTasks/useUi/useWrite，非 Pinia） |
| 路由 | `src/router.js`（自研/hash 或 history，见 11 个 views 对应路由） |
| 依赖 | Vue 3.5、naive-ui、pdfjs-dist 4.10.38、TipTap 3.32、marked、turndown |
| 测试 | `frontend/tests/` **61 个测试文件 / 760 条全过**（vitest + happy-dom） |
| mock | `src/mock/contract.js`（`docs/contracts/api.md` §4 约定：默认关闭，`localStorage.docwise_mock==='1'` 开启） |

---

## 11. 实测命令与结果（2026-12-24，本机）

| 命令 | 结果 |
|---|---|
| `.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider --basetemp=...` | **755 passed, 2 warnings in 73.38s** |
| `.venv/Scripts/python.exe -m ruff check .` | **All checks passed!** |
| `.venv/Scripts/python.exe scripts/check_contract.py` | 退出码 **0**（86 个，不含 HEAD/OPTIONS） |
| `.venv/Scripts/python.exe` + `app.openapi()` | **65 paths / 86 operations** |
| `registry.packs() / scenes()` | packs **18** / tools **32** / scenes **2** |
| 前端 `node_modules/.bin/vitest run` | **Test Files 61 passed / Tests 760 passed**（17.54s 与 28.57s 两次） |
| 只读查 `backend/data/docwise.db` | 31 表 / 55 tasks / 4482 blocks / 2191 有译文 |

---

## 12. 文档漂移清单（文档说法 vs 实测）

| # | 位置 | 文档说 | 实测 | 证据 |
|---|---|---|---|---|
| D1 | `docs/contracts/frontend.md:5` | 「现在根本没有 `views/` 目录，所有视图都在 App.vue 里（2509 行 / 102.9 KB）」 | 有 `views/` **11 个**，`App.vue` **906 行** | `ls frontend/src/views`、`wc -l` |
| D2 | `docs/contracts/frontend.md:14` | 「前端 97 条用例（app.smoke 30 + blockLabel 25 + pdfText 24 + progressText 18）」 | **760 条 / 61 文件**，`app.smoke.test.js` 4 处 `test(` 顶层段（含循环生成多条） | vitest 汇总 |
| D3 | `docs/contracts/frontend.md:15` | 「CI 里没有前端任务——ci.yml 只跑 backend/」 | `ci.yml:55-75` **有 `frontend` job**（bun + vitest + vite build） | `.github/workflows/ci.yml` |
| D4 | `docs/contracts/data-model.md:1,354` | 「已有 7 张表 + 本期新增 11 张 = 18 张」 | `models.py` **23 张** | `grep -c "^class .*(Base)"` = 23 |
| D5 | `docs/contracts/api.md:6` | 「基线 23 个端点」（冻结于 `a998585`） | 实际 **86**；契约闸 86==86 通过；文档末尾自己加了警告「别拿上表当现在有多少端点」（:450） | `check_contract.py` |
| D6 | `docs/ARCHITECTURE.md:508` | 「契约闸：**85 个端点**」 | **86** | OpenAPI 实测 |
| D7 | `docs/ARCHITECTURE.md:509` | 「pytest **576 passed**；vitest **634 passed / 47 文件**」 | 755 / 760 / 61 | 实跑 |
| D8 | `docs/ARCHITECTURE.md:590-591` | 「743 passed；744 passed / 58 文件」 | 755 / 760 / 61（**同一文件内三组数字互相矛盾**） | 实跑 |
| D9 | 仓内 `AGENTS.md:16`、`:52-53` | 「形态 v2 尚未实现……真实产品仍按 v1 结构」 | v2 已落地（11 views、WriteView 1954 行、write-* 测试 15 个文件） | `ls views`、`ls tests` |
| D10 | 仓内 `AGENTS.md` 位置 | 协作规则文件 | `.gitignore:4` **把 `AGENTS.md` 忽略**，不在版本库里；且与工作区根 `AGENTS.md`（133,847 字节）内容漂移 | `.gitignore`、`git ls-files AGENTS.md` = 空 |
| D11 | `backend/.env.example` | 配置示例 | **只有 DATABASE_URL + 注释**；无 `SILICONFLOW_API_KEY / ZHIPU_API_KEY / DOCWISE_SECRET` 占位 | 读文件 |
| D12 | `docs/ARCHITECTURE.md:399/405/420` | 「不建向量库」等历史决策 | 仍然成立（代码无向量），但**已与阶段1 目标冲突**（阶段0 后将有 ADR 修订） | grep |

> 备注：任务提示词里提到「api.json 86 个契约锚点，68 是旧口径」——**实测当前 api.json：declared=86 / anchors=86 / expected_new=0，且代码 86 一致；「68」是更早的数字，已被 #184 之前的提交覆盖。**

---

## 13. 问题清单（按严重度；阶段0 是否覆盖）

### P0（影响正确性/安全/阶段0 结论）

| ID | 问题 | 证据 | 阶段0 归属 |
|---|---|---|---|
| P0-1 | 问答/Agent 只有 FTS5 词法检索，无向量无 rerank；且 `ask.py` 与 `services/search.py` **两份重复实现**，口径靠人维护 | `ask.py:41-123`、`search.py:31-123` | 0.4 / 0.5（阶段1 改造基线） |
| P0-2 | `llm.py` 兜底模型写死 `deepseek-chat`，不是固定套装的 `deepseek-flash`；`.env` 中 `DEEPSEEK_MODEL` 是否已改为 flash **未核实**（不读值） | `llm.py:75` | 0.9（契约测试） |
| P0-3 | `backend/.env` 缺 `SILICONFLOW_API_KEY`、`ZHIPU_API_KEY`、`DOCWISE_SECRET`；`.env.example` 也没有后两者占位 | 键名列举、`config.py:69-73` | 0.9 前需负责人补 `.env`（变量名按固定约定） |
| P0-4 | 工作区存在明文文件名 `资料/API_KEY.env`（**不在仓库内、未被跟踪、我未打开**） | `ls 资料` | 0.8 安全报告里列为整改项 |
| P0-5 | 协作规则文件（仓内 `AGENTS.md`）被 `.gitignore` 排除，与根 `AGENTS.md` 漂移；新人/AI 读到的规则过期 | `.gitignore:4`、两文件字节数 133,847 vs 23,203 | 0.8 文档漂移清单 |
| P0-6 | 人读契约文档四处过期数字（§12 D1–D9），且同一文件内自相矛盾 | 见 §12 |
| P0-7 | 推送时 GitHub 报「default branch 上有 36 个依赖漏洞告警（1 critical / 3 high / 7 moderate / 25 low）」（未逐条核实是否影响本机路径） | `git push` 远端回显（2026-12-24） | 0.1 记录；修复建议进阶段1 |

### P1（工程债，阶段0 只记录不改）

| ID | 问题 | 证据 |
|---|---|---|
| P1-1 | 无 Alembic；手写 `ALTER TABLE` 集中写在 `main.py`，启动时对真实库做 DDL | `main.py:61-146` |
| P1-2 | `ensure_fts()` 每次启动 **DROP + 重建 + rebuild**，代价随块数增长（当前 4482 块） | `db.py:42-93` |
| P1-3 | Worker 单进程串行：长翻译/OCR 阻塞其它任务；问答不走 worker | `worker.py:75,134` |
| P1-4 | 草稿保存无乐观锁（`Draft` 无 version 列，`PUT` 后写覆盖） | `models.py:332-349`、`routers/drafts.py` 无 version 比对 |
| P1-5 | 自研可逆加密（HMAC-CTR）无第三方审计，仅防「翻库看到明文」 | `agent/crypto.py:1-9` |
| P1-6 | 无 MCP 能力（`ToolSpec` 仅进程内协议） | grep 0 |
| P1-7 | 无评测数据/脚本（`evals/`、`experiments/`、`docs/stage0/` 均不存在，本任务新建） | `ls` |
| P1-8 | 证据只有「块级」没有「区域级 bbox 列」（`layout` 有 y0/page_h 但无 x 与 w/h） | `models.py:132-136`、`base.py:89-92` |
| P1-9 | `engine/docengine/` 是 4809 行修改过的 AGPL 上游代码（需持续保留署名与许可证） | `NOTICE.md`、行数统计 |

### P2（体量与卫生）

| ID | 问题 | 证据 |
|---|---|---|
| P2-1 | 本地保留了两个引擎 venv（`engine/.venv` 与 `engine/.venv_py314_unused`） | `ls engine` |
| P2-2 | 工作区根 `AGENTS.md` 133 KB，单文件过大、难维护 | `ls -la` |
| P2-3 | 本地 `backend/data/` 有 3 个历史库文件（`docwise.db` / `_snapshot.db` / `_view.db`）+ backups 目录 | `ls backend/data` |
| P2-4 | 本地 Python 3.13.14、CI 3.12；未验证两者差异 | 版本对比 |

---

## 14. 对后续任务（0.2–0.9）的输入

| 后续任务 | 本报告提供的真实约束 |
|---|---|
| 0.2 评测集 | 证据锚只有 `(task_id, block_id)`；`block_id` 需按 `p{页序}_b{序}` 解析页号；样本 PDF 需自备（工作区 208 个 PDF 可选，其中 `test_samples/` 2 篇为现成 arXiv 样本）。现有 4482 块里 2191 有译文可用于 FTS 基线题目取材，但**答案须重新人工核验**。**每条标注需区分来源通道**：`text-layer` / `ocr（线①产物复用，标 ocr_unverified）` / `visual（带 bbox 与页码的 VisualArtifact）`。 |
| 0.3 评测框架 | 生产问答无流式、无 tool 调用，评测应直接调 `POST /api/tasks/{id}/ask` 或 `llm.answer_question`，以「API 级黑盒」为主；`LLM` 单一出口便于换 mock。指标需按证据状态分桶：`ocr_unverified` 计入「可答但需人工复核」而非「verified」。 |
| 0.4 FTS5 基线 | 真实检索入口两份（`ask._fts_search`、`services.search.search_blocks`），基线必须**指定测哪一份**，并注明另一份的差异。trigram 3 字下限会天然压低 2 字中文查询的 Recall → 评测集要区分「≥3 字 / 2 字」子集。 |
| 0.5 向量/Hybrid | `block_id` 跨任务重名是硬事实 → LanceDB 主键必须 `(task_id, block_id)`；`task_blocks` 无 `content_hash` 列（需在派生侧算，不改生产表）；4482 块的本地库可先小规模验证。 |
| 0.6 视觉直读（**已拆四段**） | **0.6.1** 线① OCR 只读确认（`engine/docengine/ocr.py`、`scripts/ocr_blocks.py`、`pyproject.toml:37`；不评估去留、不动依赖）；**0.6.2** 问答线基线：原生文本 + `glm-4v-flash` 视觉直读（整页/裁剪/放大 × DPI），不引入 PaddleOCR/Tesseract；**0.6.3** 线① OCR 产物复用到问答线的价值验证（含 `原始块↔合并块`映射、旋转/CropBox/DPI/原点核对、`ocr_unverified` 标记），收益不明显 → 两条线独立产出；**0.6.4** Docling/MinerU 对照（只验是否显著改善定位/表格/公式，不因 Docling 默认带 OCR 就把 OCR 加回问答线）。**硬约束**：视觉按需触发、不做扫描件默认全文 OCR（普通正文优先复用线①产物）；两条线不得互为运行依赖；视觉 API 不可用不影响翻译线。 |
| 0.7 MCP/Zotero | 全仓无 MCP；`ToolSpec` 已有 JSON Schema `parameters`，是包 MCP 的天然适配点；`Scene.packs` 白名单可直接映射为「工具可见性」——只读/写需另立权限层（现无工具级权限字段）。 |
| 0.8 安全/许可 | 起点：`agent/crypto.py`、`.gitignore`、`.env.example`、`engine/THIRD_PARTY/NOTICE.md`（AGPL-3.0 ×2）、`资料/API_KEY.env`（明文文件名）、`AGENTS.md` 被忽略。**另需核对线① OCR 依赖（`rapidocr-onnxruntime`、`onnxruntime`）的许可证与署名是否已随 AGPL 声明覆盖。** |
| 0.9 跨厂商 API | 当前只有一个 Provider 出口（`llm.py`，DeepSeek）；硅基流动/智谱**零代码**，需从零建 Provider 层与配置；`.env` 需补 2 个键名；`DEEPSEEK_MODEL` 兜底名需与 `deepseek-flash` 对齐。**故障注入需分别验证：视觉侧 429/超时不阻塞翻译线；线① OCR 是本地进程，不做外部 API 依赖。** |

---

## 15. 本次提交内容

- `stage0(0.8a)`：`784b841` —— 移除 `temp_backend.log` 跟踪；`.gitignore` 增 `*.log`。
- `stage0(0.1)`：本报告 `docs/stage0/01_repo_baseline.md`。
- 未提交：工作区既有本地改动 `backend/tests/test_agent_core.py`（占位串去敏）、`frontend/src/style.css`（素材卡折叠）仍保留在原处、未暂存、未提交；本地备份补丁在 `D:/新建文件夹/docwise-web项目/_stage0_本地改动备份_20261224.patch`。

---

## 16. 口径修订记录（OCR 两条线，2026-12-24 负责人两次纠正后生效）

**修订依据**：负责人两次紧急纠正（16:18、16:21）。**本文件与后续全部阶段0 报告以此节为准，与提示词旧口径冲突时以本节为准。**

| 受影响的计划条目 | 旧口径（已作废） | 修订后 |
|---|---|---|
| 总体路线 1「砍独立 OCR」 | 「砍独立 OCR：不引入 PaddleOCR/Tesseract，图表/表格/公式/扫描页直接用 glm-4v-flash 视觉直读」（看似全局结论） | **只砍「问答/Agent 拆文档线（线②）」的独立 OCR**；**线①「结构保留型翻译链路的 OCR」（`engine/docengine/ocr.py` + rapidocr-onnxruntime + `backend/scripts/ocr_blocks.py`）冻结保留，不评估、不动依赖、不动代码**。0.6 只评估线② |
| 总体路线 5 证据四档 | `verified_text / verified_cross_modal / visual_only / conflict` 四档 | **五档**：新增 **`ocr_unverified`**。线① OCR 产物可被问答线复用，但**必须经证据适配，不得直接标 `verified_text`**；复用需记录「原始块 ↔ 合并块」映射与坐标系（旋转 / CropBox / DPI / 原点）核对结果 |
| 0.6（原为单任务） | 一整块：A 视觉直读 + B Docling + C MinerU + D 证据状态 + E 缓存队列 + F 额度故障 + G 决策 | **拆四段**：`0.6.1` 线① OCR 只读确认（不重新评估去留）｜`0.6.2` 问答线：原生文本 + 视觉直读基线（整页/裁剪/放大 × DPI 对照，只针对线②，不引入 PaddleOCR/Tesseract）｜`0.6.3` 线① OCR 产物复用到问答线的价值验证（收益不明显则两条线独立产出）｜`0.6.4` Docling/MinerU 对照（不因 Docling 默认带 OCR 就把 OCR 加回问答线） |
| 0.6 的边界（新增） | 无 | ① 视觉**按需触发**，不做扫描件默认全文 OCR；普通扫描正文**优先复用线① OCR 产物**，图表/复杂表格/公式才上视觉；② **两条线不得互为运行依赖**：没跑翻译时问答入库/检索/问答照常工作，视觉 API 不可用不影响翻译线 |
| 0.2 评测集标注 | 四档证据状态、通道未分 | 每条标注增加「来源通道」：`text-layer` / `ocr（线①产物复用，标 ocr_unverified）` / `visual（VisualArtifact + 页码 + bbox）`；视觉题与 OCR 题分栏标注 |
| 0.3 指标 | 统一口径 | 指标按证据状态分桶；`ocr_unverified` 不计入「已核验原文」那分子 |
| 0.8 许可证 | 只列已知 AGPL 两组件 | 补核 `rapidocr-onnxruntime` / `onnxruntime` 的许可与署名是否已由 AGPL 声明覆盖；把「两条线独立性」列入安全/依赖边界检查项 |
| 0.9 故障注入 | 三家 API 统一降级 | 增加「视觉（智谱）不可用 → 翻译线照常」与「线① OCR 为本地进程、不依赖外部 API」两条断言 |
| 所有报告的措辞 | 可能出现「砍 OCR」 | 禁止全局结论；只能写「砍**问答/Agent 拆文档线（线②）**的独立 OCR」，且线①在每次报告中单列并注明「冻结保留、未评估」 |

**对代码事实的更正（本报告 §0 第 4 条、§5 已同步）**：`backend/scripts/ocr_blocks.py` 归属**线①**（翻译线取字产物），不是线②；线②在当前代码里**不存在实现**（`ask.py`/`services/search.py` 无任何 OCR 调用），0.6.2 是从零验证视觉替代，不是拆现有代码。

---

## 17. 口径修订记录（2026-12-24 16:55/16:57，覆盖此前冲突处）

> 本节为本报告最高优先级口径；与 §5、§13、§14、§16 中任何评估性措辞冲突时，以本节为准。

- **结构保留型翻译 = 嵌入成熟开源**：直接嵌入 BabelDOC / PDFMathTranslate（AGPL），省赛已实际跑通；不是阶段 0 的待验证对象。
- **阶段 0 对翻译线只做只读确认**：实际嵌入版本、依赖、调用关系；加 AGPL 许可证与署名核对（实际嵌入版本、有无本地修改、分发义务）。**不测翻译质量、不做 OCR 横向比较、不做替换实验。**
- **0.6.3 降级为非验收观察**：只读查看现有 OCR 产物是否天然可复用；不做专门 PoC、不设交付门槛，不据收益做路线裁决。
- **0.6.4 Docling / MinerU 对照保留**（16:57 修正）：它测的是**问答线解析能力**（Docling 无 OCR 原生抽取、MinerU 公式/表格专项），不是翻译线 OCR 横向比较，不在删除范围。
- **0.2 的 30 条 / 300 条**：问答/Agent 评测集，不是翻译测试，**不给 BabelDOC 打分**；OCR 题只评价问答证据状态（`ocr_unverified`）。
- **答辩/报告口径**：承认集成开源，自主工作落在集成与业务层（排版链路接入、阅读/问答/写作闭环、证据体系、交互与 Agent 业务）；不认领底层引擎或底层 OCR 能力。

| 原位置 / 计划项 | 旧口径（被本节覆盖） | 修订后口径 |
|---|---|---|
| §5、§14 | 把翻译引擎当作阶段 0 的评估/替换对象（「0.6 只评估线②」等），易被读成可改引擎或自研 OCR | 翻译线只做只读确认 + AGPL 核对；0.6 只服务问答/Agent 线；0.6.4 保留为问答线解析对照 |
| §13 P1-9 | 「`engine/docengine/` 是 4809 行**修改过的** AGPL 上游代码」 | 改为「嵌入的成熟开源上游代码」；**是否有本地修改属 0.8 实测 diff 项**，未 diff 前不预设结论；署名与分发义务以 0.8 核对为准 |
| §14 / §16 `0.6.1` | 线① OCR 只读确认（带去留评估意味） | 仅只读确认：版本/依赖/调用关系；不评估去留、不评 OCR 质量；证据可与 0.8 许可核对共享 |
| §14 / §16 `0.6.2` | 问答线：原生文本 + 视觉直读基线 | 保留，仅针对问答/Agent 线；不涉及翻译质量评分、不做 OCR 横向比较/替换 |
| §14 / §16 `0.6.3` | 「OCR 产物复用到问答线的**价值验证**（收益不明显则两条线独立产出）」 | 改为**非验收观察**：只读看现有产物能否天然复用（块映射/坐标系/`ocr_unverified`）；无专门 PoC、无交付门槛、不做收益分叉；不天然可复用就如实记缺口 |
| §14 / §16 `0.6.4` | 「Docling/MinerU 对照」在“不删范围”外有歧义 | **保留**：仅测问答线解析能力（无 OCR 原生抽取、公式/表格专项），不是翻译线 OCR 横向比较，不做替换 |
| §14 `0.8` | 仅「补核 rapidocr/onnxruntime 许可与署名」 | **AGPL 审计升级为主线**：核对实际嵌入版本（BabelDOC/PDFMathTranslate 等）、依赖、与上游 diff、AGPL-3.0 网络交互/分发义务、许可证与署名保留、`NOTICE` 一致性；`rapidocr-onnxruntime`/`onnxruntime` 作为依赖许可一并核对（不评估去留） |
| §14 `0.9` | 「视觉不可用 → 翻译线照常」等 | 保留为架构独立性断言；不扩展为翻译质量或翻译链路故障评测 |
| §14 `0.2`、§15、§16 | 0.2 样本未声明“非翻译评测” | 0.2 为问答/Agent 评测集，**不为 BabelDOC 打分**；后续在 `evals/stage0/` 标注与报告头部补范围声明 |

**固化日期**：2026-12-24 16:57（负责人第二轮修正：0.6.4 保留为问答线解析能力对照）。

