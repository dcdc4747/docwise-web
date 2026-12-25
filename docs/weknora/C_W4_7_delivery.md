# C-W4.7 交付单（解析缺失逐题分类 + 公式保真 + 文字表格结构，2026-12-26）

- 分支：`refactor/weknora-parser`（worktree `.weknora_worktrees/parser`）
- 基线：`01b5504`（= `refactor/weknora-agent-integration` @ `01b5504`，候选代码 `be72a7e`；`git fetch + merge --ff-only` 成功）
- 交付内容：49 题逐题源页分类审计（`docs/weknora/C_W4_7_parse_loss_audit.md`）+ PyMuPDF 公式保真（span→LaTeX）+ 无框线文字表格重建 + 6 个新用例
- 外部调用：**DeepSeek 0**；**glm-4v-flash 12 张**（≤20 上限，计数见 §4）；免费 bge/rerank 0；子 Agent 0（≤1 只读配额未用满）
- 未合并 `main`、未迁主库、未切默认开关、未改 `engine/**` 与翻译 OCR、未动受保护两文件、未改 B/D/A 独占文件、未泄漏 Key

## 1. 49 题逐题分类结论（详见 `docs/weknora/C_W4_7_parse_loss_audit.md`）

| 归类 | 题数 | 占比 | 关键证据 |
|---|---|---|---|
| 原生文本可提取但 parser 丢失 | **39** | 79.6% | PyMuPDF 原生 `get_text` 已含公式/表值/图内矢量文字；旧语料 `w4-v2-rebuild`（旧 `task_blocks`）剥离数学符号、表体、图内文字 |
| 字符公式损坏 | **2** | 4.1% | S02-020 下标 `P_l/P_v` 字体映射成 `𝑃!/𝑃"`；S02-139 万方 PDF 原生文字层乱码（`鼢rm`/`七黼`/`惫`） |
| 图表仅图像 | **2** | 4.1% | S02-188（D1 p8 图 5/6 轴标签与颜色）、S02-212（D11 p3 人物照片；图注文字已在语料，缺图号关联） |
| 表格切割 | **0** | 0% | D4 三张表是**表体整块丢失**（只剩表题），不是切割 |
| 扫描无文本 | **6** | 12.2% | S02-273/274/278/279/280/281（D9/D10 原生文字层 0 字符，OCR 误识/截断，答案在原图） |
| 源文档无答案 | **0** | 0% | S02-042/199 的图表数值实测在 D4 p1 原生文字层（`Albedo PSNR Best: 23.4 dB` 等） |

**根因定位**：39 题不是"源文档缺内容"，而是旧语料重建走了旧 `task_blocks`（公式/表体/图内文字被剥）；当前新 PyMuPDF 通道 `extract_blocks._page_blocks` 实测保留公式与表值（D1 p2 得 `EJK = J(J+1)+(A/B−1)K2`、`τ := Bt/ℏ`；D4 p8 得 26.94/15.25 等）。**最大杠杆是让语料重建走新 parser，而不是继续补视觉**。

## 2. 代码改动（C 授权文件）

### 2.1 `backend/app/services/structured_parser.py`
1. **PyMuPDF runner 保留 span 级信息**：新增 `block_spans(pg)`，每块附 `spans`（`text/font/size/flags/bbox/origin_y`）；`--tables 1` 时附页级 `words`（x0,y0,x1,y1,text）。
2. **公式保真**（`_detect_formula_item` / `_spans_to_latex` / `_math_text`）：
   - 数学字体识别（CMMI/CMSY/CMEX/MSBM/STIX/Symbol/CambriaMath/LMMath 等）+ 数学字符占比判定块级公式；正文段落（少量行内公式）不转；
   - `_spans_to_latex` 按字号（≤0.85×基准）与 `origin_y` 基线还原 `^{}`/`_{}`；希腊字母（τ κ Φ Ω ϵ ℓ ℏ 等）与运算符（`−`→`-`、`×`→`\times`、`≥`→`\ge`、`≡`→`\equiv`、`∥`→`\|` 等）映射；NFKC 归一数学字母；剥离 `\x00/\x01` 控制符；
   - 输出 `formulas[] = {block_id, latex, text(原文), bbox, quality}`；原文、LaTeX、页码（page）、位置（bbox）同时保留；公式块不再重复进 `blocks`。
3. **无框线文字表格重建**（`_reconstruct_text_tables` / `_raw_table_usable`）：
   - `find_tables()` lines 策略结果退化（如 D4 2 行×26 列重复填充、单行表）时丢弃；用 `words` 按 y 聚行、x 间隙切格、按列 x 中心对齐、按"出现在 ≥2 数据行的数字列"确定表格 x 范围并排除邻栏正文；
   - 表头行后挂（表格上方紧邻短标签行）+ 稀疏多级表头行补值；交现有 `normalize_table_grid` 处理合并/重复表头/质量；
   - `detect_table_header_rows` 支持连续多行表头（原先要求第二行即有数字，导致 3 行表头不识别）。
