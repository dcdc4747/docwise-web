# W4.5 契约议题清单与 Proposal 流程（A 维护，2026-12-26）

> 规则：B/C/D 不得直接改共享文件（`models.py`/`contracts.py`/`config.py`/`main.py`/`db.py`/`retrieval_service.py`/`api.json`/`conftest.py`/`docs/contracts/**`/`docs/weknora/**` 总调度文档/`migrate_decouple_v1.py`）。需要共享字段、schema、默认参数、facade、路由挂载变更时，**先提 proposal 给 A 裁决**；A 裁决后更新契约（以 §18 补记）与共享文件，再通知实现组。

## 0. Proposal 模板（提交到交付单/消息给 A）

```
Proposal 编号：CI-? / 任务号
提出组 / 日期：
1. 变更对象：文件/字段/表/默认参数/接口签名
2. 变更内容：字段名、类型、默认值、枚举值、语义（逐项）
3. 理由：通用机制问题（非单题）；引用实测证据（副本/块/排名/分数）
4. 影响面：调用方、检索/切块/编辑/迁移/回滚/显式 generation 查询/前端/测试
5. 迁移与兼容：旧库/旧数据/旧代/回滚（是否需迁移脚本、是否破坏回滚）
6. 回退方案：
7. 是否涉及默认开关/默认参数（默认开关切换需负责人单独批准）
```

## 1. 议题清单（W4.5）

### CI-1（核心，本波评审）active-only FTS 与 bm25 可复现性

**现象（已实测）**：
- `retrieval_chunks_fts` 是全代表 FTS 索引（g1 1399 + g2 1203 = 2602 行；B 叠加副本再加旧 g2 1189 = 3791 行）；检索 SQL 虽按 `rc.generation = active_generation` 过滤结果，但 SQLite FTS5 `bm25()` 的语料统计覆盖整张 FTS 表（含非 active 代行）。
- 同一 active 代 chunk 内容（chunk_hash 相同）下：S02-144 的 D13 p1 块在 clean（2602 行）FTS 排 **#11**（`bm25=-5.310332`，未进 top8，召回 0.0）；在叠加库（3791 行）排 **#4**（`bm25=-5.527096`，召回 1.0）。`chunks_fts` 0.8211 vs 0.8278、`chunks_auto R@5` 0.9456 vs 0.9489 均由此 1 题导致。
- 含义：检索结果依赖库历史（重建/重索引/旧代累积会改变排序）→ 不满足"FTS 结果可复现"。

**需评审的三个决策面（A 最终裁决）**：
1. **共享 schema**：是否引入"active-only"FTS 语义及其落地方式（例如：FTS 查询/索引的等价隔离方案、是否加代字段/派生表/触发器/视图；是否改 `retrieval_chunks_fts` 结构）。**任何 schema 变更须 A 批准并写契约 §18；迁移脚本改动仅 A（`migrate_decouple_v1.py`）或经 A 批准的 D 补丁。**
2. **事务边界**：`build_generation`（建新代→写块→FTS→原子激活）、`rollback_generation`（翻指针）、显式 `generation=` 查询、编辑/回滚块（FTS 同步）各事务内 FTS 读写边界；失败回滚不得留下半套 FTS 行。
3. **generation 激活/回滚协议**：新代激活后 FTS 如何切换；旧代 FTS 行保留/重建/清理规则（**不得物理删历史事实块**；显式 `generation=` 查询是否仍可检索旧代、如何保证）；回滚到旧代时 FTS 是否仍一致；对主库迁移与 W5 切流的影响。

**分工与交付**：
- **B（检索方案，授权：`chunker.py`/`retrieval_backend.py`/`tests/test_weknora_b_*`）**：给出不改共享文件的检索侧方案或共享改动需求（proposal）；说明查询语义、性能、对 bm25 可复现性的效果、显式 `generation=` 兼容、与父子/子窗去重的交互；用协议做单因素实验（确定性阶段先筛，完整 rerank ≤2 档，3 次全报）。
- **D（迁移/回滚方案，授权：`migrate_weknora_v2.py`/`tests/test_weknora_d_*`；`migrate_decouple_v1.py` 改动需 A 批准）**：给出对旧库/已含多代库的迁移、FTS 重建（幂等）、回滚、重迁、对账方案；主库零写入；备份（VACUUM INTO）；回滚顺序与验证。
- **A**：汇总两方案，裁决共享 schema、事务边界、激活/回滚协议，更新契约 §18 与共享文件（如需），再下发实现任务卡。

**A 裁决检查表（评审时逐项核对）**：① 干净副本与叠加库 FTS 结果是否一致（可复现）；② 显式 `generation=` 旧代查询是否仍工作（或明确冻结口径）；③ 回滚后 FTS 一致性；④ 迁移幂等/回滚/重迁全过、旧表行数不变、integrity ok；⑤ 不删历史块；⑥ 无单题特判；⑦ 性能与扫描量可接受；⑧ 测试覆盖（B 单测 + D 迁移测试 + A 契约测试）。

### CI-2 短段合并策略（`min_paragraph_merge`）与 S02-212

