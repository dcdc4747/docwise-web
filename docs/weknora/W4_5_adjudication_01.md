# W4.5 集成与裁决记录 #01（A，2026-12-26）

- 基线：`refactor/weknora-agent-integration`；本轮合并后 HEAD 见推送记录。
- 本批合并：**C-W4.5**（`850bebb` merge `29d9ec6`）+ **D-W4.5 文档**（`dbcb9ff` merge `242bcef`，仅 docs）。

## 1. C-W4.5 集成复核（PASS，无返工）

| 项 | 结果 |
|---|---|
| 分支/提交 | `refactor/weknora-parser` @ `29d9ec6`（`75e8396` 实现+fixture+测试、`29d9ec6` 审计+交付单）；基线 `381a89a` |
| 改动范围 | 仅 C 授权文件：`parsers/docx_parser.py`、`parsers/stage1_adapter.py`、`parsers/markdown_v2.py`、`parsers/markdown_builder.py`、`evidence_builder.py`、`services/structured_parser.py`、2 新测试、7 新 fixture、2 交付文档；未改共享/契约/B/D/前端/engine/OCR |
| **先测再合**（临时 detached worktree @ `29d9ec6`） | C 专项 **302 passed**；全量后端 **1562 passed**（基线 1536 + 新增 26）；`ruff check .` 干净 |
| 合并 | `850bebb`（merge `29d9ec6`，无冲突） |
| 合并后门禁 | ruff 干净；契约闸 **103 = 103 = 103**；泄漏扫描 790 文件 0 命中；受保护两文件与主库 `26faf405…` 未变；DeepSeek/glm 0（C 自报） |
| 审查要点 | 新增富节点类型保留（footnote/figure/list_item/code）、页眉页脚过滤、DOCX 脚注/表下题注/图注不误绑、双栏保守重排、Evidence 按 `structure.nodes` 对齐（按页+归一化文本顺序，容错跳块）、`parser="markdown"`→`text-layer` 通道；无共享字段/schema 变更；无单题特判 |

## 2. C 待批准字段裁决

| 字段 | 裁决 | 理由 / 落点 |
|---|---|---|
| `StructureNode.block_id: str \| None` | **批准**（JSON 级可选字段，默认缺省/null，不改 DB schema） | 只存在于 `parse_artifacts.structure/markdown_doc` JSON 内，向后兼容；供 Evidence/Chunker 稳定对齐；由 **C-W4.5-1** 在 `markdown_v2`/`stage1_adapter`/`docx_parser` 产出并更新 fixture/测试 |
| `StructureNode.caption_of_node_id: str \| None`（可选） | **批准**（同上，JSON 级可选） | 图注/表题归属关系；不强制所有解析器都产出 |
| `StructureNode.column: int \| None`（可选） | **批准为可选 JSON 字段**（不强制本波落地） | 双栏 provenance；仅在 C 双栏重排时写入；无 DB 迁移 |
| `Evidence.evidence_type`（默认 `"paragraph"`） | **原则同意，暂缓落库** | 需 `evidence_items` 新列 → 迁移；与 CI-1 active-only FTS 共享 schema 冻结一并裁决，避免两次 schema 迁移；不阻塞 W4.5（B 可直接用 `node.node_type`）。批准后由 A 改 `contracts.py`/`models.py` + 迁移脚本 |
| 运行时 `.md` 源解析器 / `source_type="markdown"` | **本波不立项** | 需改 parser registry/channel 契约；列 backlog 单独立项。当前样例 artifact `parser="markdown"` 已走 `text-layer` 通道，无冲突 |
| C 给 B 的结构建议（合并池按 `node_type` 分组、优先 `node.markdown`、caption 关联 `table_key`、问答/条款边界停合并、跨页不合并） | **转交 B 作为 CI-2 proposal 输入** | 属 B 切块策略，A 在 B proposal 后裁决；方向符合"通用文档第一" |

## 3. D-W4.5 Proposal（D-W4.5-P1 / CI-1）评审

**总原则**：D 方案审查扎实，H1–H4 风险确认；**active-only FTS 共享 schema（方案 A/B、DDL 落点、触发器定义、事务边界细节）必须等 B 的检索方案到达后由 A 一并裁决，本记录不单方面定死**。

### 3.1 现在可裁决（与 B 方案低耦合）

| # | 事项 | 裁决 |
|---|---|---|
| 1 | 迁移打包方式 | **同意**在 `migrate_weknora_v2.py` 增加独立 `--fts-active` 模式（默认 v2 模式行为不变、旧 20 用例不变）；不新增脚本 |
| 2 | 迁移私有快照表 `_migration_fts_snapshot(name, sql, captured_at)` | **批准**（仅迁移脚本事务内创建、回滚后删除；不进 ORM/契约；如最终方案无需快照可省） |
| 3 | 迁移/回滚顺序保护 | **批准强顺序**：v1 → v2 → fts-active；回滚严格反向；v2 rollback 检测到 active FTS 标记时**拒绝**并提示先回滚 active FTS（不做自动级联） |
| 4 | API/前端可选字段（`GET /api/chunks` 追加 `active_generation`；`/api/decouple/status` 追加 fts 字段） | **本波不加**：保持响应形状不变、不改前端；后续需要另提 proposal |
| 5 | D-W4.5-1 迁移安全加固（**可立即开工，不依赖 CI-1 schema**） | **批准**：修 H1（worktree 主库保护失效 + 测试）、H2（回滚遇 v2 数据默认拒绝 + 预览 + `--allow-data-loss`）、M1（只读连接 `query_only`）、M2（apply/verify 退出码）、M3（备份健壮性/清理/记录）、L1/L3；见任务卡 D-W4.5-1 |

