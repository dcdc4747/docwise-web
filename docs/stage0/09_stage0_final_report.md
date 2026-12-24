# 阶段 0 总报告（多 Agent 协作完成）

- 日期：2026-12-24；分支 `stage0-baseline`（**未合并 `main`**；阶段1未启动；未改生产代码）
- 范围：0.1 仓库基线、0.2 评测集 300 条、0.3 现有问答基线、0.4 FTS5 基线、0.5 混合检索 PoC、0.6 视觉/解析/OCR复用观察、0.7 MCP/Zotero PoC、0.8 安全许可审查、0.9 故障降级 PoC
- 主 Agent 负责总控/验收/汇总/提交；子 Agent A（0.6a 视觉）、C（0.7 MCP/Zotero）、D（0.8 安全许可）各自独立目录/上下文；子 Agent B（0.6b 解析）因平台 429 频率限制失败，仅留下未提交中间产物，**未把其中间产物当作已验收结论**；0.6b 由新主 Agent 独立重跑核验（baseline/MinerU 逐页 0 差异、Docling 指标一致、compare_metrics 汇总一致）后补完正式报告并脱敏。所有子 Agent 未自行 git 提交，主 Agent 核对证据后分任务提交
- **待负责人单独拍板：0.8 AGPL 重大合规风险（见 §2）——当前不得声称已合规，未修复**

## 1. 各任务结果与交付

