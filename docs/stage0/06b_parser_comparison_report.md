# 阶段 0 · 0.6b 解析对照正式报告（0.6.4 问答线解析能力对照）

- 日期：2026-12-24；分支 `stage0-baseline`（未合并 `main`；阶段1未启动；未改生产代码、未新增生产依赖、未动 `backend/.env`）
- 任务定位：**仅做问答/Agent 线解析能力对照**（现有 PyMuPDF 轻量抽取 / 现有问答上下文 `task_blocks` / Docling / MinerU），不是翻译线 OCR 横向比较，不做 OCR 替换实验、不测翻译质量、不给 BabelDOC/PDFMathTranslate 打分。
- 边界（先写明）：
  1. **Docling 为“无 OCR”原生抽取**：`do_ocr=False`，不调用任何 OCR 引擎；扫描页只得到图片占位，不识别文字。
  2. **MinerU 扫描页文本来自其内置流程**（basic 档自带 PP-OCRv6 小模型 ONNX，`image_analysis=False` 不调用 VLM/远程服务）。该文本**不作为问答线新增独立 OCR**，只作为 MinerU 自身解析产物的属性如实记录。
  3. `line1_ocr`（翻译线 OCR 产物，`corpus.json` 的 `ocr_blocks`）只作扫描页参照，**属翻译线冻结范围，不评估去留、不做横向比较/替换**。
  4. 全部本地运行；**DeepSeek / SiliconFlow / 智谱调用均为 0**；WorkBuddy 积分本地无可读计数器，无法量化，不编造。
- 交付：本文；`experiments/stage0/06b_parser/` 下 5 个脚本与脱敏结果 5 个 JSON。

## 0. 结论摘要（先看这里）

1. **文本层页（非扫描，13 页 / 80 条有锚点题）**：现有 PyMuPDF 文字层已能读全锚点数字与词元（num 292/292、token 618/618）。Docling 与 MinerU 没有提升词元召回（Docling 611/618、MinerU 607/618），主要增益在**表格结构**（4 页表格页可还原行列形状）与**公式 LaTeX 块**，但存在表格行合并/漏列、图内文字缺失等失败。
2. **扫描页（D9/D10，2 页 / 16 条题）**：Docling 无 OCR → 0 文本（D9 仅 markdown 图片占位 14 字符，1 个 token 命中为占位符巧合；D10 0 字符）；MinerU 靠内置 OCR 得到 num 0.8571 / token 0.9574；`line1_ocr` 参照为 1.0 / 0.9745。**不据此建议问答线新增 OCR**。
3. **现有问答上下文 `task_blocks` 才是当前最大短板**：仅 77/96 条有锚点题可用（D5/D7 无本地任务），num 召回 **0.1018**、token **0.2751**、表格密集页 num **0.0074**；因 `task_blocks` 是中文译文块且表格正文缺失（如 D3_p22 只有 4 条表题块、111 字符），与 0.3 中 D3 得分偏低一致。**这属于上下文内容覆盖问题，不是换 PDF 解析器能直接解决的。**
4. **是否建议进阶段1**：**不建议把 Docling/MinerU 整体替换现有 PyMuPDF 抽取进入阶段1**。建议阶段1优先修 `task_blocks` 内容覆盖；如确需结构化表格/公式，可另立小范围可选通道评估（需负责人批准，并先做许可/体积/延迟审查）。阶段1未授权，本轮不改生产代码。

## 1. 实际读取/检查的文件清单

| 文件/目录 | 用途 |
|---|---|
| `experiments/stage0/06b_parser/run_baseline.py`、`run_docling.py`、`run_mineru.py`、`compare_metrics.py`、`sanitize_results.py` | 复核脚本逻辑、参数与脱敏步骤 |
| `experiments/stage0/06b_parser/results/{baseline_pages,docling_pages,mineru_pages,page_metrics,summary}.json` | 逐页/汇总结果（提交前已脱敏） |
| 工作区外临时目录（不提交）：`manifest.json`、`pdf_map.json`、`normalized/{baseline,docling,mineru}/*.json`（各 15 页）、`raw/{docling,mineru}/`、`logs/`、`versions.txt`、`metrics_detail.jsonl` | 归一化产物、原始产物、安装/运行日志与逐题明细 |
| `backend/scripts/extract_blocks.py::_page_blocks` | 基线调用（只读导入，未改） |
| `backend/data/docwise.db`（只读 `mode=ro`）的 `task_blocks` | 现有问答上下文基线（`COALESCE(translated,text)`） |
| 工作区外语料 `corpus.json` 的 `ocr_blocks` | `line1_ocr` 扫描页参照（只读） |
| `evals/stage0/02_eval_set_samples.jsonl` | 15 页对应评测题与 `anchor_quote`（100 条，其中 96 条有锚点） |
| `docs/stage0/09_stage0_final_report.md`、`0.6c_ocr_reuse_observation.md`、`0.9_fault_degradation_report.md` | 口径与回填上下文 |

