# 阶段 1 · B1 task_blocks 证据覆盖修复（交付文档）

- 分支：`stage1/b1-evidence-coverage`（worktree `.stage1_worktrees/b1-evidence`）
- 基线：`e671667`（契约 v1.1）
- 范围：只新增/修改所有权表允许的 7 个文件；零 schema 变更；不触碰翻译引擎、阶段 0 证据与主仓 `backend/data/docwise.db`。
- 开关：`DOCWISE_STAGE1_EVIDENCE_BACKFILL`（默认 `false`）。

## 1. 完成情况

| 项 | 状态 | 说明 |
|---|---|---|
| `backend/app/services/evidence_coverage.py` | 完成 | `diagnose_coverage` / `build_backfill_blocks` / `plan_backfill` / `apply_backfill_blocks` / `rollback_backfill_blocks`；可注入抽取器、可降级 |
| `backend/scripts/backfill_evidence_blocks.py` | 完成 | 默认 dry-run；`--apply` / `--rollback` / `--task-id` / `--db-url`；写库前 `VACUUM INTO` 备份并打印路径 |
| `backend/app/worker.py`（仅 `_persist_result`） | 完成 | 开关打开时新任务落库后自动回填；失败只记日志；关闭时零额外查询 |
| `backend/app/routers/tasks.py`（仅 `_serialize_block` 段及调用点） | 完成 | 块对象追加 `source` / `evidence_status`，既有字段不变 |
| `backend/tests/test_evidence_coverage.py` | 完成 | 11 个单元 + 2 个真实 PDF/DB 副本集成（共 13 个用例） |
| 指标对比与报告 | 完成 | 见 §4/§5 |

### 1.1 回填源与抽取器

- 回填源：`tasks.original_path` 指向的源 PDF 文字层；扫描件（`tasks.text_source == "ocr"`）不回填；非 `completed` 任务（failed / cancelled / pending 等）也不回填，避免把没跑完的任务伪装成有内容。
- 抽取口径与 `backend/scripts/extract_blocks.py::_page_blocks` 一致（只读 import / 子进程复用同一函数）：每页块顺序 = PyMuPDF `page.get_text("dict")` 的 blocks 顺序。
- 后端 venv 没有 PyMuPDF 时的降级顺序：
  1. 本进程 `import fitz` 可用 → 直接调用 `_page_blocks`；
  2. 否则用引擎 Python（`settings.docwise_engine_python` 或 `<repo>/engine/.venv`）起只读子进程抽取 JSON；
  3. 仍不可用 → 返回 `reason="extractor-unavailable"` / `"extraction-failed"` 与脱敏后的中文 `error`，不抛未捕获异常。
- 源 PDF 不存在/不可读 → `reason="source-pdf-missing"`，不编造块。

### 1.2 覆盖判定（宁可少补不可错配）

规范化：NFKC、小写折叠、空白折叠（含零宽/软连字符）；比较时再去除全部空白与 `- – — − _`。与同页已有块的 `text` / `translated` 比较，满足任一条即视为已覆盖：

1. 源块扁平串被某个已有块包含；
2. 已有块是源块子串且覆盖源块 ≥80% 长度（切段略不同但内容已在）；
3. 与已有块相似度 ≥0.88 **且数字 token 完全一致**（防止 `Table E.5` / `E.6` 只差编号/数值被误判已覆盖）；
4. 源块被同页已有块拼接文本包含；
5. 源块词元（英文词/数字/CJK 二元组）≥90% 已出现在同页已有块中 **且数字 token 已全部出现**（容忍引擎切段碎片化，同时不放过表体数值行）。

### 1.3 页眉/页脚过滤规则

只作用于页面上下边缘区（`y1 <= 10% page_h` 或 `y0 >= 88% page_h`）：

