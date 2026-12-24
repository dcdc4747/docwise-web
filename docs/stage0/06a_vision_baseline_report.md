# 阶段 0 · 0.6.2 视觉直读基线报告（问答/Agent 线）

| 项 | 值 |
|---|---|
| 分支 | `stage0-baseline`（不合并 `main`；只新增本支线自有文件，未改生产代码/已有文档/已有脚本/评测集） |
| 日期 | 2026-12-24 |
| 子任务 | 0.6.2（本支线编号 0.6a）：问答/Agent 拆文档线（线②）的视觉直读基线 |
| 模型 | `glm-4v-flash`（智谱开放平台，temperature=0.0，max_tokens=800） |
| 样本 | 300 条评测集中选 **18 条**（覆盖 T1/T2/T3/T4/T5/T8 与五档中四档），每样本 3 个图像条件 = **54 次调用 / 54 张图** |
| 范围声明 | **只测问答/Agent 拆文档线（线②）**。线①「结构保留型翻译链路的 OCR」（`engine/docengine/ocr.py`、`rapidocr-onnxruntime`、`backend/scripts/ocr_blocks.py` 所属翻译线）**冻结保留，本支线未改动、未读取运行结果做评估、不做 OCR 横向比较或替换**；**不评测 BabelDOC/PDFMathTranslate 翻译质量、不为 BabelDOC 打分**；不引入 PaddleOCR/Tesseract；不调用 DeepSeek；不改 `evals/stage0/02_eval_set_samples.jsonl`；不形成生产改动 |
| 判定性质 | 参考答答案 `answer_draft` 300/300 仍为 `pending_human_verification`；本报告等级为**子 Agent 对照参考答案/文字层/OCR 的人工规则判定**，不是人工签核结论；升级建议均标注「待人工核验」 |

---

## 0. 结论摘要

1. **调用量与限流**：实际成功 **54 次**（18 样本 × A/B/C 三条件），`HTTP 200` 54/54，**0 次重试、0 次 429/5xx、0 次失败**；总 token **128,347**（prompt 121,560 + completion 6,787）。阶段 0 累计 glm-4v-flash 图片 **41 + 54 = 95 张**（≤150），**剩余 55 张**。
2. **总体得分（18 题 × 3 条件 = 54 次）**：`correct` 25、`partial` 21、`fail` 6、`parse_fail` 2；**严格通过率 25/54 = 46.30%**，加权均分（correct=1、partial=0.5）**65.74%**。
3. **三条件对比**：
   - A 整页 150dpi：correct 8/18 = **44.44%**，加权 61.11%，均延迟 4,919ms，token 69,570；
   - B 裁剪 150dpi：correct 7/18 = **38.89%**，加权 66.67%，均延迟 3,560ms，token 17,839；
   - C 裁剪 300dpi：correct 10/18 = **55.56%**，加权 69.44%，均延迟 4,352ms，token 40,938。
   - **不是 DPI/裁剪越高越好的单调关系**：裁剪能消除「整页有多图时读错图」（S02-014 A 误读 Fig. 8），但**表格列对齐**在裁剪/300dpi 下反而出现新错位（S02-017 C、S02-013 B/C）；公式/上标在 300dpi 裁剪下明显改善（T3：A 0/3 → B 1/3 → C 2/3 correct）。
4. **表现差的情形**：① 密集表格列漂移（S02-013 三条件均把 relight SSIM 91.73 误读为 91.05；B/C 还把 LPIPS 1.39 误读为 43.93）；② 整页多图/多子图干扰（S02-014 A 整页误读成 Fig. 8 的 4×3 网格；S02-188 A 仅读出部分颜色与轴）；③ 小字号括号字形（S02-278 三条件均把原页六角括号〔2026〕写成 `[2026]`，未能精确还原）；④ 整页 150dpi 读公式点/上标差（S02-113 A 点符号错乱、S02-115 A 多负号）；⑤ 模型 JSON 合规 52/54（2 条解析失败：S02-188 C 花括号重复、S02-208 A 尾逗号）；⑥ 多小问 `answer` 字段遗漏（S02-026 只答 79%、S02-280 B/C 只答 CMIT、S02-115 B/C 只答 ket），但 `evidence_quote` 往往含完整句。
5. **模型自报 bbox 不可直接当定位证据**：A 条件 17 条可解析结果中仅 14 条给出数值 bbox；其中**与目标 ROI 有交集仅 6/14、IoU≥0.3 为 0/14、中心落在目标内 3/14**，另有整页框/全 None 框；应使用已知裁剪框/版面 ROI 作为证据定位，不信任模型自报坐标。
6. **发现评测集 `visual.bbox` 3 处错位 + 1 处整页**（只记录、不修改 0.2 评测集）：S02-030 bbox 只截到「择优推荐与全」而漏掉「遴选」；S02-274 bbox 漏掉标题第三行 `in the Age of AI`；S02-278 bbox 截到红头标题笔画而非发文字号；S02-208 bbox 是整页（与 A 条件重复）。本实验对这些样本改用人工目视核对的派生 ROI，并在 `samples.json` 记录 `roi_source=derived`。
7. **证据状态对照（五档，仅这 18 条）**：
   - `conflict` 4 条：**4/4 定性确认 OCR 与页面视觉冲突**（S02-030 三条件均读「遴选」纠正「遂选」；S02-274 三条件均读 `AI` 纠正 `Al`；S02-280 A 读出「订阅号：CMIT」、B/C 至少读出 `CMIT`；S02-278 三条件均用成对括号纠正 OCR 的「【2026]」，但未还原六角括号〔〕，精确字形**待人工核验**）。
   - `ocr_unverified` 2 条：S02-026、S02-104 由独立视觉读出与线① OCR 产物/参考答案一致（79% + 四类任务；页脚起始页 20），**建议升级 `verified_cross_modal`（待人工确认原始块↔合并块映射与坐标系后生效）**；本支线未复用 OCR 结果。
   - `visual_only` 5 条：检查发现 S02-012/014/199/208 的**原始 PDF 文字层（PyMuPDF `get_text`）已含全部关键字符串**（图注/轴标注/数值/行列标签），视觉正确结果与之相符，**建议改为 `verified_cross_modal`（待人工复核生产抽取能否拿到这些文字块及坐标归属）**；S02-188 的文字层无 `yellow`、无 Fig. 6 轴标签，**维持 `visual_only`**。
   - `verified_cross_modal` 4 条（S02-013/017/172/184）：原有升级依据成立，逐条写入实际一致/不一致依据（模型读错不改变证据状态，只说明模型不可靠）。
   - `verified_text` 3 条 T3 公式：维持 `verified_text`；C 条件视觉与文字层公式一致，可作交叉核验但不能替代文字层原件。
8. **是否建议进入阶段 1**：**建议进入，但只作为「按需触发的视觉核验/补读通道」进入，不作为默认全文 OCR、不替代文字层/FTS 基线、不改生产代码**。优先用于：扫描页 OCR 冲突复核、小字补充核验、整页定位后的目标区域补读；高风险场景：密集表格列对齐、整页多图选择、极小标点/括号字形、多小问输出规范。保留本次协议并增加 JSON Schema 校验/修复、强制 `answer` 为字符串且逐项回答、禁止信任自报 bbox、表格按单元格/列裁剪再试。

---

## 1. 实际读取的文件清单（路径 + 读了什么）