未读取/未回显 `backend/.env` 或任何 Key；未提交 PDF 原件或全文。

## 2. 样本与参数

- **样本**：从评测集 15 个“页样本”抽取，覆盖 8 个文档别名（D1–D5、D7、D9、D10），共 **15 页 / 100 条评测题**（其中 96 条有非空 `anchor_quote` 进入指标，4 条无锚点不计入召回分母）。
- **用途覆盖**：table-heavy 27 题（1 页）、table 24 题（3 页）、formula 7 题（2 页）、formula-garbled 3 题（1 页）、formula+figure 4 题（1 页）、formula+chart 8 题（1 页）、figure 7 题（2 页）、scan 16 题（2 页）、plain 4 题（2 页）。覆盖表格、公式、图注/图页、扫描页、普通页。
- **manifest 字段**：`alias`（D1–D15）、`sha12`（sha256 前 12 位）、`page`、`purpose`、本地 PDF 路径（工作区外 manifest，不入库）、`eval_items`。
- **引擎参数**：
  - `baseline_pymupdf`：PyMuPDF 1.25.2 文字层，调用 `extract_blocks._page_blocks`；不做表格结构/公式/OCR；`n_tables=0`。
  - `baseline_task_blocks`：本地 `task_blocks` 中 `COALESCE(translated,text)`，按 `p{page-1}_b*` 过滤；无任务文档（D5/D7）记 `na`。
  - `docling`：2.159.2（Python 3.12.13）；`do_ocr=False`、`force_full_page_ocr=False`、`do_table_structure=True`（TableFormer ACCURATE、cell matching）、`do_formula_enrichment=True`（CodeFormulaV2）、`do_code_enrichment=False`、`do_picture_classification=False`、`do_picture_description=False`、`do_chart_extraction=False`、`generate_page_images=False`、`generate_picture_images=False`、`enable_remote_services=False`、`allow_external_plugins=False`。
  - `mineru`：4.5.0（Python 3.12.13）；`tier=basic`、`parse_mode=auto`、`image_analysis=False`（不调用 VLM/远程服务；basic 档 ONNX 小模型 + 自带 PP-OCRv6 小模型；本机走 ONNX GPU 提供者）。**扫描页文本属其内置流程，不作为问答线新增独立 OCR。**
  - `line1_ocr`：翻译线 OCR 产物参照（仅 D9/D10），不参与候选比较。
- **指标口径**（`compare_metrics.py`，纯规则、不调 LLM）：`num_recall`（锚点数字 token）、`token_recall`（数字+英文词+中文二元组）、`symbol_recall`（希腊/数学符号，兼容 LaTeX）、`row_coverage` / `row_complete_rate`（同一行/表格行覆盖该题数字的最大比例及完整率）、`table_num_recall`（数字落在结构化表格单元格中的比例）、公式块数与上下标代理率（`^`/`_`/`\dot`/`\ddot`/`\frac`）。**这些是“可定位/可读到”的代理指标，不是答案正确性判分。**

## 3. 实际运行命令、版本、依赖安装与耗时

