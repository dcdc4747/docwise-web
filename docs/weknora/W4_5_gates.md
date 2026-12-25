# W4.5 门禁清单（A，2026-12-26）

## A. 严格评测门禁（A-W4-3，已获批额度，仅在最终候选版本执行）

**前置条件（全部满足才可启动）**
1. 最终候选版本冻结：集成分支 HEAD 已推 origin+gitee，工作树干净，SHA 记录在案。
2. 干净副本重建（全新复制基础库 → 集成分支代码重建一次）成功：15/15、orphan 0、warning 0、跨页合并 0、重复表块 0、重复 logical_key 0。
3. shadow 3 次：`chunks_auto R@5` 中位 ≥ **0.9472**（报区间 + 同轮 `legacy_auto` 对照），三次全报；表格 **26/26**、串表 **0**、degraded 0；确定性阶段三次一致。
4. 全量回归：后端 pytest 全过（≥1536 + 新增）、ruff 干净；前端 vitest 全过（≥840 + 新增）+ build（如动前端）；契约闸 103=103=103（或按声明同步）；泄漏 0；受保护两文件/主库/默认开关不变。

**执行约束**
- 预算：批准 **600–620 次 DeepSeek 调用、约 1.5–4.0M tokens**；脚本硬上限 **620 次**、tokens 检查线 **3,900,000**（触闸即停，保留已锁定答案，输出 `budget_exceeded` 与已用量，报负责人再定，不超发）。
- 模型：仅 `deepseek-flash`；不得换其他付费模型；不得调用 `glm-4v-flash` 真实视觉（如需另报量）。
- 口径：与阶段0严格评测一致（300 题、答案先锁定再判定、同 RUBRIC、空答案判 incorrect 不调判定）；候选链路 = 生产 `/ask` 解耦路径（`ChunksRetrievalService.retrieve(mode=auto, top_k=8, include_parent=True, max_parent_chars=4000)` → `hits_to_ask_items` → `llm.answer_question`）。
- 记录：按 purpose 分记 calls / prompt_tokens / completion_tokens / total_tokens；费用口径按 DeepSeek 官方 `deepseek-flash` 输入/输出 token 计费口径记录（实际以账单为准）；Key 不打印/不落盘。
- 结果：如实报告严格通过率（对照阶段0 严格 71% 基线）、partial/incorrect 分布、失败分类、实际调用量与 token；未执行/触闸如实标 `BLOCKED`，不造假。

## B. 合并 `main` 申请门禁（另行批准，不在 W4.5 自动执行）

1. W4.5 结论 **`INTEGRATED`**（非 `INTEGRATED_WITH_BLOCKERS`）；`W4_5_acceptance.md` 与严格评测报告齐全。
2. 全部门禁（A 节第 4 条）通过；集成 HEAD 与所有交付单/文档一致；无未关闭的 blocker。
3. **主库迁移与默认开关切换已另行获负责人批准**（合并 main 不等于切流；切流需 W5 门禁）。
4. 走仓库协作流程（AGENTS.md）：不直接推 `main`；提交 PR（说明做了什么/怎么验证/截图/风险与回退/受影响文件），由仓库管理员 `dcdc4747` 审批，Squash and merge；合并后删除功能分支。
5. 两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）处理口径须负责人确认（不得擅自提交/覆盖/还原）。
6. 申请单模板：基线 SHA、变更摘要、测试/门禁证据（数字+路径）、严格评测结果、已知限制/遗留、回滚方案、审批请求。

## C. W5 迁移 / 影子 / 切流门禁（预备，另行批准）

1. **主库迁移**：负责人单独批准（窗口、备份、回滚预案、执行人）；迁移链 = `migrate_decouple_v1.py --apply` → `migrate_weknora_v2.py --apply`（+ active-only FTS 变更如批）；主库先 `VACUUM INTO` 备份；对账（表/列/索引/旧表行数不变/`integrity_check=ok`/迁移标记）；回滚顺序相反（先 v2 rollback 再 decouple rollback），回滚/重迁演练先在副本全过。
2. **影子/双跑**：迁移后副本/影子环境 `dual` 或离线 shadow 对照（legacy vs chunks，同语料 ≥3 次中位 + 区间 + 同轮 legacy 对照；表格 26/26 串表 0；degraded 0；差异逐题归因）；观察期达标后才申请切 `chunks`。
3. **默认开关切换（逐项单独批准）**：`docwise_decouple_enabled`、`docwise_decouple_retrieval_backend`（`dual`→`chunks`）、`docwise_weknora_v2_enabled`、`docwise_weknora_vision_worker_enabled`；每次只切一项并观察；开关回退 ≠ DB 回滚（不删新表/新代）；回退预案与责任人。
4. **切流后**：监控 degraded/error/延迟/引用定位；保留旧代与旧链路可回退；不自动 GC 历史代。

## D. W6 验收清单（预备）

1. 端到端：上传 → 解析（v2 artifact）→ 切块（generation）→ 检索 → 问答（含父块上下文）→ 引用定位（页级/句级、无出处置灰、不假高亮）。
2. 指标：shadow `chunks_auto R@5` 中位 ≥0.9472（区间 + legacy 对照）；表格 26/26 串表 0；严格通过率如实报告；FTS 可复现（clean 与叠加库一致或按 §18 冻结口径）。
3. 质量：通用文档第一（多题型 T1–T8、多文档分布）；无单题补丁/无 300 过拟合（审查 diff 与报告）。
4. 工程：后端全量 pytest 全过、ruff 干净；前端 vitest 全过 + build；契约闸一致；泄漏 0；受保护/主库/默认开关检查；W3 块管理/视觉任务接口回归（13 端点、worker 默认关闭）。
5. 运维：迁移/回滚演练记录；备份与恢复验证；开关切换与回退记录；监控/日志；文档（W4.5/W5 验收、交付单、契约 §18）。
6. 遗留与限制清单、回退方案、负责人签收。

## E. 每批通用门禁（快速表）

| 检查 | 通过标准 |
|---|---|
| 专项测试 | 新增用例全过；旧断言不删减 |
| 后端全量 | ≥1536 + 新增，0 failed |
| ruff | 整个 backend All checks passed |
| 前端 | 未动前端：≥840 全过；动前端：≥840 + 新增全过 + `vite build` 成功 |
| 契约闸 | 103=103=103（或按声明同步） |
| 泄漏扫描 | 0 命中 |
| 受保护两文件 | sha256 `6eeef0f3…` / `d540f9cc…` 未变 |
| 主库 | sha256 `26faf405…` 未变 |
| 默认开关 | 全 `false`，backend `legacy` |
| 模型调用 | DeepSeek 0（仅 A-W4-3 例外）、glm-4v-flash 0；免费模型记录次数/tokens |
| 实验不变量 | 跨页合并 0、重复表块 0、重复 logical_key 0、orphan 0、warning 0 |
| shadow（涉及检索/切块变更） | 3 次全报，中位 ≥0.9472，表格 26/26 串表 0，确定性阶段一致 |
