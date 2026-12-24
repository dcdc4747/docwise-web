# 阶段 1 接口契约 v1.4（冻结）

- **冻结日期**：2026-12-24（v1.0；v1.1 对齐 D 组提案；v1.2 集成 C1/C2 后修订；v1.3 负责人拍板全部启用；v1.4 串表修复）
- **基线**：`stage0-baseline` @ `6674a13`（**不合并 `main`**）
- **唯一集成目标分支**：`stage1-implementation`
- **契约管理者**：A（总集成与调度）；B/C/D 只能提变更提案，不能自行改本文件
- **机器闸**：`backend/scripts/check_contract.py`、`backend/.contract/api.json`（端点总数以闸为准，本文不写死数字）
- **变更流程**：提出方写提案到 `.stage1_coord/<组>_to_A_<日期>.md` 或 `docs/stage1/proposals/` → A 裁决 → A 更新本文件并升版本号（v1.1、v1.2…）→ A 通知 B/C/D。**口头/聊天里说的不算数。**

---

## 0. 总则与红线（所有组适用）

1. 阶段1**不得合并 `main`**；不得删除、重写、覆盖阶段0证据（`docs/stage0/*`、`evals/stage0/*`、`experiments/stage0/*`）。
2. **翻译线冻结**：不得修改 `engine/`（含 BabelDOC / PDFMathTranslate）、`backend/scripts/ocr_blocks.py`、`backend/scripts/translate_blocks.py`、翻译 worker 的引擎调用协议。
3. **受保护未提交改动**：`backend/tests/test_agent_core.py`、`frontend/src/style.css` 不得被任何组 reset / checkout / stash / 格式化 / 提交；D5 需要新样式时只能新建 CSS 文件。
4. **密钥红线**：不得把 `.env`、Key、Token 写入仓库、提交、日志、测试夹具、提示词或文档；不得回显三把 Key 的值；日志/错误信息必须脱敏。只允许检查变量名与是否可用。
5. **DeepSeek 付费调用审批**：任何批量真实问答、批量判分、大规模回归调用，必须先向负责人报告（预计调用次数、token、目的、样本量、能否 mock、预算影响、是否需批准），未批准不得启动。SiliconFlow `BAAI/bge-m3`、`BAAI/bge-reranker-v2-m3` 与智谱 `glm-4v-flash` 按负责人口径属免费资源，仍须限速、故障隔离、控机器负载。
6. **证据优先**：只根据知识库回答；无依据拒答；数字不得编造。不得为提高通过率放宽引用验证、数字绑定或拒答逻辑。
7. **未完成不得伪装完成**：外部条件导致无法生产接入的模块，必须交付可验证降级成果、接口、测试、原因与后续启用条件。
8. **所有权**：每个文件同一时间只有一个写入所有者；`models.py` / `db.py` / `main.py` / `config.py` / 公共契约由 A 管理；跨组共享文件由 A 裁决。

---

## 1. 统一数据结构（文档 / 页面 / 块 / 表格 / 证据）

> 原则：**能推导的不落库，能追加的不改名**。老数据字段缺失时按既定规则回退，不猜、不编。

### 1.1 枚举

```ts
type SourceChannel =
  | "text-layer"          // 原生 PDF 文字层（PyMuPDF 抽取）
  | "ocr"                 // 本地 OCR（扫描件）
  | "engine"              // 翻译引擎段落（外文文献）
  | "text-layer-backfill" // B1 后端增量回填（来自源 PDF 文字层）
  | "vision"              // 受控视觉补读
  | "docling"             // C1 可选结构化解析：Docling（仅 TableRef/formula 等结构化产物）
  | "mineru";             // C1 可选结构化解析：MinerU（仅结构化产物）

type EvidenceStatus =
  | "verified_text"         // 文字层/引擎文本直接支撑
  | "verified_cross_modal"  // 文本 + 视觉/表格交叉确认
  | "visual_only"           // 仅视觉补读可得，文本层没有
  | "ocr_unverified"        // OCR 识别，未经人工核验
  | "conflict"              // 多来源互相冲突
  | "unverified";           // 默认：未经核验
```

- `EvidenceStatus` 是**计算/标注结果，不落 `task_blocks` 列**；接口返回时按来源与核验记录推导。
- 既有 `block_type ∈ {title, heading, caption, body}` 不变（`blocktypes.py` 唯一权威，不落库）。
- `task_blocks.status` 仍是原有 `BlockState`（翻译状态），**与 `EvidenceStatus` 不是一回事**，不得混用。

### 1.2 引用对象

```json
// DocumentRef
{"task_id": 50, "filename": "paper.pdf", "source_lang": "en", "target_lang": "zh",
 "native": false, "text_source": "text-layer", "page_count": 17}

// BlockRef
{"task_id": 50, "block_id": "p12_b3", "page": 13, "block_type": "body",
 "source": "text-layer", "evidence_status": "verified_text"}

// TableRef（可选结构化解析 / 视觉补读产出；阶段1不落库）
{"task_id": 50, "page": 13, "table_id": "p12_t1", "bbox": [72, 120, 520, 360],
 "caption_block_id": "p12_b4", "markdown": "| a | b |\n|---|---|\n| 1 | 2 |",
 "n_rows": 3, "n_cols": 2, "source": "text-layer", "evidence_status": "verified_text"}

// EvidenceRef（引用/出处统一口径）
{"task_id": 50, "block_id": "p12_b3", "page": 13, "source": "text-layer",
 "evidence_status": "verified_text", "quote": "原文片段", "translated_quote": "译文片段"}
```

### 1.3 页码与块编号（**已踩过坑，照此执行**）