### 3.1 命令（复核重跑）
```bash
# 基线（只读现有脚本/DB/语料；PyMuPDF 1.25.2）
engine/.venv/Scripts/python.exe experiments/stage0/06b_parser/run_baseline.py \
  --manifest <工作区外>/manifest.json --work <工作区外>/06b_parser_verify \
  --results <工作区外>/06b_parser_verify/results \
  --corpus <工作区外>/corpus.json --db backend/data/docwise.db

# Docling（独立 venv，Python 3.12.13 / docling 2.159.2；重跑用离线模式读本地缓存）
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 experiments/stage0/06b_parser/.venv/Scripts/python.exe \
  experiments/stage0/06b_parser/run_docling.py \
  --manifest <工作区外>/manifest.json --work <工作区外>/06b_parser_verify2 \
  --results <工作区外>/06b_parser_verify2/results

# MinerU（独立 venv，Python 3.12.13 / mineru 4.5.0）
experiments/stage0/06b_parser/.venv_mineru/Scripts/python.exe \
  experiments/stage0/06b_parser/run_mineru.py \
  --manifest <工作区外>/manifest.json --work <工作区外>/06b_parser_verify \
  --results <工作区外>/06b_parser_verify/results

# 指标与脱敏
python experiments/stage0/06b_parser/compare_metrics.py \
  --eval evals/stage0/02_eval_set_samples.jsonl \
  --manifest <工作区外>/manifest.json --work <工作区外>/06b_parser_verify \
  --results <工作区外>/06b_parser_verify/results
python experiments/stage0/06b_parser/sanitize_results.py \
  --results experiments/stage0/06b_parser/results
```
原始子 Agent 运行命令同脚本用法；工作区外 `logs/` 保留了安装/运行日志。**未安装任何包到 `backend/.venv`**，未改 `backend/requirements*`/`package.json`。

### 3.2 依赖安装与耗时（时间线来自日志与目录时间戳）
| 项 | 版本/来源 | 耗时/体积 | 备注 |
|---|---|---|---|
| Docling 独立 venv | Python 3.12.13；docling 2.159.2、docling-core 2.110.0、docling-ibm-models 4.0.6、docling-parse 7.29.1、torch 2.16.0、transformers 5.27.1、rapidocr 3.10.1 等 | venv 约 **1.6GB**；venv 创建 21:30:24 → 安装日志完成 21:35:16（约 **4 分 52 秒**，含下载/解包） | 安装日志在工作区外；未动 backend 环境 |
| Docling 模型 | HuggingFace 缓存 3 个仓库：CodeFormulaV2 611MB、docling-layout-heron 164MB、docling-models 342MB | 约 **1.12GB**（首次加载时下载/校验） | 重跑已用 `HF_HUB_OFFLINE=1` 证明缓存完整、可离线；PP-OCRv6 目录仅空壳（未下权重，符合 `do_ocr=False`） |
| MinerU 独立 venv | Python 3.12.13；mineru 4.5.0、docvortex 0.9.2、onnx 1.24.0、onnxruntime-windowsml/ep-webgpu、modelscope 1.40.3 等 | venv 约 **638MB**；venv 创建 21:47:00 → 安装日志完成 21:49:47（约 **2 分 47 秒**） | 首次装到共享 `.venv` 时 pip 替换 python-pptx 触发运行环境批量删除保护且会覆盖 Docling 的 pptx 依赖，已中止并改独立 `.venv_mineru`（日志 `install_mineru.log` 保留失败记录） |
| MinerU 模型 | ModelScope `OpenDataLab/MinerU-4.5_models_onnx@df0dfd8`，15 个文件 | **414MB**（磁盘 434MB）；下载 21:50:58→21:51:10（约 **12 秒**） | 缓存于用户目录 `~/.mineru/models`；重跑使用本地缓存，无新增下载 |
| 重跑耗时 | baseline 15 页 **2.6 秒**；MinerU 15 页 **49.2 秒**；Docling 15 页 **6 分 03 秒** | 原始 Docling 全量 21:41:50→21:49:21（约 7 分 31 秒，逐页累计 391.2 秒） | Docling 逐页 1.14–100.65 秒（公式/图页最慢）；MinerU 1.10–14.51 秒（表格密集页最慢） |

## 4. 独立核验（可复现性）

在独立工作目录重跑全部 15 页并重新计算指标，与既有结果逐字段对比（忽略耗时字段 `elapsed_s`）：

| 引擎 | 重跑结果 | 与既有结果差异 |
|---|---|---|
| `baseline_pymupdf` / `task_blocks` | 15/15 页 `ok`，2.6 秒 | **0 差异**（所有字段一致） |
| `mineru` | 15/15 页 `ok`，49.2 秒 | **0 差异**（所有字段一致；与原始两次运行日志内容指标也一致） |
| `docling` | 15/15 页 `ok`，6 分 03 秒（离线缓存） | 仅 1 处：D9_p1 `blocks_preview` 多一个空 `captions: []` 键（该字段已脱敏移除）；**所有计数/标签/表格/指标一致** |
| `compare_metrics.py` | 重跑 `summary.json` | **完全一致**；`page_metrics.json` 仅 `elapsed_s` 不同，非耗时字段 **0 差异** |

