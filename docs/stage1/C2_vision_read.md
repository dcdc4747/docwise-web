# 阶段1 · C2 交付报告：受控视觉补读（契约 §4）

- 日期：2026-12-24
- 契约：`docs/stage1/stage1_contract.md` **v1.1（冻结）** §4、§1.1、§8.2、§11
- 分支：`stage1/c2-vision-read` @ `.stage1_worktrees/c2-vision`（基线 `stage1-implementation` @ `e671667`，未合并）
- 代码提交：**`ee55742`**（本报告随后的 docs 提交单独记录）
- 定位：视觉只作**按需补读**；默认关闭；失败只降级、不伪造证据、不阻塞文本/翻译线。

## 1. 交付物与修改文件清单（全部新增，严格按所有权表）

| 文件 | 说明 |
|---|---|
| `backend/app/services/vision_read.py` | `VisionRequest`、`read_region(db, *, user_id, task_id, req)`、开关/模型/Key 读取、渲染、限速重试、缓存、预算、交叉核验 |
| `backend/app/routers/vision.py` | 预留端点 N46 `POST /api/tasks/{task_id}/vision-read`（**由 A 在 `main.py` 注册并更新 `api.json`**；未注册前契约闸仍 86=86） |
| `backend/tests/test_vision_read.py` | 26 个单测（开关/校验/区域反推/交叉核验/冲突/失败态/重试/预算/缓存/路由） |
| `docs/stage1/C2_vision_read.md` | 本报告 |

未修改：`main.py`、`config.py`、`models.py`、`db.py`、`api.json`、`ask.py`、`worker.py`、`engine/**`、翻译线、`frontend/**`、受保护文件（`test_agent_core.py` / `style.css`）。

## 2. 接口与行为（对照契约）

- 函数：`read_region(db: Session, *, user_id: int, task_id: int, req: VisionRequest) -> dict`。
- `VisionRequest`：`{page(1 起), block_ids[], bbox[4]|null, question, reason}`；`bbox` 可空，由 `block_ids` 对应 `task_blocks.layout` 反推并集；都没有 → `no_region`。
- `VisionResult`（契约字段）：`{status, page, bbox, text, structured, source:"vision", evidence_status, model, cached, error}`。
  - 失败时 `text=""`、`error` 为中文可读原因；额外追加 `failure_state="visual_unavailable"`（落实 §8.2 的失败标签；不改枚举）。
  - 成功时额外追加 `checks`（数字/实体/表格交叉核验明细，只追加字段）。
- 状态枚举（契约）：`ok | disabled | unavailable | invalid_request | no_region | budget_exceeded | invalid_response | rate_limited | timeout`。
- 证据状态（契约 §1.1）：`verified_text | verified_cross_modal | visual_only | ocr_unverified | conflict | unverified`。
  - 视觉默认 `visual_only`；数字全部在**该页文本层原文**命中且无表格结构冲突 → `verified_cross_modal`；表格结构问题（`ragged_rows`/`duplicate_header`/`single_column` 等）→ `conflict`；`text_source="ocr"` 的任务不参与交叉核验，恒 `visual_only`；失败 `unverified`。
  - 守卫：未通过 `cross_verified` 的绝不标 `verified_*`。
- 开关：`DOCWISE_STAGE1_VISION_READ`（默认 `false`，读 `settings.docwise_stage1_vision_read`，可被同名环境变量覆盖）；关闭时直接 `status="disabled"`，**不渲染、不请求**。
- 模型/Key：`settings.docwise_stage1_vision_model`（默认 `glm-4v-flash`）；Key 只读 `ZHIPU_API_KEY` / `settings.zhipu_api_key`，不打印、不落日志；`ZHIPU_BASE_URL` 默认 `https://open.bigmodel.cn/api/paas/v4`。
- 缓存：键 `(task_id, page, bbox, model)`，命中返回 `cached=true` 且不再调用；**失败不缓存为成功**（仅缓存 `ok`）。
- 预算：模块常量 `MAX_IMAGES_PER_TASK=3`、`MAX_IMAGES_PER_DAY=30`（按实际发图计数，缓存命中不扣），超限 `budget_exceeded`。
- 限速/重试：超时 60s；429/5xx/超时/网络最多重试 2 次（退避 2/4s，上限 10s）；429 耗尽 → `rate_limited`，超时 → `timeout`，其它 → `unavailable`，坏 JSON/空答案 → `invalid_response`。
- 路由 N46：`POST /api/tasks/{task_id}/vision-read`；`load_owned_task` 非本人 404；`status="unavailable"` 返回 503（响应体仍是 `VisionResult`）；`disabled` 返回 200（`status=disabled`）。

## 3. 测试命令与真实结果

```bash
cd backend
<backend venv python> -m ruff check .            # All checks passed!
<backend venv python> scripts/check_contract.py  # 契约闸：通过（86=86，未偷偷挂路由）
<backend venv python> -m pytest tests/test_vision_read.py -q  # 26 passed
<backend venv python> -m pytest -q               # 781 passed（基线 755 + C2 26）
```

## 4. 真实小样本（免费模型 `glm-4v-flash`）

