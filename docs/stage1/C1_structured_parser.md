# 阶段1 · C1 交付报告：Docling / MinerU 可选结构化解析（契约 §5）

- 日期：2026-12-24
- 契约：`docs/stage1/stage1_contract.md` **v1.1（冻结）** §5、§1.1–1.5、§11
- 分支：`stage1/c1-structured-parser` @ `.stage1_worktrees/c1-parser`（基线 `stage1-implementation` @ `e671667`，未合并）
- 提交：**`403336b`**（实现 + 测试）、**`ff7f9ff`**（OCR 像素坐标修正）；本报告随后的 docs 提交单独记录
- 定位：Docling / MinerU 是**可选结构化后端**；**PyMuPDF 仍是默认文本层主通道**，未整体替换，未改 `engine/`、翻译线、`worker.py`、`routers/**`、`config.py`、库表或前端。

## 1. 交付物与修改文件清单（严格按所有权表，全部新增）

| 文件 | 说明 |
|---|---|
| `backend/app/services/structured_parser.py` | 契约接口 `parse_document(pdf_path, *, engine="pymupdf", pages=None) -> dict`：开关/引擎配置、三引擎子进程适配（runner 脚本内嵌，运行时写临时目录）、统一 ParseResult、表格/公式/坐标质量检查 |
| `backend/tests/test_structured_parser.py` | 25 个单测（默认 PyMuPDF、开关、不可用/不支持/错误、Docling 映射、表格/公式质量、MinerU 归一化 bbox、失败/超时/缺模块、OCR 坐标） |
| `docs/stage1/C1_structured_parser.md` | 本报告 |

未修改：`config.py`、`models.py`、`db.py`、`main.py`、`worker.py`、`routers/**`、`engine/**`、`backend/scripts/ocr_blocks.py`、`translate_blocks.py`、`extract_blocks.py`、翻译线 BabelDOC/PDFMathTranslate、`frontend/**`、受保护文件。
（只读复用 `backend/scripts/extract_blocks.py` 的 `_page_blocks` 与 `_ocr_fallback` 口径，不改其代码。）

## 2. 接口与行为（对照契约 §5）

- 函数：`parse_document(pdf_path: str, *, engine: str = "pymupdf", pages: list[int] | None = None) -> dict`；`pages` 为 1 起人读页码。
- 返回（契约字段）：`status`、`engine`、`engine_version`、`pages[{page, blocks[{block_id,text,bbox,block_type}], tables[TableRef], formulas[]}]`、`headings[{block_id,level,text}]`、`references(null)`、`warnings[]`、`elapsed_ms`；额外追加 `schema_version`、`source{filename,sha256,selected_pages,mode,engine_elapsed_ms}`、`metrics{peak_rss_mb,pages_total}`。
- `status ∈ {ok, unavailable, unsupported, error}`：
  - `unavailable`：开关未开启、未配置/找不到解释器、引擎缺模块（如 `ModuleNotFoundError` / 离线模型代理失败）；
  - `unsupported`：未知引擎或非法 `pages`；
  - `error`：源文件不存在、子进程超时、引擎报错、全部页失败；
  - **不静默退回后声称用了 Docling**：请求 `docling` 但开关关闭/未安装 → `unavailable` + `warnings` 中文原因，调用方继续用 PyMuPDF 现网结果。
- 引擎：
  - `pymupdf`（默认，零新依赖）：文本层逐页抽取，块分级复用 `app.blocktypes.classify_blocks`（`block_type ∈ {title, heading, caption, body}`）；无文字层时沿用现有本地 OCR 兜底（`mode="ocr"`；OCR 像素坐标不冒充页内点坐标，`bbox=null`）；
  - `docling`：独立 venv 子进程，`do_ocr=False`、表格结构（TableFormer + cell matching）、公式 LaTeX、远程服务/外部插件关闭、默认离线（`HF_HUB_OFFLINE=1` / `TRANSFORMERS_OFFLINE=1`）；bbox 由左下原点翻成左上原点（PDF 点）；
  - `mineru`：独立 venv 子进程，`tier=basic`、`parse_mode=auto`、`image_analysis=False`；bbox 为 0–1 归一化坐标，由服务层用 PyMuPDF 子进程取页尺寸换算成点（缺尺寸则置空，不编坐标）。