说明与异常：
- 首次重跑 Docling 时因默认模型解析走 HuggingFace `snapshot_download` 在线检查，被本机代理返回 `ProxyError: 502 Bad Gateway`（15 页全失败，工作区外日志可查）；改用 `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1` 读已缓存模型后 15/15 成功。说明：**Docling 默认启动会联网校验模型，离线部署需显式设置离线环境变量或提供本地 artifacts 路径**。
- 原始结果中 D5_p3、D3_p9、D4_p1、D5_p6 四页曾在 21:55 单独重跑：当时仅修正 `text_chars` 统计（把 picture 图注文本计入），`n_blocks`/标签/表格数不变；当前脚本重跑已复现当前结果（`text_chars` 一致）。

## 5. 逐页结果

> 单元格格式：`字符数 / num_recall / token_recall / row_coverage`；表格列 `表数 形状` 中形状为 `[行,列]`。`-` 表示该页无对应锚点分母或引擎不适用；`(na)` 表示无本地任务文档。

| 页 | 用途 | 题数 | 基线 PyMuPDF | task_blocks | Docling | MinerU |
|---|---|---|---|---|---|---|
| D3_p22 | table-heavy | 27 | 2058 / 1.0000 / 1.0000 / 0.9938 | 111 / 0.0074 / 0.0153 / 0.0062 | 4134 / 1.0000 / 1.0000 / 0.9938；4 表 [[10,7]×4] | 2832 / 0.9926 / 0.9949 / 0.9938；4 表 [[10,7]×4] |
| D3_p13 | table | 3 | 5035 / 1.0000 / 1.0000 / 1.0000 | 31 / 0.0000 / 0.0000 / 0.0000 | 12826 / 0.8750 / 0.8889 / 0.9165；1 表 [[49,9]] | 6119 / 1.0000 / 1.0000 / 1.0000；1 表 [[49,9]] |
| D4_p8 | table | 12 | 5481 / 1.0000 / 1.0000 / 0.9765 | 1396 / 0.0000 / 0.0000 / 0.0000 | 8137 / 1.0000 / 1.0000 / 0.9265；3 表 [[9,14],[7,4],[6,4]] | 6726 / 1.0000 / 1.0000 / 0.9265；3 表 [[9,14],[7,4],[6,4]] |
| D5_p5 | table | 9 | 5084 / 1.0000 / 1.0000 / 1.0000 | (na) | 13134 / 1.0000 / 1.0000 / 1.0000；2 表 [[24,14],[16,3]] | 7293 / 1.0000 / 1.0000 / 1.0000；1 表 [[24,13]] |
| D1_p4 | formula | 5 | 4307 / - / 1.0000 / - | 1131 / - / 0.0000 / - | 5629 / - / 1.0000 / -；0 表 | 6655 / - / 1.0000 / -；0 表 |
| D2_p4 | formula | 2 | 2113 / - / 1.0000 / - | 695 / - / 0.0000 / - | 2474 / - / 1.0000 / -；0 表 | 2979 / - / 0.5000 / -；0 表 |
| D7_p3 | formula-garbled | 3 | 870 / - / 1.0000 / - | (na) | 1063 / - / 1.0000 / -；0 表 | 1689 / - / 0.8696 / -；0 表 |
| D5_p3 | formula+figure | 4 | 3531 / 1.0000 / 1.0000 / 1.0000 | (na) | 3582 / 1.0000 / 1.0000 / 1.0000；0 表 | 4460 / 1.0000 / 1.0000 / 1.0000；0 表 |
| D3_p9 | formula+chart | 8 | 5530 / 1.0000 / 1.0000 / 1.0000 | 1906 / 1.0000 / 0.3725 / 1.0000 | 5262 / 1.0000 / 1.0000 / 1.0000；0 表 | 5557 / 1.0000 / 1.0000 / 1.0000；0 表 |
| D4_p1 | figure | 4 | 5035 / 1.0000 / 1.0000 / 1.0000 | 1329 / 0.0000 / 0.1250 / 0.0000 | 4814 / 0.0000 / 0.6250 / 0.0000；0 表 | 5284 / 0.0000 / 0.6250 / 0.0000；0 表 |
| D5_p6 | figure | 3 | 4414 / 1.0000 / 1.0000 / 1.0000 | (na) | 3985 / 1.0000 / 1.0000 / 1.0000；0 表 | 4366 / 1.0000 / 1.0000 / 1.0000；0 表 |
| D9_p1 | scan | 12 | 0 / 0.0000 / 0.0000 / 0.0000 | 373 / 1.0000 / 0.3008 / 1.0000 | 14 / 0.0000 / 0.0081 / 0.0000；0 表 | 837 / 0.8571 / 0.9187 / 1.0000；0 表 |
| D10_p3 | scan | 4 | 0 / - / 0.0000 / - | 604 / - / 1.0000 / - | 0 / - / 0.0000 / -；0 表 | 616 / - / 1.0000 / -；0 表 |
| D3_p2 | plain | 3 | 7668 / 1.0000 / 1.0000 / 1.0000 | 2854 / 1.0000 / 0.2128 / 1.0000 | 7581 / 1.0000 / 1.0000 / 1.0000；0 表 | 7975 / 1.0000 / 1.0000 / 1.0000；0 表 |
| D4_p2 | plain | 1 | 7015 / - / 1.0000 / - | 2280 / - / 0.2000 / - | 6881 / - / 1.0000 / -；0 表 | 6886 / - / 1.0000 / -；0 表 |

