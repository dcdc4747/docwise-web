# W4.7 回归题/上下文拒答题对齐与统一分类表（A，2026-12-26）

数据来源：
- W4.6 300 题最终验收：`.weknora_w4_eval/out/eval300/w46_300_20261226_041029.json`（候选 `be72a7e`；204 correct / 35 partial / 61 incorrect）
- W4.5 严格评测：`.weknora_w4_eval/out/strict/answers_locked_w4strict.jsonl` + `judge_results_w4strict.jsonl`（226 correct / 23 partial / 51 incorrect）
- B 组只读拒答分析：`.weknora_w4_eval/b_refusal_ro/B_W4_6_refusal_analysis.md`（78 条 `insufficient_evidence` 分类）
- 评测集：`evals/stage0/02_eval_set_samples.jsonl`（参考答案用 `answer_draft`）

## 1. 12 道回归题与 6 道上下文拒答题的对齐

- **12 道回归题**（口径：W4.5 判 correct → W4.6 判 incorrect 且 `answer_status=insufficient_evidence`）：
  `S02-017, S02-064, S02-094, S02-100, S02-104, S02-108, S02-119, S02-144, S02-262, S02-273, S02-278, S02-281`
- **6 道上下文拒答题**（口径：证据已在上下文、模型仍 `insufficient_evidence`，B 审计）：`S02-064, S02-094, S02-104, S02-108, S02-144, S02-260`
- **交集（5 题）**：`S02-064, S02-094, S02-104, S02-108, S02-144`
- **并集（13 题）**：上列 12 + `S02-260`
- **计数说明**：12 清单 12 条 + 6 清单 6 条 = **18 条目**（其中 5 题重复出现在两清单，去重后 13 题）。`S02-260` 在 W4.5 为 correct、W4.6 为 **partial**（`insufficient_evidence`），不是 incorrect，故不在这 12 道“变 incorrect”清单内；若按“旧 correct → 新拒答（任意非 correct）”宽口径则为 13 题（12 incorrect + 1 partial）。

### 1.1 13 题题目/参考映射（覆盖 18 条目）

| 题号 | 文档 | 类型 | 问题 | 参考答案（answer_draft） | 归属 | W4.5 → W4.6 |
|---|---|---|---|---|---|---|
| S02-017 | D5 | T4 | Table 1 中 ParVL-1B (Pv = 4, Pl = 4) 在右侧 Average 组的 General、Math、OCR、All 四个值分别是多少？ | General = 39.0；Math = 28.0；OCR = 75.9；All = 50.5。 | 回归12 | correct → incorrect（insufficient_evidence） |
| S02-064 | D10 | T1 | 报名及作品提交的赛程时间截至何时？ | 2026年10月23日23:59:59 | 回归12 / 上下文6 | correct → incorrect（insufficient_evidence） |
| S02-094 | D13 | T2 | 截至 2025 年 1 月，我国生成式 AI 用户规模是多少？预计到 2030 年国内 AIGC 市场规模将如何？ | 截至 2025 年 1 月用户规模达 2.49 亿人；预计至 2030 年国内 AIGC 市场规模将突破万亿元。 | 回归12 / 上下文6 | correct → incorrect（insufficient_evidence） |
| S02-100 | D4 | T2 | 根据 Table 1，GS-PI（Ours）在 albedo 上的 PSNR 为 23.38 dB，MaterialAnything 为 15.25 dB。请计算 GS-PI 相比 MaterialAnything 在 albedo PSNR 上提高了多少 dB，并判断是否超过 8 dB。 | 23.38 − 15.25 = 8.13 dB，因此 GS-PI 在 albedo PSNR 上比 MaterialAnything 高 8.13 dB，超过 8 dB。 | 回归12 | correct → incorrect（insufficient_evidence） |
| S02-104 | D9 | T2 | 该文在 AALL Spectrum 的起始页码是多少？ | 20（页脚为 20 AALL SPECTRUM \| WWW.AALLNET.ORG）。 | 回归12 / 上下文6 | correct → incorrect（insufficient_evidence） |
| S02-108 | D10 | T2 | 报名及作品提交的赛程截止时间是什么？ | 2026年10月23日23:59:59 | 回归12 / 上下文6 | correct → incorrect（insufficient_evidence） |
| S02-119 | D2 | T3 | 在 Theorem 3.1 中，参数 τ 被定义为哪些量的最大值？ | τ = max(B, log κ, log(1/ε))。 | 回归12 | correct → incorrect（insufficient_evidence） |
| S02-144 | D13 | T3 | 文中AIGC这一缩写的含义是什么？ | AIGC指生成式人工智能（Artificial Intelligence Generated Content）。 | 回归12 / 上下文6 | correct → incorrect（insufficient_evidence） |
| S02-260 | D12 | T7 | 文中“MDA framework”中的 MDA 代表哪三个英文词？请保留英文原词并给出中文解释。 | MDA 代表 Mechanics、Dynamics、Aesthetics，即机制、动态、美学；文中称其为理解游戏的形式化方法。 | 上下文6 | correct → partial（insufficient_evidence） |
| S02-262 | D13 | T7 | 文中“精细化似然模型”区分了哪两条信息加工路径？请保留英文原词并解释。 | 该模型区分 central route（中心路径）与 peripheral route（边缘路径）：中心路径下消费者认知投入较高，关注内容逻辑性、专业性与论据强度；边缘路径下更依赖视觉呈现、情绪氛围、信源吸引力等外围因素。 | 回归12 | correct → incorrect（insufficient_evidence） |
| S02-273 | D10 | T7 | 文中提到的官方微信“服务号：数媒引力场”原名是什么？ | 原名是“数媒竞赛”。 | 回归12 | correct → incorrect（insufficient_evidence） |
| S02-278 | D10 | T8 | OCR 块 p0_b1 把发文字号识为“组委会发【2026]006号”；对照原页右上角发文字号，正确写法是什么？ | 正确写法为“组委会发〔2026〕006号”（六角括号〔〕包住年份，方括号未配对是 OCR 误识）。 | 回归12 | correct → incorrect（insufficient_evidence） |
| S02-281 | D10 | T8 | OCR 块 p7_b2 把落款单位识为“全国大学生数字媒体科技作品波创意竞赛组委”；对照原页落款，哪一字被误识、正确为何字？ | “波”为误识，正确应为“及”：“全国大学生数字媒体科技作品及创意竞赛组委会”。 | 回归12 | correct → incorrect（insufficient_evidence） |