- 纯页码（`12` / `Page 3 of 17` / `Article number, page 22 of 24` / `- 3 -` / 罗马数字 / `第 N 页`）过滤；
- 常见运行页眉/页脚戳记（`manuscript no.` / `A&A proofs` / `Astronomy & Astrophysics` / `preprint` / `ISSN` / `Publication date` / `Vol. x, No. y`）过滤；
- 数字归一化后的模式（如 `8•Xu et al.` → `#•xu et al.`）在 ≥2 个页面边缘区重复出现 → 过滤；
- `arXiv:xxxx.xxxxx` 水印戳记不论位置过滤；
- 无任何字母/数字/CJK 的碎片（`......`、私用区/替换符乱码）过滤。

正文中的表格/图注/数值行（即使含纯数字或重复）不会被边缘规则过滤。

### 1.4 回填块形状

- 编号：`p{page_index}_b{9000 + seq}`（`page_index` 从 0 起，`seq` 从 1 起、按页内源块阅读顺序递增；保留段 `b9000+`）。同一页编号基于“非回填已有块”的覆盖结果计算，因此部分回填/二次执行编号稳定。
- `layout`：保留 `extract_blocks` 的 `unit_h / bold / x0 / y0 / x1 / y1 / page_h`（能拿到多少给多少），追加 `source: "text-layer-backfill"`、`page`（人读页码 1 起）、`bbox: [x0,y0,x1,y1]`（坐标齐全时）。`row_range` 暂不添加：仅凭文字层块无法可靠判断表格行号，避免编造。
- `translated = None`（不调付费模型）、`status = success`（现有 `BlockState` 默认）、`error = None`。
- 不改已有块的 `block_id / text / translated / status / layout`；插入触发 `task_blocks_fts` 触发器自动索引，不手动改 FTS 表。

### 1.5 API 字段（契约 §1.4）

`_serialize_block(block, task)` 追加：

- `source`：`layout.source` 存在优先；否则 `task.text_source == "ocr"` → `"ocr"`；否则 `is_native_pair(source_lang, target_lang)` → `"text-layer"`；否则 `"engine"`。
- `evidence_status`：`source == "ocr"` → `"ocr_unverified"`；其余 → `"unverified"`（未核验文本不标 `verified_*`）。

既有字段 `block_id/text/status/translated/error/layout` 保持不变。

## 2. 新增/修改接口

- 新服务模块 `app.services.evidence_coverage`：
  - `diagnose_coverage(task_id, *, db, extractor=None) -> CoverageReport`
  - `build_backfill_blocks(task_id, *, db, extractor=None) -> list[BackfillBlock]`
  - 辅助（脚本/worker 复用）：`plan_backfill`、`apply_backfill_blocks`、`rollback_backfill_blocks`、`extract_source_blocks`、`filter_source_blocks`、`is_covered`
- `CoverageReport.to_dict()` 形状：契约 §2.2 字段 + `error`（失败原因，可空）+ `filtered_blocks`（被页眉/页脚/碎片规则过滤数）。
- `BackfillBlock.to_dict()`：`{"block_id","text","page","layout","reason"}`。
- 新脚本 `scripts/backfill_evidence_blocks.py`（不新增 HTTP 端点，契约闸保持 86/86）。
- `GET /api/tasks/{id}` 的 `blocks[]` 追加 `source` / `evidence_status`（只追加）。

## 3. 数据迁移 / 重建与回滚

**零 schema 变更**：不改 `models.py` / `db.py` / `main.py`；只追加 `task_blocks` 行。

命令（在 `backend/` 下，后端 venv 即可；PyMuPDF 走引擎 Python 子进程；可用 `DOCWISE_ENGINE_PYTHON` 指定引擎解释器）：

