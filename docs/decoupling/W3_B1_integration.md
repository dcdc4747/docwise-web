# W3-B1 集成记录与 W3-D2 开工令（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`ad6235b`（W3-A1 演练记录）
- 合并方式：`--no-ff` 合并 `refactor/decouple-w3b1-switch`（HEAD `437698d`，实现 `c8b8b64`，基线 `006f659`）→ 合并提交 `4821576`
- 契约冻结：`docs/contracts/decoupling-v1.md` §9 追加 `citation_check` 冻结接口 + §14 记录（同批提交）
- 未合并/未推送 `main`；主库未迁移（`docwise.db` sha256 `26faf405…` 未变）；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 分支基线 `006f659`；改动 9 个文件均在 B 独占 + 本任务授权范围：`backend/app/decouple/citation_check.py`（新）、`chunk_store.py`、`evidence_builder.py`、`indexer.py`、`retrieval_backend.py`、新增 3 个测试（`test_decouple_citation_check.py` / `test_decouple_w3b1_vision.py` / `test_decouple_w3b1_switch.py`）、`docs/decoupling/B_W3B1_delivery.md`。
- 禁止项检查 clean：未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**`、`services/vision_read.py`、`routers/**`（未接 `ask.py`）、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动。
- 合并无冲突（与集成 HEAD 改动无重叠）。
- 默认开关未改：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`。
- A 抽查：
  - `citation_check.verify_table_citations` 与阶段1 `routers/ask.py::_verify_table_citations` 同签名、同正则（`(?:\btable\b|\btab\.?\b|表)\s*([A-Za-z]?\.?\d+(?:\.\d+)?)`）、同三态文案与 `source_ids` 处理（mismatch 清空、unverified 保留、match 原样）。
  - 自动键口径一致：`tbl:{doc}:p{page}:{seq}` / `tbl:{doc}:p{page}:v{seq}` 均不当表号（`normalize_table_number` 拒绝自动键尾与含 `:` 脏值）；`table_number_from_key` / `normalize_table_number` 与 `citation_check` 共用 B 的同一实现。
  - `persist_vision_drafts` 不写 `task_blocks`、草稿专用字段不落 `evidence_items`、视觉表封顶 `visual_only`/`conflict`、按 `(document_id, evidence_key)` 幂等（同内容跳过/变化走版本化）；`_status_for` 不再把视觉草稿降为 `unverified`。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 全部解耦测试（`tests/test_decouple_*.py`） | **257 passed**（基线 237 + W3-B1 新增 20） |
| 后端全量 pytest | **1247 passed, 2 warnings**（137.23s；基线 1227 + 20） |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **694 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交；集成 worktree 两文件与 HEAD 一致 |
| 前端 | 未触碰 `frontend/**`（以 W3-D1 基线 800 passed / build 成功为准） |
| 主库 | 未迁移未改动（sha256 `26faf405…`） |
| 模型调用 | DeepSeek 0 / 免费 0（B 交付时评测调用已记录：rerank HTTP 1,304 / 3,013,418 tokens、embedding HTTP 0 命中缓存；A 集成阶段 0 调用） |

## 3. 验收结论与是否需要 B 返工

- **通过，无需 B 返工。** 与交付单一致，无阻断性差异：
  - 引用/表号校验：三态与阶段1 同口径，不静默串表；覆盖表号归一化、混合引用 mismatch 优先、续表根表表号、无表题自动键与视觉自动键不当表号、脏值清洗、表题块有效表号、`table_row` 视为表体、Evidence 输入。
  - 视觉写入：`persist_vision_drafts` 幂等/版本化/状态封顶/父表头继承/不写旧表；索引不升级 `verified_*`；视觉表号 NULL。
  - 切换/降级/回退：默认值未改；显式 `chunks` 经 facade 全链路；embedding 失败→`chunk_fts`、rerank 失败→`chunk_hybrid_rrf`、成功→`chunk_hybrid_rerank`；`mode=fts`/开关关闭不调外部模型；一键回退 `legacy`/关闭。
  - 离线 300 题（两次独立复跑）：`chunks_auto` R@5 **0.9472** 与 W2-B1-fix 基线持平；MRR@5 0.8652–0.8655、nDCG@5 0.8770–0.8772 较基线低 0.0004–0.0009（<0.001，rerank 免费模型逐次波动，同轮 `legacy_auto` 亦在 0.8477–0.8493 / 0.8596–0.8617 波动；未改检索排序逻辑/口径/金标）；两次均 `chunks_auto > legacy_auto`（R@5 +0.0133、MRR +0.0155~+0.0175、nDCG +0.0155~+0.0174）；`chunks_fts` R@5 0.8228 > `legacy_fts` 0.7878；真实 hybrid 降级率 0.0。
  - 26 表格题：两系统均 **26/26** top8/top2、串表污染 **0**、降级率 0；`chunks_auto` mean rank **1.00**（legacy 1.04）、run2 avg 308ms vs legacy 356ms。
- 已知限制（接受）：① `citation_check` 尚未接 `routers/ask.py`（D 的 W3-D2）；② `persist_vision_drafts` 尚未接视觉调度/路由；③ 译文召回为 LIKE + 匹配词数启发式（不伪造 bm25）；④ 评测为 15 文档实验语料（非生产全库），embedding HTTP 0 依赖磁盘缓存；⑤ 未实现向量持久化；⑥ 未改 `config.py` 默认值。

## 4. 冻结接口：`app.decouple.citation_check`（已写入契约 §9）

- 模块：`backend/app/decouple/citation_check.py`（**冻结**；D 的 W3-D2 只调用，不得修改；发现缺陷报 A 由 B 修订）。
- 公开接口：
  - `CitationCheckResult(status, verification, answer, source_ids)` + `ok` + `to_dict()`
  - `verify_table_citations(question, answer, source_ids, block_info) -> tuple[dict | None, str, list[str]]`（与阶段1 `_verify_table_citations` 同签名/同口径）
  - `check_table_citations(question, answer, source_ids, *, block_info=None, items=None) -> CitationCheckResult`
  - `check_table_citations_from_hits(question, answer, hits, *, source_ids=None, block_info=None) -> CitationCheckResult`
  - `block_info_from_items / block_info_from_hits / block_info_from_evidence -> dict[str, tuple[str | None, bool]]`
  - `effective_table_number(item, *, text=None, is_body=None, is_caption=None)`、`requested_table_ids(question)`、`source_id_of(item)`
  - 常量 `TABLE_MATCH = "table_match"`、`TABLE_UNVERIFIED = "table_unverified"`、`TABLE_MISMATCH = "table_mismatch"`
- 三态：`table_mismatch`（答案替换为「【引用校验未通过】…」、`source_ids=[]`）/ `table_unverified`（答案末尾追加未核验提示、保留 `source_ids`）/ `table_match`（原样）；`verification = {status, requested_tables, cited_tables, matched_body_tables}`。

## 5. 决定：下达 W3-D2（正式开工令，可原样传给 D）

> **W3-D2 正式开工令（A，2026-12-25）**
>
> - 负责人：D（单写 `routers/ask.py`）；配额：D ≤1 子 Agent；全局 ≤1（B 已完成、C 待命）；A 不启动子 Agent。
> - 基线：`refactor/decouple-integration` 最新提交（含 W3-B1 合并 `4821576` 与本记录提交；开工前先 `git fetch` 从最新集成 HEAD 拉）。
> - 分支：`refactor/decouple-w3d2-ask-citation`；worktree：`.decouple_worktrees/w3d2-ask-citation`（从最新集成 HEAD 拉，不堆叠、不 force-push）。
> - 任务：把冻结的 `app.decouple.citation_check` 接入 `backend/app/routers/ask.py`（**只改 `ask.py` 与 D 测试/交付单**）：
>   1. `_verify_table_citations(...)` 改为委托 `citation_check.verify_table_citations(...)`（同签名替换，旧链路与解耦链路共用，文案/三态/`source_ids` 处理保持不变）；
>   2. `_ask_decoupled` 的 `merged_block_info` 改用 `citation_check.block_info_from_hits(result.items)` 合并既有 `block_info`（替代 `api_adapter.table_verification_info(result)` 的旧口径；若保留旧调用，也须保证 hits 的 `table_row`/自动键/续表口径由 `citation_check` 覆盖且不重复覆盖既有 `block_info`）；
>   3. 保持旧 `/ask` 响应字段 `answer/source_block_ids/mode/retrieval/verification` 语义与形状不变；`verification` 仅在非 None 时追加；解耦关闭/默认 `legacy` 时行为不变；
>   4. 不改 `backend/app/decouple/citation_check.py`（已冻结）、`config.py` 默认值（仍 `false/legacy`）、`contracts.py`、`retrieval_service.py`、`adapters/**`、`parsers/**`、`worker.py`、`agent/**`、`frontend/**`、`engine/**`、`translation.py`、`models.py/db.py/main.py/conftest.py`、迁移脚本、两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）；不合并/不推送 main；不迁移主库；不调 DeepSeek 批量（单测全部 mock LLM/检索）。
> - 独占文件：`backend/app/routers/ask.py`、新增 `backend/tests/test_decouple_w3d2_ask_citation.py`（可复用既有 D 测试但不改 A/B/C 测试）、`docs/decoupling/D_W3D2_delivery.md`。
> - 验收：
>   - 新增测试覆盖：`_ask_decoupled`（显式 chunks 或注入 fake 检索 + mock LLM）回答引用目标表体 → `table_match`；只引表题/未引表体 → `table_unverified` 且保留 `source_ids` 并追加提示；引用其他表 → `table_mismatch` 且答案替换、`source_ids=[]`（不静默串表）；无表号问题 → 不追加 `verification`；自动键 `p{page}:{seq}`/`p{page}:v{seq}` 不当表号；`table_row` 视为表体；旧 `/ask` 响应字段与旧 `_ask_ftf_legacy` 行为不变；开关关闭/legacy 路径不变。
>   - `ruff check .`（整个 backend）All checks passed；契约闸 90=90=90；全部解耦测试 + 后端全量 pytest 全绿；泄漏扫描 0 命中；受保护两文件未动；DeepSeek 0 次。
>   - 交付单含提交 SHA/改动文件/接口/真实测试/限制/回退/集成说明；推送 origin+gitee（不合并集成分支、不合并/推送 main）。
> - 回退：`git revert <实现提交>`（仅 `ask.py` 委托/block_info 接线与测试，无 schema/默认开关改动）。

## 6. 其他组

- **B**：W3-B1 已集成通过，本波待命（W4 前如 D 接线发现 `citation_check` 缺陷，由 A 开小修令，不擅自改冻结模块）。
- **C**：继续待命（0 子 Agent，不开分支不改文件），等 W4 开工令。
- **A**：提交本记录与契约冻结并推送 origin+gitee；W3-D2 交付后集成验收，再决定是否切 `DOCWISE_DECOUPLE_ENABLED=true` + `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=chunks` 默认值（`config.py` A 独占，需单独记录/可一键回退）；主库迁移仍须负责人单独批准。
