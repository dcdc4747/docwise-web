# C-W4.5-1 交付单：已批 JSON 级字段 `StructureNode.block_id` / `caption_of_node_id` / `column`

- 组/任务：C（解析多模态）/ C-W4.5-1
- 分支：`refactor/weknora-parser`；worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`
- 基线：`c5f7c93815100769cceb294c322e525b1a903ee2`（`refactor/weknora-agent-integration`，已 `fetch + merge --ff-only`；未越过该基线合并更新提交）
- 裁决依据：`docs/weknora/W4_5_adjudication_01.md` §2（`block_id` 批准；`caption_of_node_id` / `column` 可选 JSON 字段批准；`Evidence.evidence_type` 暂缓落库；运行时 `.md` 解析器 backlog）
- 授权文件：`parsers/**`、`evidence_builder.py`、`tests/test_weknora_c_*`、`docs/weknora/fixtures/**`、`docs/weknora/C_*.md`
- 未改：共享文件/`contracts.py`/`models.py`/schema/ORM、`parsers/base.py` 协议、B/D 文件、`engine/**`、翻译线 OCR、`test_agent_core.py`、`frontend/src/style.css`；未合并 `main`、未迁主库、未切默认开关、未调用任何模型

## 1. 字段语义与实现

| 字段 | 类型 | 默认 | 语义 / 产出位置 |
|---|---|---|---|
| `block_id` | `str \| None` | `null` | 来源页块 id（`pages[].blocks[*].block_id`）；`markdown_v2` 从块写入节点；`docx_parser`/`stage1_adapter`/`structured_parser` 的块自带 `block_id`，节点直接回溯；无 `block_id` 的块为 `null` |
| `caption_of_node_id` | `str \| None` | `null` | 题注归属节点 id：① 块带显式 `caption_of_block_id`（DOCX 图注紧邻图块时由 `docx_parser` 写入；fixture 可显式给出）→ 解析为对应节点 `node_id`；② 表题节点按 `table_key` 指向同表 `table` 节点；推不出/无归属保持 `null`（不编造） |
| `column` | `int \| None` | `null` | 双栏 provenance：仅 PyMuPDF 保守双栏重排生效时写入（左栏 `0`、右栏 `1`，通栏块 `null`）；单栏/结构化引擎/DOCX 为 `null` |

实现要点：
- `markdown_v2.build_markdown_v2`：节点字典追加三键（默认 `null`）；`caption_of_node_id` 在节点列表构建后二遍解析（`block_id → node_id` 与 `table_key → 表节点`）；`column` 仅接受 `int`（排除 `bool`）。
- `structured_parser._reorder_two_column_items`：仅在确认双栏（左右各 ≥2 块且纵向重叠）并重排后写 `column`（左 0 / 右 1 / 通栏 None）；单栏不写；`_normalize_pymupdf` 仅在非空时把 `column` 写入页块。
- `stage1_adapter`：块透传 `column`（并保留既有 `level/markdown/latex`、题注 `table_key`）。
- `docx_parser`：图块与图注相邻时写块级 `caption_of_block_id`（图注在图下方或上方均可），`markdown_v2` 解析为节点级 `caption_of_node_id`；表题走既有 `table_key` 关联。
- 未改 `contracts.py` 的 `StructureNode` dataclass（JSON 级字段，向后兼容；旧消费者忽略新键即可）。

## 2. Fixture 更新（7 个 W4.5 fixture + W2 样例）

全部由 `backend/tests/test_weknora_c_w4_fixtures.py` / `test_weknora_c_w2_fixture.py` 构建器重新生成（LF 行尾、逐键一致）：
- 所有节点新增 `block_id`（均有值）、`caption_of_node_id`、`column`（默认 `null`）；
- `parse_artifact_v2_captions_sample.json`：新增 `figure` 节点（`b4`）+ 图注 `b5`（`caption_of_node_id = n:2001:p1:4`）+ 表题 `b7`（`caption_of_node_id = n:2001:p1:8` 表节点）；
- `parse_artifact_v2_two_column_sample.json`：`column` 序列 `[null, 0, 0, 1, 1, 1]`（题名通栏 null、左栏 0、右栏 1）；
- `parse_artifact_v2_docx_sample.json`：表题 `caption_of_node_id` 指向表节点；图注无图块归属保持 `null`（不编造）；
- 其余 fixture（footnotes/interview_qa/policy_clauses/markdown/W2 sample）：节点 `block_id` 回溯原块、其余两键 `null`。

## 3. 测试与验证

新增 `backend/tests/test_weknora_c_w4_5_1_fields.py`（10 用例）：
- `markdown_v2` 三键默认 `null`、`block_id` 缺失为 `null`、JSON 可序列化；
- 题注归属：显式 `caption_of_block_id`（图）与 `table_key`（表）解析到正确 `node_id`；无目标/孤立题注保持 `null`；
- `column` 仅接受 `int`（`bool`/`None` 为 `null`）；
- PyMuPDF 双栏：`column` 0/1/None 写入页块并贯穿到节点、`block_id` 保持原块号；单栏不写 `column`（节点为 `null`）；
- DOCX：节点 `block_id` 与页块一一对应；图注在图下方/上方均能关联图块；表题关联表节点；
- fixture：8 个样例节点均带三键、`block_id` 非空、captions/two_column/docx/W2 断言。

真实输出：
```
$ python -m pytest tests/test_weknora_c_w4_5_1_fields.py tests/test_weknora_c_w4_fixtures.py \
    tests/test_weknora_c_w4_structures.py tests/test_weknora_c_w2_fixture.py \
    tests/test_decouple_parser_v2_markdown.py tests/test_decouple_parser_v2_docx.py \
    tests/test_structured_parser.py -q
102 passed, 1 warning in 5.73s

$ python -m ruff check .
All checks passed!

$ python -m pytest -q --basetemp=<workspace tmp>     # 全量后端
1572 passed, 2 warnings in 263.43s (0:04:23)         # 基线 1562 + 新增 10
```

## 4. 限制 / 未覆盖

- `caption_of_node_id` 仅在图注与图块相邻（DOCX）或表题已绑定 `table_key`（DOCX/PDF）时产出；PDF 图注暂无图块对象、保持 `null`（不编造）；
- `column` 仅在 PyMuPDF 明确双栏重排时写入；结构化引擎（docling/mineru）与 DOCX 不写（`null`）；
- `Evidence.evidence_type` 按裁决暂缓落库（未改 `contracts.py`/`models.py`/迁移）；
- 运行时 `.md` 源解析器按裁决不立项（backlog）；本次未触碰 `evidence_builder.py`（无需改）。

## 5. 回退方式

- revert 本卡提交即可：`markdown_v2.py`/`structured_parser.py`/`stage1_adapter.py`/`docx_parser.py` 回退，7+1 fixture 与 `test_weknora_c_w4_5_1_fields.py` 删除；无 DB/配置/路由/依赖变更，旧消费者忽略新键，向后兼容。

## 6. 回报

- 分支 `refactor/weknora-parser`，基线 `c5f7c93`；提交见推送记录；已普通推送 `origin` + `gitee`；
- 子 Agent 峰值：**0**（配额 ≤1）；
- 模型调用：DeepSeek **0**、`glm-4v-flash` **0**、HTTP **0**；
- 主库/受保护文件/默认开关未变；泄漏扫描 0 命中；
- 结论：**DONE**（等 A 集成）。