补充：`line1_ocr` 仅在 D9/D10 有值（D9 813 字符 / num 1.0 / token 0.9512 / row 1.0；D10 604 字符 / token 1.0），仅作参照。

## 6. 汇总结果

### 6.1 全样本（15 页；有锚点题 96 条）
| 引擎 | 有锚点题 | num_recall | token_recall | symbol_recall | row_coverage | row_complete | table_num_recall |
|---|---|---|---|---|---|---|---|
| baseline_pymupdf | 96 | 292/299 = **0.9766** | 618/853 = **0.7245** | 34/40 = 0.8500 | 0.8895 | 0.8657 | null（无表格结构） |
| baseline_task_blocks | 77（D5/D7 无任务） | 23/226 = **0.1018** | 186/676 = **0.2751** | 0/34 = 0.0000 | 0.2576 | 0.2545 | null |
| docling | 96 | 289/299 = **0.9666** | 612/853 = **0.7175** | 34/40 = 0.8500 | 0.8497 | 0.8060 | 261/262 = **0.9962** |
| mineru | 96 | 295/299 = **0.9866** | 832/853 = **0.9754** | 34/40 = 0.8500 | 0.9567 | 0.9254 | 261/262 = **0.9962** |
| line1_ocr（参照，仅扫描页 16 条） | 16 | 7/7 = 1.0000 | 229/235 = 0.9745 | - | 1.0000 | 1.0000 | null |

### 6.2 分桶：非扫描页 vs 扫描页（按逐题明细聚合）
| 引擎 | 非扫描（13 页 / 80 条有锚点） | 扫描页（2 页 / 16 条有锚点） |
|---|---|---|
| baseline_pymupdf | num 292/292 = 1.0000；token 618/618 = 1.0000；row 0.9933 | num 0/7 = 0；token 0/235 = 0 |
| docling | num 289/292 = 0.9897；token 611/618 = 0.9887；row 0.9488 | num 0/7 = 0；token 1/235 = 0.0043 |
| mineru | num 289/292 = 0.9897；token 607/618 = 0.9822；row 0.9516 | num 6/7 = 0.8571；token 225/235 = 0.9574 |
| baseline_task_blocks | 仅 61 条有任务且计入汇总；num 16/219 = 0.0731；token 37/441 = 0.0839 | num 7/7 = 1.0；token 149/235 = 0.6340 |

**解读**：全样本 MinerU 的 token 优势（0.9754 vs 0.7175）几乎全部来自扫描页内置 OCR；在文本层页 Docling 与 MinerU 词元召回略低于 PyMuPDF 文字层（611/618、607/618 vs 618/618），主要差异来自公式/排版转换（LaTeX 化、空格/连字符变化）。

