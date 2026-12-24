# 波次0 · 仓库与环境基线记录

- 记录时间：2026-12-24
- 记录人：A
- **实际 Git 仓库**：`D:/新建文件夹/docwise-web项目/docwise-web/`（工作区根 `D:/新建文件夹/docwise-web项目/` 本身不是 Git 仓库）
- 当前分支：`stage1-implementation`（从 `stage0-baseline` @ `6674a13` 创建；未合并 `main`）
- 远端：`origin` = `https://github.com/dcdc4747/docwise-web.git`；`gitee` = `https://gitee.com/zouzhou4747/smart-reading.git`
- 基线一致性：`HEAD` / `origin/stage0-baseline` / `gitee/stage0-baseline` 均为 `6674a13a6bab6e5149665feb919175c0acf937cd`（0 ahead / 0 behind）
- `main` 最新：`914b521`（阶段0 未合并；阶段1 也不得合并 `main`）

## 1. 初始工作区状态（切换分支前记录）

```
## stage0-baseline...origin/stage0-baseline
 M backend/tests/test_agent_core.py
 M frontend/src/style.css
```

- 未提交改动仅上述两处（无暂存、无其他未跟踪文件进入 Git 视角）。
- 备份位置：`D:/新建文件夹/docwise-web项目/.stage1_state/`
  - `protected_changes.patch`（两文件完整 diff，2540 bytes）
  - `status_before.txt`
  - `protected_files.sha256`：
    - `backend/tests/test_agent_core.py` = `6eeef0f383e92131876412abec64a8e1a04536db16652d1d39f1355d8df76702`
    - `frontend/src/style.css` = `d540f9cca6be2ecb76fbe7b2d3ad10872ea68d8fed045e2a5086f10d8f2bdcfe`
- 改动摘要：
  - `backend/tests/test_agent_core.py`：测试明文示例 `sk-abcdef123456` → `sk-dummy-key-3456`（1 行）。
  - `frontend/src/style.css`：素材卡文本/译文 3–4 行截断、出处条换行与 `min-width:0` 约束（+29/-2 行）。
- **保护措施**：未 reset / 未 checkout 覆盖 / 未 stash / 未格式化；切换分支时 Git 原样携带到工作区；阶段1所有提交只按显式路径 `git add`，**不包含**这两文件。

## 2. 运行中的服务与数据位置

- 常见端口（8000/5173/3000/8080/7860/8501/9000）**无监听服务**。
- 数据库：`backend/data/docwise.db`（含 `-wal` / `-shm`）；另有 `backend/data/docwise_snapshot.db`、`docwise_view.db`、`backups/docwise-20260910-145818.db`。`backend/data/` 已被 `.gitignore` 排除，**不进仓库、测试不写该目录**。
- 后端测试使用独立随机临时库（`backend/tests/conftest.py` 设置 `DATABASE_URL` 到系统临时目录），并行测试互不踩。
- Python：`backend/.venv/Scripts/python.exe` = Python 3.12.14；Node v22.23.4；git 2.55.0.windows.3；`frontend/node_modules` 存在（主工作树）。
- 仓库对象体积：约 12.6 MiB（pack），worktree 创建成本低。

## 3. 环境变量检查（只查键名与是否非空，不打印值）

`backend/.env` 存在且被 `.gitignore` 排除。键名核对结果：

| 键 | 状态 |
|---|---|
| `DEEPSEEK_API_KEY` | 已设置（非空） |
| `SILICONFLOW_API_KEY` | 已设置（非空） |
| `ZHIPU_API_KEY` | 已设置（非空） |
| `DOCWISE_SECRET` | 已设置（非空） |
| `DEEPSEEK_MODEL` | 已设置 |
| `DOCWISE_DEMO_AUTOLOGIN` | 已设置 |
| `DATABASE_URL` | 已设置 |
| `DOCWISE_LEGACY_OWNER` | 已设置 |

- 三把 Key 已配置；**未回显、未复制、未提交**。`config.py` 原先未声明 `SILICONFLOW_API_KEY` / `ZHIPU_API_KEY` 字段（阶段0 0.8 已指出），本波由 A 预置只读字段供 B2/C2 使用。
- `.env.example` 仅追加占位变量名，不含真实值。

## 4. 阶段1分支与 worktree（本波创建）

集成分支与组分支：

- `stage1-implementation`（A，唯一集成目标）
- `stage1/b-retrieval`（B 组）
- `stage1/c-parsing`（C 组）
- `stage1/d-platform`（D 组）

任务分支 + worktree（均在 `D:/新建文件夹/docwise-web项目/.stage1_worktrees/`）：

| 任务 | 分支 | worktree |
|---|---|---|
| B1 | `stage1/b1-evidence-coverage` | `b1-evidence` |
| B2 | `stage1/b2-hybrid-search` | `b2-hybrid` |
| C1 | `stage1/c1-structured-parser` | `c1-parser` |
| C2 | `stage1/c2-vision-read` | `c2-vision` |
| D1 | `stage1/d1-mcp` | `d1-mcp` |
| D2 | `stage1/d2-zotero` | `d2-zotero` |
| D3 | `stage1/d3-security` | `d3-security` |
| D4 | `stage1/d4-resilience` | `d4-resilience` |
| D5 | `stage1/d5-frontend` | `d5-frontend` |

- 所有 worktree 初始指向 `stage1-implementation` 的契约提交（波次0 提交后由 A 快进同步）。
- 已存在一个 C 组早期工作树 `.stage1_work_C`（分支 `feat/stage1-c-parsing-vision`，停在 `6674a13`，干净）——**不是规范分支**，已在所有权表注明，C 组改用 `c1-parser`/`c2-vision`。
- 协调目录：`D:/新建文件夹/docwise-web项目/.stage1_coord/`（已有 B 组提案 `B_to_A_20261224.md`）；本波 A 将写 `A_to_B_20261224.md`、`A_to_all_20261224.md`、`agent_slots.md`。

## 5. 阶段0证据与冻结区（阶段1不得触碰）

- `docs/stage0/` 13 个文件受控；`evals/stage0/`、`experiments/stage0/` 为阶段0证据。
- `engine/`（含 BabelDOC / PDFMathTranslate）与 `backend/scripts/ocr_blocks.py`、`backend/scripts/translate_blocks.py` 冻结。
- 未提交改动两文件受保护（见 §1）。

## 6. 风险与备注

- 阶段0 0.8 报告的 AGPL 重大风险仍待负责人单独拍板，阶段1 不处置、不声称合规。
- DeepSeek 付费调用：本波 0 次；后续批量真实调用须先审批（次数/token/目的/样本/mock 优先/预算影响）。
- 全局子 Agent 当前占用 0/4；波次1 先启 B1+B2 两个试运行。