- `block_id` 正则：`^p(\d+)_b\d+$`；**`p{页序从 0 起}_b{块序号}`**。
- 人读页码 = 页序 + 1；**无法解析时返回 `null`，绝不编页码**。
- 任何新块（含 B1 回填）必须保持上述形状，否则 `materials` / `figures` / `block_events` / `blocktypes` 的页码推导会失效。
- **B1 回填块编号**：`p{page_index}_b{9000 + seq}`（`seq` 从 1 起、按页内阅读顺序递增）。`b9000+` 为回填保留段，避免与引擎/抽取块冲突；回填块同时在 `layout.source = "text-layer-backfill"` 标识。

### 1.4 证据来源追踪（`task_blocks` 不加列）

`task_blocks` 现有列不变。来源与几何信息**追加**在 `layout` JSON 中（老任务 `NULL`）：

```json
{
  "unit_h": 12.0, "y0": 320.5, "page_h": 792.0,
  "x0": 72.0, "x1": 520.0, "y1": 340.0,
  "source": "text-layer-backfill",
  "page": 13,
  "bbox": [72.0, 320.5, 520.0, 340.0],
  "row_range": [2, 5],
  "table_id": "E.5",
  "table_label": "Table E.5",
  "table_caption": "Table E.5: Neutral PAH flux ratios for log 3.00.",
  "table_caption_block_id": "p21_b152",
  "table_header": "Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17"
}
```

- **表格绑定（v1.4，B1 串表修复）**：回填块若为表体（≥3 个独立数字且同页上方/下方有表题 `Table X` / `Tab. X` / `表 X`），在 `layout` 追加 `table_id`（如 `E.5`）、`table_label`、`table_caption`、`table_caption_block_id`、`table_header`；存量回填块由 `scripts/bind_backfill_tables.py` 补写（幂等，可 `--rollback`）。表题块本身不修改。

- 既有键（`unit_h/y0/page_h/x0/x1/y1/bold`）语义不变；新键一律可选、只许追加。
- **老任务来源推导**（无 `layout.source` 时，按顺序判定，接口层计算，不落库）：
  1. `task.text_source == "ocr"` → `ocr`
  2. 否则 `task.native == true` → `text-layer`
  3. 否则 → `engine`
- API 的 `block` 对象**追加**字段 `source`（`_serialize_block` 计算）；前端必须容忍未知字段。
- **证据状态推导**（默认值）：`ocr` → `ocr_unverified`；其余 → `unverified`；只有经过明确核验/视觉补读/冲突记录才升为 `verified_*` / `visual_only` / `conflict`。**不得把未核验文本标成 `verified_*`。**

### 1.5 表格证据

- 阶段1 表格只能来自：C1 可选结构化解析（Docling/MinerU）或 C2 视觉补读；**不得伪造表格**。
- `TableRef` 作为服务层/接口层对象存在；**是否落库由 A 另行裁决**（默认不落库、不改 schema）。
- 表格数值进入问答上下文时，必须能回溯到 `page` + `table_id`/`block_id`，并带 `source` 与 `evidence_status`。

---

## 2. task_blocks 证据覆盖（B1）

### 2.1 目标与边界

- 只补**源 PDF 文字层真实存在、但 `task_blocks` 缺失**的块（典型：表格正文、表体数值行、图注）。
- **不得修改已有块的 `block_id` / 文本 / 译文 / 状态**；**不得改翻译引擎**；**不得重复落块**。
- 回填源：任务原始 PDF（`tasks.original_path`）文字层；OCR 扫描件不做此回填（仍走 OCR 块）。
- 回填块的 `translated` 留空（不现场翻译、不调付费模型），`status` 按现有枚举默认成功或显式标记，`error` 可为说明；**不伪装已有译文**。

### 2.2 接口

```python
# backend/app/services/evidence_coverage.py（B1 新文件）
def diagnose_coverage(task_id: int, *, db: Session) -> CoverageReport: ...
def build_backfill_blocks(task_id: int, *, db: Session) -> list[BackfillBlock]: ...
```

`CoverageReport`（JSON 形状）：

```json
{"task_id": 50, "page_count": 17, "existing_blocks": 4,
 "source_text_blocks": 10, "missing_blocks": 6,
 "per_page": [{"page": 13, "existing": 2, "source": 10, "missing": 8}],
 "reason": "text-layer-blocks-not-persisted"}
```

`BackfillBlock`：`{"block_id","text","page","layout":{...},"reason"}`。

### 2.3 回填脚本与回滚

- `backend/scripts/backfill_evidence_blocks.py`：
  - 默认 **dry-run**（只打印将补多少块）；`--apply` 才写；`--task-id` 可限定任务；**幂等**（已存在同 `block_id` 或同 `layout.source="text-layer-backfill"` 且文本相同的块跳过）。
  - `--rollback`：只删除 `layout.source == "text-layer-backfill"` 的块（按任务/前缀），不碰原有块。
  - 写入后 FTS 触发器自动索引；不手动改 `task_blocks_fts`。
  - 写库前备份（复用 `backend/scripts/backup_db.py` 口径），输出操作计数。
- **零 schema 变更**（B1 方案已批准）：不改 `models.py` / `db.py` / `main.py`。

### 2.4 开关与回退

- 开关：`DOCWISE_STAGE1_EVIDENCE_BACKFILL`（默认 `false`）。
- 关闭时：不自动回填、问答链路与现网完全一致。
- 验收不过/异常：不执行回填脚本；已有回填块可用 `--rollback` 清除；主链路不依赖回填块。
- 验收指标：缺失块诊断与源文字层块数可对账；回填后 `task_blocks` 覆盖数提升；已有块零改动；幂等（二次执行 0 新增）；回滚后恢复原状。

---

