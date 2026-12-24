# 波次0 · WorkBuddy 国际版能力核实记录

- 核实时间：2026-12-24
- 核实人：A（总集成与调度）
- 客户端版本：WorkBuddy `5.12.5`（读取本机 `~/.workbuddy-ai/app/renderer-version.json` 与 `startup-seed-version.json`）
- 核实原则：**只把本会话工具面/本机可验证的事实写成"已核实"；额度、并发上限、后台限制等无法读取的一律标"未核实"，不猜测、不把国内版能力当国际版既有能力。**

## 1. 逐项核实结论

| # | 能力项 | 结论 | 依据 / 边界 |
|---|---|---|---|
| 1 | 是否有子 Agent 功能 | **已核实（工具面可用）** | 本会话提供 `Agent` 工具，含 `subagent_type`（如 `general-purpose`、`Explore`）、`run_in_background`、`resume`、`max_turns`、`model` 等参数；配套 `TaskOutput` / `TaskStop` 查看/停止后台任务。 |
| 2 | 如何创建/启动/停止/查看 | **已核实（接口层）** | 创建：调用 `Agent`（可指定 name/描述/prompt/subagent_type）；后台：`run_in_background=true`；查看：`TaskOutput(task_id, block=...)`；停止：`TaskStop(task_id)`。实际运行表现待波次1两个子 Agent 试运行确认。 |
| 3 | 是否独立上下文 | **已核实（设计如此）** | 每个子 Agent 以独立 prompt 启动，不共享本对话上下文；因此 prompt 必须自包含（目标、路径、所有权、接口、验收、禁止事项）。 |
| 4 | 是否可后台运行、是否可并行 | **已核实（接口支持后台与同消息多调用）** | `run_in_background` 参数存在；一条消息可发多个 `Agent` 调用并行。**实际并行稳定性、同时运行上限未核实**。 |
| 5 | 是否能访问指定目录、Git worktree、终端 | **已核实（工具面）** | `general-purpose` 子 Agent 具备读写文件、`Bash`/`PowerShell`、`Glob`/`Grep` 等工具，可操作本机路径与 worktree；**跨 worktree 的并发写入安全依赖 Git worktree 隔离，不依赖 WorkBuddy 额外隔离**。试运行确认实际 cwd 继承与权限。 |
| 6 | 并发数量 / 额度 / 模型调用 / 后台运行限制 | **未核实** | 本机无可读的额度/并发计数器；不猜测数字。按负责人规则执行硬上限：**全局同时运行子 Agent ≤4**；分组上限 B≤2、C≤1、D≤1；A 不启动子 Agent。先以 2 个试运行，出现额度警告/启动失败/资源紧张/测试干扰/集成积压立即降到 2 或 1。 |
| 7 | 多个主对话能否安全访问同一仓库不同 worktree | **Git 层已核实；WorkBuddy 层待试运行** | 本机 `git worktree list` 已列出主工作树 + 9 个阶段1任务 worktree（另有 C 组早期 `.stage1_work_C`）；每个 worktree 独立分支、独立工作目录。只要各组只在自己的 worktree 写、不碰主工作树，Git 层安全；WorkBuddy 多主对话是否共享同一文件锁/终端需试运行观察。 |
| 8 | 子 Agent 结果是否只返回主 Agent / 是否需人工转交 | **已核实（工具层：结果返回调用方）** | `Agent` 返回单个结果消息给主 Agent；后台任务经 `TaskOutput` 读取；不需要人工转交。**跨主对话（A/B/C/D 四个对话之间）不共享上下文**，协调统一走磁盘文件 `.stage1_coord/`，由 A 汇总。 |

## 2. 试运行方案（波次1，先 2 个）

1. 先启动 **B1**、**B2** 两个子 Agent（全局占用 2/4），分别绑定独立 worktree：
   - B1：`.stage1_worktrees/b1-evidence`（分支 `stage1/b1-evidence-coverage`）
   - B2：`.stage1_worktrees/b2-hybrid`（分支 `stage1/b2-hybrid-search`）
2. 试运行观察项：能否正常启动/后台运行；是否按 worktree 工作且不污染主工作树；测试是否互相干扰（后端测试用随机临时库/临时目录，理论隔离，需实测）；机器负载；是否出现额度/限流警告；结果是否完整回传；交付质量是否可审查集成。
3. **扩到 4 的前提**：上述 2 个均完成并被 A 集成、确认额度/负载/隔离无异常后，才允许补位到最多 4 个；若任一项异常，立即降到 2 或 1，并记录原因。
4. 降级方案（若不支持子 Agent 或额度受限）：A 自行执行关键路径，B/C/D 主对话只读审查，**绝不让多个对话同时修改同一工作目录**。

## 3. 多主对话协调方式（已落地）

- 因四个主对话（A/B/C/D）上下文互不可见，统一用磁盘文件协调：
  - `.stage1_coord/agent_slots.md`：全局/分组子 Agent 占用登记；
  - `.stage1_coord/<组>_to_A_<日期>.md`：组→A 提案/交付单；
  - `.stage1_coord/A_to_<组>_<日期>.md`：A→组裁决/通知；
  - 仓库内 `docs/stage1/stage1_contract.md`、`stage1_ownership.md`：唯一权威契约与所有权表（A 维护）。
- 任何口头/聊天里的接口变更不算数，必须落到上述文件并由 A 更新契约版本。

## 4. 未核实清单（后续补记）

- WorkBuddy 国际版子 Agent 并发硬上限、后台任务数量上限、单任务最长运行时间、额度/计费计数：**未核实**（本机无可读接口；不编造）。
- 子 Agent 实际继承的 cwd 与工具权限范围：**待波次1试运行确认**。
- 多主对话同时操作同一 Git 仓库（不同 worktree）时的客户端锁/终端行为：**待观察**。
- 子 Agent 是否可使用与主 Agent 相同的模型/是否消耗额外额度：**未核实**。
