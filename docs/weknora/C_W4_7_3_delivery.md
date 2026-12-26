# C-W4.7-3 交付单（页眉/页脚元数据豁免 + S02-278 视觉探针，2026-12-26）

- 分支：`refactor/weknora-parser`（worktree `.weknora_worktrees/parser`）
- 基线：`e86f726`（`origin/refactor/weknora-agent-integration`，`git fetch + merge --ff-only` 成功；未合并集成分支，等 A 核验）
- 外部调用：**DeepSeek 0**；**GLM glm-4v-flash 3 次**（≤3 上限，探针用，见 §4）；**BGE/rerank 0**；子 Agent 0
- 未合并 `main`、未迁主库、未切默认开关、未重建语料副本（由 A 做）、未改共享契约/共享字段/`evidence_coverage.py`/`parsers/base.py`/`routers`/`worker`/前端/B/D/`engine/**`/翻译 OCR/受保护两文件

## 1. 改动文件

- `backend/app/services/structured_parser.py`
- `backend/tests/test_weknora_c_w4_7_3_margin_metadata.py`（新增 5 用例）

## 2. 页眉/页脚/页码过滤的元数据豁免（通用规则，非单题特判）

在 `structured_parser._normalize_pymupdf` 的页边过滤环节（复用 `evidence_coverage.filter_source_blocks` 的边界区判定：上边距 `y1 ≤ 10% page_h`、下边距 `y0 ≥ 88% page_h`）后增加元数据豁免；**不修改共享 `evidence_coverage.py`**。

### 2.1 保留规则（命中任一即保留，`block_type="other"`）
- **强元数据**：URL / 域名（`www.`、`http(s)://`、`.org/.com/.net/.edu/.gov/.io/.cn` 等）、DOI（`doi:`/`doi.org`/`10.xxxx/`）、email、ISSN/ISBN、`Vol./No./Issue/pp./pages a-b`、中文 `第N卷/第N期/卷N/期N`；
- **弱元数据（页码+文本）**：含 1–3 位页码 token（排除 1900–2100 的四位年份）且同时含 ≥2 个英文词（≥3 字母）或中文词（≥2 字），如 `20 AALL SPECTRUM`；
- **明确排除**：纯页码短语（`22`、`Page 1 of 2`、`Article number, page 1 of 2`、`第 1 页`、`- 1 -`）、装饰性 stamp（`arXiv:...`、`preprint`、`manuscript no.`、`A&A proofs`、`publication date`、`astronomy & astrophysics`）不豁免，仍按噪声过滤；
- 仅年份（如 `Journal of Tests 2026`）不当作页码，**纯装饰性重复页眉仍过滤**。

### 2.2 标记与保留方式（沿用现有块类型/字段，不新增共享字段）
- 保留块使用现有枚举 `block_type="other"` 作为页边元数据标记（不混入 `body`）；原 `text` 原样保留，`bbox` 保留；内部 `_margin_metadata` 仅用于跳过列表/脚注分类；
- 清洗/防代理字符逻辑继续生效（`sanitize_text`）；不写新字段、不改契约；
- 检索口径：`markdown_v2` 将 `other` 映射为 `other` 节点，`ChunkerV2` 把 `other` 纳入 `_PLAIN_NODE_TYPES` 生成普通文本 chunk，因此页脚原文可被 FTS/向量/rerank 检索到（是否与相邻正文合并由既有 chunker 规则决定，不保证独立 chunk 边界）。

### 2.3 误留/误删权衡
- 保留重复的「期刊名+页码/URL/卷期」页脚会带来少量重复文本噪声（每页 1 块），但换取元数据可检索（S02-104 需要起始页码）；纯装饰重复页眉（无页码/URL/卷期）仍过滤；
- 页面中偶发的 URL/卷期正文若恰在页边会被保留为 `other`（视为元数据而非噪声），可接受。

## 3. D9 实测（整篇 OCR，真实源文件，无模型）

命令：`structured_parser.parse_document(scan-en-paper.pdf, engine="pymupdf", extract_tables=False)`

- `status=ok`；warning：`已过滤 0 个页眉/页脚/页码/无内容块（不进入正文）；保留 4 个含可检索元数据的页边块（block_type=other，不并入正文）`
- 4 个页脚元数据块全部保留为 `other`：
  - p1 `p0_b12`：`20AALLSPECTRUMIWWW.AALLNET.ORG`
  - p2 `p1_b8`：`JULY/AUGUST2026|AALLSPECTRUM21`
  - p3 `p2_b6`：`22AALLSPECTRUMIWWW.AALLNET.ORG`
  - p4 `p3_b15`：`JULY/AUGUST2026|AALLSPECTRUM23`
- D9 p1 块数 12 → 13（含页脚）；修复前这些块被重复模式过滤（A 实测新语料 D9 无页脚）。

## 4. S02-278 视觉探针（只探不接 QA，GLM 共 3 次）

