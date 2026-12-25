# W1 集成验收与裁决记录（A，2026-12-25）

- 结论：**W1 INTEGRATED**（C 三项交付已合入集成分支并全量回归通过；A 侧契约增补已落地；可进入 W2）。
- 集成分支：`refactor/weknora-agent-integration`
- 合并提交：`036b176`（`merge(weknora): 集成 C W1（Markdown v2 / Table v2 / DOCX Parser）`；父：`dce30da` + `df37b99`）
- C 分支：`refactor/weknora-parser` @ `df37b995e30ba2902d234858985d0a077639b8a5`（origin+gitee 均为此；未强推）
- 本文件与 A 集成补丁随后提交（W1 最终 HEAD 见推送消息）
- 未合并 `main`、未迁主库、默认开关未切、未调任何模型、两处受保护改动未触碰。

## 1. 集成复核结果

| 检查 | 结果 |
|---|---|
| 合并 | `036b176` 无冲突；C 提交 6 个（`5e9b0bf` `8930e66` `63256eb` `119db2b` `bbee4cd` `df37b99`） |
| 后端全量 pytest（集成 worktree） | **1348 passed, 2 warnings**（222.60s）；= 基线 1278 + A-W1-0 10 + C 54 + A-W1 集成测试 6 |
| C 新增测试实跑（集成后） | 54 项：`test_decouple_parser_v2_markdown.py` 14、`..._table.py` 20、`..._docx.py` 20 |
| 前端 vitest / build | **66 files / 815 passed**；`vite build` 成功 |
| ruff（整个 backend） | All checks passed |
| 契约闸 | 通过：**90 = 90 = 90**（W1 未加路由；W3 才 +13） |
| 泄漏扫描 | **723 文件 / 0 命中**（跳过二进制 29） |
| 受保护文件 | `test_agent_core.py` / `style.css` sha256 与记录一致 |
| 主库 | `docwise.db` sha256 `26faf405…` 未变 |
| 模型调用 | DeepSeek **0**；免费模型 **0** |

## 2. C 交付核对（两项异常已查清）

1. **用例数不一致（C 汇报 vs 实测）**：C 汇报写“新增 54 个（14+20+17）”且全量 `1327 passed`，两处不一致。
   - 实测：`14 + 20 + 20 = 54`（`test_decouple_parser_v2_docx.py` 实际 **20** 个 `test_*`，不是 17；C 交付单中 17/1327 是最后三个 DOCX 用例补入前的旧输出）。
   - C 分支 `df37b99` collect = **1332**（1278 + 54）；集成后 = **1348**（1332 + A-W1-0 10 + A 集成测试 6）。
   - 结论：C 代码与测试数量正确为 54；交付单中的 `17`/`1327` 为过期数字，**不返工**，仅在本记录更正。
2. **顶层字段同步（A-W1-0 后是否生效）**：
   - 已核实 C 的 `markdown_v2.dataclass_field_names()` / `set_parser_supports()` 和 `extract_tables(..., table_v2=True)` 会按 `dataclasses.fields` 探测：A-W1-0 落地后 `ParseArtifact.markdown_doc` / `parser_supports`、`Table` 7 个 v2 字段位于契约对象上，**自动写入顶层字段**；`structure` 镜像同时保留。
   - 集成测试 `backend/tests/test_weknora_w1_integration.py` 断言：`attach_markdown_v2` 后 `artifact.markdown_doc == result["markdown_doc"]`、`artifact.parser_supports` 含 `markdown_v2`、节点偏移切片一致；`extract_tables(table_v2=True)` 的 `Table` 带 `has_spans=True/render_format="html"/gfm_markdown=None/html_markdown` 含 `rowspan` / `cell_spans` / `header_row_count` / `caption_text`。
   - **唯一失败**：C 的 `test_decouple_parser_v2_markdown.py::test_attach_markdown_v2_to_artifact` 硬断言 `artifact.structure["parser_supports"]` 存在（A-W1-0 后字段写顶层，不再写 structure）。A 在集成提交中改为「有顶层字段则断言顶层，否则断言 structure」；**C 代码无需返工**，仅该测试断言过时（C 在 W2 工作分支可保留此修正）。
