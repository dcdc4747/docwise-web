# W4-C1 交付单：视觉补读 → 草稿落库编排入口（C 组）

- 日期：2026-12-25
- 契约：`docs/contracts/decoupling-v1.md` **decoupling-v1.1**（W3-C1 视觉落库口径已记入 §5/§14）
- 基线：`refactor/decouple-integration` @ `9dd7bb690f20abf2d3acdbeb656970122f7e35fd`（开工前 `git fetch` 核对一致）
- 分支：`refactor/decouple-w4c1-vision-ingest`
- worktree：`.decouple_worktrees/w4c1-vision-ingest`
- **实现提交**：`094964cd138374abd20b6fb1cad889f3fa8e4d96`
- 本交付单提交：紧随 `094964c` 的 `docs(decouple): W4-C1 交付单` 提交
- 子 Agent 占用：**0**（本对话未启动子 Agent，C 组上限 1）
- 付费/外部调用：**DeepSeek 0 次、免费模型（含视觉）0 次**；视觉全部 mock transport，0 网络请求

## 1. 文件清单（严格在 W4-C1 独占范围内）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/decouple/vision_ingest.py` | 新 | `ingest_vision_region(db, *, document_id, parse_artifact_id, source_path, page, bbox, question, reason=None, ...)`：编排 C 的 `read_vision_drafts` + B 的 `chunk_store.persist_vision_drafts`（只调用不改），成功幂等落库、失败如实降级不落库不抛 500 |
| `backend/tests/test_decouple_w4c1_vision_ingest.py` | 新 | **20 个单测**（成功落库/幂等/自动键/既有表键与表头保留/父表头继承/冲突状态/OCR 不升级/开关关闭/无 Key/预算超限/超时/无效响应/参数错误/产物缺失不匹配/源文件缺失/文档校验/落库异常回滚/commit=False/显式 artifact） |
| `docs/decoupling/C_W4C1_delivery.md` | 新 | 本交付单 |