```bash
# dry-run（默认；只诊断，不写库）
python scripts/backfill_evidence_blocks.py
python scripts/backfill_evidence_blocks.py --task-id 50
# 真正写入（写前自动 VACUUM INTO 备份并打印备份路径；幂等）
python scripts/backfill_evidence_blocks.py --apply
python scripts/backfill_evidence_blocks.py --apply --task-id 50,56
# 在 DB 副本上验证（不碰主库）
python scripts/backfill_evidence_blocks.py --db-url sqlite:///D:/tmp/copy.db --task-id 50 --apply
# 回滚（只删 layout.source == "text-layer-backfill" 的块，不碰原有块；写前同样备份）
python scripts/backfill_evidence_blocks.py --rollback
python scripts/backfill_evidence_blocks.py --rollback --task-id 50
```

- 输出最终一行 JSON：`{"scanned","missing","inserted","skipped","rolled_back","dry_run","mode","backup","errors"}`。
- 备份口径与 `backup_db.py` 一致（`VACUUM INTO` + `PRAGMA integrity_check`）；`--db-url` 时默认备份到副本同目录 `backups/`。
- 回滚方案：① 脚本 `--rollback` 按任务/全库清除回填块；② 关闭 `DOCWISE_STAGE1_EVIDENCE_BACKFILL` 恢复现网行为；③ 代码 revert。
- 本次所有验证只在仓库外临时 DB 副本（`.stage1_worktrees/_b1_scratch/metrics/copy.db`）上进行，**未修改主仓 `backend/data/docwise.db`**。

## 4. 指标对比（0.6b 同口径）

方法：复用 `experiments/stage0/06b_parser/compare_metrics.py` 的规则函数，在只读复制的主仓 DB 副本上按 0.6b 的 15 页 / 100 题（96 条有锚点，其中 77 条有本地任务）重算 `baseline_task_blocks` 口径（`COALESCE(translated, text)`，按 `p{page-1}_b*` 过滤）。修复前数值与 0.6b 报告完全一致（num 0.1018 / token 0.2751 / row 0.2576 / row_complete 0.2545），证明口径对齐。

### 4.1 全样本（有锚点题 77 条；D5/D7 无本地任务仍记 na）

| 指标 | 修复前 | 修复后 | 变化 |
|---|---|---|---|
| num_recall | 23/226 = **0.1018** | 226/226 = **1.0000** | +0.8982 |
| token_recall | 186/676 = **0.2751** | 529/676 = **0.7825** | +0.5074 |
| symbol_recall | 0/34 = **0.0000** | 27/34 = **0.7941** | +0.7941 |
| row_coverage | **0.2576** | **0.9927** | +0.7351 |
| row_complete_rate | **0.2545** | **0.9636** | +0.7091 |
| table_num_recall | null（无表格结构） | null | 不变（本模块不做表格结构解析） |

### 4.2 按用途（有锚点题；num / token / row_coverage / row_complete）

| 用途 | 有锚点题 | num_recall | token_recall | row_coverage | row_complete |
|---|---|---|---|---|---|
| table-heavy | 27 | 0.0074 → **1.0000** | 0.0153 → **0.9796** | 0.0062 → **0.9938** | 0.0 → **0.9630** |
| table | 13 | 0.0 → **1.0000** | 0.0 → **0.8600** | 0.0 → **0.9804** | 0.0 → **0.9167** |
| formula+chart | 7 | 1.0 → 1.0 | 0.3725 → **1.0000** | 1.0 → 1.0 | 1.0 → 1.0 |
| plain | 4 | 1.0 → 1.0 | 0.2097 → **0.6129** | 1.0 → 1.0 | 1.0 → 1.0 |
| figure | 3 | 0.0 → **1.0000** | 0.1250 → **0.6250** | 0.0 → **1.0000** | 0.0 → **1.0000** |
| formula | 7 | null → null | 0.0 → 0.1875 | null → null | null → null |
| scan | 16 | 1.0 → 1.0 | 0.6340 → 0.6340 | 1.0 → 1.0 | 1.0 → 1.0 |

### 4.3 关键页修复前后（blocks / 字符数 / num / token / row）