3. **SourceChannel.DOCX**：批准（见契约 §15.1）；A 已在 `contracts.py` 追加 `SourceChannel.DOCX="docx"` 于末尾，`SOURCE_CHANNELS` 末尾追加 `"docx"`；C 在 W2 小修 `docx_parser.py` 表格草稿/块写 `source_channel="docx"`，B 在 `evidence_builder.py` 补 `"docx"→"docx"` 映射。
4. C 限制（记录，不阻塞 W1）：参考式链接不识别、行内公式保守、DOCX 不解析页眉页脚/批注/脚注/文本框/SmartArt、嵌套表扁平化强制 HTML、OMML 常用子集、尚未接 B 的 Chunker v2（W2 接）。

## 3. 裁决清单（完整条款见契约 §15；此处为索引）

### 3.1 B P1–P10
- **P1 批准**：`retrieval_chunk_revisions.generation` 可空列（A 已落 models.py；D 迁移列数 21）。
- **P2 批准**：B 新增 `chunker.py` / `generation.py` / `embedding_cache.py`；可改既有 B 文件与 `services/embeddings.py`（仅追加缓存适配）；`retrieval_service.py` 仍 A 独占。
- **P3 批准**：`logical_key` 按 §15.3 公式（含切窗子块 `w{index}`、合并短段首块锚、代码块、兜底 ordinal）。
- **P4 批准**：`embedding_cache` 固定六键；多文档混合时 generation 混则 None；`context_expanded` = 附上 parent_text 的 hit 数；flags 固定字符串（§15.4）。
- **P5 批准**：`IndexOptions` 增加尺寸参数（A 已落：900/120/80/" > "）。
- **P6 批准**：facade 可选管理方法已由 A 实现并冻结签名（§15.6）；B 在 `ChunksRetrievalService` 实现、Dual 转发、legacy 抛 `ChunkAdminUnavailableError`。
- **P7 批准**：异常→HTTP 映射表（§15.6）；错误体 `{"detail","error_code"}`。
- **P8 批准**：表格父块/受保护块 edit/rollback/archive → 409 `chunk_not_editable`；lock 允许；`expected_revision` 仅显式传入时校验。
- **P9 批准**：stats 固定 10 键；supersede 不改旧代 `retrieval_chunks.status`，只换代状态/指针。
- **P10 批准**：迁移部分唯一索引 + 4 索引（含 `ix_retrieval_chunks_chunk_key`，A 已落 models.py）；显式 SQL DEFAULT。

### 3.2 B 高风险异议（逐项裁定）
| 异议 | 裁定 |
|---|---|
| `is_current` 范围不改则回滚/显式代失败 | v2 操作按 `documents.active_generation`/显式 `generation` + 所有权定位，**不要求 `ParseArtifact.is_current`**；仅 v1(g1) 保留 `is_current` 过滤（§15.5.6） |
| carry 须复制修订历史 | **必须复制**：先复制全部历史修订到新 `chunk_key`（改 key/generation，保留修订号/动作/快照/时间），再追加 `action="carry"` 新修订，新块 revision 取连续号（§15.5.3） |
| v1→v2 首次 carry 来源 | **批准 g1 只读作来源**：不回填、不改 g1；按 `evidence_key`/`table_key` 只读匹配；未匹配写搬运孤块 `source_orphaned=true`；g1 行子块不搬运（§15.5.4） |
| embedding cache 门控与统计口径 | **不额外受 v2 开关门控**；chunks/dual dense 阶段且表存在即用；六键与计数定义见 §15.4.1 |
| 章节父块仅标题文本是否接受 | **接受**（结构直系父块，不合成正文）；长段落切窗父=完整段落、表行父=完整表块；`context_expanded` 按实际附 parent_text 计 |
| 仅 locked 未编辑继承口径 | 保留文本与 locked；上游未变 fresh、变则 `upstream_changed=true`+stale；计 `carried_locked`，与 `carried_edits` 区分（§15.5.5） |
| 行组 8 行/600 字影响 R@5/表格指标 | 默认暂不改；B W2 同语料复跑，硬门槛 `chunks_auto R@5 ≥ 0.9472`、26/26、串表 0；回归须提数据申请调参，不得静默放宽 |

