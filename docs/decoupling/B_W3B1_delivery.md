# W3-B1 交付单：检索切换、引用/表号校验与视觉草稿写入路径（2026-12-25）

- 组：B（解耦重构 · 检索证据链）
- 分支：`refactor/decouple-w3b1-switch`
- worktree：`.decouple_worktrees/w3b1-switch`
- 基线：`refactor/decouple-integration` @ `006f65996ba3131f5d52dc7d78207dec69ef84fe`（契约 `decoupling-v1.1`；W1 + W2 + W3-C1 已集成）
- 实现提交：`c8b8b64d1b30f0c48f817a1f2040053c8c699aab`
- 交付单提交：本文件所在提交（分支 HEAD）
- 结论：**可释放给 A 集成**（默认开关仍 `false` / `legacy` 未改；未接 routers/worker/前端；无 schema/迁移/旧表/主库改动；DeepSeek 0 次）

## 1. 交付文件清单（均为授权 B 独占文件）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/decouple/citation_check.py` | 新 | 答案后表号/引用校验纯函数：`verify_table_citations`（与阶段1 `_verify_table_citations` 同签名/同口径三态）、`check_table_citations` / `check_table_citations_from_hits`（结构化结果）、`block_info_from_items/hits/evidence`、`effective_table_number`、`requested_table_ids`、`source_id_of` |
| `backend/app/decouple/evidence_builder.py` | 改 | 视觉草稿状态口径：`_vision_evidence_status` 保留 `visual_only`/`verified_cross_modal`/`conflict`、缺失/非法回落 `visual_only`（不降 `unverified`、不升 `verified_*`）；`_status_for` 不再用于视觉草稿；`_table_status` 视觉表封顶 `visual_only`/`conflict`；新增 `normalize_table_number`（自动键尾 `p{page}:{seq}` / `p{page}:v{seq}` 一律不当表号，视觉自动键表 `table_number` 强制 NULL） |
| `backend/app/decouple/chunk_store.py` | 改 | 新增 `persist_vision_drafts`（视觉草稿/表格写入路径）：`source_channel="vision"`、`evidence_key=ev:{doc}:{block_id}`、保留草稿状态、视觉表封顶 `visual_only`/`conflict`、视觉自动键 `table_number=NULL`、视觉表沿 `parent_table_key` 用 `resolve_header_rows` 继承根表表头、草稿专用字段不写 `evidence_items`、按 `(document_id, evidence_key)` 幂等（同内容跳过）、不写 `task_blocks` |
| `backend/app/decouple/indexer.py` | 改 | 视觉表块状态防御性封顶（不升级 `verified_*`）；沿用 `resolve_header_rows` 继承表头与状态原样透传 |
| `backend/app/decouple/retrieval_backend.py` | 改 | 有效表号使用 `normalize_table_number`，拒绝 `p{page}:{seq}` / `p{page}:v{seq}` 自动键尾被当作表号（表号作用域/匹配/命中返回） |
| `backend/tests/test_decouple_citation_check.py` | 新 | **11 用例**：三态、表号归一化、混合引用 mismatch 优先、续表（同表号/键解析/其他表续表）、无表题自动键、视觉自动键 `p{page}:v{seq}` 不当表号（含脏值 `P3:V1`）、表题文本有效表号、`table_row` 视为表体、Evidence 输入、block_info 脏值清洗 |
| `backend/tests/test_decouple_w3b1_vision.py` | 新 | **4 用例**：Builder 视觉状态保留/表封顶、`persist_vision_drafts` 幂等与字段/状态/自动键、视觉表父表头继承+索引不升级+不写 `task_blocks`、检索命中视觉表号 NULL |
| `backend/tests/test_decouple_w3b1_switch.py` | 新 | **5 用例**：默认开关值不变、开关矩阵（显式 chunks / dual / legacy / 关闭回退）、经 facade 的 chunks 全链路与降级矩阵（embedding 失败→`chunk_fts`、rerank 失败→`chunk_hybrid_rrf`、成功→`chunk_hybrid_rerank`、开关关闭/mode=fts 不调外部模型）、回退到 legacy、无命中/归档收口、检索结果→引用校验端到端 |
| `docs/decoupling/B_W3B1_delivery.md` | 新 | 本交付单 |

