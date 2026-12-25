# B-W4-1 交付单：真实重建语料切块/检索回归修复（shadow 达标）

- 组别：B 检索证据链
- 分支：`refactor/weknora-retrieval`（worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/retrieval`）
- 基线：`06d90af9469d8e88d5ce8dbc5713350c1fe0e478`（`refactor/weknora-agent-integration`，已 `git fetch origin && git merge --ff-only` 快进）
- 代码提交：`e593031`（`fix(weknora): B-W4-1 真实重建语料切块/检索回归修复（跨页不合并/表块去重/子窗检索去重）`）
- 契约依据：`weknora-agent-v2` §4 / §6 / §7 / §16.2；未改契约默认参数（`chunk_size_max=900`、`min_paragraph_merge=true`、`parent_child=true` 原样保留，**无需 §18 proposal**）
- 子 Agent 峰值：**0**（配额 B≤1，未启动任何子 Agent）
- 范围：仅 B 授权文件（`chunker.py`、`retrieval_backend.py`、`tests/test_weknora_b_w4_*.py`、`tests/test_weknora_b_helpers.py` 测试辅助 3 行修正、本交付单）；未改共享/契约/前端/C/D 文件；未合并 `main`、未自行并入集成分支；未写/迁移主库（sha256 `26faf405e192…` 未变）；默认开关全 `false`；未触碰 `backend/tests/test_agent_core.py`（sha256 `a8387dd5…`）与 `frontend/src/style.css`（sha256 `d540f9cc…`）；未改 `engine/**` 与翻译 OCR；无 Key 泄漏；DeepSeek 0 次、glm-4v-flash 0 次。

## 1. 改动文件

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/chunker.py` | ① 短段合并加**同页**约束：候选节点 `page` 必须相同，且命中证据 `page` 必须与节点 `page` 一致（`_merge_page_consistent`），合并块 `page` 与 `evidence_keys` 页一致；② 同 `table_key` 表节点去重：已 `emitted_tables` 的 key 直接跳过，`_resolve_table_for_node` 不再复用已发射表对象（无 Table 对象的节点文本路径同样去重） |
| `backend/app/decouple/retrieval_backend.py` | ③ 切窗父子检索口径：默认作用域排除"有子窗的父段落"（父块仅作上下文，`include_parent` 仍返回完整父段落；显式 `chunk_levels` 过滤行为不变）；FTS/短词兜底/密集召回/最终 top-k 对同一父段落的多个子窗按排序保留最优 1 个（`_dedup_child_windows` 与 dense 内联去重），避免同页重复挤占候选与 top-k；表格父块/表行块不受影响（仅 `chunk_level=='child'`） |
| `backend/tests/test_weknora_b_helpers.py` | 测试辅助修正（3 行）：`attach_markdown_v2` 前先复制 `structure` 字典，避免与 `row.structure` 同对象原地变更导致 SQLAlchemy 判为无变化而不落库（仅测试辅助，不影响生产代码；原有用例行为不变） |
| `backend/tests/test_weknora_b_w4_chunker.py`（新增，3 用例） | 跨页短段不合并（page 与 evidence_keys 页一致）、同页短段仍合并、同 `table_key` 双表节点只建 1 个表块（有/无 Table 对象两种路径，无 `duplicate_logical_key` 警告） |
| `backend/tests/test_weknora_b_w4_retrieval.py`（新增，2 用例） | FTS：切窗父段落不参与召回、同父子窗去重、`include_parent` 仍以完整父段落作上下文；hybrid：dense 候选阶段子窗去重 + rerank 最终结果仅叶子窗且同父子窗唯一 |

未修改任何既有测试断言；旧 1531 用例全部原样通过。

## 2. 根因对照与修复效果（真实重建语料）

| 阶段 | 修复内容 | 1399 语料块数 | chunks_auto R@5（单次诊断） |
|---|---|---|---|
| W4 基线（A-W4-2） | 无 | 1189 | 0.9267（3 次中位） |
| 修复 ①+② | 跨页不合并 + 同表键去重 | 1203 | 0.9383 |
| 修复 ①+②+③（叶子检索+子窗去重） | 候选/最终去重 | 1203 | 0.9456 → 候选阶段去重后 **0.9489** |

- 跨页合并：修复前 **20** 块跨页（`evidence_keys` 页与 `page` 不一致）→ 修复后 **0**。
- 重复表块：修复前 `eval_db_tables` 中 D3 `A.1` 同表键 2 个整表块（15 表 17 表块）→ 修复后 15 表 15 表块、同代同表键重复 **0**。
- 切窗父段落：65 个父段落仅作上下文；157 个子窗参与召回，同父子窗在 FTS/密集/最终结果中均只保留最优 1 个；页级出处（`page`/`evidence_keys`/`source_locator`）不变。

## 3. 验收实测（全新副本 + 官方口径脚本）

- 评测副本：在仓库外 `D:/新建文件夹/docwise-web项目/.weknora_w4_eval/b_w4_work/` 下由 `eval_db_1399_v2.db`/`eval_db_tables_v2.db` 复制出 `final1399.db`/`final_tables.db`，用与 A 的 `rebuild_v2_generations.py` 相同流程（仅把 BACKEND 指向 B worktree，脚本放仓库外未提交）重建真实 v2 parse artifact + generation `g3`：

| 副本 | 文档 | g3 块数 | 结构 | orphan | warning | 耗时 |
|---|---|---|---|---|---|---|
| `final1399.db` | 15/15 | **1203** | paragraph 1045（含 65 父段落+子窗 157）/ table 1；按类型 paragraph 1186 / caption 16 / table 1 | 0 | 0 | 2.53s |
| `final_tables.db` | 15/15 | **1217** | paragraph 1045 / child 157 / table 15 | 0 | 0 | 3.52s |

- shadow（与 A 的 `run_w4_shadow_eval.py` 同口径，仅 BACKEND 指向 B worktree、DB 指向上述副本；脚本仓库外未提交；`workers=3`，300 页级金标题 + 26 表格题），**完整 3 次运行**（含同轮 `legacy_auto` 对照）：

| 运行 | chunks_auto R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | degraded | legacy_auto R@5（同轮） |
|---|---|---|---|---|---|---|---|
| #1 | 0.7367 | 0.9050 | **0.9489** | 0.8605 | 0.8744 | 0.0 | 0.9339 |
| #2 | 0.7367 | 0.9050 | **0.9489** | 0.8605 | 0.8744 | 0.0 | 0.9339 |
| #3 | 0.7367 | 0.9050 | **0.9489** | 0.8608 | 0.8746 | 0.0 | 0.9339 |

- **chunks_auto R@5 三次中位 = 0.9489（区间 0.9489–0.9489）≥ 门槛 0.9472**；同轮 `legacy_auto` 0.9339；未挑单次最优、未放宽阈值。
- 确定性阶段三次完全一致：`chunks_fts` R@5 0.8278、`chunks_auto_rrf`（强制降级）R@5 0.9239 / degraded 1.0；`legacy_auto_rrf` 0.9194。
- 表格题（`final_tables.db`，26 题）：三次均 **26/26（top8）**、top2 26/26、mean_rank **1.00**、**串表 0**、degraded 0；同轮 `legacy_auto` 26/26（mean_rank 1.04、串表 0）。
- 模型调用量（3 次完整 shadow 合计）：
  - 免费 `bge-reranker-v2-m3`：每次 652 次 / 1,635,500 tokens，3 次合计 **1956 次 / 4,906,500 tokens**（每次含 legacy 与 chunks 对照；与 A-W4-2 每次 652 次口径一致）；
  - 免费 `bge-m3`：3 次运行期间 HTTP **0 次**（embedding 缓存命中 83,317–83,404 次/次、miss 0；修复诊断阶段预热的 5 次 / 4,410 tokens 已入磁盘缓存）；
  - **DeepSeek 0 次、glm-4v-flash 0 次**；无 Key 输出/落盘。

## 4. 测试与门禁

```text
$ python -m ruff check .        # 整个 backend
All checks passed!

$ python -m pytest -q tests/test_weknora_b_w4_chunker.py tests/test_weknora_b_w4_retrieval.py
5 passed, 1 warning

$ python -m pytest -q --basetemp="D:/新建文件夹/docwise-web项目/.weknora_worktrees/_bw4_tmp"
1536 passed, 2 warnings in 246.48s (0:04:06)   # W3 基线 1531 + 新增 5
```

## 5. 限制与说明

- 未改任何契约默认参数（`chunk_size_max=900` / `min_paragraph_merge=true` / `parent_child=true`），无需 A 裁决 §18；修复均在 B 授权文件内。
- 检索作用域默认排除"有子窗的父段落"：父块仍保留在库中供 `include_parent` 上下文展开与块管理接口读取；显式传 `RetrievalQuery.chunk_levels` 时按用户过滤执行（不受该默认排除影响）。
- 去重仅针对切窗子块（`chunk_level='child'`），表格父块/表行组/章节块/普通段落与合并块行为不变；表格题 26/26、串表 0 保持。
- 子窗去重保留"排序最靠前的子窗"（FTS 用综合分、密集用余弦分、最终用 rerank/RRF 顺序），页级出处（`page`/`evidence_key`/`source_locator`）由该子块自带，未伪造。
- 本地评测脚本副本与重建 DB 副本均在仓库外 `b_w4_work/`（未提交）；A 的 `.weknora_w4_eval` 原始脚本与 DB 未被修改，A 可按同口径在标准副本复跑（`rebuild_v2_generations.py` 重建后 `run_w4_shadow_eval.py` 3 次）。
- 严格通过率（A-W4-3，DeepSeek）不在 B 范围，未调用；未执行主库迁移/切流。

## 6. 回退方式

- 代码回退：`git revert e593031`（仅 2 个源文件 + 3 个测试文件）；回退后 W3 基线行为完全保持（1531 旧测试不受影响）。
- 运行期：默认开关 `docwise_decouple_enabled=false` / `docwise_weknora_v2_enabled=false` 时旧路径不变；本任务无 schema/数据迁移改动，无需数据库回滚。