| 任务 | 结果摘要 | 提交/报告 |
|---|---|---|
| 0.1 仓库基线 | 86 API/65 路径、23 ORM 表、本地 31 表/55 任务/4482 块；pytest 755、vitest 760；口径修订固化（翻译线嵌入只读+AGPL核对；0.6.3 观察；0.6.4 保留） | `docs/stage0/01_repo_baseline.md`（含 §17）；提交 `8ffcda1`/`e40c51b` |
| 0.2 评测集 | 30 试点 + 270 扩样 = **300 条**，15 文档；T1=40/T2=50/T3=40/T4=40/T5=40/T6=30/T7=30/T8=30；五档齐全（verified_text 214 / cross_modal 29 / visual_only 13 / ocr_unverified 33 / conflict 11）；参考答案全部待人工核验 | `evals/stage0/02_eval_set_samples.jsonl`、`02_标注说明.md`、`03_eval_set_300_report.md`；`19d2e97`/`fa81f20` |
| 0.3 现有问答基线 | 300 条：**总分 71.00%**（213/300，严格 correct；加权 74.83%）；D3 53.62%、非 D3 76.19%、文档宏均 83.45%；T4 17.50%、T3 62.50%、T5 70.00%；7 条 `_extract_json` 解析失败计 incorrect（剔除后 72.70%） | `evals/stage0/03_*`、`docs/stage0/04_eval_baseline_report.md`；`011d198` |
| 0.4 FTS5 基线 | 同语料 1399 块、页级金标 300 条；主入口 `ask._fts_search`（task 内）**R@5 0.7794 / MRR@5 0.6143 / nDCG@5 0.6470**；`search_blocks` task 0.7644、global 0.7161；最弱 T3 0.55；15 无命中；API 0 | `experiments/stage0/04_fts/*`、`docs/stage0/0.4_fts5_baseline_report.md`；`7fc2dec` |
| 0.5 混合检索 | 同语料/金标；bge-m3 + bge-reranker-v2-m3；**doc_hybrid_rerank R@5 0.9372 / MRR@5 0.8495 / nDCG@5 0.8634**（较 0.4 +15.78pp）；doc_dense 0.9139；doc_rrf 0.9072；global_rerank 0.8789；SiliconFlow 654 次 + 2 探针、0 限流 0 错；DeepSeek 0 | `experiments/stage0/05_hybrid/*`、`docs/stage0/0.5_hybrid_retrieval_report.md`；`5b06752` |
| 0.6a 视觉直读（A） | 18 样本×3 条件（整页150dpi/裁剪150dpi/裁剪300dpi）=54 图；严格通过 **25/54=46.30%**，加权 65.74%（C 55.56% > A 44.44% > B 38.89%）；0 限流/0 HTTP失败；2 JSON解析失败；表格列漂移/整页多图误选；模型自报 bbox 不可信；3 处评测 bbox 问题；建议按需视觉通道、不改生产 | `docs/stage0/06a_vision_baseline_report.md`、`experiments/stage0/06a_vision/*`；`38d1e55` |
| 0.6b 解析对照（主 Agent 核验补完） | 15 页/8 文档/100 题（96 条有锚点）；仅问答线解析能力对照。非扫描页 PyMuPDF 文字层已读全锚点（num 292/292、token 618/618），Docling/MinerU 词元未超基线（611/618、607/618），增益在表格结构/公式 LaTeX；Docling 无 OCR（扫描页 0 文本，仅 D9 14 字符图片占位），MinerU 扫描页文本来自其内置流程（num 0.8571/token 0.9574，**不作为问答线新增独立 OCR**）；现有 `task_blocks` 仅 77/96 条可用、num 0.1018/token 0.2751（table-heavy 0.0074），是问答上下文短板；表格行合并/漏列、图内文字缺失；**不建议整体替换 PyMuPDF**，0 付费调用；本地模型下载约 1.12GB+414MB | `docs/stage0/06b_parser_comparison_report.md`、`experiments/stage0/06b_parser/*`（结果已脱敏）；`b865743` |
| 0.6c OCR 产物复用观察 | 只读观察（非验收、无 PoC/门槛）：D9 task34 46 块、D10 task33 72 块，仅有 `block_id/text/translated`，**无 bbox/layout/坐标系**；文本可经 task_blocks 复用但只能标 `ocr_unverified`，区域/视觉定位不可天然复用 | `docs/stage0/0.6c_ocr_reuse_observation.md`；`83e143a` |
| 0.7 MCP/Zotero（C） | MCP 包 ToolSpec 实测跑通：低层 `Server` 透传 schema **1:1（0 diff）**；`MCPServer` 自动 schema 丢 `additionalProperties:false`、静默放行未知参数；发现 `ReadBudget` 跨调用串扰；Zotero 仅离线 mock（真实连接 0，无本地库/无 Key）；报告/结果已脱敏（路径/片段/文件名） | `docs/stage0/07_mcp_zotero_poc_report.md`、`experiments/stage0/07_mcp/*`；`67feb61` |
| 0.8 安全/许可（D） | **重大 AGPL 风险（P0-AGPL-1/2/3）**：主动移除上游署名/水印且无逐文件修改声明；NOTICE 漏列 PyMuPDF(AGPL-3.0)/python-Levenshtein(GPL-2.0+)等；PDFMathTranslate 1.9.12 无发布/tag 快照、嵌入版本不可精确追溯；§13 网络源码入口缺失；密钥扫描跟踪 509 文件无真实 Key（`.env` 8 键全非空，config 未读 SILICONFLOW/ZHIPU）；日志有 1006 处本地用户路径；**未称合规、未修复** | `docs/stage0/08_security_license_report.md`、`experiments/stage0/08_security/*`；`eab2065`（含主 Agent 复核注记） |
| 0.9 故障降级 | 本地 127.0.0.1 mock，19 次本地请求；真实厂商付费调用 **0**；DeepSeek 429/500/401/超时/坏 JSON 直接抛错（问答无自动降级、无重试；Agent `_human_error` 有中文映射）；SiliconFlow embed 429/500/超时/坏 JSON 重试后失败（PoC 无 FTS 回退，建议 FTS-only）；rerank 失败返回 None→RRF 回退（已有设计）；智谱视觉故障不阻塞文本/翻译线；0.3 真实 7/300 解析失败、0.5 0/656 限流/错误、0.6a 0/54 限流/2 解析失败已统一汇总 | `docs/stage0/0.9_fault_degradation_report.md`、`experiments/stage0/09_fault/*`；`846df79` |

## 2. 待负责人单独拍板：0.8 AGPL 合规风险（不得声称已合规）