**未改动**（核对 `git status`）：`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**`、`services/vision_read.py`、`routers/**`（未接 `ask.py`）、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）。默认 `DOCWISE_DECOUPLE_ENABLED=false` / `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy` 未改；未合并/未推送 main；未动主库/旧表；DeepSeek 0 次。

## 2. 接口与口径

### 2.1 `app.decouple.citation_check`（纯函数，不直接改 `routers/ask.py`）

```python
@dataclass
class CitationCheckResult:
    status: str | None          # table_match | table_unverified | table_mismatch | None
    verification: dict | None   # {status, requested_tables, cited_tables, matched_body_tables}
    answer: str
    source_ids: list[str]
    ok: bool                    # 非 table_mismatch

def verify_table_citations(question, answer, source_ids, block_info)
    -> tuple[dict | None, str, list[str]]   # 与阶段1 _verify_table_citations 同签名/同口径
def check_table_citations(question, answer, source_ids, *, block_info=None, items=None) -> CitationCheckResult
def check_table_citations_from_hits(question, answer, hits, *, source_ids=None, block_info=None) -> CitationCheckResult
def block_info_from_items(items) / block_info_from_hits(hits) / block_info_from_evidence(evidence)
    -> dict[str, tuple[str | None, bool]]
def effective_table_number(item, *, text=None, is_body=None, is_caption=None) -> str | None
def requested_table_ids(question) -> set[str]
def source_id_of(item) -> str
```

- 三态与阶段1一致：`table_mismatch` 答案替换为「【引用校验未通过】…」、`source_ids=[]`；`table_unverified` 答案末尾追加「（注：引用中未包含 Table X 的表体块，表格归属未核验。）」、保留 `source_ids`；`table_match` 原样返回；问题未点名表号 → `None`/原样。
- 表号归一化：`normalize_table_number`（大写、去空白；`表 e.5` / `Tab. 2` 等价 `E.5` / `2`）。
- 表体判定：`chunk_type in {"table", "table_row"}` 或 `table_body`/`table_row` flag；表题：`chunk_type="caption"` / `table_caption` flag / 表题文本；Evidence 无 chunk_type 时按表题文本与 `table_key/table_number` 判定。
- 续表：`tbl:{doc}:{number}:p{page}` 有效表号为根表 `{number}`（字段缺失时由 `table_key` 解析）；其他表续表仍判串表。
- 无表题自动键 `tbl:{doc}:p{page}:{seq}` 与视觉自动键 `tbl:{doc}:p{page}:v{seq}` **不当表号**（`effective_table_number` 返回 `None`；`table_number` 脏值如 `P3:V1` 也被清洗为 `None`），不会误判串表；仅可能落到 `table_unverified`。
- 表题块有效表号：字段 → `table_key` → 仅表题块从表题文本解析（`Table 2 shows ...` 正文不产生表号）。
- 接线说明：D 单写 `routers/ask.py` 时可直接把 `_verify_table_citations` 替换为 `citation_check.verify_table_citations`（同签名），或用 `check_table_citations_from_hits` 合并 `api_adapter.table_verification_info`；本任务未改 `ask.py`。

### 2.2 视觉草稿/表格写入路径（遵守 A 对 C 待决事项的决定）

