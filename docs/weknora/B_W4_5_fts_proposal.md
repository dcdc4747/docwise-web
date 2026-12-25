# B-W4.5 方案建议：FTS 语料与 active 代隔离（提交 A/D）

- 组别：B 检索证据链；日期：2026-12-26；基线：`381a89a`
- 状态：**已落地查询期原型**（仅改 `retrieval_backend.py`，不改 models/contracts/schema）；**schema 级方案未实施，待 A/D 批准**。

## 1. 问题（实测）

- SQLite FTS5 `bm25()` 的语料统计（N / df / avgdl）基于整张 `retrieval_chunks_fts` 表，不随查询 `WHERE` 缩小。该表由触发器同步 `retrieval_chunks` 全表（含所有历史 generation、archived、其他用户文档行）。
- 实测（同一 S02-144 查询）：干净库 FTS 行 2602（g1 1399 + g2 1203）→ D13 p1 块排第 **11**（top8 外）；叠加旧 g2 1189 行后 FTS 行 3791 → p1 排第 **4**（召回 1.0）。`chunks_auto R@5` 因此差 1 题（0.9456 vs 0.9489），结果依赖 DB 历史、不可复现。
- 显式 `generation=` 查询也受同一表统计影响（结果过滤正确但排序分数随历史变化）。

## 2. 已落地方案（查询期 active-only FTS 原型，无需 schema 变更）

- 在 `ChunksRetrievalService._fts_search` 内，每次 FTS 查询：
  1. `_scope_sql(query, corpus_only=True)` 生成 active 语料条件：`rc.status='active'` + `d.user_id=:user` + `d.status='active'` + 未归档/未删除 + 当前 active 代（或显式 `generation` 过滤）+ v1/v2 可见性；
  2. `CREATE VIRTUAL TABLE temp.retrieval_chunks_fts_scope USING fts5(chunk_key UNINDEXED, text, markdown, tokenize='trigram')`，`INSERT ... SELECT` 装入该语料（rowid=chunk_id）；
  3. 在该临时表上 `MATCH` + `bm25()` 排序取候选，结果再按完整查询作用域（`document_ids`/`filters`/`chunk_levels`/切窗父块排除）过滤。
- 性质：不删除/不改写任何历史代 FTS 行；不新增表/列/触发器；显式 `generation="g1"` 仍可查询历史代（其 bm25 语料=该用户 g1 行，结果确定可复现）。
- 实测效果（干净副本重建一次）：`clean1399.db` 与叠加 `final1399.db` 的 S02-144 top8 页与 bm25 分数逐项一致；`chunks_fts R@5` 0.8211→0.8311；完整 rerank 3 次 `chunks_auto R@5 = 0.9522`（门槛 0.9472）；表格 26/26、串表 0。
- 代价/限制：每次查询重建临时 FTS 表（单文档 ~200 块/多文档 ~1200 块），确定性 FTS 平均延迟约 150–190 ms（与主表方案同量级，rerank 档总延迟 430–514 ms）；临时表连接级、每次调用前 `DROP IF EXISTS` 重建；未持久化。

## 3. 后续 schema 级方案（待批准，不擅自改）

| 方案 | 做法 | 优点 | 代价/风险 |
|---|---|---|---|
| A. 常驻 active-only FTS 表 + 维护逻辑 | 新增 `retrieval_chunks_fts_active`（同列）或按 generation 分区 FTS；触发器/`rebuild_index`/编辑/归档/回滚时同步；查询只查 active 表 | 查询零构建成本、bm25 语料天然稳定；可复用触发器模式 | 需改 models/db/迁移脚本/契约（A 独占）；需保证回滚/归档/编辑/代切换同步正确；旧库需回填 |
| B. 每代独立 FTS 表或 generation 列进 FTS 语料过滤 | FTS5 外部内容按 generation 分表（或 FTS5 content 表带 generation 不可行，需物理分表） | 代隔离彻底、显式 generation 查询也稳定 | 表数量随代数增长；清理/迁移复杂 |
| C. 保留现查询期原型，仅加连接级缓存 | 同连接缓存最近一次语料表（按 user/generation 版本号失效） | 零 schema 变更、改动小；命中率高（同用户同代多次查询） | 仍需临时表构建（首次）；缓存失效需版本号/写操作钩子 |

- B 组建议：**短期采用已落地的查询期原型（C 可选加连接级缓存）**；若 A/D 希望彻底消除查询期构建开销，优先评估 **方案 A**（A 负责 models/db/迁移与契约，B 负责检索侧接入与测试）。任何方案都不得物理删除历史代行，必须保留显式 `generation=` 查询与回滚能力。

## 4. 需 A/D 裁决点

1. 是否接受查询期 active-only FTS 原型进入候选版本（已随 W4.5 交付，默认生效、无需开关）；
2. 是否立项 schema 级 active FTS 表（方案 A）及由谁改共享文件/迁移脚本；
3. 若采用方案 A，FTS 语料口径是否固定为"用户 + active 代 + active 状态 + 有效文档"（与原型一致），还是全库 active（跨用户共享 df）；B 建议按用户隔离（与现有权限/所有权一致，且避免跨用户语料统计泄漏）。