- 表格 `TableRef`：`{task_id:null, page, table_id:"p{page-1}_t{i}", block_id, bbox, caption_block_id:null, markdown, n_rows, n_cols, rows, cells, source: engine, evidence_status:"unverified", quality:{trust, issues}}`。
  - `trust ∈ {structured_unverified, suspect}`，**永不 verified**；
  - 问题码：`empty_table / ragged_rows / header_missing_cells / missing_cells_row:r / empty_row:r / empty_column:c / single_column / duplicate_header / numeric_column_outlier:c`（数值列混入 ≥12 字符长文本）；可疑表格同时写入 `warnings`。
- 公式：`{block_id:"p{page-1}_f{i}", latex, bbox, quality:{trust,issues}}`（`empty_formula / unbalanced_braces / unbalanced_dollar / formula_too_long`）。
- 开关（只读 `settings` / 环境变量，不改 `config.py`）：
  - `DOCWISE_STAGE1_STRUCTURED_PARSER`（默认 `false`，`settings.docwise_stage1_structured_parser`）；
  - `DOCWISE_STAGE1_STRUCTURED_PARSER_ENGINE`（默认 `pymupdf`，`settings.docwise_stage1_structured_parser_engine`）；
  - 解释器：`DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON`（PyMuPDF，缺省 `engine/.venv`）、`DOCWISE_STAGE1_DOCLING_PYTHON`、`DOCWISE_STAGE1_MINERU_PYTHON`（独立 venv，不装入 `backend/.venv`，不自动下载模型）。
  - 辅助函数：`switch_enabled()`、`configured_engine()`（开关关闭时回退 `pymupdf`）。

## 3. 测试命令与真实结果

```bash
cd backend
<backend venv python> -m ruff check .            # All checks passed!
<backend venv python> scripts/check_contract.py  # 契约闸：通过（86=86）
<backend venv python> -m pytest tests/test_structured_parser.py -q  # 25 passed
<backend venv python> -m pytest -q               # 780 passed（基线 755 + C1 25）
```

单测全部用 mock runner / 假子进程，不依赖外网与模型文件；真实子进程验证见 §4。

## 4. 真实三引擎对比（契约版 `structured_parser.parse_document`，2026-12-24 实测）

样本取阶段0 同源页面：`D3:22`（table-heavy）、`D5:5`（table）、`D1:4`（formula）、`D9:1`（scan）；每页 3 引擎，**0 付费 API 调用**（DeepSeek/SiliconFlow/智谱均 0）。脚本与原始结果在工作区外 `temp/c1_canonical_compare.py`、`temp/c1_canonical_results.json`。

| 页 | 引擎 | 状态 | 版本 | 耗时 ms | 峰值 RSS MB | 块数 | 表格形状 | 表格质量 | 公式 | 告警 |
|---|---|---|---|---|---|---|---|---|---|---|
| D3:22 | pymupdf | ok | 1.25.2 | 1,151 | 132.9 | 10 | — | — | 0 | 无 |
| D3:22 | docling | ok | 2.159.2 | 29,181 | 1,736.8 | 2 | 4×(10×7) | 全部 `structured_unverified` | 0 | 无 |
| D3:22 | mineru | ok | 4.5.0 | 17,811 | 3,255.0 | 2 | 4×(10×7) | 全部 `structured_unverified` | 0 | 无 |
| D5:5 | pymupdf | ok | 1.25.2 | 1,902 | 134.8 | 52 | — | — | 0 | 无 |
| D5:5 | docling | ok | 2.159.2 | 34,896 | 1,851.5 | 4 | 24×14 + **16×3（多检）** | 主表 `suspect`（`numeric_column_outlier:2,3`） | 0 | 表格可疑 |
| D5:5 | mineru | ok | 4.5.0 | 22,339 | 3,301.8 | 6 | **24×13（少一列）** | `suspect`（`numeric_column_outlier:1,4,5`） | 0 | 表格可疑 |
| D1:4 | pymupdf | ok | 1.25.2 | 1,700 | 134.5 | 38 | — | — | 0 | 无 |
| D1:4 | docling | ok | 2.159.2 | 113,588 | 2,434.4 | 17 | — | — | 9（LaTeX 非空） | 无 |
| D1:4 | mineru | ok | 4.5.0 | 18,766 | 3,229.0 | 18 | — | — | 9（LaTeX 非空） | 无 |
| D9:1 | pymupdf（OCR 兜底） | ok | 1.25.2 | 73,847 | 823.5 | 13 | — | — | 0 | 无（`mode=ocr`，bbox 置空） |
| D9:1 | docling | ok | 2.159.2 | 18,443 | 1,862.8 | 0 | — | — | 0 | **未解析出文本**（无 OCR） |
| D9:1 | mineru | ok | 4.5.0 | 11,300 | 1,509.1 | 7 | — | — | 0 | 无（内置 OCR 流程属性） |

