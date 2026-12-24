# W3-C1 交付单：视觉 / 结构化解析接 EvidenceDraft（C 组）

- 日期：2026-12-25
- 契约：`docs/contracts/decoupling-v1.md` **decoupling-v1.1**（W2-C1 追加形状已记入 §5）
- 基线：`refactor/decouple-integration` @ `5a5d54ee1a7c1a61ac78302c86e95d1b2e7c16c8`
- 分支：`refactor/decouple-w3c1-vision-evidence`
- worktree：`.decouple_worktrees/w3c1-vision-evidence`
- **实现提交**：`c80ab625a7f68db24cd05ef05da974c7824abda4`
- 本交付单提交：紧随 `c80ab62` 的 `docs(decouple): W3-C1 交付单` 提交
- 子 Agent 占用：**0**（本对话未启动子 Agent，C 组上限 1）
- 付费/外部调用：**DeepSeek 0 次、免费模型（含视觉）0 次**；视觉路径全部用 mock transport（`_render_pdf_region` / `_http_chat`）验证，0 网络请求

## 1. 文件清单（全部在 C 组独占范围内）

| 文件 | 类型 | 说明 |
|---|---|---|
| `backend/app/decouple/parsers/evidence_draft.py` | 新 | `EvidenceDraft` / `VisionDraftResult`；`drafts_from_artifact`（C1→草稿）、`vision_drafts_from_result`（C2 结果→视觉草稿/Table）、`read_vision_drafts`（解耦视觉入口）、`artifact_text_layer`（文字层取文，OCR 为空） |
| `backend/app/services/vision_read.py` | 改 | 抽出 `_read_region_core` / `_validate_bbox`；`_budget_exceeded/_consume_budget` 的 owner 可为 task_id（旧）或 `doc:{id}`（解耦）；旧 `read_region` 行为/缓存键/预算口径**不变**；新增 `read_region_for_document(...)`（不读/不写 Task/TaskBlock，共用同一开关/渲染/模型/交叉核验/守卫/缓存/预算） |
| `backend/app/decouple/parsers/__init__.py` | 改 | 导出 `EvidenceDraft` / `VisionDraftResult` / `drafts_from_artifact` / `vision_drafts_from_result` / `read_vision_drafts` / `artifact_text_layer` |
| `backend/tests/test_decouple_parser_w3.py` | 新 | **32 个单测**（C1 草稿字段/键对齐/OCR 状态/空与失败/无表头不伪造/JSON；C2 visual_only/交叉核验守卫/结构化表/8 种失败降级/空结果；解耦视觉开关/参数校验/缺 Key/交叉核验/OCR 不升级/缓存/预算/失败不缓存/超时降级/不阻塞文本/不写库） |
| `docs/decoupling/C_W3C1_delivery.md` | 新 | 本交付单 |

**未改**：`engine/**`、翻译线 OCR、`models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/base.py/docs/contracts/**`、`routers/**`、`worker.py`、`frontend/**`、B/D 独占文件、两处受保护改动；**未写任何数据库表、未加依赖/开关/路由、未改旧 `/vision` 路由与阶段1 默认行为**。

## 2. 接口

### 2.1 `app.decouple.parsers.evidence_draft`（新）

```python
@dataclass
class EvidenceDraft:
    # 契约 Evidence 字段：document_id / parse_artifact_id / evidence_key / text /
    # schema_version="evidence.v1" / legacy_block_id / version / supersedes_id / page /
    # block_id / source_channel / evidence_status / translated_text / table_key /
    # table_number / parent_evidence_key / heading_path / source_locator / ordinal /
    # status / created_at / updated_at
    # 草稿专用（不写入 Evidence 表）：draft_kind ∈ {text, table_caption, table, vision} /
    # block_type / table_label / header_rows / parent_table_key / vision
    def to_dict(self) -> dict: ...
    def to_evidence(self) -> contracts.Evidence: ...

@dataclass
class VisionDraftResult:
    drafts: list[EvidenceDraft]
    table: contracts.Table | None
    degraded: bool
    failure_state: str | None      # 降级时恒为 "visual_unavailable"
    status: str                    # vision_read 原始 status
    warnings: list[str]
    vision: dict | None

drafts_from_artifact(artifact, *, parse_artifact_id=None, tables=None) -> list[EvidenceDraft]
vision_drafts_from_result(result, *, document_id, parse_artifact_id, page=None,
                          ordinal=0, block_id=None, table_key=None,
                          table_number=None, table_label=None,
                          heading_path=None, bbox=None) -> VisionDraftResult
read_vision_drafts(artifact, *, source_path, page, bbox, question, reason=None,
                   parse_artifact_id=None, ordinal=0, block_id=None,
                   table_key=None, table_number=None, table_label=None,
                   heading_path=None) -> VisionDraftResult
artifact_text_layer(artifact, page: int) -> str
```