**未改**：`citation_check.py`、`chunk_store.py`、`evidence_builder.py`、`indexer.py`、`retrieval_backend.py`、`routers/**`、`worker.py`、`agent/**`、`parsers/**`、`services/vision_read.py`、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py`、`frontend/**`、`engine/**`、`translation.py`、`adapters/**`、`docs/contracts/**`、迁移脚本、两处受保护改动。未新增/修改路由、worker、默认开关；未合并/未推送 main；未迁移主库。

## 2. 接口

```python
ingest_vision_region(
    db: Session,
    *,
    document_id: int,
    parse_artifact_id: int,
    source_path: str | None,
    page: int,
    bbox: list[float] | None,
    question: str,
    reason: str | None = None,
    user_id: int | None = None,
    ordinal: int = 0,
    block_id: str | None = None,
    table_key: str | None = None,
    table_number: str | None = None,
    table_label: str | None = None,
    heading_path: list[str] | None = None,
    parent_table_key: str | None = None,
    artifact: ParseArtifact | None = None,
    commit: bool = True,
) -> dict[str, Any]
```

返回字典：

```python
{
  "ok": bool,                    # 仅成功落库为 True
  "degraded": bool,              # 失败/不可用为 True
  "failure_state": str | None,   # 降级时恒为 "visual_unavailable"
  "status": str,                 # 视觉状态：ok/disabled/unavailable/budget_exceeded/timeout/
                                 #   rate_limited/invalid_response/no_region/invalid_request/error
  "document_id": int, "parse_artifact_id": int,
  "evidence_key": str | None,    # ev:{doc}:{block_id}（默认 block_id=p{page-1}_v{ordinal}）
  "evidence_status": str | None, # visual_only / verified_cross_modal / conflict
  "table_key": str | None, "table_number": str | None,
  "vision": dict | None,         # model/cached/status/evidence_status/checks/bbox/structured
  "persisted": dict | None,      # persist_vision_drafts 计数：evidence_created/updated/skipped、
                                 #   tables_created/updated
  "warnings": list[str],
  "error": str | None,
}
```

### 2.1 编排流程

1. **开关**：`vision_read.switch_enabled()` 为假 → 直接降级 `status="disabled"`，不读产物、不渲染、不调模型、不落库。
2. **文档校验**：`Document` 不存在 / `user_id` 不匹配（给出时）/ 已删除（`deleted_at` 或 `status="deleted"`）→ 降级不落库；`source_path` 为空时回退 `documents.source_path`。
3. **解析产物**：按 `parse_artifact_id` 取 `parse_artifacts` 行并校验 `document_id` 一致（或直接传 `artifact`）；缺失/不属于该文档/还原失败 → 降级不落库；文字层用于视觉交叉核验（OCR 产物为空，不升级 `verified_cross_modal`）。
4. **视觉补读**：调用 C 的 `read_vision_drafts`（→ `vision_read.read_region_for_document`，不读/不写 `Task`/`TaskBlock`，保留 C2 开关/预算/缓存/守卫/交叉核验）。
5. **降级判定**：`out.degraded` 或无草稿且无表 → 返回 `degraded=True` + `failure_state="visual_unavailable"`，**不调用落库**、不伪造。
6. **视觉表边界适配**（只读调用 B 模块，不改文件）：
   - 传 `parent_table_key` 时写入视觉表 `parent_table_key`，落库时由 `persist_vision_drafts` 沿父链用 `resolve_header_rows` 继承根表表头（取不到保持 `[]`，不编造）；
   - 未给表头且未给父表键、但 `table_key` 命中既有 `tables` 行时，沿用该表已持久化的表头（既有表格区域补读不清空原表头，不编造）。
7. **落库**：调用 B 的 `chunk_store.persist_vision_drafts(db, document_id=..., parse_artifact_id=..., drafts=out.drafts, table=table)`：
   - `source_channel="vision"`、`evidence_key=ev:{doc}:{block_id}`、保留草稿 `evidence_status`（`visual_only` / `verified_cross_modal` / `conflict`，不降 `unverified`、不升 `verified_*`）；视觉表状态封顶 `visual_only`/`conflict`；
   - 视觉表自动键 `tbl:{doc}:p{page}:v{seq}` 的 `table_number=NULL`（不当表号）；已有表格区域补读传既有 `table_key`/`table_number` 时保持既有表号并 upsert；
   - 按 `(document_id, evidence_key)` 幂等（同内容 `evidence_skipped`）；`tables` 按 `(parse_artifact_id, table_key)` upsert；草稿专用字段不写 `evidence_items`；
   - 默认 `commit=True` 提交事务；`commit=False` 仅 `flush`，事务由调用方提交/回滚；**不写 `task_blocks`**、不依赖翻译。
8. **落库异常**：捕获后 `db.rollback()`，返回 `ok=False, degraded=True, failure_state="visual_unavailable", status="error"` + 中文 warning，不抛 500、不留下半成品。

## 3. 测试真实结果（worktree `w4c1-vision-ingest/backend`）

| 项目 | 结果 |
|---|---|
| `ruff check .`（整个 backend，含 scripts） | **All checks passed!** |
| `pytest tests/test_decouple_w4c1_vision_ingest.py -q` | **20 passed** |
| 全部解耦测试 `pytest tests/test_decouple_*.py -q` | **288 passed**（基线 268 + 新增 20） |
| 全量 `pytest -q`（提交 `094964c` 后，独立 `--basetemp`） | **1278 passed, 2 warnings**（140.03s；基线 1258 + 新增 20） |
| `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| `scripts/scan_secrets.py --repo <w4c1 worktree>` | **700 文件 / 0 命中**（代码提交 `094964c`；含交付单 701 / 0，见提交后复跑） |
| 两处受保护改动 sha256 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` **未变** |
| 付费 / 免费模型调用 / 子 Agent | **0 / 0 / 0** |

### 3.1 覆盖点（20 条）

- **成功落库**：`evidence_items`（`source_channel=vision`、`evidence_key=ev:{doc}:p0_v1`、`evidence_status=verified_cross_modal`、`text=12.5`、`page/block_id/table_key/table_number=NULL/translated_text=None/version=1/status=active/source_locator`）与 `tables`（自动键 `tbl:{doc}:p1:v1`、`table_number=NULL`、`source_channel=vision`、`evidence_status=visual_only`（封顶）、`header_rows` 启发式、`rows/n_rows/n_cols/quality`）；**`task_blocks` 计数恒 0**。
- **幂等**：同参数二次调用 → 视觉缓存命中（模型调用仍 1 次）、`evidence_skipped=1`、`evidence_created/updated=0`、`tables_created/updated=0`、DB 仍 1 evidence / 1 table。
- **既有表格区域补读**：传既有 `table_key`/`table_number="1"` → 保留既有 `header_rows=[["Method","Acc"]]`、更新 `rows`、`tables_updated=1`、表号保持 `"1"`、状态 `visual_only`。
- **父表头继承**：视觉表 `tbl:{doc}:p2:v1` + `parent_table_key=tbl:{doc}:1` → 落库后 `header_rows=[["H1","H2"]]`（沿父表继承）、`table_number=NULL`、`parent_table_key` 保留。
- **冲突**：畸形表 + 命中文字层 → 草稿与表均 `conflict`，warning 提示 conflict，不伪造。
- **OCR 产物**：文字层为空 → 视觉草稿 `visual_only`（不升 `verified_cross_modal`）。
- **失败降级不落库**（每例断言 DB 三表计数全 0、`persisted=None`、`failure_state="visual_unavailable"`）：开关关闭（模型/渲染 0 次）、无 Key、预算超限（`MAX_IMAGES_PER_TASK=0`，模型/渲染 0 次）、超时（`timeout`）、空回答（`invalid_response`）、空问题/`bbox=None`/`page=0`/非法 bbox（`invalid_request`/`no_region`）、解析产物缺失/不属于该文档（`unavailable`）、源文件缺失（`unavailable`）、文档不存在/无权/已删除（`invalid_request`）。
- **落库异常**：monkeypatch `persist_vision_drafts` 抛错 → 回滚、降级 `status="error"`、`error` 含原因、无半成品、不抛异常。
- **`commit=False`**：同会话可见（flush）但未提交；`rollback` 后 DB 归零。
- **显式 `artifact`**：不查 `parse_artifacts` 行也可落库。

## 4. 已知限制 / 未解决事项

- **未接路由/worker/调度**：本模块是编排入口函数，尚无 HTTP 路由、worker 任务或自动触发；接线由后续任务/负责人决定（未新增/修改 `routers/**`、`worker.py`、`config.py` 默认开关）。
- **视觉调度策略不在本任务**：何时对哪些区域触发视觉补读（表格/图/公式/用户提问）仍由调用方决定；本入口只负责「给定区域 → 补读 → 落库/降级」。
- **预算为进程内计数**（沿用 C2 `vision_read` 既有实现）：解耦入口按 `doc:{document_id}` 计每文档图片数并与旧任务共享每日总预算；服务重启后计数清零；未新增持久化预算表。
- **视觉表表头**：仅支持显式表头 / C2 保守启发式 / 父表继承 / 既有表头沿用；**视觉表多行表头识别未实现**（候选 W4 后续或 W5）。
- **已有表键补读的语义**：视觉 `Table` 落库按 `(parse_artifact_id, table_key)` upsert 更新该行（`rows/header_rows/status/source_channel` 等），旧表行被覆盖而非版本化（B `persist_evidence` 的既有语义，本次未改）；需要保留旧值须由调用方使用新 `table_key` 或新 `parse_artifact_id`。
- **视觉草稿证据版本化**：同 `(document_id, evidence_key)` 内容变化时由 B `persist_evidence` 走新版本 + 旧行 `archived`（沿用 B 实现）；本模块不额外处理版本。
- **真实免费模型未调用**（0 次）；真实 PDF 渲染/视觉链路沿用 C2（26 条旧测试 + W3 32 条保持）；测试均用 mock transport + 临时 DB。
- **文档校验**：`user_id` 为可选参数（未传时不校验归属，供内部/后台调用）；对外暴露前建议调用方始终传入已鉴权 `user_id`。

## 5. 回退方式

- 纯新增 2 个文件（1 模块 + 1 测试），**未改任何现有文件、无数据库迁移、无新依赖、无配置/开关/路由/前端改动**。
- 回退：`git revert 094964c`（实现+测试），如已集成再 `git revert <交付单提交>`；或直接不合并本分支。
- 数据级：未被现有链路调用；若调用过 `ingest_vision_region`，其写入的 `evidence_items`（`source_channel=vision`）/`tables`（视觉键）可按 `(document_id, evidence_key/table_key)` 精确清理或随 `Document purge` 删除；`task_blocks` 全程未写。

## 6. 是否可释放给 A 集成

**可释放**：实现 + 20 条新测 + 解耦 288 passed + 全量 1278 passed + ruff + 契约闸 90=90=90 + 泄漏扫描 0 命中 + 受保护文件未变；分支已推 origin 与 gitee（未合并集成分支、未触碰 main）。

给 A / 后续接线：
- 入口签名见 §2；成功判定用 `ok=True`（`degraded=False`），失败/不可用一律 `degraded=True` + `failure_state="visual_unavailable"`，调用方可直接据此降级展示，无需捕获异常（模块内部已兜底并回滚）。
- 对外暴露前请由调用方（路由/worker，D 或后续任务）做鉴权并把 `user_id` 传入；`commit=False` 可用于把落库并入调用方事务。
- 视觉表自动键 `tbl:{doc}:p{page}:v{seq}`、`table_number=NULL` 口径沿用 A 在契约 §5/§14 的确认；既有表格区域补读请传既有 `table_key`/`table_number`。