- `EvidenceDraft` 不入正式契约（未改 `contracts.py`）；入契约只经 `to_evidence()` / `VisionDraftResult.table`；草稿专用字段（`draft_kind/block_type/table_label/header_rows/parent_table_key/vision`）不写 `evidence_items`。
- `chunk_store.persist_vision_drafts(db, *, document_id, parse_artifact_id, drafts=None, table=None, result=None, tables=None) -> dict`：
  - 接受 `EvidenceDraft` / 契约 `Evidence` / dict；`source_channel` 强制 `"vision"`、`evidence_key` 强制 `ev:{doc}:{block_id}`（无 `block_id` 时沿用草稿 key）；
  - 保留草稿 `evidence_status`（`visual_only` / `verified_cross_modal` / `conflict` 原样；缺失/非法回落 `visual_only`，不降 `unverified`、不伪造 `verified_text`）；
  - 视觉 Table 状态封顶 `visual_only` / `conflict`；自动键 `tbl:{doc}:p{page}:v{seq}` 的 `table_number` 强制 `None`（不当表号）；
  - 视觉表 `header_rows=[]` 且 `parent_table_key` 非空时用 `parsers.table_extractor.resolve_header_rows` 沿父链继承根表表头（取不到保持 `[]`，不编造）；
  - 幂等：同 `(document_id, evidence_key)` 同内容跳过；内容变化走 `persist_evidence` 版本化（新 `version` + `supersedes_id`），旧版本保留；Table 按 `(parse_artifact_id, table_key)` upsert；
  - 不写 `task_blocks`；不依赖翻译；不调模型。
- 索引：`Indexer` 原样透传证据/表状态（视觉表块防御性封顶 `visual_only`/`conflict`），不升级 `verified_*`；视觉表沿 `parent_table_key` 继承的表头进入 `header_context` 与表块/行块文本；`table_protected=true`、`editable=false` 口径不变。

### 2.3 chunks 切换与回退（显式 `chunks` 验证；默认值未改）

- 开关矩阵（`retrieval_service.configured_backend` / `get_retrieval_service`）：
  - 默认 `DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy` → `legacy`（不变）；
  - `ENABLED=true` + `BACKEND=chunks` → `ChunksRetrievalService`；`dual` → `DualRetrievalService`；`legacy` → `LegacyRetrievalService`；非法值/关闭 → 回落 `legacy`；
  - 回退：改 `BACKEND=legacy` 或 `ENABLED=false` 即回旧链路；即使切 `chunks`，`mode="fts"` 或 `DOCWISE_STAGE1_HYBRID_RETRIEVAL=false` 也可回纯 FTS5（不调外部模型）。
- 显式 chunks 全链路/降级矩阵（经 facade 测试）：embedding 失败（含无 Key）→ `chunk_fts` + `degraded=true` + `fallback_reason=embedding_*`；rerank 失败 → `chunk_hybrid_rrf` + `degraded=true` + `fallback_reason=rerank_*`；成功 → `chunk_hybrid_rerank`；`mode="fts"`/开关关闭不调 `embed_texts`/`rerank`；无命中诚实空结果；归档文档不返回；异常不抛栈。

## 3. 测试真实结果（本机 worktree，2026-12-25）

| 项目 | 命令 | 结果 |
|---|---|---|
| W3-B1 新增单测 | `pytest tests/test_decouple_citation_check.py tests/test_decouple_w3b1_vision.py tests/test_decouple_w3b1_switch.py -q` | **20 passed**（11 + 4 + 5） |
| 全部解耦测试 | `pytest tests/test_decouple_*.py -q` | **256 passed**（基线 237 + 新增 19；随后补 1 个端到端用例，全量计数见下） |
| 后端全量 | `pytest -q --basetemp <仓库外 .decouple_w2b_eval/pytest_tmp_w3b1>` | **1247 passed, 2 warnings**（126.31s；基线 1227 + 新增 20；warnings 与基线同类） |
| ruff（整个 backend，含 scripts） | `python -m ruff check .` | **All checks passed!** |
| 契约闸 | `python scripts/check_contract.py` | **通过：90 = 90 = 90** |
| 泄漏扫描（提交后 tracked） | `python scripts/scan_secrets.py --repo <worktree>` | **693 文件 / 0 命中**（跳过二进制 29；含本交付单） |
| 前端 | 未触碰 `frontend/**`，未运行 | 以 A 交接基线为准 |
| 受保护两文件 | `test_agent_core.py` / `style.css` | 未触碰、未提交 |
| 付费调用 | DeepSeek | **0 次** |

## 4. 离线复跑对比（仓库外 `.decouple_w2b_eval/`，不提交进仓库）

