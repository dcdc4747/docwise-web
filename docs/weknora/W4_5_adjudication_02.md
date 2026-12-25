# W4.5 集成与裁决记录 #02（A，2026-12-26）

- 集成分支：`refactor/weknora-agent-integration`；B 合并提交 **`e61a82e`**（merge `77912b1`）；本裁决文档提交后为最新 HEAD。
- 前序：C 已合入 `850bebb`；D 文档已合入 `dbcb9ff`；裁决 #01 见 `W4_5_adjudication_01.md`。

## 1. B-W4.5 核验与集成（PASS，候选版本达标）

| 项 | 结果 |
|---|---|
| 分支/提交 | `refactor/weknora-retrieval` @ `77912b1`（`5ac3aa7` 结构化短块合并边界、`dd6b1cc` 查询期 active-only FTS + 实验常量、`77912b1` 报告+方案）；基线 `381a89a` |
| 改动范围 | 仅 B 授权文件：`chunker.py`、`retrieval_backend.py`、`tests/test_weknora_b_w4_chunker.py`、`test_weknora_b_w4_retrieval.py`、`B_W4_5_report.md`、`B_W4_5_fts_proposal.md`；未改共享/schema/契约默认参数/其他组文件 |
| 先测再合（临时 worktree：`c5f7c93` + `77912b1`，含 C） | ruff 干净；全量后端 **1564 passed**（W4 基线 1536 + C 26 + B 2）；无冲突 |
| 合并 | `e61a82e`（merge `77912b1`） |
| 合并后门禁 | ruff 干净；契约闸 **103 = 103 = 103**；泄漏扫描 799 文件 0 命中；受保护两文件与主库 `26faf405…` 未变；前端 67 files/840 passed + build 成功；DeepSeek 0 |
| 干净副本重建（全新复制基础库 → 合并后代码重建一次） | 1399 副本 1218 块、tables 副本 1232 块；active `g2`；跨页合并 **0**、重复表块 **0**、重复 logical_key **0**、orphan 0、warning 0、integrity ok；FTS 行 2617 / 2648；chunk_hash `771851e1c0fc15d4f614b63821931a990ba3540469726b6c55b8f9a3d6768c13` / `78d5a79e3cdee02e085dddb5cd20808d91fb1aba9faab5126a646d7a02de41f5`；副本 sha256 `357ebc4c…` / `5a3e8e59…` |
| shadow 3 次（`w45_1/2/3`） | `chunks_auto R@5 = 0.9506 / 0.9522 / 0.9522`（**中位 0.9522 ≥ 0.9472**，区间 0.9506–0.9522；#1 与 #2 仅差 `S02-232` 0.5→1.0，属已披露免费 rerank 抖动；#2/#3 完全一致）；R@1 0.7367–0.7400；MRR@5 0.8622–0.8641；nDCG@5 0.8763–0.8775；degraded 0；同轮 `legacy_auto` 0.9322/0.9322/0.9339 |
| 确定性阶段（三次一致） | `chunks_fts R@5 = 0.8311`；`chunks_auto_rrf = 0.9239`（强制降级） |
| 表格题（3 次） | **26/26、mean_rank 1.00、串表 0、degraded 0** |
| 关键题 | S02-212 = 1.0（结构化短块保护）；S02-144 = 1.0（active-only FTS）；S02-227 = 1.0 |
| 可复现性核查 | 查询期 active-only FTS 下 clean 副本与叠加旧代副本的 S02-144 p1 均排 **#4**（进入 top8；语料/块数不同故 bm25 分数略有差异，B 报告为同 chunk 两库逐项一致）；历史代不再影响结果集合与排序结构 |
| 模型调用（3 次） | rerank 3×652 次 / 4,912,068 tokens（免费）；bge-m3 HTTP 0；DeepSeek 0、glm-4v-flash 0 |
| 规模性能实测（A 在 55 文档主库副本 2802 active 块上） | 临时 FTS 构建 **60–90 ms/次**、查询 <1 ms；当前规模可接受 |

**审查结论**：两项改动均为通用机制（① 查询期 FTS 语料=当前用户 active 代+active 状态+有效文档，不删历史、不改 schema、显式 `generation=` 仍可查；② 多行且各行不以句末标点收尾、行长 ≤60 的短块不参与短段合并，保留 evidence 边界），无单题特判；实验常量 `_EXCLUDE_WINDOW_PARENTS`/`_DEDUP_CHILD_WINDOWS` 为模块级默认 True（仅测试 monkeypatch，不暴露为配置开关）。**PASS，无需返工。**

## 2. 裁决（回应 B 三个问题 + CI-1 终局）

1. **① 接受查询期 active-only FTS 原型进入候选版本**（默认生效、无需开关）。语义冻结（写入契约 §18）：
   - FTS 语料 = 当前用户 + active 代（或显式 `generation=` 指定的代）+ `status='active'` + 文档有效（active/未归档未删）+ v1 当前产物可见性；与 `_scope_sql` 同口径。
   - 每次 FTS 查询在连接级 `temp.retrieval_chunks_fts_scope` 装入该语料并在其上算 `bm25()`；结果再按完整查询作用域（`document_ids`/filters/chunk_levels/切窗父块排除）过滤。
   - **不删除/不改写历史代行、不改持久 schema/触发器**；显式 `generation=` 查询语料=该用户该代，仍可用且可复现。