### 2.2 `app.services.vision_read`（增量，旧接口不变）

```python
read_region(db, *, user_id, task_id, req) -> dict          # 旧链路：行为/缓存键/预算不变
read_region_for_document(*, document_id, source_path, page, bbox,
                         question, reason=None, text_layer="") -> dict
```

- 解耦入口不读/不写 `Task`/`TaskBlock`；无 Task 行也可用；结果形状与 `read_region` 相同。
- 开关仍为 `DOCWISE_STAGE1_VISION_READ`（默认关）；Key 仍只读 `ZHIPU_API_KEY`/settings（不打印）；渲染/模型/重试/交叉核验/守卫逻辑复用同一份。
- 缓存：旧链路键 `(task_id, page, bbox, model)` 不变；解耦链路键 `("doc:{document_id}", page, bbox, model)`；**失败不缓存**。
- 预算：每 owner `MAX_IMAGES_PER_TASK`（文档维度同值）+ 每日 `MAX_IMAGES_PER_DAY` 共享计数；超限返回 `budget_exceeded` + `failure_state="visual_unavailable"`。
- `text_layer` 由调用方从 `ParseArtifact` 提供（`artifact_text_layer`：OCR 产物/ocr 块一律不参与交叉核验，避免把 OCR 当原文升级 `verified_cross_modal`）。

## 3. 行为规则

### 3.1 C1：`ParseArtifact` + `Table` → `EvidenceDraft`

- 跳过空文本块；`artifact.status ∈ {unavailable, error}` → 返回 `[]`。
- `evidence_key`/`ordinal` 与 B `EvidenceBuilder` 完全同口径（`ev:{doc}:{block_id}`，无 `block_id` 用 `ev:{doc}:p{page}:{ordinal}`，重复加 `:{ordinal}`；ordinal 从 1 起按阅读顺序）。
- 来源/状态：`source_channel` 取块来源（`text-layer`/`ocr`/`docling`/`mineru`，不冒充 `vision`）；`evidence_status` 仅 `unverified`（文字层/结构化）或 `ocr_unverified`（OCR）；**永不**出现 `visual_only` / `verified_*` / `conflict`。
- `draft_kind`：`table`（表体块）/ `table_caption`（绑定到表的表题块）/ `text`（其余）。
- 表体/表题带 `table_key` / `table_number` / `table_label`；表体 `header_rows` 为**有效表头**（`resolve_header_rows`：续表沿 `parent_table_key` 继承根表；无表头保持 `[]`，不编造）；表题草稿 `header_rows=[]`。
- `parent_evidence_key`：普通块/标题沿标题栈（title=0 级）；表体优先指向表题证据，其次续表根表证据，再次当前章节标题；表题沿标题栈。
- `source_locator`：`document_id / parse_artifact_id / page / bbox / block_id / table_key / table_number / markdown_anchor`（`to_evidence()` 转 dict）。
- `translated_text` 恒 `None`（不依赖翻译）。

### 3.2 C2：视觉补读 → 视觉 `EvidenceDraft` / `Table`