## 3. 检索接口（B2：Dense + FTS5 + RRF + Rerank）

### 3.1 内部接口与候选结构

```python
# backend/app/services/retrieval.py（B2 新文件）
def retrieve(
    db: Session, *, user_id: int, task_id: int, query: str,
    limit: int = 8, requested: str = "auto",  # auto | hybrid | fts
) -> RetrievalResult: ...
```

```json
// Candidate（内部结构，不进公共响应）
{"task_id": 50, "block_id": "p12_b3", "page": 13,
 "text": "原文", "translated": "译文",
 "source_channel": "text-layer",
 "scores": {"fts": -3.21, "dense": 0.81, "rrf": 0.032, "rerank": 0.94},
 "ranks": {"fts": 2, "dense": 1, "rrf": 1, "rerank": 1},
 "flags": []}

// RetrievalResult
{"requested": "auto", "used": "hybrid_rerank",  // full_context | hybrid_rerank | hybrid_rrf | fts
 "degraded": false, "fallback_reason": null,
 "stages": [{"name": "fts", "ok": true, "n_in": 0, "n_out": 8, "ms": 12},
            {"name": "dense", "ok": true, "n_in": 0, "n_out": 8, "ms": 180},
            {"name": "rrf", "ok": true, "n_in": 16, "n_out": 8, "ms": 1},
            {"name": "rerank", "ok": true, "n_in": 16, "n_out": 8, "ms": 210}],
 "items": [ /* Candidate */ ]}
```

- 候选文本与 0.5 口径一致：`combined = text + "\n" + translated`（空值跳过）；rerank 单块截断 ≤1200 字符；`limit` 默认 8、上限 20。
- **作用域**：必须按 `user_id` 收口，排除回收站（`deleted_at` 非空）与归档（`archived_at` 非空）；`task_id` 必填（本篇问答）。全局检索如需要另开接口，不在本次冻结范围。
- 页码从 `block_id` 推导；推不出为 `null`。
- **表号筛选（v1.4）**：问题中出现 `Table X` / `Tab. X` / `表 X` 且任务内存在 `layout.table_id == X` 的表体/表题块时，检索只保留「非表格块 + 目标表块」，过滤同页/其他表的表体与表题，并把目标表题+表体优先放入最终上下文；重排文本前置 `[Table X 表体] 表题/表头`。

### 3.2 分数与排序语义（**只冻结口径，不跨方法比较原始分**）

| 阶段 | 分数含义 | 排序方向 | 说明 |
|---|---|---|---|
| FTS5 | `bm25(task_blocks_fts)` | **越小越好**（负值） | 保留现有 `search_blocks`/`_fts_search` 词法口径（trigram + 短 CJK LIKE） |
| Dense | bge-m3 余弦相似度（L2 归一化后点积） | 越大越好 | 模型 `BAAI/bge-m3`，1024 维 |
| RRF | `Σ 1/(k + rank_i)`，`k=60` | 越大越好 | 融合 FTS5 top8 与 Dense top8 |
| Rerank | `BAAI/bge-reranker-v2-m3` 相关性分 | 越大越好 | 对 `union(FTS5 top8, Dense top8)` 去重（≤16）重排，取 top `limit` |

- 最终 `items` 顺序：rerank 成功 → 按 `rerank` 降序；rerank 失败 → 按 `rrf` 降序；仅 FTS → 按 FTS 原始顺序（bm25 升序）。
- 同分平局：`(task_id, block_id)` 升序，保证确定性。
- `scores` 缺失键表示该阶段未参与；**不得把不同阶段的原始分混比**。
- 向量缓存：优先**零迁移**方案（进程内 LRU + 外部缓存目录，缓存键含模型名+文本哈希+块版本）；如要落库新表，B2 先提迁移提案，由 A 裁决并写迁移脚本。

### 3.3 降级矩阵（必须逐条测试）

| 故障 | 行为 | `used` | `degraded` | `fallback_reason` |
|---|---|---|---|---|
| 开关关闭 | 走现网 FTS5 路径 | `fts` | `false` | `null` |
| embedding 失败（429/5xx/超时/坏 JSON/无 Key） | 回退 FTS5-only，不阻断问答 | `fts` | `true` | `embedding_unavailable` / `embedding_rate_limited` / `embedding_timeout` / `embedding_config_missing` |
| rerank 失败（429/5xx/超时/坏 JSON） | 回退 RRF 顺序 | `hybrid_rrf` | `true` | `rerank_unavailable` / `rerank_timeout` 等 |
| FTS 无命中且 hybrid 也失败 | 如实拒答（不调模型），沿用 `_HONEST_NO_HIT` | `fts` | `true` | 记录原因 |
| 超过重试/熔断 | 快速失败并降级，不长时间挂起 | 按上 | `true` | 对应错误 |

- 所有降级**不得绕过引用校验**（`_keep_known_sources` 语义不变）。
- 外部调用必须设超时、有限重试（仅 429/5xx/超时，退避）、失败隔离；不得把 Key 写入日志/异常。
- 开关：`DOCWISE_STAGE1_HYBRID_RETRIEVAL`（默认 `false`）；模型/超时/`top_n`/`rrf_k` 走 A 预置配置（§11）。

### 3.4 公共 API 变更（A 已批准 B 提案 1 方案 A）

`POST /api/tasks/{task_id}/ask` 响应：

- `mode` 枚举由 `{full_context, fts}` **扩展为** `{full_context, fts, hybrid}`（只追加枚举值）。
- 追加可选字段 `retrieval`（仅 `hybrid` 或降级路径出现；`full_context` 可不带）：

