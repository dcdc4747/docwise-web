# B-W3-1 交付单：Q&A / Agent 接入 v2（父块上下文 + 追加字段 + fixture 端到端）

- 组别：B 检索证据链
- 分支：`refactor/weknora-retrieval`（worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/retrieval`）
- 基线：`d9962ee3c45878dcec932ec7128d0f9d51504fd5`（`refactor/weknora-agent-integration`，已 `git fetch origin && git merge --ff-only` 快进；未用旧点）
- 代码提交：`1e3d8d48e569e4c23ec903775a8bf32b806d57c0`（`feat(weknora): B-W3-1 Q&A/Agent 接入 v2（父块上下文 + 追加字段 + fixture 端到端）`）
- 契约依据：`weknora-agent-v2` §6 / §7 / §15.4 / §16.2
- 子 Agent 峰值：**0**（W3 配额 B≤1；本波未启动任何子 Agent）
- 范围：仅 W3 授权文件；未改共享/他人文件；未合并 `main`、未自行并入集成分支；主库未迁移未写入（sha256 `26faf405e192…` 未变）；默认开关全关；未触碰 `backend/tests/test_agent_core.py` / `frontend/src/style.css`、`engine/**`、翻译线 OCR；无 Key 泄漏；DeepSeek 0 次、glm-4v-flash 0 次（测试全 mock）。

## 1. 改动文件（仅 W3 授权单写者文件 + 新测试）

| 文件 | 说明 |
|---|---|
| `backend/app/decouple/adapters/api_adapter.py` | `result_to_ask_retrieval` 旧 6 键不变 + v2 可选 4 键；`compose_hit_context`（§16.2 规则）；`hits_to_ask_items` v2 父块上下文分支；`_evidence_row`/`_chunk_row` 可选暴露 v2/父块字段；`_hit_from_chunk` 保留 v2 元数据 |
| `backend/app/decouple/adapters/agent_adapter.py` | `search_library` 传 `include_parent=True, max_parent_chars=4000`，命中带 `parent_text` 时按 §16.2 同规则组装 snippet（block_id/出处、task/filename 不变）；`document_blocks`/`read_blocks` 沿用 W2 v2 代隔离块视图（未改旧形状） |
| `backend/app/routers/ask.py` | 仅 `_ask_decoupled` 的 `RetrievalQuery` 追加 `include_parent=True, max_parent_chars=4000`；全量上下文/旧 FTS/旧响应字段与降级路径零改动 |
| `backend/tests/test_weknora_b_w3_qa.py`（新增，10 用例） | 适配器映射、父块上下文规则、/ask 解耦分支传参/追加字段、旧路径不变 |
| `backend/tests/test_weknora_b_w3_e2e.py`（新增，6 用例） | 真实 `docs/weknora/fixtures/parse_artifact_v2_sample.json` 全链路：ChunkerV2 → `build_generation` → `retrieve(include_parent)` → edit/rollback/revisions/list/get → `/ask` 与 Agent |

未修改任何既有测试文件/断言；旧 1419 用例全部原样通过。

## 2. 实现口径与契约对照

1. **`result_to_ask_retrieval`**（①）：
   - 旧 6 键 `requested/used/degraded/fallback_reason/stages/error` 名称与语义不变；
   - **v2 结果追加 4 键** `generation`、`chunker_version`、`embedding_cache`（副本 dict）、`context_expanded`（int）；当结果含任一 v2 标记（`generation` / `chunker_version` 非 None，或 `embedding_cache` 非空，或 `context_expanded != 0`）时四键齐出，缺省字段为 `None` / `{}` / `0`；
   - legacy/未命中/旧默认结果不追加四键，保持既有 `/ask` 响应旧 6 键精确形状（保证旧断言与旧客户端兼容；与 A 的 `result_to_legacy_ask` 始终带新键（另一接口）并行，互不冲突）。
2. **`_ask_decoupled`**（②）：仅追加 `include_parent=True`、`max_parent_chars=4000`；legacy 后端忽略父块参数行为不变；`source_block_ids`/引用校验/拒答/降级不 500/旧字段全部保持；非解耦路径（全量上下文、旧 FTS、`hybrid` 旧路径）零改动。
3. **父块上下文组装**（③，§16.2）：
   - `compose_hit_context(hit)`：去首尾空白；`parent_text` 为空 → `hit.text`；去空白规范化（`\s+`→单空格 + strip）后 `parent_text` 包含 `hit.text` → 用 `parent_text`（保留父块原格式）；否则 `hit.text + "\n" + parent_text`（空 hit.text 仅父块）。
   - `hits_to_ask_items`：有 `parent_text` 的 v2 命中直接走上述组装（即使 `block_by_id` 有旧块也不跳过；出处 `source_id` 仍 `source_id_of(hit)` 不变）；无 `parent_text` 的 legacy/旧命中仍走旧 `translated or text` + 布局/表号标注，输出逐字不变。
   - `search_library`：命中带 `parent_text` 时 `snippet = compose_hit_context(hit)[:240]`，`task_id/filename/block_id` 不变；legacy 命中仍优先旧块译文/原文。
   - `chunks[]`/`evidence[]` 可选追加 v2 字段（`generation/chunker_version/logical_key/node_id/protected_kinds/parent_text/parent_heading_path/parent_page/parent_truncated`），仅在字段非空/存在时输出；legacy 行形状不变；不追加 `scores/ranks`。
4. **fixture 真实 v2 端到端**（④）：
   - 加载 `parse_artifact_v2_sample.json`（6 节点、5 保护区、DOCX 通道、GFM 表 1 + HTML 合并单元格表 2）→ `ParseArtifact` 契约 → `extract_tables(table_v2=True)` → `EvidenceBuilder` → 临时库 `ParseArtifact`/`ParsedTable`/`EvidenceItem` → `generation.build_generation`；
   - 断言：8 块（section×2、paragraph×2、table×2、table_row×2）；段落 `$E=mc^2$`/链接原样 + `protected_kinds` 含 formula/link；code 块保留代码并标 `code`；表 1 GFM 文本；表 2 `has_spans` 走 `<table>`/`rowspan` 不伪造 GFM；表行组 `table_row_start/end=0-2` 与 `header_context`；`source_channel="docx"`；
   - `retrieve(include_parent=True)` 挂 `parent_text`/`parent_heading_path`/`parent_page`/`parent_truncated`、`parent_expanded` flag、`context_expanded`、`scope/fts/parent_expand` stages；`get_chunks(include_parent=True)` 返回行+整表父块；
   - 编辑（`expected_revision` 冲突 409 语义 / 正常编辑 / reindex=true 成功 fresh / FTS 生效）→ 回滚（新修订延续）→ `list_chunk_revisions`（[4,3,2,1] 动作/代）→ `list_chunks` 游标分页（8 块全覆盖）→ `get_chunk`；表格/受保护块 edit/archive 抛 `ChunkNotEditableError`、lock 允许；
   - `/ask` 真实服务（hybrid mock 嵌入/重排）响应 `retrieval` 旧 6 + 新 4 键、上下文使用父块、`chunks[]` 带父块字段；生成回滚/显式代查询；Agent `search_library` 父块 snippet 与直接命中一致、`document_blocks`/`read_blocks` v2 代块视图正常。
5. **测试**（⑤）：新增 16 用例（≥10）；旧测试文件零改动。

## 3. 真实测试输出

```text
$ python -m ruff check .        # 整个 backend
All checks passed!

$ python -m pytest -q tests/test_weknora_b_w3_*.py
16 passed, 1 warning in 2.29s

$ python -m pytest -q tests/test_decouple_adapters_*.py tests/test_decouple_retrieval*.py \
    tests/test_decouple_w2_integration.py tests/test_decouple_w3_integration.py \
    tests/test_decouple_w3d2_ask_citation.py tests/test_hybrid_retrieval.py \
    tests/test_weknora_b_*.py
188 passed, 1 warning in 21.29s

$ python -m pytest -q --basetemp="D:/新建文件夹/docwise-web项目/.weknora_worktrees/_bw3_tmp"
1435 passed, 2 warnings in 242.00s (0:04:01)   # W2 基线 1419 + 新增 16
```

模型调用量：DeepSeek **0**、glm-4v-flash **0**、免费模型真实调用 **0**（测试 embed/rerank 全 monkeypatch）；无 Key 输出/落盘。

## 4. 限制与说明

- `result_to_ask_retrieval` 对 legacy/无 v2 标记结果不输出 4 个新键（为保证旧测试“精确 6 键”断言与旧响应形状；有 v2 标记时四键齐出）。如后续希望旧结果也带空值键，需 A 统一下调旧断言口径。
- `hits_to_ask_items` 在 v2 父块路径只按 §16.2 拼上下文，不叠加旧表体 `【Table … 表体】` 前缀（该前缀仅保留在无 `parent_text` 的旧路径；表号/表体信息仍由 `hit.table_number/table_key` 与 `table_verification_info` 提供）。
- `agent_adapter.document_blocks` / `read_blocks` 输出仍为块视图旧形状（`AgentBlock` / `[{block_id,text}]`），未注入 `parent_text`（RetrievalChunk 无该字段；父块本身在同一文档块流/显式 `get_chunks(include_parent=True)` 可取）；Agent 检索命中父块上下文在 `search_library` 生效。
- fixture 表父块/表行块 `evidence_key` 均关联表块 Evidence（`legacy_block_id` 相同），Agent `block_id` 仍按既有 `legacy_block_id or chunk_key` 规则；未改出处规则。
- 未执行严格通过率评测（W4）；未调用真实视觉/DeepSeek；未主库迁移；未切默认开关。
- 与 A 的 `result_to_legacy_ask`（`retrieval_service.py`，A 已补 v2 键）为不同入口，均只追加；`/ask` 主响应沿用 `api_adapter.result_to_ask_retrieval`。

## 5. 回退方式

- 代码回退：`git revert 1e3d8d4`（仅 3 个源文件 + 2 个新测试文件）；回退后 W2 行为完全保持（1419 旧测试不受影响）。
- 运行期：默认 `docwise_decouple_enabled=false` / `docwise_weknora_v2_enabled=false` 时旧路径与旧响应形状不变；无需任何数据库回滚（本任务无 schema/数据改动）。
- 无未完成项；可回退且不触碰主库/共享文件。
