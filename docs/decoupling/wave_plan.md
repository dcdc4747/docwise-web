# 解耦重构 · 波次计划（v1.0，波次0 冻结）

- 依据契约：`docs/contracts/decoupling-v1.md`（`decoupling-v1.1`）
- 基线：`stage1-implementation` @ `2d6c641`；集成目标：`refactor/decouple-integration`
- 并发规则：全局子 Agent ≤4；B≤2、C≤1、D≤1；A 不启动子 Agent；**一任务一分支/worktree，从最新集成提交拉，不堆叠**；交付→A 集成→释放名额→补位。
- 付费规则：DeepSeek 仅 `deepseek-flash`，批量调用先报数等批准；本计划所有离线验证使用 mock/本地/免费模型（bge-m3/bge-reranker-v2-m3/glm-4v-flash），并记录调用量。

## 波次0：准备（当前，已完成）

| 任务 | 负责 | 交付物 | 状态 |
|---|---|---|---|
| W0-A1 仓库/源码盘点 | A | `docs/decoupling/wave0_inventory.md` | 完成 |
| W0-A2 独立集成分支/worktree | A | `refactor/decouple-integration` @ `.decouple_worktrees/integration` | 完成 |
| W0-A3 契约 v1 | A | `docs/contracts/decoupling-v1.md`（decoupling-v1.1） | 完成 |
| W0-A4 文件所有权表 | A | `docs/decoupling/ownership.md` | 完成 |
| W0-A5 迁移策略 | A | `docs/decoupling/migration_strategy.md` | 完成 |
| W0-A6 波次计划 | A | 本文件 | 完成 |
| W0-A7 基线测试 | A | 后端 990 passed / 前端 792 passed + build / 契约 90=90 / ruff 通过 | 完成 |
| W0-A8 受保护改动核对 | A | 两文件哈希未变；未提交 | 完成 |

**波次0 不做**：不改业务代码、不建新表、不通知 B/C/D 开工、不调用付费模型、不合并 main。

## 波次1：基础边界落地（建议，待负责人确认后启动）

> 前置：A 先提交共享类型/新表模型/迁移脚本骨架（W1-A1），随后 B/C/D 才能基于其开工。

| 任务 | 组 | 范围 | 依赖 | 交付物/验收 |
|---|---|---|---|---|
| W1-A1 共享契约类型 + 新表/迁移骨架 | A | `app/decouple/contracts.py`、`parsers/base.py`、`retrieval_service.py`（facade 接口）、`models.py` 新表、`scripts/migrate_decouple_v1.py`（dry-run/apply/rollback/备份/幂等） | 契约 v1 | 新表可 `create_all`；迁移脚本在副本 dry-run/apply/rollback；旧表零改动；测试 |
| W1-C1 Parser→ParseArtifact 最小实现 | C | PyMuPDF 文字层解析（含结构化 Markdown、标题/面包屑、表题/表体/表头）；OCR/Docling/MinerU/vision 适配器占位或复用阶段1服务 | W1-A1 | `ParseArtifact` 落新表（可 mock）；解析失败如实 `unavailable/error`；不改 engine/翻译 OCR；测试 |
| W1-B1 EvidenceBuilder + Table + Indexer 最小实现 | B | 从 ParseArtifact/Table 构建 Evidence/RetrievalChunk（父子/面包屑/表保护/表头补齐），新 FTS `retrieval_chunks_fts`；幂等/重建保留 locked | W1-A1、C1 产物形状（可先用契约样例） | 新表可写入/重建；旧 task_blocks 可迁移为 v1；测试；不接问答 |
| W1-D1 Translation 边界 + legacy 适配器 | D | `translation.py`（TranslationJob/Artifact/Binding，只写自己表）；`adapters/legacy_adapter.py`（旧 task_blocks→Evidence/Chunk 兼容视图）；开关骨架 | W1-A1 | 翻译删除不影响证据；legacy 适配器返回 `legacy_block_id`；测试 |

- 并发：B1 + C1 + D1 = 3 个子 Agent（全局 3/4）；A 做 W1-A1 并集成。
- 验收门槛：旧链路行为不变（默认开关关/legacy）；新表测试通过；迁移副本对账；无付费调用。