```json
{"answer": "…", "source_block_ids": ["p12_b3"], "mode": "hybrid",
 "retrieval": {"requested": "auto", "used": "hybrid_rerank", "degraded": false,
               "fallback_reason": null,
               "stages": [{"name": "fts", "ok": true, "n_in": 0, "n_out": 8, "ms": 12}],
               "error": null}}
```

- `source_block_ids` 语义与校验**不变**：只保留本任务真实存在且确实进入上下文的块。
- **表号引用校验（v1.4，只追加可选字段）**：问题点名表号时，回答后校验引用块的表号；响应可追加 `verification: {status, requested_tables, cited_tables, matched_body_tables}`：
  - `table_match`：引用了目标表体，正常返回；
  - `table_unverified`：只引用了目标表题/未引用目标表体，答案末尾追加「表格归属未核验」提示；
  - `table_mismatch`：引用了其他表的表体，**不静默给出串表答案**——答案替换为「引用校验未通过…」、`source_block_ids=[]`。
- `mode` 真实性：实际走到混合/重排 → `hybrid`；embedding 失败回退 FTS → `mode="fts"` 且 `retrieval.degraded=true`；低于 `docwise_ask_full_context_max_chars` → `full_context`（行为不变）。
- 不新增端点；`backend/.contract/api.json` 端点计数不变。`docs/contracts/api.md` §1.6 由 A 同步（见本次提交）。
- 前端 mock 由 A 维护；D5 消费时如需要 `retrieval` 徽标，按"降级/正常"两态展示，不显示内部原始分。

### 3.5 引用与数字校验（沿用并加强，不得放宽）

- 答案中 `source_block_ids` 必须是 `known_ids ∩ 进入上下文块` 的子集；不在上下文的引用必须剔除。
- 答案中出现的阿拉伯数字/关键数值，必须能在被引用块（`text`/`translated`）中找到；找不到的必须删除该数字或整句拒答，**不得编造**。
- 无检索命中 → 不调模型、返回诚实拒答（`source_block_ids=[]`）。
- 引用块来自 OCR → 答案/出处需保留 `ocr_unverified` 状态，界面显示 OCR 提示。
- 任何测试不得以"放宽校验"换通过率。

---

## 4. 受控视觉补读（C2）

### 4.1 接口

```python
# backend/app/services/vision_read.py（C2 新文件）
def read_region(db: Session, *, user_id: int, task_id: int,
                req: VisionRequest) -> VisionResult: ...
```

```json
// VisionRequest
{"page": 13, "block_ids": ["p12_b4"], "bbox": [72, 120, 520, 360],
 "question": "这张表第 2 行第 3 列是什么", "reason": "table"}

// VisionResult
{"status": "ok", "page": 13, "bbox": [72, 120, 520, 360],
 "text": "…", "structured": null, "source": "vision",
 "evidence_status": "visual_only", "model": "glm-4v-flash",
 "cached": false, "error": null}
```

- `page` 为**人读页码（1 起）**；`bbox` 为页内坐标（PDF point），可空（由 `block_ids` 反推区域）。
- 状态枚举：`ok | disabled | unavailable | invalid_request | no_region | budget_exceeded | invalid_response | rate_limited | timeout`。
- 失败时：`status != ok`、`text=""`、`error` 为**中文可读原因**（不含 Key/栈/内部路径）；**不得伪造视觉证据**，**不得把文本证据标成视觉核验**。
- 视觉结果只作为**补充证据**：`source="vision"`、`evidence_status="visual_only"` 或经交叉确认后由调用方标 `verified_cross_modal`；不覆盖文字层块。

### 4.2 约束

- 仅按需触发（表格/图/公式/用户明确提问），不默认全页扫；每任务/每日图片预算可配（A 预置 `docwise_stage1_vision_model`，预算常量在模块内，超限返回 `budget_exceeded`）。
- 缓存：`(task_id, page, bbox, model)` 命中不重复调；失败不缓存为成功。
- 超时、429、坏 JSON 有限重试后按失败态返回；不阻塞翻译线、不阻塞基础问答。
- 智谱 `glm-4v-flash` 按免费资源管理，仍须限速与故障隔离；Key 只读环境变量 `ZHIPU_API_KEY`，不落日志。
- 开关：`DOCWISE_STAGE1_VISION_READ`（默认 `false`）；关闭时服务直接返回 `disabled`，不发起外部请求。
- 预留端点（**实现时由 A 更新 `api.json`，未更新前代码不得偷偷挂路由**）：
  - `N52 POST /api/tasks/{task_id}/vision-read` 请求同 `VisionRequest`，响应同 `VisionResult`；需登录与任务归属；`404` 非本人；`503` 服务不可用。（原草案写作 N46，因 N46–N51 已被既有 Agent 端点占用，v1.2 改为 N52）
  - C2 追加字段 `failure_state="visual_unavailable"`（失败态）与 `checks`（成功态交叉核验明细）**批准为只追加字段**。
- 验收：开关关闭零外部请求；mock 故障矩阵覆盖 `rate_limited/timeout/invalid_response/budget_exceeded`；正常路径小样本（免费模型，需记录调用量）；失败不影响文本证据。

---

## 5. Docling / MinerU 可选结构化解析（C1）

### 5.1 接口

```python
# backend/app/services/structured_parser.py（C1 新文件）
def parse_document(pdf_path: str, *, engine: str = "pymupdf",
                   pages: list[int] | None = None) -> ParseResult: ...
```

```json
// ParseResult
{"status": "ok", "engine": "docling", "engine_version": "2.159.2",
 "pages": [{"page": 13, "blocks": [{"block_id": "p12_b1", "text": "…",
            "bbox": [72, 120, 520, 360], "block_type": "body"}],
            "tables": [ /* TableRef */ ], "formulas": []}],
 "headings": [], "references": null, "warnings": [], "elapsed_ms": 1234}
```

