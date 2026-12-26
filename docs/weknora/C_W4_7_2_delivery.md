# C-W4.7-2 交付单（表题/表号识别与同页多表绑定，2026-12-26）

- 分支：`refactor/weknora-parser`（worktree `.weknora_worktrees/parser`）
- 基线：`2c3363d`（`origin/refactor/weknora-agent-integration`，`git fetch + merge --ff-only` 成功；未合并集成分支，等 A 核验）
- 目标：修 A 实测缺口——D4 `Table 1.`/`Table 3.` 点号表题不识别、D3 E.5–E.8 表题块为 `body` 且同页多表未绑定，导致 `table_number`/`caption` 大面积为 None、串表口径不可验证
- 外部调用：**DeepSeek 0、GLM 0、BGE/rerank 0**；子 Agent 0
- 未合并 `main`、未迁主库、未切默认开关、未重建语料副本（由 A 做）、未改共享字段/`parsers/base.py`/`routers`/`worker`/前端/B/D/`engine/**`/翻译 OCR/受保护两文件

## 1. 改动文件

- `backend/app/decouple/parsers/table_extractor.py`
- `backend/app/decouple/parsers/stage1_adapter.py`
- `backend/tests/test_weknora_c_w4_7_2_table_caption.py`（新增 6 用例）

## 2. 识别与绑定策略（通用，无单文档特判）

### 2.1 表题变体识别（`parse_table_caption_info` / `looks_like_table_caption`）
- 正则修正：表号后允许点号（`Table 1.` / `Table E.5.`），同时不破坏小数/多级编号（`Table 1.5` 仍识别为 `1.5`，`Table 1.5.2` 拒绝）；
- 覆盖：`Table 1.`、`Table 1:`、`Table A.1`、`Table E.5`、`Tab. 3`、`TABLE 1`、`表1 实验`、`表 1：实验`、`表A.1`、续表/`(continued)` 等；
- 误判防护 `_caption_rest_ok`：表号后的剩余文本若以句末虚词/动词开头（`Table 1 shows…`、`Table 2 presents…`、`表 1 显示了…`、`表 2 给出了…`）或英文小写动词开头则拒绝；分隔符（`. : ： , 、 ( )`）或大写/数字/正常中文标题才接受；`from_body=True` 时限制长度 ≤260 且拒绝多行文本。

### 2.2 表题-表体绑定（`bind_table_captions`）
- **不依赖 `block_type == "caption"`**：`caption`/`body`/`paragraph` 等块只要文本通过保守表题判定即可作为表题候选；`table`/`figure`/`formula`/`code` 块排除；
- **同页**：块/表带 `page` 时要求同页；
- **同页多表逐一对应**：全局就近配对，表题在表上方（表题 y1 ≤ 表 y0）距离不放大，表题在表下方距离 ×1.15 偏置；同一表题只绑一张表、同一张表只绑一个表题；按 (有效距离, 上方优先, 原始距离) 排序贪心分配。效果：
  - 夹在两表之间的表题优先绑下方表（D3 p22 `Table E.6` 绑 E.6 表，不再被上方 E.5 表抢走）；
  - 表下方表题仍能绑到紧邻上表（既有测试场景）；
  - 无表体的表题（D4 `Table 2`）不会抢走 `Table 3` 的表题。
- **误绑防护**：正文句子（`Table 1 shows…` / `表 1 显示了…`）不升格、不绑定；图注（`Figure 1:`）不绑定；跨页/无 bbox 不猜。

### 2.3 表题升格与元数据落盘（`stage1_adapter.py`）
- `body` 块若通过 `looks_like_table_caption(..., from_body=True)` 升格为 `caption`（仅正文型块；已有 caption 保持）；因此 D3 `Table E.5: …` 等成为 caption 节点/块；
- `_build_table_drafts` 改为传全部 `blocks` 给 `bind_table_captions`（不再只传 caption 块）；
- 绑定后 `table_number`/`table_label`/`caption`/`caption_block_id` 写入表草稿与表块元数据，表题块回填 `table_key`。

## 3. 表题进入可检索内容的口径