| 文件/目录 | 读取内容与用途 |
|---|---|
| `docs/stage0/01_repo_baseline.md` | 全文 427 行：线①/线②边界（线①冻结、线②唯一评估对象）、五档证据状态含 `ocr_unverified`、0.6 拆四段、0.6.3 降级为只读观察、0.6.4 仅问答线解析对照、禁止全局「砍 OCR」措辞 |
| `docs/stage0/04_eval_baseline_report.md` | 全文 163 行：0.3 现有问答基线 300 条总分 71.00%、T4 17.50%、T3 62.50%、T5 70.00%、`visual_only` 53.85%、`verified_cross_modal` 62.07%；确认现有文本问答缺图表/表格/公式视觉证据；本轮智谱剩余预算 109 张的出处 |
| `evals/stage0/02_eval_set_samples.jsonl` | 300 行逐条读取（只读、未修改）：统计 evidence 五档分布 `verified_text 214 / ocr_unverified 33 / verified_cross_modal 29 / visual_only 13 / conflict 11`；通道 `text-layer 216 / visual 42 / ocr 42`；题型与文档分布；筛选视觉/扫描/公式候选时读取 `question / answer_draft / evidence_basis / visual / ocr / block_ids / page / doc_sha256` 等字段 |
| `experiments/stage0/visual_probe.py` | 全文 99 行：前序 7 图探针的 prompt、JSON 输出约定、从 `backend/.env` 读 `ZHIPU_API_KEY` 的方式（不打印） |
| `experiments/stage0/visual_probe_results.json` | 全文 72 行：前序 7 张图（D1_p7/D3_p9/D4_p7/D4_p8/D5_p3/D5_p5/D10_p6）原始返回与 usage，用于识别前序 PoC 已暴露的错误（D4_p7 误读 Fig.8、D4_p8 relight SSIM 误读 91.05） |
| `experiments/stage0/probe_t5.py` | 全文 100 行：前序 T5 页面渲染（150dpi）与调用/重试方式；文件内 `PATH_MAP` 仅用于理解已有 PoC 口径，本支线不把本地 PDF 路径写入报告 |
| `.stage0_work_0.2/corpus.json` | 读取结构：15 文档 `{sha256,n_pages,pages[{page,text,w,h,n_images}]}`；读取 `meta.json` 的 D1–D10 页数/字节数；用于确认选中页的页面尺寸/文本层长度 |
| `.stage0_work_0.2/t5_visual_results.json` | 读取键与 usage：34 张前序 T5 视觉图（键 D1_p3…D3_p19），合计 105,445 token；与 `visual_probe_results.json` 7 张合计 41 张，核对「阶段 0 累计已用 41 张」 |
| `.stage0_work_0.2/renders_conflict/D9_p1.png`、`D10_p1.png`、`.stage0_work_0.2/renders/D10_p6.png` | 目视检查扫描页版式、标题/发文字号/正文位置，用于设计派生 ROI |
| `.stage0_work_0.2/renders_t5/`、`renders_conflict/` | 目录清单（文件名/大小），未修改；本实验所有新图写入独立外部目录 `.stage0_work_0.2/06a_vision/images/`，共 54 张、约 17MB |
| `backend/.env` | 仅由脚本在内存中读取 `ZHIPU_API_KEY` 值用于请求头；**未回显、未写入任何文件/结果/日志**；未读取其它键值 |
| 选中文档 PDF（按 `doc_sha256` 在工作区匹配定位） | 用 PyMuPDF 打开并核对 sha256 与评测集 `doc_sha256` 一致（全 15 篇均能匹配，本实验用 7 篇：D1/D2/D3/D4/D5/D9/D10）；读取页面 `rect / mediabox / rotation / get_text / get_text("words") / search_for`，用于 ROI 定位、文字层对照、渲染。报告不写本地 PDF 路径，只用代号+sha256 前缀 |
| `.stage0_work_0.2/06a_vision/_inspect/*.png`（本支线生成的检查裁剪） | 110dpi 目视核查每个 ROI 是否覆盖目标（含发现 3 处评测 bbox 错位/过紧）；仅用于核查，不提交 |

> 说明：本支线使用既有 `experiments/stage0/.venv`（Python 3.13.14，已含 PyMuPDF 2.3）以只读方式运行，**未安装任何依赖、未改该 venv、未新建额外 venv**。未读取/修改其它支线目录（`05_hybrid/`、`07_mcp/`、`08_security/` 等）。

---

## 2. 样本选择与实验参数

### 2.1 样本选择依据与完整 sample_id 列表

从 300 条评测集中按「覆盖题型 × 证据状态 × 视觉/扫描情形 × 文档多样性」人工目的性抽取 **18 条**（非随机分层，不对 300 条做总体推断）：

- 图表/图注 T5（6 条）：轴/刻度/图例、多面板散点、雷达图数值标注、子图颜色编码、多图消融网格；
- 表格 T4（3 条）：密集数值表跨列、分组表头、括号内外口径；
- 公式/上下标 T3（3 条）：范数/叉积/导数点、上下标与负号、帽子符号与逆矩阵幂；
- 扫描页 OCR 冲突 T8（4 条）：中文扫描件错字、英文扫描件大写 I/l、发文字号括号、二维码说明碎片；
- 扫描页 OCR 复用 T1/T2（2 条）：大段正文百分比+任务列表、页脚小字起始页码；
- 文档覆盖 D1/D2/D3/D4/D5（原生文字层+矢量图）、D9/D10（纯扫描图像页）；证据状态覆盖 `visual_only` 5、`verified_cross_modal` 4、`verified_text` 3、`conflict` 4、`ocr_unverified` 2；题型覆盖 T1/T2/T3/T4/T5/T8。

选中文档代号与 sha256 前缀（与评测集一致，脚本已逐篇校验完整 sha256）：

| 代号 | sha256 前缀（12 位） | 用途 |
|---|---|---|
| D1 | `f192c6023d93` | 图表/图注、T3 公式 |
| D2 | `5903800d274b` | T3 公式 |
| D3 | `321b498a6bbb` | 图表（双面板散点+颜色条） |
| D4 | `c58d172a6326` | 图表、密集表格、T3 公式 |
| D5 | `880c3dc72cb9` | 分组表头表格、整页多图 |
| D9 | `41d0e7529fee` | 英文扫描页（标题、正文、页脚页数） |
| D10 | `6af528a5fb32` | 中文扫描通知（错字、发文字号、二维码说明） |

完整 sample_id 列表（18 条）：

`S02-012, S02-014, S02-188, S02-199, S02-208, S02-184, S02-013, S02-017, S02-172, S02-113, S02-115, S02-124, S02-030, S02-274, S02-278, S02-280, S02-026, S02-104`

样本配置与每条件 ROI（`roi` 为 PDF 页面点坐标，左上原点；详见 `experiments/stage0/06a_vision/samples.json`）：