- 路径：`parsers.evidence_draft.read_vision_drafts`（VisionIngestWorker 底层同一 C 视觉草稿入口）→ `vision_read.read_region_for_document` → `glm-4v-flash`；`mode="ocr"` 的 D10 ParseArtifact（doc_id=10、pid=25）；**未落库、未改 QA/提示词/契约**。
- 调用 3 次（≤3 上限）：
  1. 第 1 次 bbox `[500,20,892,170]`：模型调用完成但脚本读错返回字段，未落盘（状态未知；该区域实际只有大标题上方空白，无可读发文字号）；
  2. 第 2 次同 bbox：`status=invalid_response`（视觉模型未给出有效答案，`failure_state=visual_unavailable`，无草稿，不伪造）；
  3. 第 3 次精确定位 bbox `[500,242,820,285]`（先本地渲染原页确认发文字号位置）：**成功**。
- 成功结果（`.tmp_c_w47/probe278.json`，仓库外）：
  - `status=ok`、`degraded=false`；1 条草稿 `draft_kind="vision"`、`block_type="vision"`、`source_channel="vision"`、`evidence_status="visual_only"`；
  - `text`：`组委会发〔2026〕006号`（**含正确六角括号〔2026〕**，`has_bracket_2026=true`）；
  - `evidence_key=ev:10:p0_b1`、`block_id=p0_b1`、`page=1`、`ordinal=1`；`source_locator={document_id:10, parse_artifact_id:25, page:1, bbox:[500,242,820,285], block_id:"p0_b1", ...}`；`vision.checks.text_layer_available=false`、`cross_verified=false`、`evidence_status=visual_only`（OCR 产物按设计不升 `verified_cross_modal`）。
- **与现有证据契约兼容性**：草稿字段与 `Evidence` 契约对齐（document_id/parse_artifact_id/evidence_key/text/source_channel/evidence_status/page/block_id/source_locator/ordinal/status），`EvidenceDraft.to_evidence()` 可直接转 Evidence；未新增共享字段。
- **接入 proposal（需 A 裁决，C 不自行接 QA）**：
  1. **触发规则**：仅对 OCR 产物（`mode="ocr"`）页边块做定向视觉补读；确定性候选如「页眉/页脚 OCR 文本含不配对括号（`【...]`/`[...）` 等）或 OCR 块与同页重复模式冲突」；不泛化全页视觉调用，不针对题号特判；
  2. **证据键冲突**：草稿 `evidence_key=ev:10:p0_b1` 与现有 OCR 证据同键；若直接落库会覆盖/冲突。建议 A 裁决：视觉核对作为新版本 supersede OCR 证据（保留 `visual_only`/`conflict` 标注、记录 bbox/原 OCR 文本），或用独立键（如 `ev:10:p0_b1:vision`）与 OCR 证据并存；
  3. **上下文拼接**：`evidence_status=visual_only` 的视觉证据如何进入检索/ContextPacker（是否给 T8/原图核对类问题召回、是否与 OCR 文本并列提示冲突）；`vision_ingest` 落库后需重建 chunk/索引，属 A/B 管线；
  4. **成本控制**：仅触发式少量调用，沿用现有 `vision_read` 每文档/每日预算；本次仅探针 3 次，未接生产路径。

## 5. 测试

- 新增 `backend/tests/test_weknora_c_w4_7_3_margin_metadata.py`（5 用例）：
  1. 页脚 `20AALLSPECTRUMIWWW.AALLNET.ORG` 类（页码+期刊名+URL）保留为 `other`，warning 含“保留 N 个”；
  2. 纯页码（`1`/`2`）与装饰性重复页眉 `Journal of Tests 2026` 仍过滤；
  3. 卷期 `Vol. 12, No. 3, pp. 45-60`、URL、`第 3 卷 第 2 期` 保留，`Page 1 of 2` 纯页码短语过滤；
  4. `arXiv:` / `A&A proofs: manuscript no.` stamp 仍过滤；
  5. 页脚 `other` 块进入 Evidence 与 Chunker chunk 文本（可检索）。
- C 相关回归（W4.7-3 + W4.7-2 + W4.7-1 清洗 + W4.7 公式表 + parser*/evidence*/w4_* + evidence_coverage）：**275 passed**（真实输出）；
- `ruff check .`：`All checks passed!`；
- 全量后端：**1665 passed**（基线 1660 + 新增 5）。

## 6. 全量后端测试

- 命令：`python -m pytest -q --basetemp=<workspace>/.tmp_pytest_c_w473_full`
- 结果：**1665 passed, 2 warnings in 209.44s**（基线 1660 + 新增 5；EXIT=0）

## 7. 限制

1. 页脚元数据块标为 `other`，chunker 可能将其与同页相邻 plain 节点合并（文本仍可检索，但独立 chunk 边界不保证）；如需严格独立 chunk 由 B/A 侧规则决定。
2. 仅识别英文/中文常见元数据模式；未穷举所有期刊页眉格式；纯刊名无页码/URL/卷期的重复页眉仍过滤（避免噪声）。
3. 视觉探针只验证单页 D10 p1 发文字号；未接生产触发/落库/上下文拼接（等 A 裁决）；第 1 次探针因 bbox 选错且脚本读错字段未留结果，第 2 次 invalid_response，第 3 次成功，3 次均计入调用量。
4. 未重建语料副本、未跑 shadow/12 题/20 题/300 题；DeepSeek 0。

## 8. 回退

- 改动仅 `structured_parser.py` 与新增测试；可整体 `git revert <实现提交>`；无 schema/迁移/开关/共享字段/共享文件变更。