## 波次2：统一 RetrievalService 与 WeKnora 扩展点

| 任务 | 组 | 范围 | 交付物/验收 |
|---|---|---|---|
| W2-B1 RetrievalService 新后端（chunks） | B | FTS5+embed+rerank 接 `retrieval_chunks`；表号筛选/表保护/表头补齐/面包屑/父子展开；降级矩阵 | 新后端 `used=chunk_*`；离线 300 条 + 26 表格题对比不低于 legacy；测试 |
| W2-B2 块编辑/回滚与索引重建保护 | B | `edit_chunk`/`rollback_chunk`/`rebuild_index`；revision 历史；locked 保护；`index_state` | 编辑/回滚/重建测试；旧编辑不回退 |
| W2-C1 表格结构/表头/Markdown/标题增强 | C | 表格行列/表头补齐/跨页续表 `parent_table_key`；标题面包屑；结构化 Markdown 锚点；表格质量 | ParseArtifact/Table 字段完整；表格题样本验证 |
| W2-D1 API/Agent/前端兼容适配（dual 读） | D | `/ask` 响应追加 `evidence/chunks`（只追加）；Agent packs 走 RetrievalService；前端消费新字段；`dual` 影子对比 | 旧 API 字段不变；前端测试+build；双读报告 |

- 并发：B1+B2+C1+D1 = 4 个子 Agent（全局 4/4，达上限）；若出现负载/额度/测试干扰立即降到 2-3。
- 验收门槛：legacy 与 chunks 离线对比；旧回归全绿；默认仍 `legacy` 或 `dual` 影子（不切主）。

## 波次3：旧数据迁移与切换

| 任务 | 组 | 范围 | 交付物/验收 |
|---|---|---|---|
| W3-A1 旧数据迁移（副本→主库备份→apply） | A | 迁移 `tasks/task_blocks` → documents/artifacts/evidence/tables/chunks；对账；rollback 演练 | 旧表零改动；计数/字符/映射覆盖对账；二次 apply 幂等 |
| W3-B1 检索切换与引用/表号校验迁移 | B | `RetrievalService` 默认 chunks；表号引用校验（Evidence/Chunk 版）；无依据拒答/数字绑定保持 | 300 条+26 表格题达标；引用校验测试；回退开关 |
| W3-C1 视觉/结构化解析接 EvidenceDraft | C | C1/C2 结果进入 Evidence/Table（不写 task_blocks）；状态/失败降级 | 测试；失败不伪造；不阻塞文本 |
| W3-D1 翻译退出证据生命周期 | D | worker/翻译边界只写 translation 表/产物；旧 task_blocks 只读兼容；ask/agent/MCP 切 RetrievalService；前端适配 | 删除翻译不影响证据；ask/agent 回归；前端 792+ |

- 并发：B1+C1+D1=3；A 负责迁移与集成。
- 验收门槛：旧表零改动；新链路全量回归；回滚演练；无批量 DeepSeek。

## 波次4：可编辑/回滚收口与最终验收

| 任务 | 组 | 范围 | 交付物/验收 |
|---|---|---|---|
| W4-D1 前端编辑/回滚/状态展示 | D | 检索块编辑/锁定/回滚 UI（如需要）；状态/降级/表号校验展示；兼容旧字段 | 前端测试+build；截图/录屏证据 |
| W4-A1 总验收 | A | 全量 pytest/vitest/build、契约闸、泄漏扫描、检索指标复跑、故障注入、迁移对账、回滚演练、总报告 | 验收记录 + 阶段2总报告；推送 origin/gitee；不合并 main |

## 当前待负责人确认（波次0 结束点）

1. 契约 v1 的 6 项待拍板（见 `decoupling-v1.md` §13）：新表命名、Evidence 隐藏权限、Chunk 编辑权限、译文视图、开关默认、main 合并策略。
2. 是否按本波次计划启动波次1（W1-A1 先做，再通知 B/C/D 开工）。
3. 是否同意 `documents` 用 `legacy_task_id` 映射旧 `tasks`（推荐）。
4. 是否同意旧 `tasks/task_blocks` 长期保留只读兼容（推荐），不急于删除。