- `status ∈ {ok, unavailable, unsupported, error}`；`unavailable` 必须带 `warnings` 原因（未安装/模型缺失/版本不符/环境不支持），**不得静默退回后声称用了 Docling**。
- 默认引擎 `pymupdf`（现网抽取口径，零新依赖）；`docling` / `mineru` 仅在已安装且可用时启用，**不在后端运行时依赖表里新增重型依赖**，不自动下载模型；测试用 mock/小样本，不依赖外网。
- **不整体替换 PyMuPDF**；不修改 `engine/`、不修改翻译线；输出仅作可选结构化通道（表格/公式/标题层级补充），**不写 `task_blocks`、不改库**（除非 A 另行批准迁移）。
- 若后续接入问答上下文，必须经 A 批准的适配层并保留来源/状态；失败/不可用 → 继续用 PyMuPDF 现网结果。
- 开关：`DOCWISE_STAGE1_STRUCTURED_PARSER`（默认 `false`）；引擎选择 `DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE`（默认 `pymupdf`）。
- 许可与体积须在交付报告里如实记录（Docling/MinerU 及传递依赖许可、模型体积、延迟）。
- C1 追加字段 `schema_version` / `source` / `metrics` **批准为只追加字段**；`TableRef.source` 取引擎名（`pymupdf` / `docling` / `mineru`），`SourceChannel` 已在 v1.2 扩入 `docling`/`mineru`；`evidence_status` 恒 `unverified`（结构化结果不自动当已验证）。

---

## 6. MCP 生产接入（D1）

### 6.1 形态与接口

- 新包 `backend/app/mcp/`（D1 独占，含 `adapter.py` / `policy.py` / `audit.py`）、`backend/scripts/run_mcp_server.py`、`backend/tests/test_mcp_*.py`；**不修改** `agent/contracts.py` / `registry.py` / `runtime.py` / 现有 routers。
- **唯一允许的 agent 侧改动**：`backend/app/agent/packs/_budget.py`（D1 独占）——仅把进程级 `(user_id, kind, task_id, draft_id)` 缓存改为按 `session_id` 隔离、默认行为向后兼容；不改 `packs/library.py` 等其他 pack。
- **依赖**：D1 可在 `backend/pyproject.toml` 增加 `mcp==2.4.1`（MIT）与 `jsonschema`（mcp 传递依赖，固定版本并记录许可）；`uv.lock` 由 D1 用 `uv lock` 更新（本机无 uv 时在交付单注明，由 A 在集成时处理）；不得装 `fastmcp` 旧包。`.env.example` 由 A 维护，D1 不改。
- 采用**低层 `mcp.server.lowlevel.Server`**（`mcp` 2.x），`on_list_tools` 直接透传 `ToolSpec.parameters`，保证 schema **1:1（0 diff，`additionalProperties:false` 不丢）**；用 `jsonschema` 按原 schema 校验参数，拒绝未知字段/越界/错误类型。
- 工具来源：复用 `app.agent.packs` 的只读 `ToolSpec`；**只读白名单**显式列出，默认 `search_library`、`read_blocks`（可加 `list_tasks` 需 A 批准）；**禁止写工具**（`memory_write`、`format` 等）。
- 身份与权限：`user_id` 与 `scope` 只能由服务端配置/已认证会话注入；**工具参数不接受 `user_id`**；不跨用户；`readOnlyHint` 只是提示不是安全边界。
- 预算：`ReadBudget` 按 `(session_id, user_id, ...)` 隔离或 MCP 通道不复用对话预算；单会话上限与 `max_result_chars` 可配；超限返回结构化说明，不静默截断 JSON。
- 返回结构：`{data, note, summary, truncated}`；截断必须是**结构化截断**（保留合法 JSON，`truncated=true`），不得把 JSON 从中间切断。
- 错误：映射为中文可读 `isError=true`，不暴露 SQL/栈/路径/Key。
- 传输：阶段1 先 stdio 本地单用户（或进程内适配器）；远程 HTTP/多用户认证**不在阶段1承诺**，如要做须 A 批准并单独验收。
- 开关：`DOCWISE_STAGE1_MCP`（默认 `false`）；白名单 `DOCWISE_STAGE1_MCP_ALLOWED_TOOLS`（默认 `search_library,read_blocks`）。
- 依赖：`mcp`（MIT）固定版本；如需 `jsonschema` 记录版本与许可；不得装 `fastmcp` 旧包。

### 6.2 验收

- 开关关闭：不启动 MCP、不影响基础问答。
- schema 0 diff；未知参数被拒；写工具不可见；跨用户不可达；预算隔离测试；stdout 不混入日志（stdio 协议纯净）；依赖版本锁定与许可记录。
- 如无法在真实后端依赖组合中跑通：交付可运行降级适配器 + 单测 + 原因 + 启用条件，不得宣称生产已接入。

---

## 7. Zotero 接入（D2）

### 7.1 接口

```python
# backend/app/connectors/zotero.py（D2 新文件）
class ZoteroConnector:
    def status(self) -> ConnectorStatus: ...
    def list_items(self, *, limit: int = 100, cursor: str | None = None) -> ZoteroPage: ...
    def preview_import(self, *, collection_key: str | None = None,
                       limit: int = 50) -> ImportPreview: ...
    def import_items(self, *, item_keys: list[str]) -> ImportResult: ...
```

```json
// ConnectorStatus
{"state": "disabled", "provider": "mock", "mode": "local_api", "configured": false,
 "library_id": null, "last_error": null}
```

