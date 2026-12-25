# C-W4.7-1 返工交付单（代理字符/控制符清洗，2026-12-26）

- 分支：`refactor/weknora-parser`（worktree `.weknora_worktrees/parser`）
- 基线：`0e2a4be`（`origin/refactor/weknora-agent-integration`，`git fetch + merge --ff-only` 成功；未合并进集成分支，等 A 核验）
- 触发：A 干跑 14/15 篇 ok，D4 p4 `extract_tables=True` 时 runner 写 JSON 报 `UnicodeEncodeError: surrogates not allowed`；另 D1 p2 公式 `text` 仍含 `\x00/\x01`（见 `docs/weknora/W4_7_corpus_rebuild_plan.md`）
- 外部调用：**DeepSeek 0、GLM 0、BGE/rerank 0**；子 Agent 0
- 未合并 `main`、未迁主库、未切默认开关、未重建语料副本、未删数据、未改 `parsers/base.py`/共享文件/`routers/**`/`worker.py`/前端/B/D/`engine/**`/翻译 OCR/`test_agent_core.py`/`style.css`、未泄漏 Key

## 1. 清洗策略（通用，非单文档特判）

新增公共函数 `structured_parser.sanitize_text` / `sanitize_value`：

1. **孤立代理字符**（U+D800–U+DFFF，无法按 UTF-8 编码）→ 替换为 `U+FFFD`（保留占位，不删除内容；源 PDF 数学字体/合并表单元把 U+1D400 数学字母截成孤立高代理时触发）。
2. **C0 控制符**（U+0000–U+001F，除 `\n` `\t` `\r` 外）与 `DEL`（U+007F）→ 删除（PDF 公式/版式标记常见 `\x00/\x01`）。
3. **有效字符原样保留**：中文、希腊字母（τ κ Φ Ω ϵ 等）、上下标/数学符号（² − × ≥ ≡）、数学斜体字母、换行/制表符均不改写。

接入点（全部 C 独占解析文件，通用覆盖所有文档/引擎）：
- `structured_parser.py` 内嵌 PyMuPDF runner：写 JSON 前对整棵输出递归清洗，并用 `json.dumps(..., ensure_ascii=False).encode("utf-8", errors="replace")` 安全落盘（双保险）；
- `structured_parser._normalize_pymupdf` / `_normalize_structured` / `_grid_text` / `_sanitize_spans`：正文块、span、公式 `text` 与 `latex`、表格单元格统一清洗；
- `parsers/stage1_adapter.py`：所有引擎（PyMuPDF/OCR/Docling/MinerU）的块 `text/markdown/latex`、表格 `caption/markdown/rows/header_rows/raw_rows`、公式 `text/latex` 在组装 ParseArtifact 前清洗；
- `parsers/markdown_v2.py`：节点 `text/markdown` 与最终 `markdown_doc` 清洗；
- `parsers/docx_parser.py`：DOCX 块 `text/markdown/caption` 在 `emit` 时清洗。

## 2. 复现与验证（真实输出）

| 项 | 修复前 | 修复后 |
|---|---|---|
| D4 p4 `extract_tables=True` | `status=error`，`pymupdf 结果不是合法 JSON`（runner 写 JSON 抛 `UnicodeEncodeError: surrogates not allowed`） | `status=ok`，1 页 / 56 blocks / 0 tables；`json.dumps` 结果 UTF-8 编码成功；清洗后含 `U+FFFD` 占位 |
| D4 整篇 11 页 `extract_tables=True` | 失败 | `status=ok`，11 页 / 208 blocks / 2 tables / 0 formulas；JSON UTF-8 编码成功（len 84365） |
| D1 p2 公式 `text` | `p1_b16` 为 `'=\x00⟨ζX⟩(τ), ⟨ζY ⟩(τ), ⟨ζZ⟩(τ)\x01,(3)'` | 8 个公式块 `text/latex` 控制符/代理字符扫描 0 命中；`p1_b16` 为 `'=⟨ζX⟩(τ), ⟨ζY ⟩(τ), ⟨ζZ⟩(τ),(3)'`，LaTeX 仍为 `\langle\zeta_{X}\rangle...` |

## 3. 测试

- 新增 `backend/tests/test_weknora_c_w4_7_1_sanitize.py`（4 用例）：
  1. `sanitize_text`：控制符删除、代理字符→`U+FFFD`、中文/希腊字母/上标/负号/换行/制表符不误伤；
  2. `sanitize_value`：dict/list 递归清洗、None 保持；
  3. `_normalize_pymupdf`：公式 `text/latex` 无 `\x00/\x01`、代理字符转 `U+FFFD`、正文块与 JSON 落盘安全；
  4. `build_artifact_from_stage1` + `markdown_v2`：块/表（含表格单元代理字符与控制符）/节点/markdown_doc 全链路无非法字符，`artifact.to_dict()` JSON UTF-8 编码成功，有效中文/希腊字母保留。
- 解析相关回归（新测试 + W4.7 公式表测试 + structured_parser + parser*/evidence*/w4_*）：**251 passed**（真实输出）；
- `ruff check .`：`All checks passed!`；
- 全量后端：**1654 passed**（基线 1650 + 新增 4）。

## 4. 全量后端测试

- 命令：`python -m pytest -q --basetemp=<workspace>/.tmp_pytest_c_w471_full`
- 结果：**1654 passed, 2 warnings in 220.10s**（基线 1650 + 新增 4；EXIT=0）

## 5. 限制

1. 孤立代理字符用 `U+FFFD` 占位，不尝试还原原数学字母（源 PDF 字体 ToUnicode 已损坏，强行猜测会造假）；原块/表内容其余文字保留。
2. `\n/\t/\r` 保留（正文/表格多行需要），其余 C0 控制符与 DEL 删除；未处理 Unicode 非字符（U+FDD0–FDEF、FFFE/FFFF）等更冷门无效码点。
3. 本次只修解析输出/JSON 落盘安全；A 的语料重建、金标重映射、shadow/12 题/300 题均不在本步执行。
4. 未新增/修改任何共享字段、契约、schema、默认开关；不需要 A 裁决字段。

## 6. 回退

- 改动集中在 `structured_parser.py`、`stage1_adapter.py`、`markdown_v2.py`、`docx_parser.py` 与新增测试文件；可整体 `git revert <实现提交>`；无 schema/迁移/开关变化。