依据 `docs/stage0/08_security_license_report.md`（含主 Agent 复核）：
1. **嵌入版本**：BabelDOC 标注 **0.2.33**（可与 PyPI sdist 逐文件核对）；PDFMathTranslate 标注 **1.9.12** 但 PyPI 最新 1.9.11、无 `v1.9.12` tag，实际为上游 `main` 未发布快照，**无精确 commit**。
2. **有无本地修改**：**有**（非原样嵌入）：BabelDOC 44 个 `.py` 中 3 个改动（+2/−36 行，含 `typesetting.py:502-504` 把 `add_watermark` 置空、`const.py`、`embedding_assets_metadata.py`）；PDFMathTranslate 10 个 `.py` 中 5 个改动（+99/−267 行，含 `docengine/__init__.py` 删除 `__author__ = "Byaidu"`、`high_level.py`、`converter.py`、`translator.py`、`config.py` 等；因 1.9.12 无 tag，部分差异可能混上游后续提交，不能全部归本地）。
3. **署名/声明现状**：NOTICE 仅一段汇总修改日期（2026-11-16），被修改源文件无逐文件修改声明；`typesetting.py:502-504` 把 `add_watermark` 置空，**`NOTICE:35` 明确承认移除页脚署名**；`LICENSE-AGPL-3.0.txt` 非上游原样（缺附录版权行）；NOTICE 漏列 PyMuPDF 1.25.2（AGPL-3.0/商业双许可）、python-Levenshtein 0.27.5（GPL-2.0-or-later）、rapidocr/onnxruntime 等；产品 UI/API 无源代码/许可入口。
4. **分发/§13 义务**：后端作为网络服务运行翻译/问答；根 `LICENSE` 为 MIT+边界说明，与嵌入 AGPL 衍生代码同仓分发；对外分发/竞赛包/网络服务需提供 Corresponding Source、保留声明与适当法律通知；当前状态**高风险，不能声称已合规**；具体方案留负责人/法务拍板，阶段0不处置。
5. 本阶段只做只读审查；修复、声明修改、上游版本锁定等均未执行。
6. **结论：当前不得声称已合规、未修复；AGPL 处置由负责人单独拍板，不委派给子 Agent、不在阶段0处置。**

## 3. 成本与实际调用量（如实汇总）
| 阶段/任务 | DeepSeek | SiliconFlow（bge-m3/rerank，免费） | 智谱 glm-4v-flash（免费） | 备注 |
|---|---|---|---|---|
| 0.2 评测集 | 115 次成功记录 / 1,105,571 tokens（+约8次调参诊断未计） | 0 | 34 图 / 105,445 tokens（试点+扩样累计 41 图 / 136,494） | 生成/视觉预算≤150 |
| 0.3 基线 | 620 次 / 3,911,403 tokens（答题310+判分310） | 0 | 0 | +1 次 preflight 未记 token |
| 0.4 FTS5 | 0 | 0 | 0 | 无外部 API |
| 0.5 混合检索 | 0 | **654 次 / 1,488,834 tokens** +2 探针(30 tokens)；限流0/错0 | 0 | 654 为脚本记录；含探针共 656 |
| 0.6a 视觉 | 0 | 0 | **54 图 / 128,347 tokens**；0限流0重试；2 解析失败 | 累计智谱 95/150 图 |
| 0.6b 解析 | 0 | 0 | 0 | 本地依赖/模型下载：Docling HF 3 仓库约 1.12GB、MinerU ModelScope 414MB；独立 venv 约 1.6GB+638MB；0 付费 API；WorkBuddy 积分不可量化 |
| 0.6c/0.8/0.9 | 0 | 0 | 0 | 0.9 仅本地 mock |
| 0.7 MCP/Zotero | 0 | 0 | 0 | 外部无 Key GET 2 次(400) |
| **阶段0累计（已记录）** | **约 735 次成功（+约9次诊断/preflight）/ 5,016,974 tokens** | **656 次 / 1,488,864 tokens** | **95 图 / 264,841 tokens** | 上限：DeepSeek≤900、图片≤150（余55） |
> 智谱累计 token=试点7图31,049 + 0.2扩样34图105,445 + 0.6a 54图128,347 = 264,841；DeepSeek 累计=0.2 115次1,105,571 +0.3 620次3,911,403。WorkBuddy 积分本地无可读计数器，无法给出精确数值，不编造。0.4/0.6b/0.7/0.8/0.9 无付费 API 调用（0.6b 仅本地模型/依赖下载约 1.12GB+414MB）。