| 页 | 用途 | 块数 | 字符数（COALESCE） | num_recall | token_recall | row_coverage |
|---|---|---|---|---|---|---|
| D3_p22（task 50 p22） | table-heavy | 4 → 8 | 111 → 1889 | 0.0074 → 1.0 | 0.0153 → 0.9796 | 0.0062 → 0.9938 |
| D3_p13（task 50 p13） | table | 2 → 4 | 31 → 4790 | 0.0 → 1.0 | 0.0 → 1.0 | 0.0 → 1.0 |
| D4_p8（task 56 p8） | table | 12 → 19 | 1396 → 2595 | 0.0 → 1.0 | 0.0 → 0.8462 | 0.0 → 0.9765 |
| D4_p1（task 56 p1） | figure | 12 → 25 | 1329 → 2266 | 0.0 → 1.0 | 0.125 → 0.625 | 0.0 → 1.0 |
| D3_p9（task 50 p9） | formula+chart | 8 → 34 | 1906 → 4108 | 1.0 → 1.0 | 0.3725 → 1.0 | 1.0 → 1.0 |
| D9_p1（task 34） | scan | 13 → 13 | 373 → 373 | 1.0 → 1.0 | 0.3008 → 0.3008 | 1.0 → 1.0 |
| D10_p3（task 33） | scan | 10 → 10 | 604 → 604 | null → null | 1.0 → 1.0 | null → null |

D5/D7 四个页样本（D5_p5 / D5_p3 / D5_p6 / D7_p3）本地无对应任务，仍为 `na`，未计入 77 条口径。

### 4.4 全库受影响统计（临时 DB 副本）

- 扫描任务：55 个有 `original_path` 的任务（48 completed / 5 failed / 2 cancelled）。
- 跳过：7 个非 completed 任务（1、10、30、47、53、54、55）；3 个 OCR 任务（33、34、35）；1 个 completed 但文字层无块的 task 29（`no-text-layer`）；其余 completed 文字层任务已覆盖或 0 缺失。
- 实际回填：**15 个任务**（31、36、37、39、40、41、42、43、46、48、49、50、51、52、56）、**187 个任务-页**、**2607 块**、**280,778 字符**。
- 全库块数：4482 → 7089；`task_blocks.text` 总字符：1,070,792 → 1,351,570；已有块 `translated` 字符数零变化（只追加，不改旧块）。

| 任务 | 修复前块数 | 回填块数 | 修复后块数 | text 字符数 | 关键数字覆盖（p21 / p7 页内） |
|---|---|---|---|---|---|
| 50（D3） | 163 | 179 | 342 | 80,229 → 120,655 | p21：`1.771`/`0.374`/`4.314`/`2.594` 修复前全无 → 修复后全部可检索 |
| 56（D4） | 108 | 75 | 183 | 52,096 → 57,692 | p7：`91.73`/`26.94`/`23.38`/`15.84` 修复前全无 → 修复后全部可检索 |

task 50 p21 原 4 个表题块（`p21_b152..155`）的 `block_id/text/translated/status/layout` 在回填/回滚前后逐字段不变；新增 4 块 `p21_b9001..9004` 为 4 张表的表体数值行，`translated=null`。task 56 p7 新增 `p7_b9001..9007` 为 Table 1/2/3 表头与表体数值行。FTS 触发器自动索引：`task_blocks_fts MATCH '"1.771"'` 命中 `p21_b9001`（无需手动改 FTS 表）。

## 5. 失败样例与未覆盖原因