- 脚本：`D:/新建文件夹/docwise-web项目/.decouple_w2b_eval/run_w3b1_eval.py`（复用 W2-B1-fix 口径；评测库副本 `eval_db_1399_w3b1.db` / `eval_db_tables_w3b1.db`，由已迁移的 1399/1416 块实验库复制，未碰主库；语料为 15 文档实验语料，非生产全库）。
- 结果（两次独立全量复跑，验证 rerank 服务输出波动）：
  - `out/w3b1_eval_w3b1_20261225_073936.json`（run1）
  - `out/w3b1_eval_w3b1r2_20261225_074400.json`（run2，主表）
- 免费模型：SiliconFlow `BAAI/bge-m3` + `BAAI/bge-reranker-v2-m3`（免费）；Key 只从主仓 `backend/.env` 只读进进程环境变量，不打印/不落盘；复用 `.stage1_b2_eval/cache` 磁盘缓存。
  - run1：embedding HTTP **0**（缓存命中 163,628）、rerank HTTP **652** / tokens 1,506,709、重试 0；
  - run2：embedding HTTP **0**（缓存命中 163,628）、rerank HTTP **652** / tokens 1,506,709、重试 0；
  - 本轮合计：embedding HTTP **0**、rerank HTTP **1,304** / tokens **3,013,418**、重试 0；**DeepSeek 0 次**。

### 4.1 300 条页级金标（top_k=8，workers=3）

| 阶段 | run | R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | 降级率 | avg / p95 |
|---|---|---|---|---|---|---|---|---|---|
| legacy_fts | 1/2 | 0.4456 | 0.7239 | 0.7878 | 0.8328 | 0.6248 | 0.6568 | 0 | — |
| chunks_fts | 1/2 | 0.5572 | 0.7539 | 0.8228 | 0.8544 | 0.6991 | 0.7202 | 0 | run2 7.89ms / 12.86ms |
| legacy_auto | run2 | 0.7317 | 0.8883 | 0.9339 | 0.9506 | 0.8493 | 0.8617 | 0 | 353.04ms / 545.34ms |
| chunks_auto | run2 | **0.7467** | **0.9100** | **0.9472** | **0.9522** | **0.8655** | **0.8772** | 0 | 374.65ms / 589.93ms |
| legacy_auto | run1 | 0.7283 | 0.8883 | 0.9322 | 0.9506 | 0.8477 | 0.8596 | 0 | 366.41ms / 606.20ms |
| chunks_auto | run1 | **0.7467** | **0.9067** | **0.9472** | **0.9522** | **0.8652** | **0.8770** | 0 | 375.65ms / 610.68ms |

- 对比 W2-B1-fix 基线（`chunks_auto` R@5 0.9472 / MRR@5 0.8661 / nDCG@5 0.8776；`legacy_auto` 0.9339/0.8493/0.8617）：
  - `chunks_auto` **R@5 与基线持平（0.9472）**；MRR@5 0.8652–0.8655（−0.0006~−0.0009）、nDCG@5 0.8770–0.8772（−0.0004~−0.0006），为 rerank 服务输出逐次微小波动（同轮 `legacy_auto` 亦在 0.8477–0.8493 / 0.8596–0.8617 波动；本任务未改检索排序/嵌入/重排逻辑，仅将表号归一化改为拒绝自动键尾，评测库表号均无自动键尾）。
  - 两次复跑中 `chunks_auto` 相对 `legacy_auto` 均保持优势：R@5 +0.0133、MRR@5 +0.0155~+0.0175、nDCG@5 +0.0155~+0.0174；`chunks_fts` 各项均高于 `legacy_fts`；真实 hybrid 降级率 0.0。
  - 如实结论：R@5 达标持平；MRR/nDCG 在 rerank 服务波动范围内（<0.001），未放宽任何口径/金标/指标公式。

### 4.2 26 条表格题（真实 hybrid_rerank，run1/run2 一致）