- 状态枚举：`disabled | not_configured | unauthorized | unavailable | mock | ok`。
- `provider ∈ {mock, real}`：**mock 必须显式标 `provider="mock"`**，统计/日志/前端不得把 mock 计入真实成功率或显示成已连接真实库。
- 模式：`local_api`（默认，本机 Zotero 7+ `127.0.0.1:23119`，只读，无需 Key）或 `web_api`（用户只读 Key，经环境变量/服务端加密配置，不落日志）。
- **只读**：不写 Zotero；不默认下载附件全文/笔记/批注；只取元数据 + 集合 + 附件元信息。
- 导入流程：`preview_import` 预览 → 用户确认 → `import_items`；去重键 `DOI + zotero_item_key`；写 DocWise 本地库前必须用户显式触发。
- 失败：未配置/未授权/未运行/超时/429/解析失败均返回明确状态与中文原因，**不影响基础问答**；无授权时 `state` 如实为 `not_configured` 或 `unauthorized`。
- 开关：`DOCWISE_STAGE1_ZOTERO`（默认 `false`）；`DOCWISE_STAGE1_ZOTERO_MODE`（默认 `local_api`）；相关 Key 只用 `ZOTERO_API_KEY` 等环境变量（当前 `.env` 未配置，不得假设存在）。
- 预留端点（实现时由 A 更新 `api.json`，未更新前代码不得偷偷挂路由）：
  - `N53 GET /api/connectors/zotero/status`
  - `N54 POST /api/connectors/zotero/preview`
  - `N55 POST /api/connectors/zotero/import`
- 真实 Zotero 库未安装/未授权时：交付离线 mock + 只读 SQLite 契约测试 + 真实连接探测（记录失败原因）+ 启用条件；**不得把 mock 当真实连接**。

---

## 8. Provider 统一调用与故障降级（D4）

### 8.1 统一接口

```python
# backend/app/providers/（D4 新包：errors.py / resilience.py / json_contract.py；llm.py 适配它）
def chat(messages, *, model, max_tokens=2000, temperature=0.2,
         timeout: float = 60.0, retry: int = 2, json_mode: bool = False) -> ProviderResponse: ...
def embed(texts: list[str], *, model: str, timeout: float = 30.0) -> list[list[float]]: ...
def rerank(query: str, docs: list[str], *, model: str, timeout: float = 30.0) -> list[float]: ...
```

- 错误类型（统一基类 `ProviderError`）：
  `ProviderConfigError`（无 Key/配置缺失）、`ProviderAuthError`（401/403）、`ProviderRateLimitError`（429）、`ProviderTimeoutError`、`ProviderServerError`（5xx）、`ProviderConnectionError`（连接失败）、`ProviderBadResponseError`（非 JSON/结构不符）。
- 重试：仅 429/5xx/超时，指数退避 + 抖动，最多 `retry` 次；401/400 不重试；熔断/冷却按 provider+model 维度，避免雪崩。
- 日志/错误：只记录 provider、model、状态码、耗时、重试次数、降级标记；**绝不记录 Key/Authorization/请求头/完整提示词原文**。
- 开关：`DOCWISE_STAGE1_PROVIDER_RESILIENCE`（默认 `false`）；`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR`（默认 `false`）。

### 8.2 降级矩阵（必须逐条测试）

| 依赖 | 失败表现 | 降级行为 | 不得做的事 |
|---|---|---|---|
| DeepSeek 问答 | 429/5xx/401/超时/坏 JSON | 有限重试后返回中文可读 503/降级提示；不返回半成品；无证据仍拒答 | 编造答案、把异常栈返回前端、绕过引用校验 |
| SiliconFlow embedding | 失败/超时/无 Key | 回退 FTS5-only（`mode="fts"`，`degraded=true`） | 整条问答 500 |
| SiliconFlow rerank | 失败/超时/坏 JSON | 回退 RRF 顺序（`used="hybrid_rrf"`） | 丢候选或伪造分数 |
| 智谱视觉 | 失败/429/坏 JSON | 跳过视觉，保留文本/OCR 证据，标 `visual_unavailable` | 伪造视觉证据、把文本标成视觉核验 |
| 引擎翻译 | 不在本次范围 | 不触碰翻译线 | 修改 `engine/` |

### 8.3 DeepSeek JSON 稳定性

- 统一 JSON 解析入口：支持代码块围栏、前后说明文字、截断抢救（按字段）、schema 校验；失败可**重试一次**（仅在开关开启且预算允许时）；仍失败 → 明确失败/诚实拒答，**不得返回不可解析的半成品**。
- 问答 schema：`{"answer": str, "source_block_ids": [str]}`；缺字段/类型错按坏 JSON 处理。
- 记录解析失败计数与原因（不含原文敏感内容），供评测统计；0.3 的 7/300 解析失败是回归基准。
- 真实调用预算：批量验证前走 DeepSeek 审批；单测全部用本地 mock，不调真实付费接口。

---

## 9. 安全加固（D3）

- **密钥保护**：
  - `.env` 保持 gitignore；仓库/提交/日志/提示词/测试夹具零真实 Key；密钥只从环境变量或加密配置读取。
  - 用户模型 Key 落库沿用 `agent/crypto.py` 加密（`DOCWISE_SECRET`），无 secret 时拒绝落库并明说原因；不得新增明文存储路径；不得在 API 响应/日志回显完整 Key（只留末四位掩码）。
  - 三把已配置 Key 只做"是否可用"探测，不打印、不复制、不提交。
- **日志脱敏**：
  - 统一过滤/格式化：脱敏 `Authorization`、`Bearer`、`sk-*`、`api_key/token/secret/password` 字段、URL query 中的 `token/ticket`、本地绝对路径中的用户名（`C:\Users\<name>` → `<USER>`）、`/home/<name>` 等。
  - 覆盖应用日志、异常堆栈、uvicorn/httpx 日志；日志轮转沿用 `logging_setup.py`。
  - 开关 `DOCWISE_STAGE1_LOG_REDACT`（默认 `true`，纯防御性、不改变业务行为）；测试须用真实日志样本断言无 Key/无用户名路径泄漏。