### 6.3 按用途（有锚点题；`num / token / row / row_complete`）
| 用途 | 题数(有锚点) | baseline_pymupdf | baseline_task_blocks | docling | mineru |
|---|---|---|---|---|---|
| table-heavy | 27 | 1.0 / 1.0 / 0.9938 / 0.963 | 0.0074 / 0.0153 / 0.0062 / 0.0 | 1.0 / 1.0 / 0.9938 / 0.963（tnr 1.0） | 0.9926 / 0.9949 / 0.9938 / 0.963（tnr 0.9926） |
| table | 22 | 1.0 / 1.0 / 0.9888 / 0.9524 | 0.0 / 0.0 / 0.0 / 0.0 | 0.9921 / 0.9941 / 0.957 / 0.8571（tnr 0.9921） | 1.0 / 1.0 / 0.965 / 0.9048（tnr 1.0） |
| formula | 7 | - / 1.0 / - / -（sym 1.0） | - / 0.0 / - / -（sym 0.0） | - / 1.0 / - / -（sym 1.0） | - / 0.9375 / - / -（sym 1.0） |
| formula-garbled | 3 | - / 1.0 / - / -（sym 1.0） | (na) | - / 1.0 / - / -（sym 1.0） | - / 0.8696 / - / -（sym 0.5） |
| formula+figure | 4 | 1.0 / 1.0 / 1.0 / 1.0 | (na) | 1.0 / 1.0 / 1.0 / 1.0 | 1.0 / 1.0 / 1.0 / 1.0 |
| formula+chart | 7 | 1.0 / 1.0 / 1.0 / 1.0（sym 0.375） | 1.0 / 0.3725 / 1.0 / 1.0（sym 0.0） | 1.0 / 1.0 / 1.0 / 1.0（sym 0.375） | 1.0 / 1.0 / 1.0 / 1.0（sym 0.625） |
| figure | 6 | 1.0 / 1.0 / 1.0 / 1.0 | 0.0 / 0.125 / 0.0 / 0.0 | 0.8571 / 0.8776 / 0.5 / 0.5 | 0.8571 / 0.8776 / 0.5 / 0.5 |
| scan | 16 | 0.0 / 0.0 / 0.0 / 0.0 | 1.0 / 0.634 / 1.0 / 1.0 | 0.0 / 0.0043 / 0.0 / 0.0 | 0.8571 / 0.9574 / 1.0 / 1.0 |
| plain | 4 | 1.0 / 1.0 / 1.0 / 1.0 | 1.0 / 0.2097 / 1.0 / 1.0 | 1.0 / 1.0 / 1.0 / 1.0 | 1.0 / 1.0 / 1.0 / 1.0 |

### 6.4 表格结构审计（4 个表格密集页，参考形状为人工按原页核对）
| 页 | 参考表数/形状 | Docling | MinerU | 两引擎表格数字 Jaccard |
|---|---|---|---|---|
| D3_p13 | 1 表 49×9 | 1 表 49×9；tnr 0.875；row_complete 0.5 | 1 表 49×9；tnr 1.0；row_complete 1.0 | 0.991（Docling 拆出 `10`/`11`，MinerU 拼为 `1010`/`1011` 类上标口径差；Docling 还合并/错位了个别跨行行） |
| D3_p22 | 4 表各 10×7 | 4 表各 10×7；tnr 0.9926；row_complete 0.963 | 4 表各 10×7；tnr 0.9926；row_complete 0.963 | 1.000 |
| D4_p8 | 3 表：9×14、7×4、6×4 | 形状全中；tnr 1.0；row_complete 0.8 | 形状全中；tnr 1.0；row_complete 0.8 | 1.000 |
| D5_p5 | 1 表 24×14 + 1 组 6 面板表（无固定行列） | 2 表：24×14 + 16×3；tnr 1.0；row_complete 1.0 | 1 表：24×13（少一列、面板表未单独检出）；tnr 1.0；row_complete 1.0 | 0.877（Docling 多出面板表数字） |

### 6.5 公式统计（口径不同，仅作规模参考）
- Docling：22 个独立 formula 块（D1_p4 9、D2_p4 5、D7_p3 4、D5_p3 2、D3_p9 2）；含上下标/分式等代理标记 19/22（86.4%）；D7_p3 仅 1/4（25%）。
- MinerU：137 个公式项（含行内 `inline_formulas`，不可与 Docling 直接比较）；含上下标/分式代理 114/137（83.2%）；D7_p3 5/9（55.6%），D1 25/31（80.6%），D2 22/30（73.3%）。
- 未做公式 LaTeX 渲染/语义正确性判定。