| 系统 | expected_in_top8 | expected_in_top2 | rank 分布 | mean rank | 串表污染 | 降级率 | run2 耗时 |
|---|---|---|---|---|---|---|---|
| legacy_auto | 26 / 26 | 26 / 26 | 1×25、2×1 | 1.04 | 0 | 0.0 | avg 355.53ms / p95 590.23ms |
| chunks_auto | 26 / 26 | 26 / 26 | 1×26 | 1.00 | 0 | 0.0 | avg 308.21ms / p95 405.76ms |

## 5. 切换建议与差异清单

**建议**：W3-B1 具备切 `chunks` 的条件，但**默认值仍由 A 决定**，建议分两步：
1. 先由 D 在 `routers/ask.py` 接入 `citation_check`（W3-D2，同签名替换 `_verify_table_citations`），完成 `/ask` 引用校验迁移验收；期间保持默认 `false/legacy` 或 `dual` 影子对比；
2. 验收通过后将默认切为 `DOCWISE_DECOUPLE_ENABLED=true` + `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=chunks`，保留 `dual` 作为影子回退；任一异常可改回 `legacy` 或 `DOCWISE_DECOUPLE_ENABLED=false` 一键回退。

**chunks 相对 legacy 的差异/注意点**：
- 检索文本：chunks 的 DB `text`/`hit.text` 仍为原文（契约语义），嵌入/重排/FTS 只读拼接 `TranslationBinding.translated_text`；译文召回为 LIKE + 匹配词数启发式（不伪造 bm25）。
- 表号：chunks 命中 `table_number` 可能由 `table_key`/表题文本计算（迁移表题块 DB 字段仍为空）；无表题/视觉自动键保持 NULL，不当表号；`citation_check` 已覆盖该口径。
- 延迟：300 题 `chunks_auto` avg 374.65ms vs `legacy_auto` 353.04ms（约 +21ms，主要 dense/rerank 相同量级、chunks 多一次作用域加载/译文视图查询）；26 表格题 chunks 更快（avg 308ms vs 356ms）。
- 视觉草稿落库：`persist_vision_drafts` 已提供幂等写入路径与状态封顶，但尚未接路由/worker/视觉调度（由后续任务接线）；视觉 `glm-4v-flash` 本轮 0 次调用。
- 未改 `config.py` 默认值；未改 `services/retrieval.py`；未改 `routers/ask.py`。

## 6. 回退方式

- 代码级：`git revert c8b8b64d1b30f0c48f817a1f2040053c8c699aab`（实现+测试）；如已集成再 revert 交付单提交。仅改 B 独占文件，无 schema/迁移/旧表/旧链路/默认配置改动。
- 运行时：默认 `false/legacy`；切过 `chunks` 可改 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy` 或 `DOCWISE_DECOUPLE_ENABLED=false`；`chunks` 内可 `mode="fts"` 或 `DOCWISE_STAGE1_HYBRID_RETRIEVAL=false` 回纯 FTS5。
- 数据级：未触碰主库与旧表；评测临时库/脚本/结果均在仓库外 `.decouple_w2b_eval/`；`persist_vision_drafts` 为新增写入函数，未被现有链路调用。

## 7. 限制与遗留（如实说明）

- `citation_check` 为纯函数，**未接 `routers/ask.py`**（D 单写；W3-D2 由 A 派发）；现有解耦 `/ask` 仍走旧 `_verify_table_citations` + `api_adapter.table_verification_info`（已回归通过）。
- `persist_vision_drafts` 尚未接视觉读取/重解析入口；`EvidenceDraft` 草稿专用字段不落库；视觉表多行表头/启发式边界沿用 C 实现。
- 跨 ParseArtifact 的视觉草稿幂等以 `(document_id, evidence_key)` 语义（同 artifact 同内容跳过；不同 artifact 走 `persist_evidence` 版本化，保留旧版本），未新增唯一约束/迁移。
- 离线评测为 15 文档实验语料（1399/1416 块），非生产全库；本轮 embedding HTTP 0 依赖已有磁盘缓存；rerank 免费模型逐次输出存在 <0.001 波动，已如实列两次结果。
- 未实现向量持久化入库；未改 `engine/**`/翻译线 OCR/前端/Agent/worker。
