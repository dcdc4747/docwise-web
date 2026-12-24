# 阶段1 串表修复记录（S02-149 真实冒烟答错 → 修复）

- 日期：2026-12-25
- 触发：真实 DeepSeek 单条冒烟（S02-149，D3 Table E.5）答成同页 Table E.7 的值（1.528/3.562，正确 1.193/4.503），引用 `p21_b152 + p21_b9003`。
- 负责人指令：立刻修串表问题（表题/表体绑定、存量补绑定、检索按表号筛选、答案后引用校验、同类题离线复核、全量回归、推送）。

## 1. 修复内容

### 1.1 B1 回填块绑定表题/表号/表头

- `backend/app/services/evidence_coverage.py`：
  - 新增 `parse_table_caption`（识别 `Table E.5` / `Tab. 2` / `表 1`）、`looks_like_table_body`（≥3 个独立数字，排除 `3.3/6.2` 比值）、`table_header_of`、`compute_page_table_bindings`（同页表体绑定最近表题：优先上方、其次下方，距离 ≤750pt）。
  - 回填块 `layout` 追加：`table_id`（如 `E.5`）、`table_label`（`Table E.5`）、`table_caption`、`table_caption_block_id`（已有表题块 id，如 `p21_b152`）、`table_header`（如 `Size Ionization 3.3/6.2 … 11.3/17`）。
  - 新增 `bind_existing_backfill_blocks` / `unbind_backfill_tables`；只改回填块 `layout` 的 `table_*` 键，不动已有块、不改 `text/translated/status`。
- 新增脚本 `backend/scripts/bind_backfill_tables.py`：默认 dry-run、`--apply`（写前 `VACUUM INTO` 备份）、`--rollback`、`--task-id`、`--db-url`、`--backup-dir`；幂等。

### 1.2 存量 2607 回填块补绑定

- 备份：`.stage1_state/backups/docwise-20261225-034006.db`（首次 apply 前自动备份）；后续表头优化再次备份 `docwise-20261225-034416.db`。
- 结果：扫描 **2607** 个回填块；**34 个表体块完成绑定**（task 49/50 各 17 个，含 Table A.1、E.1–E.8、E.10–E.15 等）；其余 2573 块为正文/公式/无表题块，不强行猜测绑定（`no_binding=2573`）。
- 幂等：二次 `--apply` → **bound=0 / unchanged=34**。
- 示例（task 50）：
  - `p21_b9001` → `table_id=E.5`, `table_caption_block_id=p21_b152`, `table_header=Size Ionization 3.3/6.2 6.2/7.7 7.7/8.6 8.6/11.3 11.3/17`
  - `p21_b9002` → E.6；`p21_b9003` → E.7；`p21_b9004` → E.8

### 1.3 检索/重排按问题表号筛选

- `backend/app/services/retrieval.py`：
  - 从问题抽取表号（`requested_table_ids`：`Table E.5` / `Tab. 2` / `表 1`）。
  - 若任务内存在匹配 `layout.table_id` 的块：过滤掉其他表的表体/表题（非表格块保留），目标表题+表体强制加入候选并排在最终上下文最前；重排文本前置 `[Table E.5 表体] 表题: … 表头: …`。
  - 未提表号或无绑定元数据时行为不变（不回归普通检索）。

### 1.4 上下文标注与答案后引用校验

- `backend/app/routers/ask.py`：
  - 表体块在上下文中标注 `【Table E.5 表体】 表题: … 表头: …`（全量/FTS/混合路径统一）。
  - 回答后校验：问题点名表号时，检查引用块的表号与表体：
    - `table_match`：引用了目标表体 → 正常返回；
    - `table_unverified`：未引用目标表体（仅表题等）→ 答案末尾追加「表格归属未核验」；
    - `table_mismatch`：引用了其他表表体 → **答案替换为「引用校验未通过…」、`source_block_ids=[]`**，不静默给出串表答案。
  - 响应追加可选 `verification: {status, requested_tables, cited_tables, matched_body_tables}`（只追加字段；未提表号不出现）。

## 2. 离线复核（同类表格题，免费模型，0 DeepSeek 调用）

- 脚本/结果：`D:/新建文件夹/docwise-web项目/.stage1_state/out/table_recheck_d3.json`
- 范围：D3 全部 T4 表格题 **26 题**（S02-009 + S02-010 + S02-148…S02-171），走集成后生产 `retrieve()`（hybrid_rerank，免费 bge-m3 + bge-reranker-v2-m3）。
- 结果：
  - 目标表体进入 **top2：26/26**（表题+表体固定前 2）
  - 其他表表体混入：**0 条**（串表污染 0）
  - 降级/失败：**0**
  - 耗时：21.4s（26 题）
- 说明：离线复核验证检索与表号筛选；不调用 DeepSeek 批量（按负责人要求，若需再真问一条需先报数批准）。

## 3. 测试

- 新增 `backend/tests/test_table_binding.py`（6 用例）：
  - 表题/表体绑定（E.5/E.6、普通正文不绑）；
  - 存量绑定幂等 + 解绑保留 `source`；
  - 检索按表号过滤（即使 E.6 重排分更高也不进结果，目标表体/表题在 top2，重排文本含 `[Table E.5 表体]`）；
  - 不提表号行为不变；
  - 答案后校验：`table_mismatch` 拒答清引用、`table_match` 正常、`table_unverified` 标注；上下文含 `【Table E.5 表体】` 与表头。
- 全量回归（集成后主仓）：见 `acceptance.md` §15 / 汇报。

## 4. 回滚

- 绑定回滚：`python scripts/bind_backfill_tables.py --rollback [--task-id 50]`（只移除回填块 `table_*` 键，保留 `source/bbox`；写前自动备份）。
- 代码回滚：`git revert <本修复提交>`；无数据库 schema 变更。
- 数据备份：`.stage1_state/backups/docwise-20261225-034006.db` / `docwise-20261225-034416.db`。