4. **实测（真实 D4 p8 / D1 p2，只读）**：
   - D4 p8 Table 1：`7 数据行 × 14 列`，表头 3 行（PSNR/SSIM/LPIPS/Runtime 分层补齐），Ours 行 `23.38 / 28.86 / 20.68 / 26.94 / ... / 5.4(10.4)` 完整；Table 3：`5 行 × 4 列`，表头 1 行 + A6 `24.43`、Ours `26.46` 完整；**Table 2 未重建（限制）**；
   - D1 p2：识别 8 个块级公式（含 `\langle\zeta\rangle(\tau) \equiv ...`、`\Gamma = ...` 等）；部分公式因 `_page_blocks` 按块切分而碎片化，LaTeX 为字体/基线启发式（限制）。

### 2.2 `backend/app/decouple/parsers/stage1_adapter.py`
- 公式块 `text` 优先用 `rf["text"]`（原文），`latex` 单独保留；旧 payload（无 `text`）回退 `latex`，向后兼容。

## 3. 测试

- 新增 `backend/tests/test_weknora_c_w4_7_formula_table.py`（6 用例）：
  1. `_math_text`：数学斜体字母归一、负号/希腊字母/上标字符、控制符剥离；
  2. `_spans_to_latex`：上下标（字号+基线）与 `\tau`/`:=` 保留；
  3. `_normalize_pymupdf` + `build_artifact_from_stage1`：公式节点同时保留 raw text、LaTeX、bbox、page，正文块不受影响；
  4. `_raw_table_usable`：拒绝退化 lines 网格、接受正常表；
  5. `_reconstruct_text_tables`：3 列×3 行文字表重建 + 邻栏正文排除；
  6. `detect_table_header_rows`：多行表头识别。
- C 相关回归（W4.7 新测试 + structured_parser + parser*/evidence*/w4_*）：**247 passed**（真实输出，`--basetemp` 工作区临时目录）；
- `ruff check .`：`All checks passed!`；
- 全量后端：**1632 passed**（基线 1626 + 新增 6）。

## 4. GLM 视觉定向补读（计数）

- 调用 **12 张问题相关页**（≤20 上限）：D1 p7/p3/p8、D3 p9/p4、D4 p1、D5 p3、D11 p3、D10 p1/p7/p8、D9 p1；模型固定 `glm-4v-flash`；经 `vision_read.read_region_for_document`（不改库、不写 Task/TaskBlock），全部 `status=ok`（12/12）。
- **限制（如实）**：审计脚本读取了错误的返回字段（`answer` 应为 `text`），12 次调用的文本未落盘；为遵守"≤20 张"上限未重调，因此只记录调用量与状态，不引用其内容做结论；分类结论全部来自源 PDF 原生文字层与旧语料对照。后续若需要把视觉结果纳入证据，应按 `text/evidence_status` 字段重跑并计入新配额。
- DeepSeek 调用 0；免费 bge/rerank 0。

## 5. 全量后端测试

- 命令：`python -m pytest -q --basetemp=<workspace>/.tmp_pytest_c_w47_full`
- 结果：**1632 passed, 2 warnings in 257.38s**（基线 1626 + 新增 6；EXIT=0）

## 6. 限制与未完成边界

1. **语料重建未执行**：39/49 题的正解依赖"用新 PyMuPDF 通道重抽旧语料"（`w4-v2-rebuild` 仍是旧 `task_blocks`）；C 不改主库/不迁数据，需 A 立项重跑评测副本或下一轮重建。
2. **公式 LaTeX 为启发式**：`_page_blocks` 会把同一公式拆成多个块，个别公式 LaTeX 碎片化；希腊字母/负号/上下标映射覆盖常见符号，复杂排版（矩阵、分式、根号结构）未还原；行内公式保留原文（unicode 数学字符），不强行包 `$...$`。
3. **无框线表格**：D4 Table 1 / Table 3 已重建，Table 2 未重建；多级表头用补值展开（如 `PSNR↑` 重复到跨列），非真正合并单元格；跨页续表沿用既有 `link_continued_tables`，本波未新增跨页文字表合并规则。
4. **字符损坏（2 题）**：D5 下标字体映射（`P!/P"`）、D7 万方 PDF 乱码，需字体编码映射表或视觉补读，本波未硬修（避免编造映射）。
5. **扫描件 6 题**：属 T8 图文冲突，答案在原图，不应由 parser 猜测；需视觉/人工核对。
6. **未改**：`parsers/base.py` 协议、共享文件、`routers/**`、`worker.py`、前端、B/D 文件、`engine/**`、翻译 OCR、默认开关、主库；未新增共享字段（`Evidence.evidence_type` 等仍待 A 裁决）。

## 7. 回退

- 本卡代码改动集中在 `structured_parser.py`（PyMuPDF runner span/words、公式函数、文字表格重建、多行表头）与 `stage1_adapter.py`（公式原文/LaTeX 透传），可整体 `git revert <实现提交>` 回退；无 schema/迁移/开关变化；新测试随提交移除。
