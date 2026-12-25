# C-W4.5 交付单：结构覆盖审计 + 第一批 fixture + parser/evidence 缺陷修复

- 组/任务：C（解析多模态）/ W4.5（通用文档结构第一，论文结构适度强化）
- 分支：`refactor/weknora-parser`；worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`
- 基线：`381a89ac3a525df04069daea873b1794ccaa08fa`（`refactor/weknora-agent-integration`，已 `fetch + merge --ff-only`）
- 授权文件：`decouple/parsers/**`、`evidence_builder.py`、`services/structured_parser.py`、C 自有测试/fixture、`docs/weknora/C_*.md`
- 未触碰：`parsers/base.py`、共享文件（`models/contracts/config/main/db/conftest`）、`routers/**`、`worker.py`、`frontend/**`、B/D 文件、`engine/**`、翻译线 OCR、两处受保护改动；未合并 `main`、未强推、未写/迁移主库、默认开关全 false、未调任何模型

## 1. 交付物

1. **结构覆盖审计**：`docs/weknora/C_W4_5_structure_audit.md`（矩阵/缺陷/建议/待批准字段/fixture 清单）
2. **第一批 fixture（五类 + 双栏 + 中英混合）**：`docs/weknora/fixtures/` 下 7 个 JSON
   - `parse_artifact_v2_captions_sample.json`（图注/表题）
   - `parse_artifact_v2_footnotes_sample.json`（脚注，真实 DOCX 解析器产出）
   - `parse_artifact_v2_interview_qa_sample.json`（访谈问答）
   - `parse_artifact_v2_policy_clauses_sample.json`（政策条款）
   - `parse_artifact_v2_docx_sample.json` + `parse_artifact_v2_markdown_sample.json`（DOCX/Markdown）
   - `parse_artifact_v2_two_column_sample.json`（双栏 + 中英混合）
3. **缺陷修复**（6 个 C 授权文件）
4. **测试**：新增 `tests/test_weknora_c_w4_fixtures.py`（9 用例）+ `tests/test_weknora_c_w4_structures.py`（17 用例），全离线 mock

## 2. 代码改动

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/parsers/docx_parser.py` | 读取 `word/footnotes.xml` + 正文 `footnoteReference/endnoteReference` 产出 `footnote` 节点（页末追加/去重/缺内容 warning）；图注不再误当表题绑定；支持表下方表题并回填 `table_key/caption_block_id/caption_text`；无样式保守题注识别；列表标记进入节点 `text` |
| `backend/app/services/structured_parser.py` | `_map_block_type` 保留 `footnote/figure/list_item/code`，丢弃 `header/footer/page_number` 并记 warning；PyMuPDF 接入 `filter_source_blocks` 过滤页眉页脚、保守双栏重排、列表/脚注识别；`_BLOCK_TYPES` 扩展为契约节点类型全集 |
| `backend/app/decouple/parsers/stage1_adapter.py` | `_ALLOWED_BLOCK_TYPES` 扩展为契约节点类型（不再把 `figure/footnote/list_item/code` 强降 `body`）；表题块回填 `table_key`；透传 `level/markdown/latex` |
| `backend/app/decouple/parsers/markdown_v2.py` | `list_item` 节点 `text` 保留列表标记；`caption` 节点可携带 `table_key` |
| `backend/app/decouple/parsers/markdown_builder.py` | 抽出 `detect_heading_level`（判不出返回 `None`）；`heading_level` 行为不变 |
| `backend/app/decouple/evidence_builder.py` | `parser="markdown"` → `text-layer` 通道；标题层级与 `markdown_builder` 同口径；按页对齐 `structure.nodes` 使用其 `heading_path`/`parent_node_id` |

未改 `parsers/base.py` 协议、共享字段（新字段仅写入审计文档提案，等 A 批准）。

## 3. 真实测试输出

```
$ python -m pytest tests/test_weknora_c_w4_structures.py tests/test_weknora_c_w4_fixtures.py -q
26 passed, 1 warning in 2.83s

$ python -m pytest tests/test_decouple_parser*.py tests/test_decouple_evidence*.py \
    tests/test_structured_parser.py tests/test_weknora_c_*.py \
    tests/test_weknora_contract_v2.py tests/test_evidence_coverage.py -q
302 passed, 1 warning in 70.22s

$ python -m pytest -q --basetemp=<workspace tmp>     # 全量后端
1562 passed, 2 warnings in 253.31s (0:04:13)         # 基线 1536 + 新增 26

$ python -m ruff check .
All checks passed!
```

新增用例覆盖：
- 结构化映射（docling/mineru）：`footnote/figure/list_item/code` 保留、`header/footer/page_number` 丢弃并 warning；
- stage1 适配层保留富类型、表题 `table_key` 关联、markdown_v2 节点类型齐全；
- PyMuPDF：双栏重排（交错块/通栏分带，`block_id` 不变）、重复页眉页脚/页码过滤、列表/脚注识别（保守不误伤同字号正文）；
- DOCX：图注不误绑表、表下方表题绑定与重新定键、无样式题注保守识别、缺失脚注内容 warning、脚注节点/列表标记；
- EvidenceBuilder：Markdown 通道、`structure.nodes` 面包屑与父子关系、图注不绑表/表题绑表、双栏 ordinal 顺序；
- fixture：7 个 JSON 与构建器逐键一致、码点偏移/保护区切片一致、各类结构断言。

## 4. 对 B 的结构接口建议 / 待 A 批准字段

详见 `docs/weknora/C_W4_5_structure_audit.md` §3/§4，摘要：
- 给 B：合并池按 `node_type` 分组（`footnote/reference/list_item/figure` 不与 `paragraph` 合并）；出块优先用 `node.markdown`；`caption` chunk 关联 `table_key`；问答/条款按行首标记（`问：/答：/Q:/A:`、`第X条`、`（一）`）停合并；跨页不合并。
- 待 A 批准：`Evidence.evidence_type`（或 `node_type`，默认 `paragraph`）；`StructureNode.block_id`（可选 `caption_of_node_id`）；可选 `StructureNode.column` / `source_type="markdown"`。

## 5. 限制 / 未覆盖

- 无运行时 `.md` 源文件解析器（`PARSER_CLASSES` 未增；新增会改解析器列表/通道契约，列为待 A 立项）；本波 Markdown 以样例 artifact 交付；
- 访谈问答/政策条款仍用既有 `paragraph/heading` 表达（不扩 enum、不引入 LLM 语义切块）；问答/条款不被合并需 B 侧配合（已给建议）；
- PyMuPDF 脚注/列表为保守规则（页底 80% + 小字号 + 标记；列表需多行标记或单行 bullet），不保证覆盖所有版式；PDF 页眉页脚仅过滤边缘区重复/页码/戳记；
- 双栏重排只处理明确左右两栏（左右各 ≥2 块且纵向重叠），三栏/复杂图文混排不重排（宁可不排不乱排）；
- 真实视觉模型（`glm-4v-flash`）调用 **0 次**；未做真实语料重建（A 负责）；未跑 shadow/严格评测。

## 6. 回退方式

- revert 本波提交即可：删除 7 个新 fixture 与 2 个新测试文件，6 个实现文件回退到 `381a89a`；
- 无 DB 表结构/配置/路由/依赖变更，默认开关未动，回退不影响现有产品与其他组。

## 7. 回报

- 组别/任务：C / W4.5；分支 `refactor/weknora-parser`；基线 `381a89a`；提交见推送记录（实现 + 文档各一提交）；
- 子 Agent 峰值：**1**（只读审计 Explore，未改代码；配额 ≤1，全局 ≤4）；
- 模型调用量：DeepSeek **0**、`glm-4v-flash` **0**、HTTP **0**；
- 主库 `docwise.db` sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 未变；受保护文件哈希未变（`test_agent_core.py` `a8387dd5…`、`style.css` `89d2fba7…`）；默认开关全 false；泄漏扫描 0 命中；
- 结论：**DONE**（等 A 集成与批准字段裁决）。