## 7. 失败案例与差异分析

1. **Docling 无 OCR → 扫描页为 0 文本（非崩溃）**：D9_p1 仅有 1 个 picture 块，markdown 为 `<!-- image -->`（14 字符，token 1/124 属占位符词元巧合）；D10_p3 0 块 0 字符。扫描页 num 0/7、token 1/235=0.0043。这是 `do_ocr=False` 的预期行为，不伪造为识别成功。
2. **Docling 大表行合并/错行（D3_p13）**：形状 49×9 正确，但把部分跨行记录合并/错位，且上标被拆成 `10 11`；tnr 0.875、row_complete 0.5；MinerU 该表 1.0/1.0。说明 TableFormer 在密集跨行表上仍有行归属风险。
3. **Docling 多面板表误检（D5_p5）**：主表 24×14 正确，另把 6 面板表检成 1 张 16×3 表；MinerU 只检出 24×13（少一列）且未单独检出面板表。两引擎锚点数字均能命中，但结构不一致。
4. **图内文字/坐标标签缺失（D4_p1）**：Docling 与 MinerU 都把图内文字归入 picture，未做 OCR/VLM，导致该页 4 题 num 0、token 0.625；PyMuPDF 文字层仍可读到图内文字（num 1.0、token 1.0）。说明“无 OCR/VLM 的结构化解析”会丢图内文本。
5. **乱码公式页（D7_p3）**：Docling token 1.0 / symbol 1.0，但 4 个公式块仅 1 个带上下标代理；MinerU token 0.8696 / symbol 0.5（9 个公式项中 5 个带代理标记）。两引擎均未可靠还原乱码公式；不作 OCR/翻译质量比较。
6. **文本层词元轻微损失**：非扫描页 PyMuPDF 618/618，Docling 611/618、MinerU 607/618；来自公式 LaTeX 化、空格/连字符变化等（如 D2_p4 MinerU 1 条 T3 题漏 1 个词元）。
7. **现有问答上下文 `task_blocks` 严重缺内容**：77/96 条有锚点题可用（D5/D7 无任务），num 0.1018 / token 0.2751；table-heavy num 0.0074、table 0.0。D3_p22 仅 4 条表题块（111 字符），表体未进入 `task_blocks`；`task_blocks` 为中文译文块，英文锚点词与部分数字/公式缺失。与 0.3 中 D3 得分偏低相互印证。**这是问答上下文覆盖问题，不是 PDF 解析器单一问题。**
8. **题集口径**：15 页共 100 条评测题，其中 4 条 `anchor_quote` 为空不进入召回指标（96 条有锚点）；D5_p5 等个别用途的“有锚点题数”因此略小于页题数。

## 8. 调用量、网络下载与成本

| 项 | 数值 |
|---|---|
| DeepSeek | **0 次 / 0 tokens**（本任务无任何 DeepSeek 调用） |
| SiliconFlow（bge-m3/rerank） | **0 次** |
| 智谱 glm-4v-flash | **0 图 / 0 tokens** |
| 本地模型下载 | Docling HuggingFace 3 仓库约 **1.12GB**；MinerU ModelScope 15 文件 **414MB**（磁盘 434MB） |
| 本地依赖体积 | Docling venv 约 1.6GB；MinerU venv 约 638MB（均独立于 `backend/.venv`，已被 `.gitignore` 忽略） |
| 网络请求 | 仅 PyPI 包下载、HuggingFace/ModelScope 模型下载；无付费 API、无模型推理云调用 |
| 重跑消耗 | 本地计算：baseline 2.6s、MinerU 49.2s、Docling 6m03s；无新增模型下载（Docling 离线缓存；MinerU 本地缓存） |
| WorkBuddy 积分 | 本地无可读计数器，无法量化，不编造 |

## 9. 证据文件位置

- 仓库内（已脱敏、将随本报告提交）：
  - `experiments/stage0/06b_parser/run_baseline.py`、`run_docling.py`、`run_mineru.py`、`compare_metrics.py`、`sanitize_results.py`
  - `experiments/stage0/06b_parser/results/baseline_pages.json`、`docling_pages.json`、`mineru_pages.json`、`page_metrics.json`、`summary.json`
  - 本文：`docs/stage0/06b_parser_comparison_report.md`