- 成功（`status="ok"` 且 `text` 非空）：
  - `source_channel="vision"`；`evidence_status` 只允许 `visual_only` / `verified_cross_modal` / `conflict`；
  - `verified_cross_modal` 必须有 `checks.cross_verified=True`，否则降级 `visual_only` 并写 warning；`verified_text`/`unverified`/`ocr_unverified` 一律按 `visual_only`；`conflict` 保留并写 warning；
  - `block_id` = 调用方给定或 `p{page-1}_v{ordinal}`；`evidence_key = ev:{doc}:{block_id}`；`vision` 元数据含 `model/cached/status/evidence_status/checks/bbox/structured`；
  - 若返回结构化表格（`structured.rows`）：产出 `Table`（`source_channel="vision"`、`evidence_status` 仅 `visual_only` 或 `conflict`（即使草稿 `verified_cross_modal`，表也不升 verified）、`quality` 用 `table_quality`、`markdown` 生成、`header_rows` 显式给出则用并去掉 rows 中重复表头行，否则用保守启发式 `detect_table_header_rows`（数字首行不当表头；判不出 `[]`，不编造）；`table_key` 用调用方给定，否则 `tbl:{doc}:p{page}:v{seq}`；草稿 `table_key/table_number/table_label/header_rows` 与表一致）。
- 失败/不可用（`disabled / unavailable / budget_exceeded / timeout / rate_limited / invalid_response / no_region / invalid_request`、`result` 非 dict、`status=ok` 但 `text` 为空）：`degraded=True`、`failure_state="visual_unavailable"`、`drafts=[]`、`table=None`、中文 `warnings`（含 status 与「不伪造」）；**不伪造任何证据**。
- 视觉降级不影响文本草稿（`drafts_from_artifact` 独立可用，测试覆盖）。

## 4. 测试真实结果（worktree `w3c1-vision-evidence/backend`）

