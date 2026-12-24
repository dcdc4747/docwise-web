# W2-B1 / W2-B2 / W2-C1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`160ce71dfec81fff9da2333729aaaccf8c684243`
- 合并方式：`--no-ff` 依次合并 B1（`6410245`）、B2（`3e9f285`）、C1（`c8ae6bb`）；无冲突
- 未合并/未推送 `main`；主库未迁移；0 付费/免费模型调用（集成验证）；两处受保护改动未动

## 1. 核对结果

| 组 | 分支 | 源提交 | 合并提交 | 文件 |
|---|---|---|---|---|
| B1 | `refactor/decouple-w2b1-chunk-retrieval` | `835e40c` / 交付单 `0925fce` | `6410245` | 5（`retrieval_backend.py`、3 测试、交付单） |
| B2 | `refactor/decouple-w2b2-chunk-edit` | `0773ef0` / 交付单 `11dc9af` | `3e9f285` | 5（`chunk_edit.py`、`chunk_store.py`、2 测试、交付单） |
| C1 | `refactor/decouple-w2c1-table-markdown` | `4fa5bd9` / 交付单 `bc69afb` | `c8ae6bb` | 7（`parsers/**`、`structured_parser.py`、测试、交付单） |

- 三者均基于 `cc3cc81`；禁止项检查 clean（未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/base.py/services/retrieval.py/engine/**/routers/**/agent/**/worker.py/frontend/**`、阶段0/1证据、两处受保护改动；B1 未改 `services/retrieval.py`）。
- C 的追加形状已由 A 确认并记入契约 §5：续表 key `tbl:{doc}:{number}:p{page}`、块/表 `parent_table_key`（只追加）；续表 `header_rows=[]` 需消费方沿 `parent_table_key` 继承根表表头。

## 2. 集成兼容调整（A）

- B1 把 chunks 后端升级为真实 hybrid 后，D2 旧测试 `test_decouple_adapters_api.py::test_ask_decouple_chunks_backend_with_legacy_task_id` 仍按 W1 FTS-only 断言 `degraded=false`；在无 SiliconFlow Key 的测试环境下 B1 如实降级 `chunk_fts`（`degraded=true, fallback_reason=embedding_config_missing`）。A 更新该测试断言以匹配 W2-B1 语义（不改生产代码）。
- 全部解耦测试（A+B+C+D）：**179 passed**。

## 3. 验收结论

- **W2-B2：通过**（编辑/回滚/重建保护、权限、表格保护、revision、FTS 同步；15 新增用例）。
- **W2-C1：通过**（多行表头/合并单元格/续表/标题面包屑/锚点；35 新增用例；`extract_tables` 默认 False 阶段1 行为不变；追加形状已确认）。
- **W2-B1：代码已集成，但验收未完全通过，需 B 返工（W2-B1-fix）**：
  1. 离线 300 题 `chunks_auto` 略低于 `legacy_auto`：R@5 0.9322 vs 0.9339、MRR@5 0.8235 vs 0.8496、nDCG@5 0.8423 vs 0.8619（`chunks_fts` 0.6933 vs `legacy_fts` 0.7878）。主因：迁移后 chunks 检索/嵌入文本仅原文，未纳入 `TranslationBinding.translated_text`（legacy 组合文本为 text+translated）；`chunks_fts` 词法口径与 legacy 不同。要求 B 在 W2-B1-fix 中让 chunks 检索（嵌入/重排/FTS 可评估）纳入译文只读视图并尽量对齐 FTS 口径，目标 300 题不低于 legacy（26 表格题已达标：26/26、串表 0、mean rank 1.00）。
  2. C→B 续表边界：B 尚未接 `parsers.resolve_header_rows`，续表 `header_rows=[]` 时仍从表体文本反推表头（会产生垃圾表头）；`evidence_builder._TABLE_KEY_NUM_RE` 会把无表题续表自动键 `tbl:{doc}:p{page}:{seq}` 的 `p{page}:{seq}` 误当表号。要求 B 用 `resolve_header_rows`/父表表头，并修正自动键/续表键解析（不改契约字段）。
  - 默认 `DOCWISE_DECOUPLE_ENABLED=false` / `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`，W2-B1 不影响现网；chunks 后端在 W2-B1-fix 验收前不得作为默认。

## 4. 回归（集成后）

| 检查 | 结果 |
|---|---|
| 全部解耦测试（A+B+C+D） | **179 passed** |
| 后端全量 pytest | **1169 passed, 2 warnings**（135.19s；基线 1069 + D 20 + A 2 + B1 28 + B2 15 + C1 35） |
| 前端 vitest | **65 files / 799 passed**（B/C 未改前端，回归确认） |
| 前端 `vite build` | **成功** |
| ruff（整个 backend） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **673 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交 |
| 模型调用（集成验证） | DeepSeek 0 / 免费 0 |

## 5. 给 B 的返工单（W2-B1-fix，W3 前置）

- 分支从最新 `refactor/decouple-integration` 拉 `refactor/decouple-w2b1-fix` / `.decouple_worktrees/w2b1-fix`；仅改 B 独占文件（`evidence_builder.py`、`indexer.py`、`retrieval_backend.py`、相关测试、交付单），不改共享/旧链路/契约字段。
- 必做：
  1. **续表表头/表键**：`EvidenceBuilder` 对 `header_rows=[]` 的续表沿 `parent_table_key` 用 `parsers.resolve_header_rows`（或等价逻辑）继承根表表头，**不得从表体文本/Markdown 反推表头**；修正 `_TABLE_KEY_NUM_RE`/自动键识别，`tbl:{doc}:{number}:p{page}` 与 `tbl:{doc}:p{page}:{seq}` 不得把 `p{page}:{seq}` 当表号；C→B 续表端到端用例（含无表题续表）。
  2. **检索质量对齐**：chunks 嵌入/重排/FTS 纳入 `TranslationBinding.translated_text` 只读译文视图（不改 `RetrievalChunk.text` 契约语义，可在检索阶段拼接；FTS 口径尽量对齐 legacy），重跑 300 题 + 26 表格题离线对比，目标 `chunks_auto` 不低于 `legacy_auto`（R@5/MRR/nDCG）；仍不达标须如实报告并给原因，不得放宽验收口径。
- 验收：新增/回归测试、ruff、契约闸、泄漏扫描；离线评测记录调用量（免费模型，DeepSeek 0）；交付单写真实指标与回退。A 集成后，chunks 后端才可进入 W3-B1 切换评估。

## 6. 给 C/D 的反馈

- **C**：W2-C1 通过；续表 key/块 `parent_table_key` 追加形状已记入契约 §5；C 对 B 的两点提醒已转成 W2-B1-fix 返工单。
- **D**：W2-D1 已集成（`160ce71`）；B1 合入后 A 更新了 D 的 1 处旧断言（`test_decouple_adapters_api.py` 的 FTS-only 降级预期，适配 W2-B1 hybrid 语义），无需 D 返工；W3-D1 将接剩余 packs/chat 透传/worker 翻译边界。