不改表体 Markdown（保持 GFM/Table v2 纯净），通过以下三处进入检索：
1. **caption chunk**：表题块升格 caption 节点后，`ChunkerV2` 产出 `chunk_type="caption"` 的 chunk，`text` 为完整表题原文（如 `Table E.5: Neutral PAH flux ratios for log U = 3.00.`），带 `table_key`/`table_number`；
2. **表块元数据**：表 chunk 的 `table_number` / `table_key` 正确（如 `tbl:3:E.5`、`tbl:4:1`），供 `table_numbers` 过滤与串表检测；
3. **rerank 文本**：`retrieval_backend._rerank_text` 对 `table`/`table_row` 自动前置 `[Table {table_number} 表体]`；embedding 文本保持 heading_path + 表体（不改 B/A 代码）。
- 实测 D3 新语料：17 个 table chunk 中 13 个有表号（E.1–E.8、E.10–E.12、E.14–E.15）；caption chunk 15 个（含 E.5/E.7 等）；D4：2 个 table chunk（num 1/3）+ 3 个 caption chunk（Table 1/2/3）。

## 4. D3 / D4 离线复现（真实 PDF，未跑 shadow/模型）

| 文档 | 表（table_key） | 表号 | caption | caption_block_id | 说明 |
|---|---|---|---|---|---|
| D3 | `tbl:3:E.1` … `tbl:3:E.8` | E.1–E.8 | 对应 `Table E.x: …` 原文 | p20_b2…p21_b7 | 同页 4 表逐一对应（p21/p22） |
| D3 | `tbl:3:E.10`–`E.12`、`E.14`、`E.15` | E.10/E.11/E.12/E.14/E.15 | 对应表题 | p22_b3…p23_b5 | p23/p24 其余表无表题文本 |
| D3 | `tbl:3:p4:1`、`tbl:3:p9:1` | None | 空 | None | find_tables 把图内表格化区域当表；无表题，不猜 |
| D3 | `tbl:3:p23:1`、`tbl:3:p24:1` | None | 空 | None | 该页首表无对应表题文本，不猜 |
| D4 | `tbl:4:1`（7×14） | 1 | `Table 1. Quantitative comparison on 1,000 images. …` | p7_b1 | 点号表题已识别并绑定 |
| D4 | `tbl:4:3`（5×4） | 3 | `Table 3. Ablation study of the Stage III distillation process…` | p7_b8 | Table 2 无表体，未误抢 |
| D4 | （无表体） | — | `Table 2. Ablation study of the Stage II…` 仍为 caption 块 | — | Table 2 表体未重建（既有表格重建限制，本卡未改） |

## 5. 测试

- 新增 `backend/tests/test_weknora_c_w4_7_2_table_caption.py`（6 用例）：
  1. 表题变体（点号/冒号/附录 A.1/E.5/中文/续表/小数 1.5）；
  2. 正文句子/图注/多级小数拒绝；
  3. 同页 4 表 + body 表题按 y 顺序绑定（E.5–E.8）；
  4. D4 场景 Table 2 无表体时不抢 Table 3；
  5. 误绑防护（正文句子、跨页表题不绑定）；
  6. `stage1_adapter` 端到端：body 表题升格 caption、表草稿 `table_number=1`/`caption`/`table_key=tbl:4:1`、表块元数据落盘、正文不误升格。
- 解析相关回归（W4.7-2 + W4.7-1 清洗 + W4.7 公式表 + parser*/evidence*/w4_*）：**257 passed**（真实输出）；
- `ruff check .`：`All checks passed!`；
- 全量后端：**1660 passed**（基线 1654 + 新增 6）。

## 6. 全量后端测试

- 命令：`python -m pytest -q --basetemp=<workspace>/.tmp_pytest_c_w472_full`
- 结果：**1660 passed, 2 warnings in 210.88s**（基线 1654 + 新增 6；EXIT=0）

## 7. 限制

1. D4 Table 2 表体未重建（既有 borderless 表格重建限制，本卡未处理）；其表题存在但无表体可绑，保持未绑定、不伪造。
2. D3 p4/p9 的 table 对象来自 `find_tables` 对图内表格化区域的误检，无表题，`table_number=None` 属正确不猜；D3 p23/p24 首表无表题文本，同样保持 None。
3. `evidence_coverage.parse_table_caption`（共享文件）未改；caption chunk 的 `table_number` 由表题节点/表键派生（`tbl:3:E.5` → `E.5`），不依赖该共享函数。
4. 表题文本不写入表体 Markdown，而是进入 caption chunk + 表块元数据 + rerank 前缀（见 §3）；若 A 需要表 chunk 正文本身含表题，请以共享字段/契约 proposal 另议。
5. 未跑 shadow/12 题/300 题；未重建语料副本；未改默认开关与主库。

## 8. 回退

- 改动仅 `table_extractor.py`、`stage1_adapter.py` 与新增测试；可整体 `git revert <实现提交>`；无 schema/迁移/开关/共享字段变化。