用临时 SQLite 库（不碰 `backend/data`）建任务 + 页文本块，真实渲染 ROI 并调用 `read_region`；样本取阶段0 的 6 张图对应页面/问题（D3:9、D4:8、D5:5、D1:4、D4:1、D9:1）。**6 次图像请求 / 7,151 tokens**（全部免费口径；DeepSeek/SiliconFlow 0 次）。

| 样本 | 页 | 题型 | 状态 | evidence_status | 耗时 ms | 说明 |
|---|---|---|---|---|---|---|
| S02-012 | 9 | T5 图表 | ok | `verified_cross_modal` | 3,689 | 5 个数字均在该页文本层命中 |
| S02-013 | 8 | T4 表格 | ok | **`conflict`** | 18,271 | 视觉表格 `ragged_rows` 等结构问题 → 冲突 |
| S02-017 | 5 | T4 表格 | **`invalid_response`** | `unverified` | 21,630 | 模型输出 JSON 解析失败（截断/坏 JSON） |
| S02-113 | 4 | T3 公式 | **`invalid_response`** | `unverified` | 3,115 | 模型返回空答案（零宽字符） |
| S02-199 | 1 | T5 图表 | ok | `verified_cross_modal` | 6,427 | 4 个数字均在该页文本层命中 |
| S02-026 | 1 | T1 扫描 | ok | `visual_only` | 4,894 | `text_source=ocr`，不做交叉核验升级 |

汇总：`ok=4`（`verified_cross_modal=2`、`visual_only=1`、`conflict=1`）、失败 `2`（均 `invalid_response`，`text=""`、`failure_state=visual_unavailable`）；平均耗时 **9,671ms**，最大 **21,630ms**。

失败降级矩阵（本地注入，不发外部请求）：

| 场景 | 返回 status | text | evidence_status | failure_state |
|---|---|---|---|---|
| 429 限流（重试耗尽） | `rate_limited` | `""` | `unverified` | `visual_unavailable` |
| 超时 | `timeout` | `""` | `unverified` | `visual_unavailable` |
| HTTP 500 / 网络错误 | `unavailable` | `""` | `unverified` | `visual_unavailable` |
| 模型输出非 JSON | `invalid_response` | `""` | `unverified` | `visual_unavailable` |
| 开关关闭 | `disabled` | `""` | `unverified` | `visual_unavailable` |
| 超预算 | `budget_exceeded` | `""` | `unverified` | `visual_unavailable` |

单测另覆盖：缓存命中不重复调用、失败不缓存、预算按任务/按日、OCR 任务不升级、空表对象忽略、路由 404/503/200。

## 5. 失败样例与已知限制

1. **模型输出不稳定（真实）**：同一批样本在上一版独立实验中曾 6/6 解析成功，本次契约版实测 2/6 失败（S02-017 坏 JSON、S02-113 空答案）→ 按契约返回 `invalid_response`，不伪造证据、不缓存；说明视觉通道必须按“可失败”设计。
2. **密集表格列对齐误读（真实）**：S02-013 视觉表格 `ragged_rows`/缺格/重复表头 → `conflict`；即使数字在文本层出现，整条结果不升级为已验证。
3. **交叉核验是页级文本存在性**：只证明数字/实体在该页文本层原文出现过，**不证明数字归属/行列对齐/语义正确**；`verified_cross_modal` 不等同于“答案正确”。表格结构信任恒为 `visual_only`（不因数字命中而升级）。
4. **OCR 任务不升级**：`text_source="ocr"` 时交叉核验禁用，避免把 OCR 文本当原文证据。
5. **缓存键不含 question**：按契约 `(task_id, page, bbox, model)`；同一区域换问题会命中旧缓存（如后续需要按问题区分，请 A 裁决扩展键）。
6. **模型自报 bbox 不采信**：来源只记请求侧 `page/bbox`；不把模型自报坐标当定位证据。
7. **未接问答链**：本模块只提供 `read_region` 与预留端点；`ask.py` / Agent / 前端如何消费由 A 决定（本组未改 `ask.py`、`worker.py`、`llm.py`）。
8. **渲染环境**：渲染走 `engine/.venv` 的 PyMuPDF（子进程）；worktree 无 `.venv` 时用 `DOCWISE_ENGINE_PYTHON` / `DOCWISE_STAGE1_VISION_PYTHON` 指定（生产主仓默认即可）。
9. **路由注册**：`routers/vision.py` 尚未在 `main.py` 注册（契约要求由 A 注册并更新 `api.json`）；注册前端点不可访问、契约闸不受影响。

## 6. 回滚方法

- 运行时：`DOCWISE_STAGE1_VISION_READ=false`（默认）→ `disabled`，零外部请求；无缓存/预算副作用。
- 代码：`git revert ee55742`（或删除 `backend/app/services/vision_read.py`、`backend/app/routers/vision.py`、`backend/tests/test_vision_read.py`）；**无数据库迁移、无公共契约变更、无新生产依赖**。
- 若 A 已注册路由：撤销 `main.py` 注册与 `api.json` 的 N46 条目即可。