### 3.2 必须等 B 方案后裁决（A 暂不定稿）

| # | 事项 | 说明 |
|---|---|---|
| 1 | 方案 A（单表替换为 active-only 内容表 FTS5）vs 方案 B（保留旧表 + 新增 `retrieval_chunks_fts_active`） | 当前**倾向 A**（单一真源、无旧表双写/漂移），但等 B 的 `_fts_search`/`ensure_retrieval_fts`/显式代回退/性能评估后定稿 |
| 2 | 共享 schema / DDL 落点（表/触发器定义归属、A 是否同步 `migrate_decouple_v1.py`、是否建共享 DDL 常量） | 随方案 A/B 一并裁决；A 独占共享文件 |
| 3 | 投影谓词单一来源（`_scope_sql` 与触发器 DDL 共用）实现方式 | 等 B 方案联合评审；A 决定事务边界 |
| 4 | 历史代显式查询回退（B `_fts_search` 非 active 代走 `_text_like_recall` + stages `historical_fallback`） | **原则同意**，待 B 方案确认实现与测试（不破坏显式 `generation=` 语义） |
| 5 | `build_generation`/`rollback_generation` 与 FTS 投影事务边界、`documents`/`parse_artifacts` 触发器覆盖清单 | 等 B 方案联合评审后由 A 定事务边界与激活/回滚协议 |
| 6 | D-W4.5-2（active FTS 迁移模式实现与测试） | 待 CI-1 裁决（契约 §18 + 共享 DDL）后开工 |

- H3（投影漂移）/ H4（顺序）已纳入 CI-1 裁决检查表；H1/H2/M1–M3 进 D-W4.5-1。
- 注：D 交付单提到在 `381a89a` 未见 `W4_5_*.md`（因 A 的 W4.5 文档提交 `961b562` 在其后）；现已随集成分支提供，D 开工前先 ff 到最新 HEAD。

## 4. 下一任务卡与文件边界（请负责人传令）

| 组 | 任务卡 | 授权文件（仅这些） | 验收 / 交付 |
|---|---|---|---|
| **B** | **B-W4.5-1**（继续）：① CI-1 检索侧方案（active-only FTS 下的 `_fts_search`/`ensure_retrieval_fts`/显式历史代回退/与方案 A/B 兼容性/事务边界建议/性能）；② CI-2 proposal（合并策略：按 `node_type` 分组、`node.markdown`、caption 关联 `table_key`、问答/条款边界停合并、跨页已修；纳入 C 建议）+ 单因素实验（确定性先筛、完整 rerank ≤2 档、3 次全报） | `backend/app/decouple/chunker.py`、`retrieval_backend.py`、`tests/test_weknora_b_w4_5_*`、`docs/weknora/B_W4_5_*.md`；**不改共享/schema/契约/其他组文件** | 方案与 proposal 先交 A 裁决（未裁决前不实现共享/schema 改动）；实验按 `W4_5_protocol.md` 报告 |
| **C** | **C-W4.5-1**（小任务，可开工）：落地已批准的 JSON 级字段 `StructureNode.block_id`、可选 `caption_of_node_id`、可选 `column` 到 `markdown_v2`/`stage1_adapter`/`docx_parser` 构建器，更新 7 个 fixture 与测试；`Evidence.evidence_type` 与 `.md` 运行时解析器暂缓 | `backend/app/decouple/parsers/**`、`evidence_builder.py`、`tests/test_weknora_c_*`、`docs/weknora/fixtures/**`（C 独占）、`docs/weknora/C_*.md`；不改共享/schema/B/D/前端 | 新增字段默认缺省/null、向后兼容；专项+全量+ruff；交付单 `C_W4_5_1_delivery.md` |
| **D** | **D-W4.5-1**（可开工）：迁移安全加固 H1/H2/M1/M2/M3/L1/L3 + 测试（不动 schema/ORM/前端）；**D-W4.5-2**（active FTS 迁移实现）**暂缓**等 A 对 CI-1 裁决 | `backend/scripts/migrate_weknora_v2.py`、`tests/test_weknora_d_*`、`docs/weknora/D_*.md`、`docs/weknora/acceptance/**`；**不改** `migrate_decouple_v1.py`（A 独占）、共享/schema/ORM/前端 | D-W4.5-1 交付单 + 测试输出 + 副本演练证据（主库零写入）；D-W4.5-2 等令 |
| **A** | 本裁决发布；等 B 方案到后做 CI-1 裁决（方案 A/B、DDL 落点、事务边界、激活/回滚协议）→ 更新契约 §18 与共享文件 → 下发 B-W4.5-2/D-W4.5-2；随后按批集成、重建 shadow 3 次、最终候选执行 A-W4-3 严格评测 | 共享文件与总调度文档 | 裁决记录 #02 + 契约 §18 + 验收 |

## 5. 基线更新

- 本轮合并后集成分支 HEAD 见推送消息（`850bebb` C 集成 → `dbcb9ff` D 文档 → 本裁决文档提交）。
- B/C/D 下一任务开工前先 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration` 到最新 HEAD（不能快进立即停手报 A）。
- 硬禁区不变：不合并 `main`、不迁主库、不切默认开关、不批量 DeepSeek（仅 A-W4-3 最终候选版本按批准额度）、不动 `test_agent_core.py`/`style.css`、不改 `engine/**` 与翻译 OCR、不泄漏 Key；A 子 Agent 0，全局 ≤4。