- **验收边界**：安全模块未通过测试不得宣称"安全验收通过"；AGPL 合规问题（阶段0 0.8 报告）仍由负责人单独拍板，不在阶段1擅自处置、不声称已合规。
- 文件所有权：`backend/app/logging_setup.py`、`backend/app/agent/crypto.py`、`backend/app/agent/config_store.py` 归 D3；新增 `backend/app/redact.py`（脱敏纯函数）、`backend/scripts/scan_secrets.py`（`git ls-files -z` 口径泄漏扫描）、`backend/tests/test_security_redaction.py` / `test_secret_scan.py`。`main.py` 已调用 `setup_logging()`，D3 只需在 `logging_setup.py` 内挂脱敏 Filter，**不需要改 `main.py`**。

---

## 10. 前端状态 / API 契约（D5）

- **API 消费**：沿用 `docs/contracts/api.md`；只追加字段、必须容忍未知字段；不重新定义后端枚举（`mode`、`evidence_status`、`source`、连接器状态由后端给）。
- **新增状态展示**（均为可选、渐进增强）：
  - 问答：`mode="hybrid"` 且 `retrieval.degraded=true` → 显示"检索已降级为词法/融合"诚实提示；不展示内部原始分；不把降级说成正常混合检索。
  - OCR：`text_source="ocr"` 沿用既有提示；`evidence_status="ocr_unverified"` 的出处显示未核验标记。
  - 视觉补读：`vision` 失败/关闭时显示"未使用视觉补读"或静默，不伪造；`visual_only` 出处需有来源标记。
  - 连接器（MCP/Zotero）：`disabled/not_configured/unauthorized/unavailable` 如实显示，不把未连接装成已连接。
  - 结构化解析：不可用时不出现"已启用 Docling/MinerU"文案。
- **功能开关暴露**：`GET /api/health` **追加** `features` 对象（A 在 `main.py` 实现）：

```json
"features": {"stage1_evidence_backfill": false, "stage1_hybrid_retrieval": false,
             "stage1_vision_read": false, "stage1_structured_parser": false,
             "stage1_mcp": false, "stage1_zotero": false,
             "stage1_provider_resilience": false, "stage1_deepseek_json_repair": false}
```

  前端据此决定是否显示入口/徽标；**不得在前端硬编码开关为 true**。
- **mock**：`frontend/src/mock/contract.js` 由 A 维护；D5 如需扩展 mock 形状，提给 A 改。
- **样式**：`frontend/src/style.css` 受保护不得改；D5 新增样式放 `frontend/src/stage1.css`（由 D5 新建并在入口引入）。
- **失败隔离**：前端改动失败/构建失败不得影响后端 API 正确性；D5 必须跑 `npm test` 与 `npm run build`。
- **v1.0 不新增的字段**：D 组提案的 `evidence[]` / `degraded[]` / `answer_status` / `refusal_reason` **暂不写入 v1.0**（避免与 B2 的 `ask.py` 集成冲突）；D5 先按 `mode` + `retrieval.degraded/fallback_reason` + `source_block_ids` 空/非空 + `text_source` 推导展示态。待 B2 集成后如确有必要，由 D 提 v1.1 变更提案，A 裁决后再追加。
- 文件所有权：`frontend/src/**`（除 `style.css`）归 D5；允许 D5 在 `frontend/src/main.js` 增加 `import './stage1.css'` 一行；`frontend/src/mock/contract.js` 仍归 A。

---

## 11. 配置与功能开关（A 预置，默认关闭）

以下配置由 A 在 `backend/app/config.py` 预置（env 名按 pydantic-settings 大写），各组只读使用，不得自行改 `config.py`：

| 模块 | 配置字段 / 环境变量 | 默认（v1.3） | 说明 |
|---|---|---|---|
| B1 | `docwise_stage1_evidence_backfill` / `DOCWISE_STAGE1_EVIDENCE_BACKFILL` | `true` | 回填脚本/自动回填开关 |
| B2 | `docwise_stage1_hybrid_retrieval` / `DOCWISE_STAGE1_HYBRID_RETRIEVAL` | `true` | 混合检索总开关 |
| B2 | `docwise_stage1_hybrid_embedding_model` | `BAAI/bge-m3` | 嵌入模型 |
| B2 | `docwise_stage1_hybrid_rerank_model` | `BAAI/bge-reranker-v2-m3` | 重排模型 |
| B2 | `docwise_stage1_hybrid_timeout_seconds` | `10.0` | 单次外部调用超时 |
| B2 | `docwise_stage1_hybrid_top_n` | `8` | 返回块数上限 |
| B2 | `docwise_stage1_hybrid_rrf_k` | `60` | RRF 常数 |
| C2 | `docwise_stage1_vision_read` / `DOCWISE_STAGE1_VISION_READ` | `true` | 视觉补读开关 |
| C2 | `docwise_stage1_vision_model` | `glm-4v-flash` | 视觉模型 |
| C1 | `docwise_stage1_structured_parser` | `true` | 可选解析开关（默认引擎仍 pymupdf） |
| C1 | `docwise_stage1_structured_parser_engine` | `pymupdf` | `pymupdf|docling|mineru` |
| D1 | `docwise_stage1_mcp` | `false` | MCP 开关 |
| D1 | `docwise_stage1_mcp_allowed_tools` | `search_library,read_blocks` | 只读白名单 |
| D2 | `docwise_stage1_zotero` | `false` | Zotero 开关 |
| D2 | `docwise_stage1_zotero_mode` | `local_api` | `local_api|web_api` |
| D2 | `zotero_api_key` / `zotero_library_id` / `zotero_library_type` / `zotero_local` | 空 / 空 / `user` / `false` | 只读凭据与模式（A 预置；不打印值） |
| D3 | `docwise_stage1_log_redact` | `true` | 日志脱敏（防御性默认开） |
| D4 | `docwise_stage1_provider_resilience` | `true` | Provider 重试/降级 |
| D4 | `docwise_stage1_deepseek_json_repair` | `true` | DeepSeek JSON 修复/重试 |