| 项目 | 结果 |
|---|---|
| `ruff check .`（整个 backend，含 scripts） | **All checks passed!** |
| `pytest tests/test_decouple_parser_w3.py -q` | **32 passed** |
| `pytest tests/test_vision_read.py -q`（旧 C2 回归） | **26 passed**（开关/预算/缓存/守卫/路由全部保持） |
| 相关回归（W3 32 + vision 26 + W1 37 + W2 35 + 阶段1 structured 25） | **155 passed**（1 warning：starlette DeprecationWarning） |
| 全量 `pytest -q`（提交 `c80ab62` 后，独立 `--basetemp`） | **1201 passed, 2 warnings**（147.11s；基线 1169 + 新增 32） |
| `scripts/check_contract.py` | **通过：锚点 90 = 代码 90 = 声明 90** |
| `scripts/scan_secrets.py --repo <w3c1 worktree>` | **676 文件 / 0 命中**（代码提交 `c80ab62`；含交付单 677 / 0，见提交后复跑） |
| 两处受保护改动 sha256 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` **未变** |
| 付费 / 免费模型调用 / 子 Agent | **0 / 0 / 0** |

## 5. 真实样本冒烟（本地 4 页 PDF + mock 视觉 transport，0 网络/0 付费）

- C1：真实 `PyMuPDFParser` 解析 4 页样本（合并两行表头 / 续表 / 无表题续表 / 重复表头）→ `drafts_from_artifact` 产出 **11 条草稿**，与 B `EvidenceBuilder().build(artifact, tables)` 的 **11 条 Evidence 键与 ordinal 完全对齐**（`keys aligned: True`、`ordinals aligned: True`），表 5 张；草稿状态集合仅 `(table, text-layer, unverified)` / `(table_caption, text-layer, unverified)` / `(text, text-layer, unverified)`。
- 表草稿：`p0_t0` `tbl:101:1` 表头两行（合并展开）、表题草稿 `p0_b2` 带 `table_number=1`；续表 `p1_t0` `tbl:101:1:p2` 表头继承根表 `[["Method Group","Method Group","Group B","Notes"],["Method","Acc","Score","Time"]]`；无表题续表 `p2_t0` `tbl:101:p3:1` 继承表头、`table_number=None`；`table_caption` 草稿 `header_rows=[]`。
- C2（mock 模型 1 次、0 网络）：`read_vision_drafts` 产出 1 条视觉草稿（`ev:101:p0_v99`、`source_channel=vision`、`evidence_status=verified_cross_modal`（0.9 命中文字层）、`table_key=tbl:101:1`、`bbox=[60,150,460,250]`）+ 视觉 `Table`（`tbl:101:1`、`source_channel=vision`、`evidence_status=visual_only`、`header_rows=[["Method","Acc"]]`（启发式）、`rows` 2 行、`quality=structured_unverified`）；整体 JSON 14,163 字节可序列化。
- 真实免费模型 `glm-4v-flash` 未调用（0 次）；旧 `read_region` 路径由 26 条既有测试覆盖，行为未变。

## 6. 已知限制 / 未解决事项

- `EvidenceDraft` 是 **C 侧草稿形状**（新文件 `parsers/evidence_draft.py`，未改 `contracts.py`）；B 的 `EvidenceBuilder` 当前只消费 `ParseArtifact + Table`，尚未直接消费 `EvidenceDraft`/视觉草稿——本次通过 `to_evidence()` 提供契约 `Evidence` 对象并验证 C1 键/ordinal 与 B 对齐；**是否把 `EvidenceDraft` 正式写入契约、以及视觉草稿如何落 `evidence_items`（版本/去重/权限）留 A/B 在 W3 集成时决定**。
- 视觉表格 `header_rows`：模型 schema 只返回 `rows`，无显式 `header_rows` 时走保守启发式（数字首行不当表头；全文本表不认表头；不支持视觉表多行表头识别）；`Table.evidence_status` 封顶 `visual_only`/`conflict`（不随草稿 `verified_cross_modal` 升级）。
- 视觉表自动键 `tbl:{doc}:p{page}:v{seq}` 是新形状（未传 `table_key` 时）；**待 A 确认**（与 W2 续表键同属只追加扩展）；通常对已有表格区域补读应传入已有 `table_key`/`table_number`。
- 解耦视觉入口要求显式 `bbox`（不提供从 `block_ids` 反推，因不读旧 `task_blocks`）；每文档预算复用 `MAX_IMAGES_PER_TASK` 常量语义（文档维度），与旧任务共享每日总预算计数；缓存为进程内（与旧 C2 一致，未新增持久化缓存）。
- 视觉失败只做单次如实降级（沿用 `vision_read` 既有重试/超时策略），不自动换模型、不重试文本；不阻塞文本草稿。
- 真实扫描件 OCR / Docling / MinerU 子进程未复跑（本波未改解析通道）；`VisionParser` 整篇解析仍为占位 `unavailable`。

## 7. 回退方式

- 纯新增模块 + `vision_read` 内部重构（旧 `read_region` 行为/缓存键/预算/测试 26 条保持）：**无数据库迁移、无新依赖、无配置/开关/路由/前端改动**。
- 回退：`git revert c80ab62`（实现提交），如已集成再 `git revert <交付单提交>`；或直接不合并本分支。

## 8. 是否可释放给 A 集成

**可释放**：实现 + 32 条新测 + 旧 C2 26 条回归 + 全量 1201 passed + ruff + 契约闸 90=90=90 + 泄漏扫描 0 命中 + 受保护文件未变；分支已推 origin 与 gitee（未合并集成分支、未触碰 main）。

给 A / B 的接入提示：
1. **A**：若要把视觉草稿/表格落库，`EvidenceDraft.to_evidence()` 直接给出契约 `Evidence`（`evidence_key=ev:{doc}:{block_id}`，视觉 `source_channel=vision`、`evidence_status ∈ {visual_only, verified_cross_modal, conflict}`），`VisionDraftResult.table` 给出契约 `Table`；视觉表自动键 `tbl:{doc}:p{page}:v{seq}` 待确认。
2. **B**：C1 草稿与 `EvidenceBuilder` 的键/ordinal 已对齐，可直接用于校验或作为草稿输入；续表 `header_rows` 已按 `resolve_header_rows` 继承根表；视觉 `Table` 仅 `visual_only`/`conflict`，请勿在索引时升级为 `verified_*`。