| sample_id | 文档/页 | 题型 | 评测证据状态 | 组 | 页码/问题摘要 | 裁剪 ROI（pt）与来源 |
|---|---|---|---|---|---|---|
| S02-012 | D3 p9 | T5 | visual_only | chart | Fig.5 左右纵轴比值、右侧颜色条量与范围 | [30,48,565,256] `eval.bbox` |
| S02-014 | D4 p7 | T5 | visual_only | chart | Fig.7 消融网格行/列数及标签 | [50,232,300,358] `eval.bbox` |
| S02-188 | D1 p8 | T5 | visual_only | chart | 图5/图6 轨迹坐标轴标签与颜色 | [54,267.4,531.5,665.5] `eval.bbox` |
| S02-199 | D4 p1 | T5 | visual_only | chart | Fig.1 Quality-Efficiency 四项最佳 PSNR | [51.5,213.1,560.6,370.4] `eval.bbox` |
| S02-208 | D5 p6 | T5 | visual_only | chart | Figure 4 两面板横纵轴及图注语义 | [312,50,570,425] `derived`（见 §2.2） |
| S02-184 | D1 p3 | T5 | verified_cross_modal | chart | FIG.1(a) 颜色编码 τ 的起止色与取值 | [317,52.1,562.1,447.6] `eval.bbox` |
| S02-013 | D4 p8 | T4 | verified_cross_modal | table | Table 1 Ours 行 relight 三值 | [50,76,562,318] `eval.bbox` |
| S02-017 | D5 p5 | T4 | verified_cross_modal | table | Table 1 ParVL-1B (4,4) Average 四值 | [54,70,558,298] `eval.bbox` |
| S02-172 | D4 p8 | T4 | verified_cross_modal | table | Table 1 Ours Runtime(min) 括号口径 | [50,76,562,318] `eval.bbox` |
| S02-113 | D1 p4 | T3 | verified_text | formula | Eq.(11) 曲率 κ(τ) 表达式 | [115,432,310,476] `derived` |
| S02-115 | D1 p7 | T3 | verified_text | formula | Eq.(34) PT 作用在 \|JKM⟩ 的结果 | [88,630,312,670] `derived` |
| S02-124 | D2 p11 | T3 | verified_text | formula | Eq.(5) 残差 A x̂−b 等于什么 | [228,76,550,116] `derived` |
| S02-030 | D10 p6 | T8 | conflict | scan_conflict | OCR「遂选」对照原页规范词 | [90,132,780,222] `derived`（见 §2.2） |
| S02-274 | D9 p1 | T8 | conflict | scan_conflict | 标题 OCR「Al」对照原页末词 | [25,25,610,185] `derived`（见 §2.2） |
| S02-278 | D10 p1 | T8 | conflict | scan_conflict | 发文字号 OCR「【2026]」对照原页 | [560,245,800,300] `derived`（见 §2.2） |
| S02-280 | D10 p7 | T8 | conflict | scan_conflict | 第二二维码说明 OCR 碎片对照原页 | [125,504.6,490.9,908.3] `eval.bbox` |
| S02-026 | D9 p1 | T1 | ocr_unverified | scan_ocr_unverified | 引用文章约百分之多少律所用 AI、用于哪些任务 | [337,512,626,705] `derived` |
| S02-104 | D9 p1 | T2 | ocr_unverified | scan_ocr_unverified | 该文在 AALL Spectrum 起始页码 | [38,768,430,814] `derived` |

### 2.2 裁剪 ROI 的来源与评测 bbox 问题（如实披露）

- **9 条直接使用评测集 `visual.bbox`**：S02-012/014/188/199/184/013/017/172/280（110dpi 检查确认覆盖目标；S02-014 的 bbox 确实只含 Fig.7 4×7 网格，前序 PoC 曾因用「图像并集框」误含 Fig.8，这次不改评测 bbox）。
- **4 条因评测 `visual.bbox` 是整页或无 bbox 而改用派生 ROI**：
  - S02-208：评测 bbox 为整页 `[0,0,612,792]`，会让 B 条件与 A 条件完全同图；派生 ROI `[312,50,570,425]` 覆盖 Fig.4 两面板、图例和完整图注（目标图正文之外的整页上下文由 A 条件承担）。
  - S02-113/115/124：T3 为 `text-layer` 题，`visual` 为 null；ROI 由 PDF 文本块坐标（Eq.(11)/(34)/(5) 所在文本块）确定并用 110dpi 裁剪目视核对公式完整。
- **3 条实测发现评测 `visual.bbox` 错位/过紧，改用修正 ROI**（**不修改评测集**，只在本实验记录，供 0.2 复查）：
  - S02-030：评测 bbox `[78,138,230,175]` 实际截到首行「择优推荐与全」，不包含目标「按照赛项专业分类遴选产生」；修正 ROI `[90,132,780,222]` 覆盖前两行（首位「遴」在第二行行首）。
  - S02-274：评测 bbox `[25.4,24.7,609.3,148.3]` 只到标题第二行，漏掉第三行 `in the Age of AI`；修正 ROI `[25,25,610,185]` 覆盖完整三行标题。
  - S02-278：评测 bbox `[553.4,164,856.8,227.1]` 截到红头大字下缘笔画，不是发文字号；修正 ROI `[560,245,800,300]` 覆盖「组委会发〔2026〕006号」整行。
- **2 条无 visual bbox（ocr_reuse 题）派生 ROI**：S02-026 覆盖右栏正文段落（OCR 块 p0_b3 的 79% 与任务列表）；S02-104 覆盖页脚 `20 AALL SPECTRUM | WWW.AALLNET.ORG`。两处均经 110dpi 裁剪目视核对。
- 所有选中页 `rotation=0`、`rect=mediabox`；坐标原点为页面左上角；渲染使用 PyMuPDF `page.get_pixmap(dpi=..., clip=...)`。本次未发现旋转/CropBox 偏移，但 D10/D9 的评测 bbox 错位说明历史标注坐标未与页面点坐标严格对齐，0.6.3 映射核对需注意。

### 2.3 三个对照条件

| 条件 | 图像内容 | DPI | 说明 |
|---|---|---|---|
| `A_page150` | 整页，不裁剪 | 150 | 模拟整页视觉直读；保留版面上下文，也包含无关正文/其它图表干扰 |
| `B_roi150` | 仅目标 ROI 裁剪 | 150 | 模拟按版面/标注裁剪出目标图、表、公式或扫描片段 |
| `C_roi300` | 同一目标 ROI 裁剪（放大 2×） | 300 | 测试更高 DPI 对上下标、括号、表格数字的改善 |

图像像素尺寸实测（记录于 `06a_vision_results.json` 每条 `image_px/image_bytes/image_sha256_prefix12`）：
- A：1241×1754（D3 p9）、1275×1650（D1/D2/D4/D5）、1323×1717（D9 p1）、1860×2629（D10 p1/p6/p7）；
- B：宽 407–1438 px、高 84–842 px（最小 S02-113 407×92，最大 S02-030 1438×188 / S02-280 763×842 / S02-274 1219×334）；
- C：宽 813–2875 px、高 167–1683 px（最小 S02-115 934×167，最大 S02-030 2875×375 / S02-280 1526×1683）。

### 2.4 统一输出协议（每次调用同一模板，只替换图像类型/尺寸/页码/问题）

每次请求 payload：`model=glm-4v-flash`、`temperature=0.0`、`max_tokens=800`、单张 PNG base64 image_url + 下述 text prompt。完整逐次 prompt 已保存在 `06a_vision_results.json` 各条 `prompt` 字段中。

```text
你是文档问答的视觉读取器。只依据本轮提供的这一张图像作答，不使用外部知识，不猜测、不编造。
图像类型：{A 整页150dpi / B 目标区域裁剪150dpi / C 同范围放大裁剪300dpi 的说明}
图像像素尺寸：宽 {w} px，高 {h} px（坐标原点在图像左上角，x 向右、y 向下）。
页码：这是原始文档的第 {page} 页（页码从 1 起，供 page 字段填写）。
问题：{question}

请只输出一个 JSON 对象（不要 Markdown 代码块、不要任何额外文字），字段固定如下：
{"answer": "简洁答案；必须写出题目要求的数值/符号/术语，保持原样的大小写、上下标、括号和单位",
 "evidence_quote": "支撑答案的图像内短原文或图形标签（不超过 60 字）；纯图形特征则简短描述",
 "page": {page}, "bbox": [x0, y0, x1, y1], "confidence": "high|medium|low", "unreadable": false}
要求：
1) bbox 为支撑答案的证据区域在本次输入图像中的像素坐标（左上为原点，x0<x1，y0<y1）；无法定位时填 null。
2) 若图像中找不到作答所需信息、或文字/符号太小无法辨认，answer 填 "无法从图像确认"，unreadable 填 true；不要编造。
3) 多小问的题目要逐项回答，不要遗漏。
```

