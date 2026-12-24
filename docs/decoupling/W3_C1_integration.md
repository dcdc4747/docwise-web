# W3-C1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`62d1844`（W2-B1-fix 集成记录）
- 合并方式：`--no-ff` 合并 `refactor/decouple-w3c1-vision-evidence`（HEAD `fb48412`，实现 `c80ab62`，基线 `5a5d54e`）→ 合并提交 `e82cdb7`
- A 集成边界修复：`2f8933c`（视觉表自动键不计为表号 + 契约 §5/§14 记录 + A 测试 2 例）
- 未合并/未推送 `main`；主库未迁移；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 分支基线 `5a5d54e`；改动 5 个文件均在 C 独占范围：`backend/app/decouple/parsers/__init__.py`、新增 `parsers/evidence_draft.py`、`backend/app/services/vision_read.py`、新增 `tests/test_decouple_parser_w3.py`、`docs/decoupling/C_W3C1_delivery.md`。
- 禁止项检查 clean：未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/base.py/docs/contracts/**`、`routers/**`、`agent/**`、`worker.py`、`frontend/**`、`engine/**`、翻译线、B/D 独占文件、迁移脚本、两处受保护改动。
- 合并无冲突（C 改动文件与 W2-B1-fix / W3-D1 无重叠）。
- `vision_read.py`：旧 `read_region(db, *, user_id, task_id, req)` 行为/缓存键/预算口径不变（26 条旧 C2 测试全过）；新增 `read_region_for_document` 不读/不写 `Task`/`TaskBlock`。
- 纯新增草稿模块 + 函数抽取，**无数据库迁移、无新依赖、无配置/开关/路由/前端改动**；默认 `DOCWISE_DECOUPLE_ENABLED=false` 时行为不变。

### 1.1 A 集成时发现并修复的边界问题

- **问题**：C 新增视觉表自动键 `tbl:{doc}:p{page}:v{seq}`，但 B 的 `table_number_from_key` 只识别 `p{page}:{seq}` 数字自动键；实测 `table_number_from_key("tbl:101:p3:v1")` 返回 **`"P3:V1"`**（会被当成表号用于表号筛选/引用校验，可能导致视觉表被误判表号或串表作用域）。
- **修复**（提交 `2f8933c`）：`evidence_builder._AUTO_TABLE_TAIL_RE` 改为 `^p\d+:(?:v?\d+)$`（同时覆盖文字层 `p{page}:{seq}` 与视觉 `p{page}:v{seq}`）；`table_number_from_key` 文档注明；新增 A 测试 `backend/tests/test_decouple_w3_integration.py`（2 例：自动键解析/既有口径不回退；视觉 Table 经 `EvidenceBuilder` 后 key 保持、`table_number` 仍为 NULL、不编造）。
- **遗留提醒（给 B W3-B1）**：`EvidenceBuilder._status_for(channel)` 目前只返回 `unverified`/`ocr_unverified`，**不得用于视觉草稿状态**；视觉草稿/表格写入 `evidence_items`/`tables` 时必须保留草稿的 `evidence_status`（`visual_only`/`verified_cross_modal`/`conflict`），视觉 Table 封顶 `visual_only`/`conflict`，索引时不得升级为 `verified_*`。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 全部解耦测试（`tests/test_decouple_*.py`） | **237 passed**（W2-B1-fix 后 203 + C 新增 32 + A 新增 2） |
| 后端全量 pytest | **1227 passed, 2 warnings**（136.28s；基线 1193 + 32 + 2） |
| ruff（整个 backend，含 scripts） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **687 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | 主仓 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交；集成 worktree 两文件与 HEAD 一致 |
| 前端 | 未触碰 `frontend/**`（以 W3-D1 基线 800 passed / build 成功为准） |
| 模型调用 | DeepSeek 0 / 免费 0（C 的视觉路径全部 mock） |

## 3. 验收结论与是否需要 C 返工

- **通过，无需 C 返工。** 交付单与实测一致：
  - C1 草稿：4 页真实 PDF（mock 视觉）产出 11 条草稿，与 B `EvidenceBuilder` 的 11 条 Evidence 键与 ordinal 完全对齐；状态仅 `unverified`/`ocr_unverified`，不伪造 `visual_only`/`verified_*`；续表沿 `parent_table_key` 继承根表表头，无表头保持 `[]`。
  - C2 视觉：成功只允许 `visual_only`/`verified_cross_modal`/`conflict`，`verified_cross_modal` 无交叉核验则降级 `visual_only`；8 种失败统一 `degraded=True` + `failure_state="visual_unavailable"` + `drafts=[]` + 中文警告，不伪造证据、不阻塞文本草稿；视觉 Table `evidence_status` 封顶 `visual_only`/`conflict`。
  - 旧 `read_region` 行为/缓存/预算/守卫保持（26 条旧 C2 测试全过）；解耦入口不读写 `Task`/`TaskBlock`；OCR 产物不参与交叉核验（不把 OCR 当原文升级 `verified_cross_modal`）。
- 已知限制（接受）：① `EvidenceDraft` 未入契约类型（见 §4 决定）；② 视觉表无显式表头时走保守启发式，不支持多行表头；③ 解耦视觉入口要求显式 `bbox`，不反推；④ 视觉草稿/表格**尚未落库**（本次不写任何 DB 表），落库路径列为后续任务；⑤ 真实 `glm-4v-flash` 未调用（0 次，全部 mock）。
- 给 C 的反馈：无需返工；待命等 W4 开工令（候选：视觉草稿落库适配/重解析入口/视觉表多行表头）。

## 4. 对 C 待决事项的决定（A 集成时确认，已写入契约 §5/§14）

1. **`EvidenceDraft` 不入正式契约**：保留为 C 侧草稿形状（`parsers/evidence_draft.py`），`contracts.py` 不新增类型；入契约只经 `EvidenceDraft.to_evidence()`（契约 `Evidence`）与 `VisionDraftResult.table`（契约 `Table`）；草稿专用字段（`draft_kind/block_type/table_label/header_rows/parent_table_key/vision`）不写入 `evidence_items`。理由：`Evidence` 已是唯一入契约证据形状；B 的 `EvidenceBuilder` 消费 `ParseArtifact + Table`，写入路径只认 `Evidence`。
2. **视觉表自动键 `tbl:{doc}:p{page}:v{seq}` 接受**为契约 §5 只追加扩展（`seq` 从 1 起，`v` 前缀与文字层自动键区分）；`table_number` 保持 NULL，**不得把 `p{page}:v{seq}` 当表号**（B 侧解析已由 `2f8933c` 修复并加测试）；已有表格区域补读应传既有 `table_key`/`table_number`。
3. **视觉草稿/表格落 `evidence_items`/`tables` 口径**：由写入路径（W3-B1 或后续写入任务）按 `(document_id, evidence_key)` 幂等写入；`source_channel="vision"`、`evidence_key=ev:{doc}:{block_id}`（默认 `block_id=p{page-1}_v{ordinal}`）、保留草稿 `evidence_status`（不得降为 `unverified`、不得升为 `verified_*`）；视觉表沿 `parent_table_key` 继承表头、索引时不得升级 `verified_*`；视觉草稿不写 `task_blocks`。

## 5. 下一波开工令（正式，2026-12-25）

> 基线：`refactor/decouple-integration` 最新提交（含 `e82cdb7` 合并与 `2f8933c` 边界修复；本记录提交后为最新 HEAD）。B 开工前先 `git fetch` 并从最新集成 HEAD 拉新分支/worktree，**不堆叠、不 force-push 已开 PR 的分支**。

### 5.1 B：W3-B1 检索切换与引用/表号校验迁移（本波唯一开工）

- 分支：`refactor/decouple-w3b1-switch`；worktree：`.decouple_worktrees/w3b1-switch`（从最新集成 HEAD 拉）
- 范围与交付物：
  1. **chunks 后端的答案后表号/引用校验**：新增 B 独占 `backend/app/decouple/citation_check.py`（纯函数，输入问题/回答/检索命中或证据，输出与阶段1 `_verify_table_citations` 同口径的 `verification`：`table_match` / `table_unverified` / `table_mismatch`，含表号归一化、续表/无表题表/表题块有效表号口径）；不一致不得静默串表（降级或显式标注）。**不直接改 `routers/ask.py`**（D 单写，接线由 A/D 后续）。
  2. **chunks 后端切换准备**：在显式 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=chunks` 下核对全链路/降级矩阵/回退开关；不改 `config.py` 默认值（默认切换由 A 在验收后改）；默认 `DOCWISE_DECOUPLE_ENABLED=false` / `legacy` 旧链路行为不变。
  3. **离线复跑对比**：300 题页级金标 + 26 表格题（免费模型 `bge-m3`/`bge-reranker-v2-m3`，DeepSeek 0，缓存可复用）；指标不低于 W2-B1-fix 基线（`chunks_auto` R@5 0.9472 / MRR@5 0.8661 / nDCG@5 0.8776；26/26、串表 0、mean rank 1.00），并给出 legacy vs chunks 的切换建议与差异清单。
  4. 交付单 `docs/decoupling/B_W3B1_delivery.md`（提交 SHA/文件/接口/真实测试/评测调用量/限制/回退/集成说明）。
- 独占文件：`backend/app/decouple/{retrieval_backend,evidence_builder,indexer,chunk_store,chunk_edit}.py`、新增 `backend/app/decouple/citation_check.py`、B 的 `backend/tests/test_decouple_*.py`、`docs/decoupling/B_W3B1_delivery.md`。
- 禁止改：`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**/services/vision_read.py/routers/**/agent/**/worker.py/frontend/**/engine/**/translation.py/adapters/**/docs/contracts/**`、迁移脚本、两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）。
- 验收：ruff 全 backend 通过；契约闸 90=90=90；解耦测试 + 后端全量 pytest 全绿；300 题 + 26 表格题达标；引用校验三态测试覆盖（含续表/无表题表/视觉自动键 `p{page}:v{seq}` 不被当表号）；泄漏扫描 0；DeepSeek 0。
- 子 Agent 配额：B ≤2（本波全局占用 ≤2/4）；A 不启动子 Agent。

### 5.2 C / D：待命（本波不启动，0 子 Agent）

- **C**：待命，不开新分支、不改文件；等 W4 开工令（候选：视觉草稿落库适配/重解析入口/视觉表多行表头）。
- **D**：待命；W3-B1 交付后 A 可能给一个小任务（W3-D2：`routers/ask.py` 接入 B 的 `citation_check`，D 单写），**收到 A 正式开工令再做**；否则等 W4-D1（前端编辑/回滚/状态展示 + 视觉/表号校验展示）。
- 全局子 Agent ≤4：当前仅 B 的 W3-B1 开工（≤2），C/D 待命（0），A 0。

### 5.3 A 本波收尾与下一步

- 已完成：W2-B1-fix、W3-C1 逐个集成并推送 origin+gitee；未合并/未推送 main。
- 下一步：W3-A1 迁移对账/回滚演练**只在副本**（不动主库；主库迁移需负责人单独批准）；等 B 的 W3-B1 交付后集成、决定是否切 `chunks` 默认值并做 W3 收口。