## 4. 关键限制与未核实
- 评测集参考答案 300/300 仍 `pending_human_verification`，0.3 判分、0.4/0.5 金标页均不是人工签核；0.4/0.5 为页级金标（page+related_pages），不是人工标注 block；0.4/0.5 语料中 52 条无本地任务文档为源文本补齐（无译文），与生产 task_blocks 不完全一致。
- 0.2 评测集 D3 占 **23%（69/300）**：只控制题型比例、未设单篇上限，导致单文档偏重；下一轮需重配表/图配额拉平。
- 0.3 判分与问答同模型存在自我偏好/噪声；复核修正 3 条 judge 误判（2 空答案、1 拒答）。0.4/0.5 只测检索，不测问答正确性。
- 0.5 为外部 PoC，未接入生产；未测延迟/吞吐/高并发；单页最长/多语言限制未核实；0.5 embedding 失败无 FTS 回退（0.9 建议）。
- 0.6a 18 样本目的性抽取非随机，不构成全量视觉能力总体估计；模型自报 bbox 不可信；评测集 3 处 visual bbox 问题未改评测集（已披露）。
- 0.6b 15 页/8 文档/100 题（96 条有锚点）目的性抽样非随机；指标为规则代理（num/token/symbol/row/table），不是答案正确性判分；Docling 无 OCR、MinerU 扫描页文本来自其内置流程（**不作为问答线新增独立 OCR**，不做翻译线 OCR 横向比较/替换）；Docling/MinerU 新依赖许可与性能未在本任务核验；0.6c 仅观察，无适配、无验收门槛。
- 0.7 MCP 仅低层 schema/stdio PoC；Zotero 未连真实库/未授权；未做 HTTP 多用户隔离。
- 0.8 法律结论未核实/不构成律师意见；AGPL 风险待负责人拍板。
- 0.9 故障均为本地 mock/客户端覆盖，未模拟真实厂商限流策略、DNS/TLS/断网；未启动真实 uvicorn 验证 500 响应（按代码无 try/except 推断）。
- 阶段1未授权；未做任何生产代码改动、未新增生产依赖、未测翻译质量、未做 OCR 横向比较/替换、未给 BabelDOC 打分。

## 5. 建议进入阶段1的事项（需负责人批准，不代表已授权）
1. **AGPL 合规前置**：先由负责人/法务决定 P0-AGPL-1/2/3 处置；未解决前不对外分发/竞赛提交，不声称合规。
2. 检索：0.4/0.5 支持阶段1优先评估 bge-m3+rerank（doc R@5 93.72% vs FTS 77.94%），保留 FTS5 词法兜底与降级；先补 0.4/0.5 金标人工核验与生产语料一致性。
3. 问答：0.3 暴露表/公式/图内容缺失与 7 条解析失败；0.9 建议统一出口重试/熔断/JSON 修复与可读错误；0.6a 视觉按需补读；0.6b 不建议整体替换 PyMuPDF，优先修 `task_blocks` 内容覆盖（表格正文/公式缺失，num 0.1018），结构化表格/公式如要做仅作可选通道并先审许可/体积/延迟；MinerU 内置 OCR 不作为问答线新增独立 OCR。
4. Agent/工具：0.7 建议低层 MCP Server 白名单 + 服务端用户注入 + 会话预算隔离；Zotero 另起本地只读 spike（需用户授权）。
5. 安全/运维：密钥卫生（`.env` 644/未配置键、`资料/API_KEY.env` 仓库外）、日志路径脱敏、AGPL/license 清单更新。

## 6. 提交清单（本阶段）
- `8ffcda1`（0.1 补记）、`266c8bb`（0.1）、`e40c51b`（口径修订固化）、`19d2e97`（0.2 试点）、`fa81f20`（0.2 300）、`011d198`（0.3）、`7fc2dec`（0.4）、`5b06752`（0.5）、`38d1e55`（0.6a）、`83e143a`（0.6c）、`67feb61`（0.7）、`eab2065`（0.8）、`846df79`（0.9）、`b865743`（0.6b）
- 总报告本身随 `stage0(final)` 提交（提交号见分支最新提交）；子 Agent 报告/脚本/脱敏结果均已按任务提交到 `stage0-baseline` 并推送；未合并 `main`；工作区原有未提交 `backend/tests/test_agent_core.py`、`frontend/src/style.css` 未动。