`A` 的图像类型说明为「整页渲染图（150 dpi，未裁剪）。画面中可能有多张图、表格或正文，请先定位与问题相关的图/表/区域，不要被无关内容干扰。」；`B` 为「目标区域的裁剪图（150 dpi，从整页按页面坐标裁剪得到）。画面只包含与问题相关的局部区域（可能含少量上下文）。」；`C` 为「目标区域的放大裁剪图（300 dpi，裁剪范围与 150 dpi 裁剪图相同）。画面只包含与问题相关的局部区域，细节更大。」。**不向模型透露 `question_type`、`evidence_status`、参考答案或目标 bbox**。

判级定义（`06a_vision_grades.json`）：`C`=correct（要点完整正确，间距/记法小差异可接受）；`P`=partial（部分要点缺失或不精确，无凭空编造核心事实）；`F`=fail（核心事实错误/读错图或列）；`X`=parse_fail（原始返回不是合法 JSON，内容可能仍可部分使用，另行注明）。`key_checks`（预注册短 token）仅作辅助统计，不作为判级替代。

---

## 3. 实际运行命令与调用量

### 3.1 运行命令

```bash
# 工作目录：<repo>（docwise-web，分支 stage0-baseline）
# 冒烟：首个样本的 A 条件（计入 54 张总额）
experiments/stage0/.venv/Scripts/python.exe experiments/stage0/06a_vision/run_vision_baseline.py --smoke --max-attempts 60
# 全量：剩余 53 个条件；脚本按 sample_id+condition 断点续跑，已成功的跳过
experiments/stage0/.venv/Scripts/python.exe experiments/stage0/06a_vision/run_vision_baseline.py --max-attempts 60 --sleep 1.2
# 汇总统计（不再调用 API）
experiments/stage0/.venv/Scripts/python.exe experiments/stage0/06a_vision/summarize_vision_baseline.py
```

- 解释器：既有 `experiments/stage0/.venv`（Python 3.13.14，PyMuPDF 2.3），只读使用，未装包。全量运行耗时约 4 分 56 秒（后台任务日志时间；54 次串行调用含每次 1.2s 间隔）。
- 原图输出到外部工作目录 `.stage0_work_0.2/06a_vision/images/`（54 张 PNG，约 17MB，不入库）；调用明细 `.stage0_work_0.2/06a_vision/calls_log.jsonl`；文档路径映射仅存于外部 `doc_paths.json`（不入库、不出现在报告）。

### 3.2 调用量、token、延迟与限流

| 条件 | 成功调用 | prompt tokens | completion tokens | total tokens | 均延迟 ms | 最大延迟 ms | JSON 可解析 | 尝试次数含重试 |
|---|---|---|---|---|---|---|---|---|
| A 整页 150dpi | 18 | 67,314 | 2,256 | 69,570 | 4,919.4 | 7,079 | 17/18 | 18 |
| B 裁剪 150dpi | 18 | 15,579 | 2,260 | 17,839 | 3,559.6 | 6,177 | 18/18 | 18 |
| C 裁剪 300dpi | 18 | 38,667 | 2,271 | 40,938 | 4,352.3 | 9,985 | 17/18 | 18 |
| **合计** | **54** | **121,560** | **6,787** | **128,347** | — | — | **52/54** | **54** |

- **限流/重试记录**：`calls_log.jsonl` 共 54 行，全部 `HTTP 200`、`ok=true`、`images_sent=1`；**0 次 429/5xx、0 次网络错误、0 次重试**；限额保护阈值设为 60 次（含重试），实际 54 次未触发停止。
- **阶段 0 累计口径**：前序已用 41 张（`visual_probe_results.json` 7 张 + `.stage0_work_0.2/t5_visual_results.json` 34 张，与 0.3 报告「累计 41、余 109」一致）；本轮 **+54 = 95 张**（≤150），**剩余 55 张**。
- **密钥**：仅运行时从 `backend/.env` 读 `ZHIPU_API_KEY` 放请求头；结果/日志/报告/脚本均不含 key 值；未调用 DeepSeek；未调用 SiliconFlow；未使用检索/重排模型。

---

## 4. 汇总结果

### 4.1 三条件总体

| 条件 | n | correct | partial | fail | parse_fail | 严格通过率 | 加权均分 | 均延迟 ms | total tokens | key_hits(answer) | key_hits(answer+quote) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A 整页 150dpi | 18 | 8 | 6 | 3 | 1 | **44.44%** | 61.11% | 4,919 | 69,570 | 62.3% | 75.4% |
| B 裁剪 150dpi | 18 | 7 | 10 | 1 | 0 | **38.89%** | 66.67% | 3,560 | 17,839 | 68.1% | 79.7% |
| C 裁剪 300dpi | 18 | 10 | 5 | 2 | 1 | **55.56%** | 69.44% | 4,352 | 40,938 | 69.6% | 79.7% |
| **合计** | **54** | **25** | **21** | **6** | **2** | **46.30%** | **65.74%** | — | **128,347** | — | — |

> `key_hits` 为预注册短 token 在 `answer` / `answer+evidence_quote` 中的命中率，仅作辅助；例如 S02-026 三条件 `answer` 只有 79%、短 token 命中低，但 `evidence_quote` 含完整句（全文本命中高），故人工判 `P` 而非 `F`。

### 4.2 按样本组 × 条件（C/P/F/X）

| 组（样本数） | A 整页150 | B 裁剪150 | C 裁剪300 |
|---|---|---|---|
| chart 图表/图注（6） | 2C / 1P / 2F / 1X | 1C / 5P | 4C / 1P / 1X |
| table 表格（3） | 2C / 1P | 2C / 1F | 1C / 2F |
| formula 公式（3） | 2P / 1F | 1C / 2P | 2C / 1P |
| scan_conflict 扫描冲突（4） | 3C / 1P | 2C / 2P | 2C / 2P |
| scan_ocr_unverified 扫描OCR复用（2） | 1C / 1P | 1C / 1P | 1C / 1P |

### 4.3 按题型 × 条件

| 题型（n） | A 整页150 | B 裁剪150 | C 裁剪300 |
|---|---|---|---|
| T1（1） | 0C / 1P | 0C / 1P | 0C / 1P |
| T2（1） | 1C | 1C | 1C |
| T3（3） | 2P / 1F | 1C / 2P | 2C / 1P |
| T4（3） | 2C / 1P | 2C / 1F | 1C / 2F |
| T5（6） | 2C / 1P / 2F / 1X | 1C / 5P | 4C / 1P / 1X |
| T8（4） | 3C / 1P | 2C / 2P | 2C / 2P |

### 4.4 按评测证据状态 × 条件

| 证据状态（n） | A 整页150 | B 裁剪150 | C 裁剪300 |
|---|---|---|---|
| visual_only（5） | 2C / 2F / 1X | 1C / 4P | 3C / 1P / 1X |
| verified_cross_modal（4） | 2C / 2P | 2C / 1P / 1F | 2C / 2F |
| verified_text（3） | 2P / 1F | 1C / 2P | 2C / 1P |
| conflict（4） | 3C / 1P | 2C / 2P | 2C / 2P |
| ocr_unverified（2） | 1C / 1P | 1C / 1P | 1C / 1P |

### 4.5 其他质量指标

