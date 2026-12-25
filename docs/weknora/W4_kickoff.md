# W4 开工令（WeKnora 升级 · 副本迁移演练 / 真实 v2 重建 + shadow 对比 / 严格通过率全量验收）

- 签发：A 总集成负责人（2026-12-25，W3 波末验收后）
- **生效条件（待生效）**：W3 波末结论为 `INTEGRATED_WITH_BLOCKERS`（唯一阻塞：**D-W3-2 前端未交付**）。须先补齐 D-W3-2 并合入使 W3 转 `INTEGRATED`，或由负责人书面豁免该项；**并经负责人确认后本开工令生效**。
- 生效方式：负责人转发给 B/C/D 各自对话后生效；不跨对话传话。
- 契约：`docs/contracts/weknora-agent-v2.md`（含 §15 裁决、§16 W2 验收补记、§17 W3 验收补记）；归属：`docs/weknora/ownership_v2.md`
- 基线：`refactor/weknora-agent-integration` 最新 HEAD（包含 `W3_acceptance.md` 与本开工令提交；A 转发时给出完整 SHA 与已推送状态）。**不得再用 `d9962ee`/`f5b57fa`/`1b6fb27` 等旧点。**
- 子 Agent 配额（全局同时运行 ≤4，含后台未结束）：**B ≤1、C ≤1、D ≤2、A = 0**（A 以脚本/命令推进，不派子 Agent）。各组汇报写明本组峰值。
- 所有分支在既有 worktree 上先 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration` 快进到基线（不能快进立即停手报告 A，不 force-push），再分任务提交、普通推送 origin+gitee、不合并 `main`、不自行并入集成分支。

## 0. 本波分工总览

| 组 | 任务 | 独占/授权文件 | 交付 |
|---|---|---|---|
| A | **A-W4-1** 评测副本迁移演练（dry-run/apply/对账/回滚/重迁，主库零写入）；**A-W4-2** 15 文档真实 v2 重建 + shadow 对比；**A-W4-3** 严格通过率评测（**批量 DeepSeek 先报量等批准**）；W4 验收与主库迁移/切流申请（另行批准） | 仓库外评测副本、`docs/weknora/**`（除各组交付单）、`docs/contracts/**`、`W4_acceptance.md` | `W4_acceptance.md` |
| B | **B-W4-1**（仅 A 立项后）：shadow 对比暴露的检索/切块缺陷最小修补 | B 既有授权文件、`tests/test_weknora_b_w4_*.py` | `docs/weknora/B_W4_1_delivery.md`（如有） |
| C | **C-W4-1**（仅 A 立项后）：重建语料 parse v2 缺陷修补 / 视觉冒烟支持（真实 glm-4v-flash 免费也先报量） | C 既有授权文件、`tests/test_weknora_c_w4_*.py` | `docs/weknora/C_W4_1_delivery.md`（如有） |
| D | **D-W4-1**：补齐 **D-W3-2 前端**（若 W3 未交付，本波首项，W3 转 `INTEGRATED` 的前置） | `frontend/src/**`（**除 `style.css`**）、`frontend/tests/**`、`docs/weknora/D_W3_2_delivery.md` | `docs/weknora/D_W3_2_delivery.md` |

**禁止**：合并 `main`；强推；写主库/迁移主库（副本演练除外，主库 sha256 `26faf405…` 必须不变）；切换默认开关（`docwise_decouple_enabled`/`docwise_weknora_v2_enabled`/`docwise_weknora_vision_worker_enabled` 保持 `false`、backend 保持 `legacy`）；改 `engine/**` 与翻译线 OCR；改两处受保护改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`）；泄漏 Key；未报量获批调用 DeepSeek 批量或真实 glm-4v-flash；改他人文件/共享文件（A 独占文件仅 A 改）；批量删除/清理共享目录。

## 1. A-W4-1：评测副本迁移演练（主库零写入）

1. 复制主库到仓库外独立目录（如 `.weknora_w4_eval/`，文件名带时间戳）；演练前后各算主库 `docwise.db` sha256，必须恒为 `26faf405e192…`。
2. 在**副本**上按 `backend/scripts/migrate_weknora_v2.py` 执行四步：`--dry-run` → `--apply`（确认自动 `VACUUM INTO` 备份生成）→ 对账（3 新表 / 21 新列 / 4 索引；旧表行数不变；`PRAGMA integrity_check=ok`；迁移标记存在）→ `--rollback --apply`（旧链路可读）→ 再 `--apply`（重迁幂等）→ 再次对账。
3. 全程只写副本；不切换默认开关、不改主库；记录命令、输出摘要、备份路径、sha256、耗时。

## 2. A-W4-2：15 文档真实 v2 重建 + shadow 对比

1. 在迁移后的评测副本上对 15 文档**重建真实 v2 parse artifact 与 chunk generation v2**（`ParseArtifact` v2 → `ChunkerV2` → `build_generation` 激活 → embedding 缓存预热）；报告每文档代/块数、失败文档、警告、孤立块、耗时；失败如实列，不编造、不静默跳过。
2. shadow 对比（legacy vs chunks，同语料同脚本 `.w2_a_verify/run_a_verify_eval.py` 口径，仓库外副本）：300 页级金标题 + 26 表格题。
   - `chunks_auto` **≥3 次运行取中位数 + 报告区间**，同轮报告 `legacy_auto` 对照；确定性阶段（fts/rrf）须一致；门槛：R@5 中位 **≥0.9472**、表格 **26/26**、串表 **0**、degraded 0。
   - 任何差异必须定位到题/文档/阶段并给出归因；不得挑单次最优、不得放宽阈值（契约 §16.4）。
   - 报 embedding 缓存统计（`persisted_all/query_embed_calls/cache_hits/cache_misses/embedded_texts`）与免费模型调用量（bge-m3/bge-reranker HTTP 次数与 tokens；DeepSeek 0）。

## 3. A-W4-3：严格通过率评测（批量 DeepSeek 先报量）

1. 口径：阶段0 300 题严格通过率（同评测集，对照阶段0 严格 71% 基线），报告分阶段数字与失败分类；与 R@5 分开陈述，不混淆。
2. **批量 DeepSeek 调用前必须先报量并等负责人批准**：报题数、预计调用次数、输入/输出 token 估算、费用、预算上限；未获批准不得发起任何 DeepSeek 批量调用（获批前严格评测项如实标 `BLOCKED`，不造假、不偷偷换模型）。
3. 模型固定 `deepseek-flash` 为唯一付费模型；不得使用其他付费模型。获批后调用量须与批准口径一致并如实记录。

## 4. B / C / D 任务

- **B-W4-1**（仅 A 立项后）：针对 shadow 对比暴露的检索/切块/父块缺陷，在 B 既有授权文件内最小修复 + 测试 + 交付单；无立项不主动改动冻结文件。
- **C-W4-1**（仅 A 立项后）：针对真实 v2 重建中暴露的 parse/table v2 缺陷最小修复；如确需真实 `glm-4v-flash` 视觉冒烟，**免费也先报量**（区域数、调用次数）等批准后执行。
- **D-W4-1（优先）**：补齐 **D-W3-2 前端**（范围同 W3 开工令 §4）：
  1. 块管理界面：按文档查看块列表（代/类型/分页）、块详情、编辑非表格块（文本+备注，PATCH）、修订历史、回滚、锁定/解锁、归档/恢复；表格父块只读提示；展示 `index_state`（fresh/stale）与 `embedding_status`（ready/deferred/skipped）；错误中文提示（读 `detail`/`error_code`）；空/加载/错误态与基础可访问性。
  2. 视觉任务界面：提交任务（文档、页/区域最简输入、可选幂等键）、列表/详情状态（queued/running/succeeded/partial/failed/cancelled + error_code 中文）、取消按钮（终态禁用并提示 `job_terminal`）、开关关闭时诚实不可用提示；轮询/手动刷新收敛，卸载清理定时器。
  3. API 封装：`frontend/src/api.js` 或新增独立模块，覆盖上述调用；错误统一解析 `{detail,error_code}` 并兼容旧 `{detail}`；不硬编码用户/文档数据、不打印敏感信息。
  4. 测试与构建：新增 vitest **≥12 用例**；`npm test` 全过（既有 66 files/815 基线不得少）+ `npm run build` 成功；**不改 `frontend/src/style.css`**；尽量不改无关既有组件（若需最小扩展在交付单列出）。
  5. 交付单 `D_W3_2_delivery.md`（文件、组件/函数、真实 vitest/build 输出、限制/回退）。

## 5. A 集成与申请（各组不要代做）

1. 合入各组交付、跑全量回归与门禁、写 `W4_acceptance.md`。
2. **主库迁移与默认开关切换不在 W4 自动执行**：W4 验收通过后另行向负责人申请（报迁移窗口、备份方案、回滚预案、开关切换顺序与观察期），获批后另开执行单。

## 6. W4 验收门槛（全部满足才 `INTEGRATED`）

1. 副本迁移四步全过（dry-run/apply/对账/回滚/重迁/幂等），备份存在、旧表行数不变、`integrity_check=ok`；主库 sha256 `26faf405…` 未变。
2. 15 文档真实 v2 重建完成并如实报告（成功/失败/警告/孤立块/耗时）。
3. shadow：`chunks_auto` R@5 ≥3 次中位 ≥0.9472（报区间 + 同轮 `legacy_auto` 对照）；26 表格题 26/26、串表 0；degraded 0；确定性阶段一致。
4. 严格通过率：获批并执行后报数（未获批如实标 `BLOCKED`）；DeepSeek 调用量与批准一致，模型仅 `deepseek-flash`。
5. 全量回归：后端 `pytest` 全过（≥1531 基线 + 新增，无删减旧断言）、`ruff check .` 干净；前端 vitest 全过（≥815 基线 + D-W3-2 新增）+ `vite build` 成功；契约闸 **103 = 103 = 103**（若有新增端点按声明同步）；泄漏扫描 0 命中；两处受保护改动与主库未变；默认开关保持全 `false`。
6. 交付单齐全（`D_W3_2_delivery.md` + 如有 B/C 交付单）+ `W4_acceptance.md` + 主库迁移/切流申请（另行批准）。
7. 波末结论：`INTEGRATED` / `INTEGRATED_WITH_BLOCKERS` / `REJECTED` / `WAITING_OWNER_DECISION`；仅 `INTEGRATED` 才申请主库迁移/切流。

## 7. 回报格式

- 组别/任务、分支与基线 SHA、提交 SHA 列表、子 Agent 峰值、改动文件、真实测试/演练输出摘要、模型调用量（分 DeepSeek 与免费模型）、限制/回退；仅全部达成才写 `DONE`，阻塞如实 `BLOCKED`。