1. **D5 / D7 无本地任务**：D5_p5 / D5_p3 / D5_p6 / D7_p3 在库中没有对应任务，无法回填；0.6b 中仍为 `na`（77/96 口径不变）。
2. **扫描件不回填**：task 33/34/35（D9/D10 等）`text_source="ocr"`，按契约不做文字层回填；扫描页指标保持原值（D9_p1 token 0.3008）。
3. **非 completed 任务不回填**：task 1/10/30/47/53/54/55（failed/cancelled）跳过；其中 task 53（`fake.pdf` 非 PDF）、54（`empty.pdf` 空文件）即使强制抽取也会诚实失败。
4. **公式与图内文字**：PyMuPDF 文字层本身对数学符号存在丢字/乱码（如 `e𝑂(𝒎𝒏log 𝜿`、`(cid:xx)` 控制符），且图片内文字不在文字层；因此 formula 类 token_recall 仅 0.0 → 0.1875，figure 类 token 0.125 → 0.625。回填只能恢复“文字层里真实存在”的字符，不能替代 OCR/视觉补读或结构化公式解析。
5. **0.6b 口径的残余 token 缺口**：剩余未命中词主要出现在“已有块带中文译文”的页上——0.6b `baseline_task_blocks` 口径取 `COALESCE(translated, text)`，中文译文不包含英文原词（例如 task 50 p2 的 `carbonaceous` 仍在已有块 `text` 列里）；以及 task 56 p8 部分正文英文词同理。这不是回填缺失，而是评测口径取译文所致。
6. **旧任务切段差异**：task 36/40/42 等公式密集文献的旧引擎产物丢符号/切段碎片化，回填会补充较多公式/图注/正文块（如 task 40 补 314 块），其中部分与已有 prose 语义重叠但恢复了丢失的符号与数字；属于“源文字层存在但 task_blocks 缺失”的诚实回填，验收时可按任务分批启用或 `--rollback`。
7. **抽取耗时**：图密集 PDF 的 `get_text("dict")` 较慢（实测 task 56 全篇约 23s，其中 p10 约 13.8s、p11 约 5s；task 50 全篇约 2.3s）。脚本按任务串行可接受；worker 自动回填在开关打开时同步执行，会占用 worker 串行时间，默认开关关闭不影响现网。

## 6. 已知限制与后续建议

- `row_range` 未落（无法仅凭文字层块可靠判断表格行号）；表格结构/单元格级解析留给 C1/C2。
- 本模块不翻译回填块（`translated=null`），不调用任何付费模型；问答上下文对回填块使用原文 `text`。
- `evidence_status` 仅按默认规则推导（回填/文字层/引擎 → `unverified`，OCR → `ocr_unverified`），未做人工核验升级。
- 全库回填建议先 dry-run 看 `missing` 分布，再按任务 `--apply`；主库写入前脚本会自动 `VACUUM INTO` 备份并打印路径。
- 回滚：`python scripts/backfill_evidence_blocks.py --rollback [--task-id ...]` 只删除 `layout.source == "text-layer-backfill"` 的块；已有块零改动。

## 7. 测试与验证

在 worktree `backend/` 下使用主仓后端 venv：

```bash
cd D:/新建文件夹/docwise-web项目/.stage1_worktrees/b1-evidence/backend
<主仓>/backend/.venv/Scripts/python.exe -m ruff check .
<主仓>/backend/.venv/Scripts/python.exe -m pytest -q tests/test_evidence_coverage.py
<主仓>/backend/.venv/Scripts/python.exe -m pytest -q
<主仓>/backend/.venv/Scripts/python.exe scripts/check_contract.py
```

结果摘要（真实输出）：

- `ruff check .`：`All checks passed!`
- `pytest -q tests/test_evidence_coverage.py`：`13 passed`（单元 11 + 真实 PDF/DB 副本集成 2；耗时约 27s）
- 相关回归（`test_task_detail.py test_upload.py test_ask.py test_blocktypes.py test_ocr_blocks.py test_engine.py test_async_task.py`）：`95 passed`
- 全量 `pytest -q`：`768 passed, 2 warnings`
- `scripts/check_contract.py`：`契约闸：通过`（锚点 86 个 = 声明 86 个，未新增端点）

集成测试断言覆盖：task 50 p22 补 4 个表体块（含 `1.771`）、原 4 个表题块逐字段不变、二次 apply 0 新增、rollback 后恢复原状、FTS 命中 `1.771`；脚本 CLI dry-run / apply / 二次 apply / rollback / 再 dry-run 计数与备份文件校验。