- **JSON 协议合规**：52/54（96.3%）；解析失败 2 条：S02-188 C（`"answer": { { ... } }` 花括号重复）、S02-208 A（`evidence_quote` 对象尾逗号/格式错误）。两条原始文本内容仍可部分阅读，已保留在结果 JSON 中未丢弃。
- **unreadable 标记**：54 次调用中 `unreadable=true` 为 **0 次**；模型即使读错（如 S02-013 SSIM、S02-278 括号）也都给 `confidence=high`。→ **模型自报 confidence 与正确率不校准，不能单独作为可信度门槛**。
- **`answer` 字段类型漂移**：模型经常返回对象/数组/字符串混用（如 `{"rows":4,...}`、`"5.4(10.4)"`），且多小问时会漏答（S02-026）。协议未强校验类型；阶段 1 需改为强约束字符串/逐项数组并做 schema 校验与重问。
- **bbox 自定位**：如 §0 第 5 条，A 条件 14 个数值有效 bbox 中仅 6 个与目标 ROI 有交集、0 个 IoU≥0.3、3 个中心在目标内；B/C 条件大量返回整图框（B 7 个 full-image、C 4 个 full-image）或全 None；**不能把模型自报 bbox 直接当证据位置**。

### 4.6 完整逐条结果表（18 样本 × 3 条件 = 54 行）

> 等级：C=correct，P=partial，F=fail，X=parse_fail；`延迟/token` 为该次调用实测；完整原始返回、prompt、图像尺寸、page、bbox、usage 见 `06a_vision_results.json`；判定理由全文见 `06a_vision_grades.json`。

| # | sample_id | 条件 | 等级 | 延迟ms / tokens | 模型答案摘录（截断） | 判定要点 |
|---|---|---|---|---|---|---|
| 1 | S02-012 | A | C | 5452 / 3428 | 左 11.3/7.7，右 6.2/7.7；Distance 0–12 kpc | 四项全对（读图注+图） |
| 2 | S02-012 | B | P | 6177 / 1290 | 左纵轴=`[NeII]15.6/[NeII]12.8`；色条 Distance 0–12 | 左纵轴错（取了横轴标签），缺右纵轴 |
| 3 | S02-012 | C | C | 5569 / 3125 | 左 11.3/7.7，右 6.2/7.7；Distance (kpc) (0,12] | 全对（区间记号瑕疵） |
| 4 | S02-014 | A | F | 6471 / 3297 | 4 行 4 列；W/O Distill/Distill/GT；Split-Sum Rendering | 整页误读 Fig.8，非 Fig.7 |
| 5 | S02-014 | B | P | 5454 / 777 | rows 4；columns 8；列标签 A1–A5,Ours(Full),GT | 行列标签对，列数写成 8（应 7） |
| 6 | S02-014 | C | P | 3768 / 1335 | 同 B | 同 B |
| 7 | S02-188 | A | F | 4367 / 3298 | 轴 X,Y；图5 蓝；图6 绿 | 轴缺 τ/χX/χY/χZ，颜色错 |
| 8 | S02-188 | B | P | 4573 / 1661 | 图5 蓝+绿；图6 蓝+黄；轴 X,Y | 颜色基本对，轴只给 X,Y |
| 9 | S02-188 | C | X | 6322 / 4758 | 原始 JSON 重复花括号；内容约同 B | 解析失败；内容近似 partial |
| 10 | S02-199 | A | C | 3602 / 3294 | 23.4 / 28.9 / 20.7 / 26.9 dB | 四项全对 |
| 11 | S02-199 | B | C | 3869 / 1076 | 23.4 / 28.9 / 20.7 / 26.9 dB | 四项全对 |
| 12 | S02-199 | C | C | 5446 / 2332 | 23.4 / 28.9 / 20.7 / 26.9 dB | 四项全对 |
| 13 | S02-208 | A | X | 6558 / 3340 | 原始 JSON 尾逗号；左图横轴 `Latency(s)`，缺图注语义 | 解析失败；内容不完整 |
| 14 | S02-208 | B | P | 5389 / 1183 | 轴正确；图注标签 `Pv,Pi`、标记形状 `Pi` | Pl 误读为 Pi |
| 15 | S02-208 | C | C | 9985 / 2799 | 轴两面板正确；标签 Pv:Pl、颜色 Pv、标记形状 Pl | 全对 |
| 16 | S02-184 | A | P | 3473 / 3259 | `[000] to yellow at τ=τR=π` | 起始色写坏，终点对；quote 对 |
| 17 | S02-184 | B | P | 5196 / 1079 | dark blue→yellow；τ=0 与 τ=τR | 终点缺 π |
| 18 | S02-184 | C | C | 5823 / 2754 | dark blue τ=0 → yellow τR=π | 全对 |
| 19 | S02-013 | A | P | 5690 / 3299 | PSNR 26.94；SSIM 91.05；LPIPS 1.39 | SSIM 错（应 91.73，取了 roughness 列）；其余对 |
| 20 | S02-013 | B | F | 3041 / 1264 | PSNR 26.94；SSIM 91.05；LPIPS 43.93 | 后两项均错（LPIPS 成 SSIM metallic 列） |
| 21 | S02-013 | C | F | 4482 / 3315 | PSNR 26.94；SSIM 91.05；LPIPS 43.93 | 同 B |
| 22 | S02-017 | A | C | 3371 / 3278 | General 39.0；Math 28.0；OCR 75.9；All 50.5 | 全对 |
| 23 | S02-017 | B | C | 3284 / 1244 | 39.0 / 28.0 / 75.9 / 50.5 | 全对 |
| 24 | S02-017 | C | F | 4041 / 3138 | General 39.0；Math 75.9；OCR 50.5；All 50.5 | 分组列错位 |
| 25 | S02-172 | A | C | 5251 / 3241 | `5.4(10.4)` | 全对 |
| 26 | S02-172 | B | C | 2790 / 1218 | `5.4(10.4)` | 全对 |
| 27 | S02-172 | C | C | 3940 / 3265 | `5.4(10.4)` | 全对 |
| 28 | S02-113 | A | P | 6755 / 3270 | `κ(τ)=‖̈Γ×˙̇Γ‖/‖˙Γ‖³` | 结构在，导数点错乱 |
| 29 | S02-113 | B | P | 3171 / 613 | LaTeX：`\dot{\mathbf{r}} × \ddot{\mathbf{r}} / \|\dot{\mathbf{r}}\|^3` | 结构对，Γ 写成 r |
| 30 | S02-113 | C | C | 5196 / 788 | LaTeX：`\dot{\Gamma} × \ddot{\Gamma} / \|\dot{\Gamma}\|^3` | 全对 |
| 31 | S02-115 | A | F | 3093 / 3235 | `-(-1)^{J-M}\|JK-M⟩` | 多出负号 |
| 32 | S02-115 | B | P | 1810 / 556 | answer 仅 `\|JK-M⟩`；quote 有完整式 | answer 缺系数与前缀；quote 对 |
| 33 | S02-115 | C | P | 2232 / 704 | 同 B | 同 B |
| 34 | S02-124 | A | P | 4925 / 3397 | `A x̂ - b = -(I+RA)^(-1)b` | 漏中间 `-x̂/R` |
| 35 | S02-124 | B | C | 4104 / 603 | `-x̂/R = -(I+RA)^-1 b` | 正确回答“等于什么”；quote 全式 |
| 36 | S02-124 | C | C | 3825 / 821 | 同 B | 同 B |
| 37 | S02-030 | A | C | 4950 / 6570 | 遴选 | 正确，纠正 OCR“遂选” |
| 38 | S02-030 | B | C | 4272 / 883 | 遴选 | 正确 |
| 39 | S02-030 | C | C | 2223 / 1869 | 遴选 | 正确 |
| 40 | S02-274 | A | C | 2844 / 3393 | AI | 正确，纠正 OCR“Al” |
| 41 | S02-274 | B | C | 2102 / 1047 | AI | 正确 |
| 42 | S02-274 | C | C | 3482 / 2609 | AI | 正确 |
| 43 | S02-278 | A | P | 7079 / 6572 | 组委会发`[2026]`006号 | 未还原六角括号〔〕 |
| 44 | S02-278 | B | P | 2340 / 595 | 组委会发`[2026]`006号 | 同 A |
| 45 | S02-278 | C | P | 1691 / 820 | 组委会发`[2026]`006号 | 同 A |
| 46 | S02-280 | A | C | 4917 / 6628 | 服务号…；订阅号: CMIT | 含“订阅号: CMIT”，全对 |
| 47 | S02-280 | B | P | 2000 / 1337 | answer 仅 CMIT | 缺“订阅号：”前缀；quote 含全称 |
| 48 | S02-280 | C | P | 4099 / 3832 | answer 仅 CMIT | 缺“订阅号：”前缀 |
| 49 | S02-026 | A | P | 3616 / 3405 | 79 percent | 缺四类任务；quote 含完整句 |
| 50 | S02-026 | B | P | 2109 / 835 | 79 percent | 同 A |
| 51 | S02-026 | C | P | 3973 / 1776 | 79 percent | 同 A |
| 52 | S02-104 | A | C | 6136 / 3366 | 20 | 正确 |
| 53 | S02-104 | B | C | 2391 / 578 | 20 | 正确 |
| 54 | S02-104 | C | C | 2245 / 898 | 20 | 正确 |

