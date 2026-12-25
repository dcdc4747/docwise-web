# W3-D2 交付单：`routers/ask.py` 接入冻结 `citation_check`

- 状态：**W3-D2 完成，可释放给 A 集成**
- 分支：`refactor/decouple-w3d2-ask-citation`
- worktree：`.decouple_worktrees/w3d2-ask-citation`
- 基线：`refactor/decouple-integration` @ `5d299a6bc6f94b7db2da98c6000c8c312a4f9387`（含 W3-B1 合并 `4821576`、契约冻结 `017e2ee`、集成记录 `5d299a6`）
- 代码+测试提交：**`71765c94ba868b23cfd883417eed503254520dd8`**
- 交付单提交：本文件所在提交（分支 HEAD，紧接 `71765c9`）
- 默认开关：`DOCWISE_DECOUPLE_ENABLED=false`、`DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`（未改）

## 1. 文件清单（仅限授权独占范围）

| 文件 | 变更 | 说明 |
|---|---|---|
| `backend/app/routers/ask.py` | 修改（+12 / -55） | ① 顶部引入 `from ..decouple import citation_check`；② `_verify_table_citations(question, answer, source_ids, block_info)` 改为委托 `citation_check.verify_table_citations(...)`（同签名替换，旧链路与解耦链路共用，三态/文案/`source_ids` 处理不变）；③ `_ask_decoupled` 的 `merged_block_info` 改用 `citation_check.block_info_from_hits(result.items)` 再 `update(block_info or {})`（既有 `block_info` 最后合并、不被命中映射覆盖；替代 `api_adapter.table_verification_info(result)` 旧调用） |
| `backend/tests/test_decouple_w3d2_ask_citation.py`（新） | 新增 11 用例 | 见 §2 |

**未修改**：`backend/app/decouple/citation_check.py`（冻结）、`config.py`、`contracts.py`、`retrieval_service.py`、`adapters/**`（`api_adapter.table_verification_info` 保留未动，仅 ask 不再调用）、`parsers/**`、`worker.py`、`agent/**`、`frontend/**`、`engine/**`、`translation.py`、`models.py/db.py/main.py/conftest.py`、迁移脚本、两处受保护改动。

## 2. 接口与行为

- **旧 `/ask` 字段语义与形状不变**：`answer` / `source_block_ids` / `mode` / `retrieval` / `verification`（仅非 None 时追加）与 W3-D1 一致；解耦关闭时仍走原 `_ask_hybrid` / `_ask_fts_legacy`，行为不变。
- **表号校验统一口径**：`_verify_table_citations` 委托冻结模块后：
  - 问题点名表号才校验（无表号 → 返回 `(None, answer, source_ids)`，响应不追加 `verification`）；
  - `table_match`：原样保留答案与 `source_ids`；
  - `table_unverified`（只引表题/未引目标表体）：答案末尾追加「表格归属未核验」提示，**保留** `source_ids`；
  - `table_mismatch`（引用其他表）：答案替换为「【引用校验未通过】…」、`source_ids=[]`，不静默串表；
  - 表题块有效表号可由表题文本解析（`chunk_type="caption"`）；`table_row` 视为表体；续表根表表号生效；无表题自动键 `tbl:{doc}:p{page}:{seq}` 与视觉自动键 `tbl:{doc}:p{page}:v{seq}` 不当表号（不误判串表）。
- **`_ask_decoupled` 命中映射**：`merged_block_info = citation_check.block_info_from_hits(result.items)`，随后 `merged_block_info.update(block_info or {})`：
  - 命中侧（chunks/legacy 适配器 `RetrievalHit`）的 `table_row`/自动键/续表/表题文本口径由 `citation_check` 统一提供；
  - 既有 `block_info`（来自本任务旧 `task_blocks` 的 layout/表题识别）优先级更高、不被命中映射覆盖；
  - 引用校验结果仍经 `_finish_ask` 写台账与响应，未绕过校验。

## 3. 测试真实结果（worktree 内，2026-12-25）

| 项 | 结果 |
|---|---|
| 新增单测 `test_decouple_w3d2_ask_citation.py` | **11 passed**（table_match / table_unverified 保留 source_ids+追加提示 / table_mismatch 替换答案+清空 source_ids / 无表号不追加 verification / 自动键 `p2:3` 与 `p2:v1` 不当表号 / `table_row` 视为表体 / 既有 block_info 不被命中覆盖 / `_verify_table_citations` 委托调用参数核对 / 开关关闭旧 `/ask` 字段与校验不变 ×2） |
| 定向回归（ask/table_binding/hybrid + 全部 `test_decouple_*.py`） | **309 passed** |
| 后端全量 pytest | **1258 passed, 2 warnings**（135.60s；基线 1247 + 新增 11） |
| ruff（整个 `backend/`，含 `scripts/`） | **All checks passed!** |
| 契约闸 `scripts/check_contract.py` | **通过：锚点 90 / 待实现 0 / 代码 90 = 声明 90** |
| 泄漏扫描 `scripts/scan_secrets.py` | **697 文件 / 0 命中**（含新增测试与交付单；跳过二进制 29） |
| 前端 | 未触碰 `frontend/**`（未重跑；以 W3-D1 基线 65 files / 800 passed + build 成功为准） |
| 两处受保护改动（主仓库工作区） | sha256 未变：`test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…`，仍未提交 |
| 付费 DeepSeek 调用 | **0 次** |
| 免费模型调用 | **0 次**（单测全部 mock LLM / 注入 fake 检索） |
| 子 Agent | **0 个** |
| 主库 | 未连接、未迁移、未写入 |

## 4. 回退方式

- `git revert 71765c9`（仅 `ask.py` 委托/`block_info` 接线与新增测试；无 schema 变更、无默认开关改动、无数据迁移）。
- 运行期兜底不变：`DOCWISE_DECOUPLE_ENABLED=false` 或 `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=legacy`。

## 5. 是否可释放给 A 集成

**是。** 集成注意点：

1. `citation_check.py` 未改（冻结）；本次只调用 `verify_table_citations` 与 `block_info_from_hits`（`check_table_citations` / `check_table_citations_from_hits` 等其余冻结接口保留原样可用）。
2. `api_adapter.table_verification_info()` 保留未删（`adapters/**` 非本任务授权范围），ask 已不再调用；现有 `test_decouple_adapters_api.py` 对其单测仍通过。
3. 已知限制（如实）：`full_context` 路径与之前一样不做表号校验（未改）；`merged_block_info` 中既有 `block_info` 覆盖命中映射（按开工令要求，确保旧块口径不被改写）；`routers/decouple.py` 仍不挂载。
4. 后续：A 集成验收后可评估切默认 `DOCWISE_DECOUPLE_ENABLED=true` + `DOCWISE_DECOUPLE_RETRIEVAL_BACKEND=chunks`（`config.py` A 独占）；主库迁移仍需负责人单独批准。
