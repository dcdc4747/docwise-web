# W4 验收登记（A，2026-12-26）

- **W4 结论：`INTEGRATED_WITH_BLOCKERS`（不标 PASS）**。
- 集成分支：`refactor/weknora-agent-integration` @ `381a89ac3a525df04069daea873b1794ccaa08fa`（已推 origin+gitee，工作树干净）。
- 未合并 `main`；未迁移主库（`docwise.db` sha256 `26faf405…` 未变）；默认开关全 `false`；未触碰受保护两文件。

## 1. 已完成项与证据

| 项 | 状态 | 证据 |
|---|---|---|
| A-W4-1 副本迁移演练 | **PASS** | `docs/weknora/W4_A1_migration_drill.md`：主库是阶段 1 v1 结构，两步链 `migrate_decouple_v1.py` → `migrate_weknora_v2.py`；副本 dry-run/apply/verify/rollback/重迁/verify 全过；4 份备份；主库零写入 |
| A-W4-2 15 文档真实 v2 重建 + shadow | **未达门槛（BLOCKER）** | `docs/weknora/W4_A2_shadow_report.md`：干净副本重建 15/15（g1 1399/1416 → g2 1189/1206 块，orphan 0、warning 0）；shadow 3 次 `chunks_auto R@5` 0.9267/0.9283/0.9267（中位 **0.9267 < 0.9472**）；表格 26/26、串表 0；根因：跨页合并 20、超短段合并 186、切窗父子重复命中、A.1 重复表块 |
| B-W4-1 修复 | 已合入（`59db220`）但**干净副本仍差 1 题** | `docs/weknora/W4_B1_recheck.md`：跨页合并 0、重复表块 0、子窗去重；干净重建 1203/1217 块；shadow 3 次 **0.9456/0.9456/0.9456**（中位 0.9456 < 0.9472，差 1 题 S02-212）；B 自报 0.9489 复现为其副本残留旧 g2 1189 条 FTS 行改变 bm25（S02-144 虚高 0→1），非干净口径 |
| A-W4-3 严格评测 | **BLOCKED（已获批未执行）** | 负责人批准 600–620 次 DeepSeek、约 1.5–4.0M tokens；脚本备好（`.weknora_w4_eval/run_w4_strict_eval.py`，硬上限 620 次 / 3.9M 检查线）；**未调用任何 DeepSeek**；只在最终候选版本执行 |

## 2. 门禁现状（集成 HEAD `381a89a`）

| 检查 | 结果 |
|---|---|
| 后端全量 pytest | **1536 passed**（W3 1531 + B-W4-1 新增 5） |
| ruff（整个 backend） | All checks passed |
| 前端 vitest + build | **67 files / 840 passed** + build 成功 |
| 契约闸 | **103 = 103 = 103** |
| 泄漏扫描 | 773 文件 0 命中 |
| 受保护两文件 | 主工作树 `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变；集成分支未触碰 |
| 主库 | `docwise.db` `26faf405…` 未变 |
| 默认开关 | 全 `false`，backend `legacy` |
| 模型调用 | DeepSeek 0、glm-4v-flash 0（shadow 仅免费 bge-m3/bge-reranker） |

## 3. 阻塞项（交 W4.5 解决）

1. **干净副本 shadow 未达门槛**：`chunks_auto R@5` 中位 0.9456 < 0.9472（唯一回归题 S02-212：短段合并使证据块 dense #2→#30，详见 W4_B1_recheck.md 与只读核查）。
2. **FTS 结果不可复现（非 active 代污染 bm25）**：`retrieval_chunks_fts` 含所有代行（g1 + 历史 v2 代），bm25 语料统计随库历史变化；同一 active 内容在 clean（FTS 2602 行）与叠加库（3791 行）上 S02-144 FTS 排名 #11 vs #4 → 0↔1。W4.5 以 **active-only FTS 评审** 立项解决。
3. **严格评测未执行**：等最终候选版本（W4.5 达标后）在批准额度内执行。

## 4. 结论口径

- W4 不判 PASS；W4.5 以 `381a89a` 为共同基线启动，目标补齐上述阻塞后重新验收并执行严格评测，再申请合并 `main` / 主库迁移 / 切流（均另行批准）。