---

## 5. 失败/低分情形与典型 case

### 5.1 密集表格：列漂移跨条件持续，裁剪放大不保证修复
- **S02-013（D4 p8，T4，verified_cross_modal，ROI [50,76,562,318]）**：问题是 Table 1 Ours 行 relight 列的 PSNR / SSIM(%) / LPIPS(%)。人工核对文字层坐标：Ours 行 13 列数值为 `23.38, 28.86, 20.68, 26.94, 83.28, 91.05, 43.93, 91.73, 2.90, 1.69, 8.62, 1.39, 5.4(10.4)`，SSIM relight 列（x≈364–384）为 **91.73**，LPIPS relight 列（x≈500–521）为 **1.39**。模型 A 输出 `{"PSNR":"26.94","SSIM(%)":"91.05","LPIPS(%)":"1.39"}`（SSIM 取到 roughness 列 91.05）；B/C 输出 `{"PSNR":"26.94","SSIM(%)":"91.05","LPIPS(%)":"43.93"}`（LPIPS 取到 SSIM metallic 列 43.93）。**结论**：模型对密集表格跨列对齐稳定失败，裁剪/300dpi 反而让列关系更混淆；需要列/单元格级裁剪或专门表格结构提示，不能靠全表图。
- **S02-017（D5 p5，T4，ROI [54,70,558,298]）**：A/B 正确读出 ParVL-1B (Pv=4,Pl=4) Average 组 `39.0 / 28.0 / 75.9 / 50.5`；C（300dpi 裁剪）输出 `{"General":39.0,"Math":75.9,"OCR":50.5,"All":50.5}`，分组列平移。**结论**：同一表格不同条件不稳定，随机性/布局敏感；不能一次调用定论。
- **S02-172（同表同页，Runtime(min) 单元格）**：三条件均正确 `5.4(10.4)`。说明同一张表上「单值/带括号小数」比跨 4 列对齐容易。

### 5.2 整页多图/多子图：读错图或漏要素
- **S02-014（D4 p7，T5，ROI [50,232,300,358]）**：A 整页输出 `rows 4, columns 4, rows=[Albedo,Roughness,Metallic,Split-Sum Rendering], columns=[W/O Distill,Distill,GT]`，即复现前序 PoC 的「把 Fig. 8 当 Fig. 7」错误；B/C 裁剪后输出 `rows 4, rows=[Albedo,Roughness,Metallic,Relight], columns=[A1,A2,A3,A4,A5,Ours(Full),GT]` 但把列数写成 8（实际 7 列）。**结论**：裁剪 ROI 能解决选错图；仍需对计数做规则校验（列标签列表长度=7）。
- **S02-188（D1 p8，T5）**：A 只读出 `坐标轴 X,Y`、图5 仅蓝色、图6 误给绿色；B 读出两图颜色（图5 蓝+绿、图6 蓝+黄）但轴仍缺 τ 与 χX/χY/χZ；C 原始 JSON 花括号重复解析失败（内容近似 B）。参考答案要求轴标签 `τ, χ̂X(τ), χ̂Y(τ), χ̂Z(τ)` 与图5 蓝/绿、图6 蓝/黄；即使最佳条件也只到 partial。**结论**：多子图小标注（希腊字母+上下标）仍是视觉弱项；C 的输出格式合规也要治理。
- **S02-208（D5 p6，T5，eval bbox 是整页）**：A 整页 JSON 尾逗号失败且只给部分轴信息（左图横轴误写 `Latency(s)`，缺图注语义）；B 裁剪 150dpi 轴基本正确但把 `Pl` 读成 `Pi`；C 裁剪 300dpi 输出完整正确（`Latency / Sample (s)`、`Avg. Score`、`Peak GPU Memory (GB)`、`Avg. Score`；标签 `Pv:Pl`、颜色 `Pv`、标记形状 `Pl`）。**结论**：含图注语义的图，300dpi 裁剪最稳；整页 150dpi 受多图正文干扰且模型 JSON 易出错。

### 5.3 公式/上下标：整页 150dpi 不可靠，300dpi 裁剪显著更好但符号细节仍会漂
- **S02-113（D1 p4，T3，Eq.(11)）**：A 输出 `κ(τ)=‖̈Γ(τ)×˙̇Γ(τ)‖/‖˙Γ(τ)‖³`（导数点错乱）；B 输出正确结构的 LaTeX 但把 Γ 写成 `\mathbf{r}`（partial）；C 输出 `κ(τ)=\frac{\|\dot{\Gamma}(\tau)\times\ddot{\Gamma}(\tau)\|}{\|\dot{\Gamma}(\tau)\|^3}`（correct）。
- **S02-115（D1 p7，T3，Eq.(34)）**：A 输出 `-(-1)^{J-M}|JK-M⟩`（多负号，fail）；B/C answer 只给 `|JK-M⟩`（partial），但 `evidence_quote` 含完整 `PT|JKM⟩ = (-1)^{J-M}|JK-M⟩`——说明模型实际读出公式但 `answer` 摘要不完整，评分/产品契约需规定 answer 必须写全式或允许引用 quote 校验。
- **S02-124（D2 p11，T3，Eq.(5)）**：A 输出 `A x̂-b=-(I+RA)^-1 b`（漏中间 `-x̂/R`，partial）；B/C 输出 `-x̂/R=-(I+RA)^-1 b`（按问题“A x̂−b 等于什么”可判 correct，且 quote 为全式）。T3 组 C 条件 2/3 correct，B 1/3，A 0/3。