- 工作区外临时目录（**不提交**）：`manifest.json`、`pdf_map.json`、`normalized/{baseline,docling,mineru}/`、`raw/{docling,mineru}/`、`logs/`（安装/运行/失败日志）、`versions.txt`、`metrics_detail.jsonl`、脱敏前结果备份 `results_presanitize/`；PDF 原件与全文均未入库。
- 脱敏说明：结果 JSON 已移除 `blocks_preview`、表格 `markdown_preview`/`captions`、参考表名等文本；仅保留 D1–D15 代号、sha256 前缀（`sha12`）、页码、计数、结构形状与指标。脚本与结果中无本地绝对路径、用户名、真实论文标题/片段/文件名。

## 10. 未核实事项与限制

- **样本非随机**：15 页/8 文档为目的性抽取（覆盖表格/公式/图/扫描/普通页），且 D3 偏重；不能外推为全库解析能力总体估计。
- **指标是代理指标**：num/token/symbol/row/table_num 为规则匹配，不等同于问答正确率，也未对表格单元格、公式 LaTeX 做人工逐项核验；`REF_TABLES` 仅 4 页人工形状参考，D5_p5 面板表无固定行列基准。
- **扫描页边界**：MinerU 扫描页文本来自其内置 OCR 流程，**不作为问答线新增独立 OCR**；本任务未做 OCR 横向比较、未做翻译线 OCR 替换、未测翻译质量；`line1_ocr` 仅参照。
- **图页/图内文字**：无 VLM/OCR 时两引擎均无法读图内文字；0.6a 视觉通道结论另见 `06a_vision_baseline_report.md`，本报告不重复评估视觉模型。
- **许可/安全未审**：Docling/MinerU 作为新依赖的许可证、供应链与漏洞未在本任务做 0.8 式审查（MinerU 4.5.0 元数据标注 `LicenseRef-MinerU-Open-Source-License`，具体条款待核）；未新增到生产依赖，不影响现有生产依赖表。
- **性能环境单一**：耗时为本机 Windows 实测（Docling 走 CPU/auto，MinerU 走 ONNX GPU 提供者），未测服务器 CPU-only、内存峰值、并发与长文档稳定性；Docling 默认启动会联网校验模型（离线需显式配置）。
- **数据一致性**：`baseline_task_blocks` 的 D5/D7 无本地任务（记 `na`），其 77 条与 96 条不同口径；0.4/0.5 语料与生产 `task_blocks` 的差异见 0.4/0.5 报告，本报告未重算问答正确率。
- WorkBuddy 积分无本地计数器；未读取 `.env`/未回显 Key；未改生产代码、未合并 `main`。

## 11. 是否建议进阶段1

- **不建议整体替换**：不把 Docling/MinerU 作为问答线 PDF 解析的唯一/默认替换进入阶段1。文本层页 PyMuPDF 已能读全锚点；Docling/MinerU 增益集中在表格结构/公式 LaTeX，但仍有行合并、漏列、图内文字缺失，且带来约 2.2GB venv + 约 1.5GB 模型、较长耗时（Docling 逐页最高 100 秒）与许可/离线部署待审问题。
- **建议阶段1优先项（需负责人批准，当前未授权）**：
  1. **修 `task_blocks` 内容覆盖**：表格正文/公式/图注进入问答上下文（0.6b 显示 `task_blocks` num 0.1018、table-heavy 0.0074，是 0.3 D3 低分的直接相关项）。
  2. 若需要结构化表格/公式：先做小范围、可回退的**可选解析通道**评估（优先只对表格密集页按需触发），并同步做许可/体积/延迟/离线模型方案审查；不直接接生产。
  3. 扫描页维持现有翻译线 OCR 产物复用观察（0.6c：文本可复用、无 bbox/layout）；**不把 MinerU 内置 OCR 当作问答线新增独立 OCR**，不做翻译线 OCR 横向比较/替换。
  4. 若引入任何新解析依赖，先补 0.8 式许可/安全审查与生产依赖评审。
- 本轮只完成 0.6b 对照与脱敏提交；阶段1未授权，不改生产代码、不合并 `main`。
