# W4.5 门禁 4：切流申请（单独批准，不自动执行）

- 门禁编号：**G4**（独立于 G1/G2/G3；迁移完成不等于可切流，必须单独批准）
- 申请方：D（平台配套）；审批方：负责人（A 复核）
- 当前状态：**未申请、未执行**；默认开关保持 `false`、backend `legacy`、未合并 `main`

## 1. 申请事项

批准在 G1/G2/G3 通过且严格评测达标后，按受控顺序把线上检索从 legacy 切到 WeKnora v2 chunks/active-only FTS 路径（及是否启用视觉 worker 另行说明），并在观察期内验证；**不合并 main**（合并 main 另行审批）。

## 2. 前置条件（缺一不可）

- [ ] G1 副本演练 PASS（含 active FTS 迁移/回滚/重迁）
- [ ] G2 主库迁移已按批准执行且迁移后 verify/对账通过，主库备份与恢复演练完成
- [ ] G3 shadow 观察通过（R@5 中位 ≥0.9472、表格 26/26、串表 0、可复现性一致）
- [ ] A-W4-3 严格评测在最终候选版本按批准额度执行并达标（模型仅 `deepseek-flash`，调用量符合批准口径）
- [ ] 代码已合并到集成分支并全量回归通过（后端 pytest、ruff、前端 vitest/build、契约闸、泄漏扫描、受保护文件/主库校验）
- [ ] 回滚预案与观察指标已确认；值班/决策人/时间窗口已确认
- [ ] `docs/weknora/W4_5_protocol.md` / 门禁要求如已由 A 发布，以其为准

## 3. 切流顺序（受控、可回退）

默认配置（切流前必须保持）：`docwise_decouple_enabled=false`、`docwise_decouple_retrieval_backend=legacy`、`docwise_weknora_v2_enabled=false`、`docwise_weknora_vision_worker_enabled=false`。

1. 切流前核对：主库已迁移且 active FTS verify ok；备份可用；线上健康检查正常；记录当前开关值。
2. 开启解耦与检索后端（按批准顺序；建议先 `docwise_decouple_enabled=true` 且 backend 暂 `dual` 或 `chunks`，以 A/负责人裁决为准），保持 `docwise_weknora_v2_enabled` 与视觉 worker 关闭，观察旧/新链路兼容。
3. 开启 `docwise_weknora_v2_enabled=true`（v2 API/块管理/视觉提交可用；视觉 worker 仍默认关闭，如需启用单独批准）。
4. 观察期只读/冒烟：问答/Agent 检索 used/degraded 正常、引用定位正常、块管理接口正常、视觉任务查询/取消正常；监控错误率/延迟/降级率；不修改数据。
5. 观察期结束且无异常 → 记录切流完成；如有异常 → 按第 4 节回退。

## 4. 回退预案

- 开关回退：将 `docwise_weknora_v2_enabled=false`、`docwise_decouple_retrieval_backend=legacy`、`docwise_decouple_enabled=false`（视觉 worker 保持 false），重启/热加载后确认线上回到 legacy；记录回退时间与原因。
- 数据回退：开关回退不需要删 v2 表/列（保留事实）；如确需回滚 schema，走 G2 的回滚预案/备份恢复，且需单独批准（停写）。
- 回退后验证：旧链路任务/问答/历史可用；主库/备份校验；不丢用户编辑（carry 保留）。

## 5. 观察指标与门槛（建议，最终以 A/负责人定稿为准）

- 错误率不高于切流前基线；检索 degraded 比例在阈值内；P95 延迟可接受
- 问答/Agent 返回结构兼容（旧字段语义不变）；引用/出处正常
- 块管理/视觉任务接口 4xx/5xx 无异常上升
- 无数据写入异常（修订/归档/恢复/编辑后 FTS 行集对账仍 0 差异）

## 6. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 切流后检索异常 | 开关回退 legacy（秒级/重启级），不删 v2 数据 |
| active FTS 漂移 | 迁移 verify + 观察期只读对账 + `--rebuild-fts` 修复预案 |
| 视觉 worker 误启动 | 保持 `docwise_weknora_vision_worker_enabled=false`；启用另行批准 |
| 用户编辑丢失 | carry 保留/修订历史保留；回退不删数据 |
| 未合并 main 前切流不合规 | 切流前确认代码来源与审批链；合并 main 单独审批 |

## 7. 申请与批准

- 申请窗口：`YYYY-MM-DD HH:MM – HH:MM`（待填）
- 目标版本 SHA：待填；主库迁移完成记录：待填
- 开关变更清单与顺序：待填
- 观察期长度/指标/决策人：待填
- 申请人（D）：__________ 日期：______
- A 复核：__________ 日期：______
- 负责人批准：__________ 日期：______（**未获批准不得切流**）
