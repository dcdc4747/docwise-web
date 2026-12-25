# C-W2-1 交付单：`parse_artifact.v2` 最小样例 fixture + DOCX source_channel

- 组/任务：C（解析多模态）/ C-W2-1
- 分支：`refactor/weknora-parser`；worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`
- W2 基线：`af07f48367fb6b34fa17f872ff767202cb0838fb`（`refactor/weknora-agent-integration`，已 `fetch + merge --ff-only` 快进）
- 实现提交：`51b267e`；本交付单与 fixture LF 行尾规范化随后续文档提交
- 契约：`docs/contracts/weknora-agent-v2.md` §15.1（§15.1.1 `SourceChannel.DOCX`、§15.1.3 fixture/码点口径）
- 开工令：`docs/weknora/W2_kickoff.md` 第 3 节、第 5 节红线

## 1. 改动文件（均在 C 独占/授权范围）

| 文件 | 变更 |
|---|---|
| `docs/weknora/fixtures/parse_artifact_v2_sample.json` | 新增：最小 `parse_artifact.v2` 样例（1 页，确定性、LF） |
| `backend/app/decouple/parsers/docx_parser.py` | 小修：`DOCX_SOURCE_CHANNEL = SourceChannel.DOCX.value`；`parse_docx_table` 返回的表格草稿写 `source_channel="docx"`；`_build_docx_artifact.emit()` 为每个页面块写入 `source_channel="docx"` |
| `backend/tests/test_weknora_c_w2_fixture.py` | 新增 7 用例（含 fixture 生成函数 `build_fixture_artifact()` 固化产出） |
| `docs/weknora/C_W2_1_delivery.md` | 本交付单 |

未改共享文件（`models.py/contracts.py/config.py/main.py/api.json/conftest.py/retrieval_service.py`）、未改 B/D 文件、
未加路由、未碰 `engine/**` 与翻译线 OCR、未合并 `main`、未写主库、未调模型（DeepSeek 0 次 / 免费模型 0 次）。

## 2. fixture 说明（供 B 联调）

- 路径：`docs/weknora/fixtures/parse_artifact_v2_sample.json`（约 20.6 KB，UTF-8、LF）。
- 形态：`ParseArtifact.to_dict()`（`schema_version="parse_artifact.v2"`、`parser="docx"`、
  `parser_version="docx-parser-1.0.0"`、`mode="docx"`、`status="ok"`、`page_count=1`、`created_at` 固定）；
  顶层 `markdown_doc` + `parser_supports=["markdown_v2","table_v2","docx"]`（A-W1 顶层字段，
  `structure` 内保留镜像，便于旧消费者回退）。
- 页面内容（1 页，6 个节点，`document_id=1001`）：

| 节点 | 类型 | 说明 |
|---|---|---|
| `n:1001:p1:1` | `title` | 题名含非 BMP emoji（`🔬`），用于校验码点偏移；`heading_path=[]` |
| `n:1001:p1:2` | `heading` (level 2) | 章节标题「1 引言」 |
| `n:1001:p1:3` | `paragraph` | 含行内公式 `$E=mc^2$` 与 Markdown 链接 `[论文](https://example.org/paper)` |
| `n:1001:p1:4` | `code` | fenced 代码块（缩进保留） |
| `n:1001:p1:5` | `table` | 简单表 `tbl:1001:1`：`gfm`、`has_spans=false`、`gfm_markdown` 非空 |
| `n:1001:p1:6` | `table` | 合并单元格表 `tbl:1001:2`：`html`、`has_spans=true`、`gfm_markdown=null`、`html_markdown` 含 `colspan="2"`/`rowspan="2"` |

- 保护区 5 个：`formula`(inline) 1、`link`(inline) 1、`code`(block) 1、`table`(block) 2；
  两个 table 保护区 `table_key` 与 `structure.tables[*].table_key` 一致。
- `structure.tables` 两张表均带 Table v2 全字段：`has_spans / render_format / gfm_markdown /
  html_markdown / markdown / cell_spans / header_row_count / caption_text / source_channel="docx"`，
  另 `header_rows/rows` 为矩形网格（从属格 `""`）、`quality`、`v2_warnings`。
- 偏移口径：全部为 Python `str` 码点下标；样例在题名含非 BMP 字符，误用 UTF-16 下标会在 emoji 后错位。
- 生成方式：`test_weknora_c_w2_fixture.py::build_fixture_artifact()` 用真实
  `build_table_v2_from_cells` + `ParseArtifact` + `markdown_v2.attach_markdown_v2` 产出，
  `test_fixture_file_matches_real_builders` 断言落盘 JSON 与生成结果逐键相等（防手改漂移）。

## 3. DOCX source_channel 修正

- 契约 §15.1.1：`SourceChannel.DOCX="docx"` 已在 W2 基线 `contracts.py` 落地（`SOURCE_CHANNELS` 含 `"docx"`）。
- `docx_parser.py`：
  - `DOCX_SOURCE_CHANNEL = SourceChannel.DOCX.value`；
  - `parse_docx_table` 返回的草稿含 `"source_channel": "docx"`；
  - `_build_docx_artifact.emit()` 为全部页面块（title/heading/paragraph/list_item/code/formula/caption/figure/table）
    写 `source_channel="docx"`；
  - `table_extractor.extract_tables` 读取草稿 `source_channel`（已在 `SOURCE_CHANNELS` 内）→
    `Table.source_channel == "docx"`，不再兜底冒名 `text-layer`；`table_v2=True` 路径同样保留。
- 未改 `extract_tables` 逻辑（其 `draft.get("source_channel") or TEXT_LAYER` 与合法性校验已满足）。

## 4. 真实测试输出（W2 基线 `af07f48` + `51b267e`）

```
$ python -m pytest tests/test_weknora_c_w2_fixture.py -q
7 passed, 1 warning in 0.74s

$ python -m pytest tests/test_decouple_parser*.py tests/test_weknora_c_w2_fixture.py -q
165 passed, 1 warning in 15.92s      # 158 既有 parser 系 + 7 新增

$ python -m pytest -q                # 全量后端（含 test_decouple_w1a1.py，无忽略）
1355 passed, 2 warnings in 286.49s (0:04:46)   # 基线 1348 + 新增 7

$ python -m ruff check .
All checks passed!
```

新增 7 用例覆盖：fixture 与真实构建器逐键一致；节点/保护区码点偏移切片与锚点；节点类型/层级/
`heading_path`/保护区种类与数量；Table v2 GFM/HTML 规则与重建一致；fixture `source_channel="docx"`；
契约 `SourceChannel.DOCX` 与 `SOURCE_CHANNELS`；DOCX 解析块/草稿/extract_tables（v1/v2 两路径）通道均为 `"docx"`。
（注：A 在 W1 集成的 `test_decouple_parser_v2_markdown.py` 断言修正已保留在分支中，本波未再改动。）

## 5. 限制 / 未覆盖

- fixture 为 1 页合成样例，用于契约/联调最小集，不替代真实 PDF/DOCX 回归（真实样本统计见 W1 交付单）；
- 图片占位、列表项、多逻辑页、跨页续表等未纳入最小 fixture（保持最小；相应行为已有 W1 单测覆盖）；
- `structure.nodes` 不写 `source_channel` 字段（保持契约 §1.2 节点字段集不变）；通道信息落在页面块与表格草稿/Table；
- 未做 chunker/检索/迁移/路由（W2 其他组范围）。

## 6. 回退方式

- revert `51b267e` 及本交付单提交即可：删除 fixture 与测试文件、`docx_parser.py` 回退为不写 `source_channel`
  （extract_tables 兜底回 `text-layer`）；无 DB/表结构/配置/依赖变更；
- 不影响默认解析链路与其他组文件。

## 7. 集成说明与回报

- 基线与快进：`af07f48367fb6b34fa17f872ff767202cb0838fb`（`fetch + merge --ff-only` 成功，未强推）；
- 提交：`51b267e`（实现+fixture+测试）+ 文档提交（本交付单 + fixture LF 规范化）；
- 推送：`origin` + `gitee` 的 `refactor/weknora-parser`（普通推送，不强推）；不合并 `main`、不自行并入集成分支；
- 子 Agent 使用数：**0**（本组峰值 0 ≤ 配额 1）；
- 模型调用量：DeepSeek **0**、免费模型 **0**、HTTP **0**；未联网；
- 红线核对：主库 `docwise.db` 未读写；默认开关未改（仍 `false + legacy`）；`engine/**`、翻译线 OCR、
  两处受保护改动未触碰；未改任何共享文件。