### 3.3 D 开放问题
- 视觉/块 API 开关语义与检查顺序：见 §15.7.1–2（POST 视觉受 v2 开关门控；GET/cancel 不受；chunks 全部受 v2 开关；顺序：认证→404→开关→迁移→校验）。
- 取消竞态与 worker 终结条件：见 §15.7.3–4（cancel 立即置 cancelled；worker 检查后不得覆盖；条件 UPDATE；租约过期 attempts≥3 → `failed/worker_abandoned`）。
- 逻辑键回填：**不回填** g1（保持 NULL），新代由 B 计算（§15.8.1）。
- chunk_key 定位：`chk2:` 默认须属 active_generation，显式 `?generation=` 可访问历史代；v1 `chk:` 仅在 `generation='g1'`+`is_current` 中取 chunk_id 最大（§15.8.2）。
- `GET /api/chunks` 默认代 / cursor：`generation` 参数 → active_generation → g1（如有）→ `null`；cursor=base64url(`ordinal:chunk_id`)，排序 `ordinal ASC, chunk_id ASC`，limit 1–200 默认 50（§15.8.3）。
- 错误体：业务错误 `{"detail":"中文","error_code":"..."}`；401/422 结构校验保持 FastAPI 默认（§15.6.3）。
- 迁移 SQL DEFAULT：显式写，列清单 21 列、表 3、索引 4（§15.8.5）。
- 端点计数：W3 新增 12 + 挂 `GET /api/decouple/status` = **13 anchors**，`declared_endpoint_count 90→103`，W3 由 A 更新；W1/W2 保持 90=90=90（§15.8.6）。
- B 服务层签名已冻结（§15.6.1），D 可按此编码，无需等 B 提交。
- 契约文档 SCHEMA_VERSIONS 变更留痕：已在 `A_W1-0_delivery.md` §1 与契约 §0 记录（确认已留痕）。
- 归属文档不一致：已修订 `ownership_v2.md`，`retrieval_service.py` **唯一写入者 A**，通知清单以 ownership 为准（已同步）。

## 4. A-W1 集成补丁（随本文件提交，均只追加）

| 文件 | 内容 |
|---|---|
| `backend/app/decouple/contracts.py` | `SourceChannel.DOCX`；`VisionErrorCode.WORKER_ABANDONED`；契约异常 7 类；`ChunkListPage`；`IndexOptions` 尺寸参数 |
| `backend/app/models.py` | `RetrievalChunkRevision.generation` 列；`ix_retrieval_chunks_chunk_key` 索引 |
| `backend/app/decouple/retrieval_service.py` | `ChunkAdminService` 可选协议；facade 9 个管理方法 + `edit_chunk/rollback_chunk` 可选参数转发；旧后端抛 `ChunkAdminUnavailableError` |
| `backend/tests/test_weknora_contract_v2.py` | 覆盖新增字段/异常/方法/索引（+3 用例） |
| `backend/tests/test_weknora_w1_integration.py` | 新增 3 用例：顶层字段同步、Table v2 写入、DOCX 通道 |
| `backend/tests/test_decouple_parser_v2_markdown.py` | 仅修正 1 处过时的 `parser_supports` 位置断言（集成修正，留痕） |
| `docs/contracts/weknora-agent-v2.md` | 追加 §15 裁决增补 |
| `docs/weknora/ownership_v2.md` | 归属统一与 W2 新文件登记 |
| `docs/weknora/W2_kickoff.md` | W2 开工令全文（负责人转发） |

## 5. 待负责人拍板（未变）

1. 主库迁移与默认开关切换：仍等单独批准（W4 副本演练达标后申请）。
2. 严格通过率评测（W4）若需批量 DeepSeek：先报请求数/token 再等批准。
3. W2 开工令由负责人转发 B/C/D 后生效（A 不直接跨对话）。