## 2. W4.6 78 条 `insufficient_evidence` 统一分类表（B 审计口径）

| 类别 | 计数 | 占 78 | 其中 incorrect | 说明/代表题号 |
|---|---|---|---|---|
| 正确拒答（题目本身不可答/参考答案即“未提供”） | 16 | 20.5% | 0（16 correct） | T8 类：014,028,030,284,287,290–300 |
| 解析缺失：公式/符号/上标/文本残缺 | 26 | 33.3% | 24（+2 partial） | 004,005,008,037,067,068,069,072,074,112–125,139,146,147,265 等 |
| 解析缺失：图/表/视觉/OCR 内容未入语料 | 23 | 29.5% | 18（+5 partial） | 012,013,015,020,042,085,100,172,175,176,177,184,188,190,199,212,228,273,274,278,279,280,281 |
| 检索/上下文未送达（证据在语料但未进上下文） | 5 | 6.4% | 5 | 041,045,106,232,017 |
| 证据已入上下文但模型仍拒答（口径/长上下文忽略） | 6 | 7.7% | 5（+1 partial） | 064,094,104,108,144,260 |
| 题目/参考答案要求超出语料（中文译文缺英文原词） | 2 | 2.6% | 2 | 261,262 |
| **合计** | **78** | **100%** | **54 incorrect + 8 partial + 16 correct** | |

- 按性质：工程可修 11（检索未送达 5 + 上下文拒答 6，14.1%）；解析/语料 49（62.8%）；题目/参考答案 18（23.1%）。
- 与 W4.6 判定分布自洽：78 条拒答 = 54 incorrect + 8 partial + 16 correct；W4.6 总判定 204 correct / 35 partial / 61 incorrect，其中非拒答的 incorrect 7、partial 27。
- W4.7 第一阶段优先修工程可修部分：提示词/仲裁（6 题上下文拒答 + 12 题回归中的口径回归）+ 一次受限补召回（表/图/公式缺失、重复挤占；覆盖检索未送达中的部分场景）；解析层公式/表格/图注由 C 组按公式 > 图表 > 表格推进。