**现象**：S02-212（D11 p3）在 g1 命中靠同页相邻块 `chk:11:paragraph:3:28`（dense #2 / 0.490449 → rerank #1）；v2 将图注块 77 字 + 相邻问句块 68 字合并为 147 字块 `chk2:11:g2:paragraph:3:27`（dense 0.384488 / #30），掉出 dense top8 候选；同页另一合并块 `…:32` dense #22（原 #9）。`min_paragraph_merge=false` 诊断时 S02-212 恢复 1.0。
**议题**：合并启发式（如避免合并多行/结构化短块、避免跨语义边界）还是调整契约默认参数（`chunk_size_min=120`/`chunk_size_max=900`/`parent_child=true`，现冻结于 §4）。**改默认参数须 proposal + A 裁决 + 通用理由 + 多文档/多题型验证**；不得针对 S02-212 单题特判。
**主责**：B（proposal + 单因素实验）；A 裁决。

### CI-3 切窗父子检索口径（B-W4-1 已实现，待契约冻结）

B-W4-1 实现：有子窗的父段落只作上下文不参与召回；FTS/短词兜底/dense/最终 top-k 对同一父段落多子窗保留排序最优 1 个；显式 `chunk_levels` 过滤行为不变；表格父块/表行块不受影响。需 A 在 §18 正式冻结口径（含 `include_parent` 仍返回完整父段落）。

### CI-4 跨页合并不允许 & 同表键表块去重（B-W4-1 已实现，待契约冻结）

- 短段合并必须同页且命中证据页与节点页一致（合并块 `page` 与 `evidence_keys` 页一致）。
- 同 `table_key` 多表节点只建 1 个表块（有/无 Table 对象两条路径），无重复 logical_key。
- A 在 §18 冻结。

### CI-5 评测口径冻结（W4.5 协议）

- 标准验收副本 = 全新复制基础库 → 集成分支代码重建一次（不叠加旧 v2 代）；实验可另做叠加库对照但**不得作验收口径**。
- 报告必录 FTS 行数/各代块数/chunk_hash/模型版本与调用量（见 `W4_5_protocol.md`）。
- R@5 3 次中位 ≥0.9472、报区间、同轮 `legacy_auto` 对照；不挑最高分。

### CI-6 默认开关与主库迁移（未决，负责人单独批准）

- 默认开关全 `false` 保持；主库迁移与切流不在 W4.5 自动执行；需另行批准（W5 门禁见 `W4_5_gates.md`）。
- DeepSeek 批量调用仅 A-W4-3 在最终候选版本按批准额度（600–620 次 / 1.5–4.0M tokens，硬上限 620 次 / 3.9M 检查线）执行。

### CI-7 合并 `main` 申请前置

W4.5 `INTEGRATED`（非 `WITH_BLOCKERS`）+ 严格评测结果 + 全部门禁通过 + 负责人确认后，由 A 整理 PR/申请（不直接推 `main`，需管理员 dcdc4747 审批，Squash merge）。

### CI-8（预留）W5 迁移/影子/切流 schema 议题

active-only FTS 若引入 schema/脚本变更，W5 迁移窗口需包含：两步迁移链（`migrate_decouple_v1.py` → `migrate_weknora_v2.py`）及 FTS 重建、备份、对账、回滚演练；`migrate_decouple_v1.py` 为 A 独占，D 需改动先提 proposal。

## 2. 裁决记录

| 编号 | 裁决内容 | 裁决人/日期 | 落点（契约/文件/提交） |
|---|---|---|---|
| CI-1 | **终局裁决**（`W4_5_adjudication_02.md` §2）：接受查询期 active-only FTS（不改持久 schema）；schema 级常驻 active FTS 表（方案 A/B/迁移/快照/顺序）**本波不立项（预留）**；D-W4.5-1 安全加固继续、D-W4.5-2 暂缓 | A / 2026-12-26 | 契约 §18.1；`W4_5_adjudication_02.md` |
| CI-2 | **关闭**：结构化短块合并边界保护落地（B-W4.5，通用版面启发式，不改契约默认参数）；C 结构建议作为后续输入 | A / 2026-12-26 | 契约 §18.4 |
| CI-3 | **冻结**：切窗父段落仅上下文 + 同父子窗去重 | A / 2026-12-26 | 契约 §18.2 |
| CI-4 | **冻结**：跨页不合并 + 同表键表块去重 | A / 2026-12-26 | 契约 §18.3 |
| CI-5 | 已发布（本协议） | A / 2026-12-26 | `W4_5_protocol.md` |
| C 字段：`StructureNode.block_id` / `caption_of_node_id` / `column` | **批准**（JSON 级可选，默认缺省，不改 DB schema） | A / 2026-12-26 | `W4_5_adjudication_01.md`；C-W4.5-1 落地 |
| C 字段：`Evidence.evidence_type` | 原则同意，**暂缓落库**（与 CI-1 schema 冻结一并裁决） | A / 2026-12-26 | `W4_5_adjudication_01.md` |
| C：`.md` 运行时解析器 / `source_type=markdown` | **本波不立项**（列 backlog） | A / 2026-12-26 | `W4_5_adjudication_01.md` |