- 表格：D3:22 两引擎形状 4×10×7 全中；D5:5 暴露真实失败——Docling 多检 16×3、MinerU 少一列（24×13）；两引擎表格 `verified=0`（3 张 `suspect` + 6 张 `structured_unverified`）。
- 公式：D1:4 两引擎均检出 9 个公式块，质量检查无问题标记（仍为 `structured_unverified`）。
- 布局：非 OCR 路径 `bbox` 有效率 100%；D9 扫描页 PyMuPDF 走 OCR，像素坐标不冒充页内点（置空）。
- 与阶段0 15 页结论一致：文本层页 PyMuPDF 词元召回不劣于两引擎（618/618 vs 611/618、607/618）；结构化引擎价值集中在表格行列、公式 LaTeX、版面 bbox；耗时与内存显著更高（Docling 单页 29–114s / 1.7–2.4GB；MinerU 11–22s / 1.5–3.3GB；PyMuPDF 1.2–1.9s / 0.13GB，扫描 OCR 86s）。

## 5. 失败样例与已知限制

1. **D5:5 MinerU 漏列**：主表 24×13（参考 24×14）→ 质量标记 `suspect` + `warnings`；不把结构化结果当正确内容。
2. **D5:5 Docling 多检面板表**：主表 24×14 正确但多出 16×3；`suspect` 标记。
3. **D9:1 Docling 扫描页 0 文本**：如实 `warnings=["docling 未解析出文本…"]`，不伪造；调用方继续用 PyMuPDF OCR 结果。MinerU 扫描页文本来自其内置 OCR 流程，**不作为问答线新增独立 OCR**。
4. **规则局限**：`numeric_column_outlier` 是启发式（可能把长文本数值列标 `suspect`）；表格/公式质量只做浅层结构检查，**不判断内容正确性**；`block_type` 依赖 `blocktypes.py`（PyMuPDF）或引擎标签映射（Docling/MinerU），标题层级 `level` 恒为 `null`（不猜层级）。
5. **MinerU bbox**：归一化坐标换算依赖 PyMuPDF 页尺寸子进程；取不到尺寸时 `bbox=null`（不编坐标）。
6. **依赖与许可**：Docling 独立 venv ≈1.6GB + HF 模型 ≈1.12GB；MinerU 独立 venv ≈638MB + ModelScope 模型 ≈414MB；均未进 `backend/.venv`/依赖表。**许可/供应链未做 0.8 式审查**（MinerU 元数据 `LicenseRef-MinerU-Open-Source-License`），进生产前需 A/负责人确认。
7. **性能口径**：本机 Windows 实测（Docling 离线 CPU/auto、MinerU ONNX GPU）；未测服务器 CPU-only、并发、长文档稳定性；不适合默认全量跑。
8. **尚未接问答上下文**：仅提供服务函数与契约结构，不写 `task_blocks`、不改库；是否/如何接入由 A 批准适配层决定。

## 6. 回滚方法

- 运行时：不配置 `DOCWISE_STAGE1_STRUCTURED_PARSER`（默认 false）或引擎保持 `pymupdf` → 只走默认文本层；请求 `docling/mineru` 会得到 `unavailable` 并由调用方继续用 PyMuPDF。
- 代码：`git revert ff7f9ff 403336b`（或删除 `backend/app/services/structured_parser.py`、`backend/tests/test_structured_parser.py`）；**无数据库迁移、无公共契约变更、无新生产依赖**。
- 依赖：可选引擎在独立 venv/缓存，删除不影响后端运行。
