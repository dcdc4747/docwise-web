# W4.5 开工说明（A 总集成，2026-12-26）

- 签发：A 总集成负责人（2026-12-26 00:52，依据负责人 W4.5 开工令）
- 生效方式：负责人转发给 B/C/D 各自对话后生效；不跨对话传话。
- 共同基线：`refactor/weknora-agent-integration` @ `381a89ac3a525df04069daea873b1794ccaa08fa`（已推 origin+gitee；工作树干净）。
- 前序状态：W0–W3 `INTEGRATED`；**W4 `INTEGRATED_WITH_BLOCKERS`（不标 PASS，见 `W4_acceptance.md`）**；干净副本 R@5 0.9456（门槛 0.9472）；表格 26/26 串表 0；后端 1536、前端 840、契约闸 103；主库未迁移、默认开关未切、未合并 `main`；DeepSeek 严格评测已获批 600–620 次但未调用（只在最终候选版本执行）。
- 契约：`docs/contracts/weknora-agent-v2.md`（含 §15/§16/§17；W4.5 新增口径经 A 裁决后以 §18 补记）；归属：`docs/weknora/ownership_v2.md`。
- 配套文档（本批发布，A 维护）：
  - 实验协议：`docs/weknora/W4_5_protocol.md`
  - 契约议题与 proposal 流程：`docs/weknora/W4_5_contract_issues.md`
  - 分批集成计划：`docs/weknora/W4_5_integration_plan.md`
  - 门禁清单（严格评测/合并 main/W5/W6）：`docs/weknora/W4_5_gates.md`

## 0. 共同目标

把 docwise 问答检索核心升级为**证据边界保留、结构感知、候选池合理、FTS 结果可复现、引用定位准确**的候选版本。
- **通用文档第一，论文结构适度强化**；
- **禁止单题补丁**（不得针对 S02-212/S02-144 等单题写特判/关键词/文档白名单）；
- **禁止 300 题过拟合**（改动须给通用理由与多文档/多题解释，不拿评测集调参）；
- 固定 `bge-m3` + `bge-reranker-v2-m3`（`embed-input-v2`，不换模型/版本）；
- **翻译线 OCR 不动**、`engine/**` 不动。

## 1. 基线核对结果（只读实测，2026-12-26 00:52）

| 对象 | 分支 | 实际 HEAD | 工作树 | 相对批准基线 `381a89a` |
|---|---|---|---|---|
| 集成 worktree（A） | `refactor/weknora-agent-integration` | **`381a89a`** | 干净 | 基线本身；origin+gitee 已同步 `381a89a` |
| retrieval worktree（B） | `refactor/weknora-retrieval` | `5c218e2`（B-W4-1 交付） | 干净 | 落后 2 提交（`59db220` merge + `381a89a` 文档）；**可直接 `merge --ff-only` 到 `381a89a`** |
| parser worktree（C） | `refactor/weknora-parser` | `a736e38`（W4 基线） | 干净 | 落后 3 提交；`381a89a` 为其后代，**可 ff-only 快进** |
| platform worktree（D） | `refactor/weknora-platform` | `a736e38`（W4 基线） | 干净 | 同上，**可 ff-only 快进** |
| 主仓（`docwise-web`） | `stage1-implementation` | `2d6c641` | 有 2 处受保护未提交改动（`backend/tests/test_agent_core.py`、`frontend/src/style.css`） | 未触碰；sha256 `6eeef0f3…` / `d540f9cc…` 与记录一致 |
| 主库 | — | — | — | `backend/data/docwise.db` sha256 `26faf405…` 未变 |

- 远端分支：origin/gitee 上 integration `381a89a`、retrieval `5c218e2`、parser `0bdc2b5`、platform `c5c618d`（后两者远端为 W3 交付点，已合入集成；其 worktree 本地在 `a736e38`）。
- 结论：**四组均以 `381a89a` 为批准基线**；B/C/D 开工第一步在各自 worktree 执行 `git fetch origin && git merge --ff-only origin/refactor/weknora-agent-integration`（不能快进立即停手报告 A，不 force-push，不 reset/checkout/stash 受保护改动）。
- 未发现基线分叉或需处理的冲突；主仓受保护改动与主库均未动。

## 2. 角色、所有权与配额

- **A 独占（B/C/D 不得改）**：`backend/app/models.py`、`backend/app/decouple/contracts.py`、`backend/app/config.py`、`backend/app/main.py`、`backend/app/db.py`、`backend/app/decouple/retrieval_service.py`、`backend/.contract/api.json`、`backend/tests/conftest.py`、公共契约测试、`docs/contracts/**`、`docs/weknora/**` 总调度文档、`backend/scripts/migrate_decouple_v1.py`。
- B/C/D 各自授权文件见 `ownership_v2.md` 与各任务卡；共享字段、schema、默认参数、facade、路由挂载需求**统一走 proposal 给 A 裁决**（见 `W4_5_contract_issues.md`）。
- 子 Agent 配额：**A = 0**；全局同时运行 ≤4（B/C/D 配额以各自任务卡为准）。汇报写明峰值。
- 禁止：写主库、切默认开关、自行合并 `main`、改 `engine/**`、翻译线 OCR、`backend/tests/test_agent_core.py`、`frontend/src/style.css`；不把共享文件交给 B/C/D 改；批量 DeepSeek 仅 A-W4-3 在最终候选版本按批准额度执行（B/C/D 不得调用 DeepSeek）；真实 `glm-4v-flash` 免费也先报量。

## 3. W4.5 工作流（四步）

1. **议题与 proposal**：B/C/D 提 proposal（模板见契约议题文档）→ A 裁决并更新契约（§18 补记）/共享文件 → 才允许在授权文件内实现。
2. **单因素实验**：按 `W4_5_protocol.md`（同干净副本起点/同代码 SHA/每次只改一个因素/确定性先筛/完整 rerank 最多两档/三次全报）。
3. **分批集成**：按 `W4_5_integration_plan.md`（每批先测再合；禁止多组同时改同一文件；A 独占共享文件）。
4. **门禁与验收**：按 `W4_5_gates.md`；最终候选版本冻结后才执行 A-W4-3 严格评测；达标后另行申请合并 `main` / 主库迁移 / 切流。

## 4. 当前立即事项

- **active-only FTS 评审（本波核心）**：B 出检索方案，D 出迁移/回滚方案，A 决定共享 schema、事务边界、generation 激活/回滚协议（议题 CI-1，见 `W4_5_contract_issues.md`）。
- B 另需就短段合并策略/召回修复提 proposal（CI-2）与子窗检索口径确认（CI-3）。
- C/D 本轮无立项时待命；收到立项令后再开工。