### 5.4 扫描页 OCR 冲突：大字号冲突可纠正，小字形/括号细节不可靠
- **成功**：S02-030（D10 p6）：OCR 块 p5_b0 为「遂选产生」，三条件均答「遴选」，`evidence_quote` 为「评审专家由主办方按照赛项专业分类遴选产生」；S02-274（D9 p1）：OCR 块 p0_b2 为 `in the Age of Al`，三条件均答 `AI`（quote 完整标题 `...in the Age of AI`）。大字号扫描正文在整页 150dpi 即可读对。
- **部分成功/失败**：S02-278（D10 p1）：OCR 为「组委会发【2026]006号」，原页为「组委会发〔2026〕006号」（子 Agent 110dpi 裁剪目视核对）；模型三条件均输出「组委会发`[2026]`006号」：纠正了 OCR 的不配对括号，但用半角方括号而非六角括号〔〕，判 partial。**精确字形冲突需要人工核验或更高倍率/专用字符校验，不能直接自动化替换 OCR 文本**。
- **碎片二维码说明**：S02-280（D10 p7）：OCR 拆为 CMH/订说/号：/MI，目标「订阅号：CMIT」。A 整页答出「订阅号: CMIT」（另附正确服务号信息，correct）；B 裁剪 answer 只写 `CMIT`（quote 含「订阅号：CMIT」，partial）；C 裁剪 answer/quote 均只 `CMIT`（partial）。小字说明需裁剪/放大，同时要求模型输出完整标签前缀。

### 5.5 扫描正文任务列表遗漏与协议问题
- **S02-026（D9 p1，T1，ocr_unverified）**：问题有 2 问（百分比 + 哪些任务）。三条件 `answer` 均只给 `79 percent`，但 `evidence_quote` 均含完整句 `...primarily for tasks like e-discovery, legal research, document review, and contract analysis.` → 均判 partial。**原因更可能是输出格式/`answer` 摘要习惯而非视觉读不到**；阶段 1 需让模型把 `answer` 结构化逐项填满，或在评分时允许用 quote 补充。
- **JSON 解析失败 2 例**：S02-208 A（`evidence_quote` 对象内尾逗号 + 结构错误）、S02-188 C（`"answer": { { ... } }` 花括号重复）。均为可读文本但非法 JSON；需 schema 校验 + 一次修复重问（预算允许时）或鲁棒抽取。
- **`confidence` 过度自信**：错误输出仍标 `high`（S02-013、S02-017 C、S02-278、S02-014 A 等）；`unreadable` 全 false。置信度字段只能作提示不能作准入门槛。

---

## 6. 证据状态对照（五档规则；仅本支线 18 样本）

> 判定规则：`verified_cross_modal` 升级必须给出实际依据（视觉读出与文字层/图注/OCR 原文核验一致）；仅图像可支持才留 `visual_only`；OCR 与页面矛盾为 `conflict`；直接复用 OCR 未核验为 `ocr_unverified`；无法确认标「待人工核验」。**不修改 `evals/stage0/02_eval_set_samples.jsonl`，以下均为建议。**

| sample_id | 评测状态 | 本支线视觉实测 | 建议状态/动作与依据 |
|---|---|---|---|
| S02-012 | visual_only | A/C correct；B partial；视觉正确结果=左 11.3/7.7、右 6.2/7.7、Distance(kpc) 0–12 | **建议升级 `verified_cross_modal`（待人工）**：PDF 原生文字层含 `PAH 11.3 m / PAH 7.7 m`、`PAH 6.2 m / PAH 7.7 m`、`Distance (kpc)`、刻度 `0 2 4 6 8 10 12` 及 Fig.5 图注 `Left: PAH 11.3 µm/7.7 µm. Right: ...`，与视觉一致；需人工确认生产 `task_blocks` 是否实际抽取到这些文字块及其归属 |
| S02-014 | visual_only | B/C 行列标签正确（列数误写 8）；A 误读 Fig.8 | **建议升级 `verified_cross_modal`（待人工，附条件）**：文字层含 `Fig. 7.` 图注、列标签 `A1 A2 A3 A4 A5 Ours(Full) GT`、行标签 `Albedo Roughness Metallic Relight`，视觉标签与之一致；列数 7 可由文字层标签计数确认（不采信模型“8 列”）；需人工复核文字块顺序与坐标 |
| S02-188 | visual_only | B 颜色对但轴标签缺；A fail；C parse fail | **维持 `visual_only`**：文字层无 `yellow`、无 Fig.6 轴/颜色描述（仅有 Fig.2 的 blue/green/red 描述），颜色与 3D 轴标注仅视觉可支持；模型仅部分读出，待更强视觉/人工 |
| S02-199 | visual_only | A/B/C 均 correct（23.4/28.9/20.7/26.9 dB） | **建议升级 `verified_cross_modal`（待人工）**：文字层 p1 直接含 `Quality-Efficiency Chart` 与 `Albedo PSNR Best: 23.4 dB ... Relight PSNR Best: 26.9 dB`，与三条件视觉一致 |
| S02-208 | visual_only | C correct；B partial（Pl→Pi）；A parse fail | **建议升级 `verified_cross_modal`（待人工）**：文字层含 `Latency / Sample (s)`、`Peak GPU Memory (GB)`、`Avg. Score`、图例 `Pv =1 ... Pl =4`、`Figure 4: Performance–cost trade-offs...`，与 C 条件视觉一致 |
| S02-184 | verified_cross_modal | C correct；A/B partial（起始色写坏/缺 π） | **维持 `verified_cross_modal`（依据成立）**：文字层/图注含 `from dark blue at τ = 0 to yellow at τ = τR = π`，C 条件视觉完全一致；A/B 的遗漏属模型输出问题，不影响证据状态 |
| S02-013 | verified_cross_modal | A partial，B/C fail；SSIM 91.05（应 91.73） | **维持 `verified_cross_modal`（依据成立）**：文字层坐标与人工渲染页确认 Ours relight 为 PSNR 26.94 / SSIM 91.73 / LPIPS 1.39；视觉模型结果不可采信，不能以之替代文字层；数据集标注无需改 |
| S02-017 | verified_cross_modal | A/B correct；C fail（列错位） | **维持 `verified_cross_modal`**：文字层与 A/B 视觉一致为 39.0/28.0/75.9/50.5；C 模型错位仅说明模型稳定性差 |
| S02-172 | verified_cross_modal | A/B/C 均 correct 5.4(10.4) | **维持 `verified_cross_modal`**：三条件视觉均与文字层/表注一致 |
| S02-113 | verified_text | C correct；A/B partial | **维持 `verified_text`**：文字层原文直接支持；C 视觉与文字层一致可作交叉核验；B 符号 Γ→r、A 点符号乱，不能替代文字层 |
| S02-115 | verified_text | A fail；B/C partial（quote 全式） | **维持 `verified_text`**：文字层含完整公式；视觉 answer 不完整/符号错，仅 quote 提示模型可读符号但不足以替代文字层 |
| S02-124 | verified_text | B/C correct；A partial | **维持 `verified_text`**：文字层 Eq.(5) 完整；B/C 视觉与文字层等式链一致 |
| S02-030 | conflict | A/B/C 均「遴选」 | **维持 `conflict`（实测强化）**：OCR 块 p5_b0 为「遂选」，三条件视觉均读出「遴选」，OCR 文本与页面视觉冲突确认；采纳视觉前仍需人工签核块映射 |
| S02-274 | conflict | A/B/C 均 `AI` | **维持 `conflict`（实测强化）**：OCR p0_b2 为 `Al`，三条件视觉均读 `AI`，冲突确认 |
| S02-278 | conflict | A/B/C 均「[2026]」（应〔2026〕） | **维持 `conflict`（方向确认、精确字形待人工）**：OCR「【2026]」与页面括号不配对冲突；模型纠正为成对括号但未还原六角括号〔〕；110dpi 人工目视为〔2026〕，需更高倍率人工复核原字符 |
| S02-280 | conflict | A correct「订阅号: CMIT」；B/C partial 仅 CMIT | **维持 `conflict`（实测强化）**：OCR p6_b4–b7 为 `CMH / 订说 / 号： / MI`，原页第二二维码说明为「订阅号：CMIT」；A 完整读出、B quote 完整，视觉与 OCR 冲突确认 |
| S02-026 | ocr_unverified | A/B/C partial：answer 79 percent；quote 含 79% 与四类任务 | **建议升级 `verified_cross_modal`（待人工）**：视觉独立从原页读出 `roughly 79 percent ... e-discovery, legal research, document review, and contract analysis`，与线① OCR/参考答案一致；未复用 OCR；升级前需按 0.6.3 要求核对原始块↔合并块映射/坐标系并人工签核 |
| S02-104 | ocr_unverified | A/B/C correct 20（页脚 20 AALL SPECTRUM） | **建议升级 `verified_cross_modal`（待人工）**：视觉三条件独立读出页脚起始页码 20，与 OCR 块/参考答案一致；同样待人工确认映射与坐标 |

