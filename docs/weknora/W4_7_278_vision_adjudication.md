# W4.7 S02-278 视觉证据接入裁决（proposal，只裁决不接入；A，2026-12-26）

- 依据：C-W4.7-3 交付单 §4（`vision_read.read_region_for_document` → `glm-4v-flash` 探针第 3 次成功：`text=组委会发〔2026〕006号`、`source_channel=vision`、`evidence_status=visual_only`、`evidence_key=ev:10:p0_b1`、`source_locator` 含 page/bbox/block_id；未落库未接 QA）。
- 裁决范围：共享契约/证据键/触发规则/检索与 ContextPacker 进入方式/落库重建成本；**本波不改 QA、不改共享字段、不接入**，避免 20 题多变量。
- 外部调用：本裁决无模型调用。

## 1. 共享契约裁决（冻结方向）

1. **独立视觉键与 OCR 证据并存，不 supersede 覆盖**：
   - OCR 证据保持原键 `ev:{document_id}:{block_id}`（如 `ev:10:p0_b1`）、原 `text=组委会发【2026]006号`、原 `source_channel=ocr`，**不归档/不覆盖**；
   - 视觉证据使用独立键 **`ev:{document_id}:{block_id}@vision`**（如 `ev:10:p0_b1@vision`；保持 3 段冒号格式，避免 `split(":", 2)` 解析歧义），`source_channel="vision"`、`evidence_status="visual_only"`、`text=组委会发〔2026〕006号`；
   - `source_locator` 保留 `page/bbox`，并记录 `parent_ocr_evidence_key`（`ev:10:p0_b1`）与 `parent_ocr_text`（原 OCR 文本）于现有 `source_locator` JSON（不新增共享字段/schema 列）；
   - 同一 `parse_artifact_id` 下两行并存（evidence_key 不同，不触发唯一约束冲突）。
2. **引用与 source_id**：视觉块在 chunk/检索层的 `source_id` 使用 `{block_id}@vision`（如 `p0_b1@vision`），与 OCR 的 `p0_b1` 区分，保证 ContextPacker 按 source_id 去重时两者都能进入上下文；前端/引用展示将 `@vision` 映射回原块 `p0_b1` 高亮（D 侧后续小改）；`_keep_known_sources`/`known_ids` 同时接受两者。
3. **不新增共享字段/不改 `evidence_coverage.py`/不改 `parsers/base.py`**；`evidence_status` 沿用既有枚举 `visual_only`（OCR 产物按设计不升 `verified_cross_modal`）。

## 2. 触发规则（确定性、非单题特判）

- 仅对 `mode="ocr"` 的 ParseArtifact 页边块（页眉/页脚/页码区或 `block_type=other` 的页边元数据块）触发；
- 命中任一确定性异常才调用视觉：
  1. OCR 文本含不配对括号（`【...]`、`[...）`、`(...】` 等）或关键数字/年份被括号包裹异常；
  2. OCR 块文本与同页重复页眉/页脚模式冲突（同位置模式与页脚模式不一致）；
  3. OCR 文本置信/字符损坏特征（替换符 U+FFFD、控制符残留、乱码比例超阈值）；
- 不泛化全页视觉调用，不按题号/问题文本触发，不做单题特判；
- 预算：沿用 `vision_read` 每文档/每日上限；每次触发仅读取 bbox 区域（1 次 glm-4v-flash），无异常不调用。

## 3. 检索与 ContextPacker 进入方式

- 落库后需重建该文档的 generation（`generation.build_generation`）生成视觉块 chunk（同页、同 bbox、`source_channel=vision`、`evidence_status=visual_only`、`source_id=p0_b1@vision`）；
- 检索：视觉块与普通 chunk 同池参与 FTS/dense/rerank，不做题号特判；同页 OCR 块与视觉块都可被召回；
- ContextPacker：两者 source_id 不同（`p0_b1` vs `p0_b1@vision`），均可作为 direct 进入上下文（受统一预算约束）；`claims`/`citation_check` 对 `p0_b1@vision` 正常存在校验；前端高亮时映射回 `p0_b1`；
- 展示：`evidence_status=visual_only` 保留，UI 需标注“视觉核对（未与原文字层交叉验证）”，不冒充 `verified_cross_modal`。

## 4. 落库与重建成本

- 落库：`persist_vision_drafts` 写 Evidence（现有表，无需 schema 迁移）；**不动主库**，先在隔离副本演练；
- 重建：对触发文档重建 generation（本地 CPU 数秒/文档；新视觉 chunk 需 1 次免费 bge-m3 嵌入，其余 chunk 缓存命中）；无数据库迁移/无默认开关变化；
- 视觉调用：仅触发文档 1 次/区域（glm-4v-flash，免费/低成本），沿用现有预算；
- 评测成本：新语料副本需重抽/重建受影响文档（D10 等），金标按 page+anchor_quote 重映射；预计对 shadow R@5 影响有限（新增少量视觉块），但需重新跑 shadow 复核后再开题。

## 5. 本波裁决与后续

- **裁决：采纳“独立视觉键并存、不 supersede OCR”方向；触发规则按 §2；本波只裁决不接入**，不改 QA/共享字段/契约/schema，避免 20 题多变量；
- 下一波建议由 A 实现 `persist_vision_drafts` 独立键 + generation 重建 + source_id `@vision` 映射（A 独占/共享字段变更需提案），B 验证检索排序与预算，D 映射 `@vision` 高亮与 visual_only 标注；C 提供确定性触发判定/预算；
- 在接入前，S02-278 仍按“文字层无正确写法（仅 OCR 误识）”处理，不要求纯文本链路答对，不用提示词猜测括号。
