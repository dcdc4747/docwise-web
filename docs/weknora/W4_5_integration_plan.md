# W4.5 分批集成计划（A，2026-12-26）

## 0. 原则

1. **先测再合**：每批交付先在交付组分支/仓库外副本验证（专项测试 + 全量回归 + 协议实验），通过后 A 才合入集成分支。
2. **禁止多组同时改同一文件**：一批内一个文件只有一个写入组；共享文件（A 独占清单）不交 B/C/D；需要共享改动先 proposal 由 A 落地。
3. **每批独立可回退**：每批一个 merge 提交（或 revert 对应提交即可回退）；不合入未达标提交；不强推。
4. **每批必过门禁**：ruff、专项测试、后端全量（≥1536 + 新增）、前端（动前端时 ≥840 + 新增 + build）、契约闸 103=103=103（或按声明同步）、泄漏 0、受保护两文件/主库/默认开关不变、DeepSeek 0（仅 A-W4-3 最终版例外）。
5. **基线**：`381a89a`；B/C/D 开工先 `fetch + merge --ff-only` 到最新集成分支 HEAD（A 每批合并后会同步新基线 SHA）。

## 1. 批次计划

| 批次 | 内容 | 主责 | 交付物 | 进入下一批条件 |
|---|---|---|---|---|
| **批 0**（已完成） | W4.5 开工：基线核对、W4 登记 `INTEGRATED_WITH_BLOCKERS`、协议/议题/集成计划/门禁发布 | A | `W4_acceptance.md`、`W4_5_kickoff.md`、`W4_5_protocol.md`、`W4_5_contract_issues.md`、`W4_5_integration_plan.md`、`W4_5_gates.md` | 已发布 |
| **批 1**（评审） | **active-only FTS 评审**：B 检索方案 + D 迁移/回滚方案 → A 裁决共享 schema/事务边界/激活回滚协议；CI-2 合并策略 proposal 裁决 | B / D / A | B 方案文档（交付单）、D 方案文档、A 裁决记录（契约 §18 补记 + 任务卡） | A 裁决完成并下发实现任务卡 |
| **批 2**（B 实现） | B-W4.5-1：active-only FTS 检索侧实现 + 合并策略/召回修复（按裁决；授权 `chunker.py`/`retrieval_backend.py`/`tests/test_weknora_b_w4_5_*`） | B | `B_W4_5_1_delivery.md` + 协议实验报告（3 次全报） | 专项/全量/ruff 通过；干净副本 shadow 3 次中位 ≥0.9472、表格 26/26 串表 0、不变量 0；A 复核通过 |
| **批 3**（D 实现，如需要） | D-W4.5-1：迁移/回滚/FTS 重建脚本与测试（按裁决；授权 `migrate_weknora_v2.py`/`tests/test_weknora_d_w4_5_*`；`migrate_decouple_v1.py` 改动须 A 批准） | D | `D_W4_5_1_delivery.md` + 副本演练证据 | 副本迁移/回滚/重迁/对账全过；主库零写入；A 复核通过 |
| **批 4**（C 实现，如需要） | C-W4.5-1：证据边界/结构感知 parse 修复（仅 A 立项后；授权 `parsers/**`/`evidence_builder.py`/`tests/test_weknora_c_w4_5_*`） | C | `C_W4_5_1_delivery.md` | 专项/全量/ruff；不破坏现有 fixture/表格；A 复核通过 |
| **批 5**（最终候选与严格评测） | A 冻结最终候选版本（合并后 HEAD）→ 干净副本重建 + shadow 3 次复核 → **A-W4-3 严格评测**（DeepSeek 批准额度内）→ `W4_5_acceptance.md` → 合并 main / 主库迁移 / 切流申请（另行批准） | A | `W4_5_acceptance.md`、严格评测报告、申请单 | 门禁全过 + 负责人确认 |

## 2. 文件冲突矩阵（W4.5）

| 文件/范围 | 写入者 | 备注 |
|---|---|---|
| `backend/app/decouple/chunker.py`、`retrieval_backend.py`、`tests/test_weknora_b_*` | **B** | 批 2 期间唯一写入组 |
| `backend/app/decouple/parsers/**`、`evidence_builder.py`、`tests/test_weknora_c_*` | **C** | 仅立项后；不碰 B/D 文件 |
| `backend/scripts/migrate_weknora_v2.py`、`backend/tests/test_weknora_d_*` | **D** | 仅立项后；`migrate_decouple_v1.py` 属 A，D 需改动先 proposal |
| `frontend/src/**`（除 `style.css`）、`frontend/tests/**` | **D** | 仅立项后；`style.css` 禁止改 |
| `models.py`、`contracts.py`、`config.py`、`main.py`、`db.py`、`retrieval_service.py`、`api.json`、`conftest.py`、`docs/contracts/**`、`docs/weknora/**` 总调度文档、`migrate_decouple_v1.py` | **A** | 独占；B/C/D 提 proposal |
| `engine/**`、翻译线 OCR、`test_agent_core.py`、`style.css` | **禁止任何人** | 红线 |

- 同一批内若两组任务涉及同一文件（例如 active-only FTS 若需 B 与 D 同时碰 `chunk_store.py`/`chunker.py`），A 拆批或指定单写者；**不允许并行写同一文件**。

## 3. 每批集成检查清单（A 执行）

1. 核实交付分支基线（`merge-base` 是否包含当前集成 HEAD）、提交 SHA、改动文件仅授权范围、工作树干净、已推 origin+gitee。
2. 读交付单 + 协议报告（SHA/副本/chunk_hash/FTS 行数/调用量/三次全报）。
3. 审查 diff（契约/默认参数/单题特判/共享文件是否被改/Key 泄漏）。
4. 合并到集成分支（`--no-ff`）→ 跑：专项测试、ruff、后端全量、前端（如动）、契约闸、泄漏扫描、受保护/主库/默认开关检查；如需实验，干净副本重建 + shadow 3 次 + 不变量。
5. 记录合并提交/新 HEAD/测试数字/裁决（PASS/返工/BLOCKED）到 `docs/weknora/**` 并推送 origin+gitee。
6. 返工时写清：缺陷、证据、授权文件、验收标准；不自行改 B/C/D 文件。