- 另有 `siliconflow_api_key` / `siliconflow_base_url` / `zhipu_api_key` / `zhipu_base_url`（A 预置，供 B2/C2 读取；**不得打印值**）。
- **默认开启规则（v1.3，2026-12-25 负责人拍板）**：已验收模块默认全部 `true`（日志脱敏保持 `true`）；任一模块异常可单独置 `false` 回退，无需改代码；记录见 `docs/stage1/acceptance.md` 与 `enablement_record.md`。
- 降级开关（紧急关闭）：上述开关随时可置 `false` 回到现网行为；不得引入"关不掉"的路径。

---

## 12. 数据库迁移策略、旧数据兼容与回滚

- **无 alembic**；迁移脚本放 `backend/scripts/migrate_<主题>.py`，铁律：**默认 dry-run / `--apply` 才写 / 幂等 / 带 `_migration_marker` / 可回滚（`--restore` 或反向脚本）**；不许直接动 `backend/data/` 数据文件；`--apply` 前备份。
- **双路径一致**：`Base.metadata.create_all`（新库）与迁移/`_ensure_schema`（老库）字段必须一致；新表/新列必须有测试断言 `PRAGMA table_info` 一致。
- **阶段1默认零 schema 变更**：B1 不新增列/表；B2 优先零迁移缓存；C1/C2/D1/D2 默认不落库；D3/D4 不改 schema。任何新表/新列必须先由 A 批准并更新本契约与 `docs/contracts/data-model.md`，迁移脚本由 A 执行或指定唯一执行方。
- **旧数据兼容**：新增字段/来源均可从既有列推导；老任务 `layout.source` 缺失走 §1.4 推导；`tasks.structure` 缺失为 `null` 不编造；老任务不重跑也能工作。
- **回滚**：每个模块有独立回退（开关关闭 + 脚本 `--rollback` + 代码 revert）；集成记录 commit SHA 与回滚命令。

---

## 13. 验收与集成门禁

每个模块交付必须附：完成情况、commit SHA、修改文件清单、新增/修改接口、测试命令与**真实输出**、性能/质量指标、未解决问题、失败回退方法、是否需要负责人决策、是否可释放 Agent/worktree。

A 集成前检查：
1. `git diff` 审查，确认未触及其他组文件、未改冻结接口、未改受保护文件；
2. `cd backend && .venv/Scripts/python.exe -m ruff check .`（整个 backend，含 `scripts/`）；
3. `cd backend && .venv/Scripts/python.exe -m pytest -q`（相关模块 + 回归；基线数字以当前 `stage1-implementation` 为准）；
4. 前端改动：`cd frontend && npm test` + `npm run build`；
5. 契约闸：`cd backend && python scripts/check_contract.py`；
6. 密钥/日志泄漏扫描（`git diff` 与新增日志输出）；
7. 失败回退路径测试（开关关闭、外部失败 mock）；
8. 记录 commit SHA 与集成结果到 `docs/stage1/acceptance.md`。

---

## 14. 变更记录

| 版本 | 日期 | 变更 | 批准 |
|---|---|---|---|
| v1.0 | 2026-12-24 | 初始冻结；批准 B 提案 1 方案 A（`mode` 扩 `hybrid` + 追加 `retrieval`）；B 提案 2 作为内部结构；B 提案 3 零 schema 变更 + 回填块编号保留 `p{页}_b{9000+seq}` 形状 | A |
| v1.1 | 2026-12-24 | 对齐 D 组提案：MCP 允许 D1 改 `agent/packs/_budget.py`（仅会话隔离）与 `pyproject.toml`（mcp/jsonschema）；Zotero 状态加 `mock` 与 `provider` 字段；Provider 包路径改 `backend/app/providers/`；安全新增 `redact.py`/`scan_secrets.py`（不改 main.py）；`ask` 额外字段 `evidence/degraded/answer_status` 暂缓到 B2 集成后评估；开关统一用 A 预置的 `DOCWISE_STAGE1_*` | A |
| v1.2 | 2026-12-24 | 集成 C1/C2 后修订：`SourceChannel` 扩入 `docling`/`mineru`（TableRef.source 裁决）；视觉端点 N46→**N52**（N46–N51 已被既有 Agent 端点占用）、Zotero 预留改 **N53–N55**；批准 C1 `schema_version/source/metrics` 与 C2 `failure_state/checks` 为只追加字段；登记 C1/C2 已集成 | A |
| v1.3 | 2026-12-25 | 负责人拍板全部启用：阶段1 已验收模块默认开关改为 `true`（日志脱敏保持 `true`；Zotero 无授权时仍如实 `not_configured`）；开关置 `false` 可单独回退 | 负责人/A |
| v1.4 | 2026-12-25 | 串表修复：B1 回填块 layout 追加 `table_id/table_label/table_caption/table_caption_block_id/table_header` 并补写存量 34 个表体；检索按问题表号筛选同页多表体；上下文标注「Table X 表体」；`/ask` 追加 `verification` 表号引用校验（mismatch 拒答/清空引用，unverified 标注） | 负责人/A |
