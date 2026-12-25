# C-W4.6 交付单：解析/多模态/Evidence 结构关系验证与修复

- 组/任务：C（解析、多模态与 Evidence 结构关系）/ W4.6
- 分支：`refactor/weknora-parser`；worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`
- 基线：`16ad02343279bb63bd90078748aa168f58e2ce90`（`refactor/weknora-agent-integration`，已 `fetch + merge --ff-only`）
- 授权文件（仅改动）：`backend/app/decouple/parsers/**`、`backend/app/decouple/evidence_builder.py`、`backend/app/services/structured_parser.py`、`backend/tests/test_weknora_c_*`、`docs/weknora/fixtures/**`、`docs/weknora/C_*.md`
- 未触碰：`parsers/base.py` 协议、共享文件/schema/ORM、`routers/**`、`worker.py`、`frontend/**`、B/D 文件、`engine/**`、翻译线 OCR、`test_agent_core.py`、`frontend/src/style.css`；未合并 `main`、未迁主库、未切默认开关、未调 DeepSeek、未调 glm-4v-flash（视觉调用 0 次）、未联网

## 1. 交付物

1. 结构关系覆盖表 + 缺失清单 + S02-212 定位：`docs/weknora/C_W4_6_relation_audit.md`
2. 通用 fixture（新增 5 个，累计 13 个含 W2 样例）：`docs/weknora/fixtures/`
   - `parse_artifact_v2_pdf_general_sample.json`（PDF 通用，真实 `stage1_adapter` 产出）
   - `parse_artifact_v2_image_figures_sample.json`（图像/图注，真实 DOCX 解析器）
   - `parse_artifact_v2_table_relations_sample.json`（表格关系）
   - `parse_artifact_v2_markdown_general_sample.json`（Markdown 通用）
   - `parse_artifact_v2_formula_explanation_sample.json`（公式—解释）
3. 代码修复（4 个 C 授权文件）+ 测试 `tests/test_weknora_c_w4_6_relations.py`（10 用例）

## 2. 代码改动

| 文件 | 变更 |
|---|---|
| `backend/app/services/structured_parser.py` | 结构化引擎（docling/mineru）表块 `captions` 产出 caption 块并写入 `table_ref.caption/caption_block_id`；图片块产出 `figure` 块 + 独立 `caption` 块（`caption_of_block_id` 显式绑定）；空图片保持跳过 |
| `backend/app/decouple/parsers/stage1_adapter.py` | 表题绑定在无 bbox 邻近绑定时回退到表对象显式 `caption/caption_block_id`；块透传 `caption_of_block_id` |
| `backend/app/decouple/parsers/docx_parser.py` | 收紧无样式题注启发式：中文编号后接虚词/动词（`图 1 的说明正文`、`表 1 显示了结果`）判正文，避免误判为 caption |
| `backend/app/decouple/evidence_builder.py` | 图注节点 `caption_of_node_id → figure` 时，Evidence `parent_evidence_key` 指向图块证据（表题仍保持表体→表题方向） |

## 3. 结构关系验证结论（摘要，详见审计文档）

- **标题路径**：四类 parser（pymupdf/docx/markdown/结构化）节点键集一致；`heading_path`/`parent_node_id` 满足不变量并传递到 Evidence/Chunk/打包。
- **表题—表格**：解析层 `caption_of_node_id → table node` + `table_key`；Evidence 表题 `table_key/table_number`、表体 `parent=表题`；Chunk 表块 `table_key/table_number` 保留；**caption chunk 当前不带 `table_key`（B 侧缺失，已记录建议）**。
- **正文—图注**：DOCX/显式/Markdown 相邻图块可绑定 `caption_of_node_id`；Evidence 图注父级→图块（本波修复）；PDF 文字层无图块时图注 `caption_of_node_id=null`（unknown，不猜绑定）。
- **公式—解释**：无显式关系字段（unknown，不猜绑定）；公式节点/保护区/`chunk_type="formula"` 与解释段落独立保留。
- **S02-212 定位**：`D11 p3` 图注文本 `LIZ REPPE / State Law Librarian / ...` 在解析产物中是 `paragraph`（源为 legacy task_blocks，无图块、无 `Figure 1` 前缀），`caption_of_node_id=null`；`evidence_items` 与 `retrieval_chunks` 均保留该文本（传递未丢失）；严格评测冒烟 top8 未选中该 chunk（检索排序/上下文选择，B/A 侧）。结论：**解析层缺图注识别/图块关系，非 Evidence/Chunk 传递丢失**；已加两条可复现测试。

## 4. 真实测试输出

```
$ python -m pytest tests/test_weknora_c_w4_6_relations.py tests/test_weknora_c_w4_fixtures.py \
    tests/test_weknora_c_w4_5_1_fields.py tests/test_weknora_c_w4_structures.py \
    tests/test_weknora_c_w2_fixture.py tests/test_weknora_c_w3_vision_worker.py \
    tests/test_decouple_parser*.py tests/test_decouple_evidence*.py \
    tests/test_structured_parser.py tests/test_weknora_contract_v2.py -q
309 passed, 1 warning in 18.39s

$ python -m pytest -q --basetemp=<fresh workspace tmp>     # 全量后端
1597 passed, 2 warnings in 234.21s (0:03:54)               # 基线 1587 + 新增 10

$ python -m ruff check .
All checks passed!
```

新增 10 用例覆盖：全部 fixture 关系不变量/重建稳定性/跨 parser 键集一致；PDF/DOCX/Markdown/表格/图像/公式 fixture 关系断言；docling 表题/图片题注归一；Evidence 表题/图注/标题路径传递与不猜绑定；Chunker 标题路径/表键/公式/列表/代码/图注传递；S02-212 两条复现测试（传递未丢失 + 页命中≠图注入上下文）。

## 5. 外部调用量与红线核对

- DeepSeek **0**、`glm-4v-flash` **0**、HTTP **0**（仅本地测试与只读评测副本查询）；
- 子 Agent：**0**（配额 ≤1）；
- 翻译线 OCR / `engine/**` 零修改；主库 `docwise.db` sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 未变；受保护两文件哈希未变；默认开关全 false；泄漏扫描 0 命中。

## 6. 限制 / 缺失（后续建议）

- PDF 文字层不产出 `figure` 节点（`extract_blocks` 跳过图片块）；PDF 图注 `caption_of_node_id=null`。建议 A 立项：PyMuPDF runner 抽取图片块或 legacy 重建注入图块元数据；
- caption chunk 不携带 `table_key`、无 caption↔table 父子关联（B `chunker.py`）；建议 B 透传 `node.table_key`/`caption_of_node_id`；
- 公式—解释无显式关系字段（需契约 proposal）；
- MinerU 独立 `figure_caption` 与 figure 块无显式绑定（unknown，未猜）；
- `Evidence.evidence_type` 仍按裁决暂缓；运行时 `.md` 解析器不立项。

## 7. 回退方式

- revert 本波提交：4 个实现文件回退、删除 5 个新 fixture 与 `tests/test_weknora_c_w4_6_relations.py`；无 DB/schema/配置/路由/依赖变更。

## 8. 回报

- 分支 `refactor/weknora-parser`，基线 `16ad023`；提交见推送记录；已普通推送 `origin` + `gitee`；
- 结论：**DONE**（等 A 集成）。