> 汇总：4 条 `conflict` 全部 4/4 定性确认（精确字形 3/4：S02-030、S02-274、S02-280 的 A 条件；S02-278 与 S02-280 B/C 为部分精确）；`ocr_unverified` 2/2 独立视觉与 OCR 一致，建议升级待人工；`visual_only` 中 4 条原始 PDF 文字层其实含全部关键字符串，建议复核是否改为 `verified_cross_modal`，S02-188 维持 `visual_only`。

---

## 7. 未核实事项与限制

1. **参考答案未人工签核**：所选 18 条 `answer_draft` 仍全部 `pending_human_verification`；本文等级为子 Agent 人工规则判定，边界例（S02-012 范围记号 `(0,12]`、S02-124 B/C 是否算完整回答、S02-278 partial/fail）需人工裁定。
2. **0.6.3 映射/坐标系未测**：`ocr_unverified` 升级所需的「线①原始块↔合并块」映射、旋转/CropBox/DPI/原点核对未在本支线执行；本轮仅确认页面 `rotation=0/rect=mediabox`，但发现 3 处评测 bbox 与页面坐标不吻合，说明历史标注坐标不可直接沿用。
3. **文字层 vs 生产抽取差异**：我们用 PyMuPDF 直接读 PDF 原生文字层发现 S02-012/014/199/208 的关键字符串实际存在；但生产 `backend` 抽取/翻译后的 `task_blocks` 是否保留这些矢量图文字、位置归属是否可用，**未核实**，因此 `visual_only→verified_cross_modal` 仅为待人工复核建议。
4. **模型/接口行为**：仅测 `glm-4v-flash`（免费），未测其它视觉模型、未做故障注入/超时/并发；平台是否对上传图做内部缩放/压缩未核实（从 prompt tokens 看整页扫描约 6,570 tokens、裁剪小图约 555–4,758 tokens，差异明显）；未实验重试预算以外的降级路径。
5. **样本规模与偏差**：18 条为人工目的性抽样，非随机/非分层概率样本，且题量小（每组 2–6 条），不能外推为 300 条总体通过率；与 0.3 文本基线 71.00% 不可直接比较（本子集本身是图表/公式/表格/扫描难题，且对 `verified_text` 仅选 T3）。
6. **人工目视范围**：ROI 裁剪用 110dpi 预览图逐一目视核对覆盖；未对全部 54 张原图做双人复核；S02-278 的〔〕字形需在 300dpi 原图由人工最终确认。
7. **未做**：未评测翻译线 BabelDOC/PDFMathTranslate；未做 OCR 横向比较/替换；未引入 PaddleOCR/Tesseract；未调 DeepSeek/SiliconFlow；未改生产代码/已有文档/已有脚本/评测集；未读 `.env` 其它键值。

---

## 8. 是否建议进入阶段 1（仅问答/Agent 线）

**建议：进入阶段 1，但定位为「按需视觉直读/核验通道」，不是默认全文 OCR、不是替代文字层与检索基线。**

推荐保留与改进：
1. **触发策略**：优先用视觉做「文字层/OCR 冲突复核、扫描页小字补读、图表/公式/表格局部补读」；普通扫描正文继续优先复用线①产物（`ocr_unverified`），不为每页默认上视觉。这与 0.1 报告中「按需触发、两条线独立」的边界一致。
2. **图像条件**：本实验 C（ROI 裁剪 300dpi）总体最好（strict 55.56%，图表 4/6 correct、公式 2/3 correct），但 token 约为 B 的 2.3 倍、延迟与 A 相近；B（裁剪 150dpi）最便宜（token 17,839，均延迟 3.56s）但 partial 多（10/18），适合粗定位；A（整页 150dpi）只在需要版面上下文/大字号扫描页时用（扫描冲突 3/4 correct，整页 token 高约 6,600/扫描页或 3,300/原生页）。**建议两段式**：先整页 150dpi 定位（或复用版面/OCR 块坐标）→ 对目标区域裁剪 300dpi 精读；对密集表格进一步按列/单元格裁剪，而非整表。
3. **协议与工程护栏**：保留 JSON 字段 `answer / evidence_quote / page / bbox / confidence / unreadable`，但阶段 1 需：① 强制 `answer` 为字符串且**逐小问完整回答**（避免 S02-026/280/115 漏项）；② JSON Schema 校验，失败时修复或按预算重问（本次 2/54 解析失败）；③ **不把模型自报 bbox 当证据位置**（A 条件 IoU≥0.3 为 0/14），证据锚用已知 ROI/裁剪页框 + 页码；④ 记录每次调用 usage/延迟/重试（沿用本次 `calls_log` 思路）；⑤ 保留原始返回以便审计。
4. **风险与验收门槛**：上视觉核验的结论必须人工抽检/签核后才会升级为 `verified_cross_modal`；对 `conflict` 项，小字形/括号（S02-278）不可自动替换 OCR 文本，需高倍率或人工确认；对 `verified_text` 公式/表格，视觉只作交叉核验，不能覆盖文字层原件。
5. **阶段 0 不改生产**：本支线未形成任何生产改动；证据适配（新增 `VisualArtifact`、字段/索引）与 Provider 层设计留给后续阶段。

---

## 9. 本支线交付物（均未自行 git add/commit/push）

仓库内新增（仅本支线文件）：
- `docs/stage0/06a_vision_baseline_report.md`（本报告）
- `experiments/stage0/06a_vision/run_vision_baseline.py`（采集脚本：按 ROI 渲染三条件、调用 glm-4v-flash、统一 prompt、记录 usage/延迟/重试/预算守卫、断点续跑）
- `experiments/stage0/06a_vision/samples.json`（18 样本、ROI、shas 记录说明、条件定义、预注册 key_checks）
- `experiments/stage0/06a_vision/06a_vision_results.json`（54 条完整记录：prompt、raw response、parsed、usage、latency、image_px/bytes/sha、roi/clip）
- `experiments/stage0/06a_vision/06a_vision_grades.json`（54 条人工判定与理由）
- `experiments/stage0/06a_vision/summarize_vision_baseline.py`（汇总/统计/bbox 分析脚本，不调用 API）
- `experiments/stage0/06a_vision/06a_vision_summary.json`（总体/分组/分条件/逐条汇总）
- `experiments/stage0/06a_vision/06a_vision_usage_summary.json`（调用量/token/延迟/预算/限流汇总）

仓库外临时目录（大图与运行日志，不入库；位于工作区 `docwise-web项目/.stage0_work_0.2/06a_vision/`）：
- `images/`（54 张 PNG，约 17MB；命名 `<sample_id>__<condition>.png`）
- `calls_log.jsonl`（54 次 HTTP 尝试逐条日志：时间、sample/condition、attempt、http_status、latency、usage）
- `doc_paths.json`（仅本地定位 PDF 的相对路径映射，不入库、不进报告）
- `_inspect/`（ROI 目视核查裁剪图）