2. **② Schema 级常驻 active FTS 表（D 方案 A / B）：本波不立项，降级为后续性能优化（backlog）**。
   - 理由：查询期原型已达成"FTS 结果可复现"且零 schema/迁移风险；55 文档副本实测构建 60–90 ms/次，当前规模可接受；避免 W5 迁移链新增第三步、旧 FTS 快照/回滚顺序与触发器漂移（D H3/H4）复杂度。
   - 影响：D-W4.5-2（active FTS 迁移实现）**暂缓/不立项**；裁决 #01 中依赖该迁移的项（`--fts-active` 打包、`_migration_fts_snapshot`、强顺序保护）**转为预留**，不实施；若未来生产库规模导致查询期构建开销不可接受，再按 §18 立项（届时走迁移窗口）。B 方案 C（连接级缓存）列为后续可选优化。
   - **D-W4.5-1（迁移安全加固 H1/H2/M1/M2/M3/L1/L3）仍然有效，继续执行**（与 active FTS schema 无关，适用于现有 v2 迁移脚本）。
3. **③ 组合块仅作派生视图的契约级方案：本波不立项**（列 backlog）。当前已满足证据边界保留：结构化短块不合并、合并块保留全量 `evidence_keys`、窗口子块保留原 evidence/page、跨页不合并、同表键表块去重；契约级派生视图需新字段/表/契约修订，留待 W5 后评估。
4. **CI-1 终局**：CI-1 关闭为"查询期 active-only FTS 方案（无 schema 变更）"；CI-3（切窗父块仅上下文+子窗去重）、CI-4（跨页不合并+同表键去重）与结构化短块合并边界、候选池默认 `top_n=8` 一并冻结进契约 §18；CI-2 关闭（结构化短块保护已落地，不改契约默认参数）。

## 3. C / D 待批准字段与任务（确认）

- **C**：`StructureNode.block_id`、可选 `caption_of_node_id`、可选 `column` —— **批准**（JSON 级可选字段，不改 DB schema），由 **C-W4.5-1** 落地；`Evidence.evidence_type` **暂缓**（本波不新增 schema/列）；运行时 `.md` 解析器 **不立项**（backlog）。
- **D**：**D-W4.5-1**（迁移安全加固 H1/H2/M1/M2/M3/L1/L3 + 测试）**继续**；D-W4.5-2（active FTS 迁移）**暂缓/不立项**；方案 A/B/快照表/`--fts-active`/强顺序等转预留。
- **B**：B-W4.5 交付通过；下一任务卡见 §4。

## 4. 下一任务卡与文件边界（配额 B≤1 / C≤1 / D≤1 / A=0）

| 组 | 任务卡 | 授权文件 | 验收 / 备注 |
|---|---|---|---|
| **B** | **B-W4.5-2（待命，无强制代码任务）**：候选版本已冻结；如 A-W4-3 严格评测或后续验收暴露检索问题再立项。可选 backlog：连接级 FTS 语料缓存（仅当规模增长、另行立项） | 如需改动仍限 `chunker.py`/`retrieval_backend.py`/`tests/test_weknora_b_*`/`B_*.md` | 不改共享/schema/契约默认参数 |
| **C** | **C-W4.5-1**：落地 `StructureNode.block_id` + 可选 `caption_of_node_id` + 可选 `column`（JSON 级、默认缺省/null，向后兼容），更新 7 个 fixture 与测试；不改 DB schema/共享文件 | `parsers/**`、`evidence_builder.py`、`tests/test_weknora_c_*`、`docs/weknora/fixtures/**`（C 独占）、`C_*.md` | 专项+全量+ruff；交付后 A 合入并复跑 shadow 确认 chunk 文本/指标不变（仅结构 JSON 变化） |
| **D** | **D-W4.5-1**：迁移安全加固 H1（worktree 主库保护）、H2（回滚遇 v2 数据默认拒绝+`--allow-data-loss`+预览）、M1（只读 `query_only`）、M2（退出码）、M3（备份健壮性/记录/清理）、L1/L3 + 测试；副本演练证据；主库零写入 | `migrate_weknora_v2.py`、`tests/test_weknora_d_*`、`D_*.md`、`acceptance/**`；不改 `migrate_decouple_v1.py`（A）、共享/schema/ORM/前端 | 副本演练+测试输出；D-W4.5-2 暂缓 |
| **A** | 冻结候选版本 → 在最终候选版本执行 **A-W4-3 严格评测**（已批 600–620 次 / 1.5–4.0M tokens，硬上限 620 次 / 3.9M 检查线）→ `W4_5_acceptance.md` → 合并 main / 主库迁移 / 切流申请（均另行批准） | 共享文件、契约、总调度文档 | 严格评测仅在冻结候选执行；不改代码 |

## 5. 候选版本与基线

- 候选版本 = 集成分支当前 HEAD（`e61a82e` 合并后 + 本裁决文档提交，推送后给完整 SHA）；干净副本重建/ shadow 证据见 §1。
- B/C/D 开工前先 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration` 到最新 HEAD。
- 硬禁区不变：不合并 `main`、不迁主库、不切默认开关、不批量 DeepSeek（仅 A-W4-3 冻结候选按批准额度）、不动 `test_agent_core.py`/`style.css`、不改 `engine/**` 与翻译 OCR、不泄漏 Key。
