# C-W3-1 交付单：独立 `VisionIngestWorker`（claim/租约/取消竞态/重试/终态/幂等）

- 组/任务：C（解析多模态）/ C-W3-1
- 分支：`refactor/weknora-parser`；worktree `D:/新建文件夹/docwise-web项目/.weknora_worktrees/parser`
- 基线：`d9962ee3c45878dcec932ec7128d0f9d51504fd5`（`refactor/weknora-agent-integration` W3 开工令提交；已确认是本分支祖先，未强推）
- 实现提交：`d950ef096072127f7d163365d406a522f1b5eddb`；本交付单随后续文档提交
- 契约：`docs/contracts/weknora-agent-v2.md` §8（8.1/8.2）、§15.7（取消竞态/租约/attempts/`worker_abandoned`/幂等/开关）
- 开工令：`docs/weknora/W3_kickoff.md` 第 2 节、第 6/7 节
- 现场核实：开工时工作树干净，`d950ef0` 已在本地分支上（实现+测试已提交、未推送）；核对代码与契约一致后重跑验证并补本交付单

## 1. 改动文件（均在 C 独占/授权范围）

| 文件 | 变更 |
|---|---|
| `backend/app/decouple/vision_worker.py` | 新增：`VisionIngestWorker`（776 行），独立于 `TranslationWorker` |
| `backend/app/decouple/vision_ingest.py` | 按需小修（+22/-1）：`ingest_vision_region` 追加可选 `before_persist` 回调（默认 `None`，旧行为不变）；回调返回 `False`/抛异常 → 不落库、返回 `status="cancelled"` 降级（不写草稿、不伪造证据） |
| `backend/tests/test_weknora_c_w3_vision_worker.py` | 新增 50 用例，全 mock、无网络、临时 SQLite |
| `docs/weknora/C_W3_1_delivery.md` | 本交付单 |

未改共享文件（`models.py/contracts.py/config.py/main.py/db.py/conftest.py/retrieval_service.py/api.json`）、
未改 `routers/**`、`worker.py`、`frontend/**`、B/D 文件、`engine/**`、翻译线 OCR；
未挂路由/未改 `api.json`/未合并 `main`/未自行并入集成分支；未写主库、未切开关、未调模型。

## 2. 冻结接口（供 A 在 `worker.py`/`main.py` 接线）

```python
# backend/app/decouple/vision_worker.py
class VisionIngestWorker:
    def __init__(self, session_factory=None, *, poll_interval: float = 2.0,
                 lease_seconds: int = 120) -> None: ...
    def run_once(self) -> int | None:            # 至多处理 1 个可领取任务；无任务/开关关闭返回 None
    def process_job(self, job_id: int) -> dict   # 处理单个已 claim 任务，返回摘要（不抛异常）
    def poll_forever(self, stop_event: threading.Event | None = None) -> None
```

`session_factory` 缺省时懒加载 `app.db.SessionLocal`；`poll_forever` 每轮检查
`docwise_weknora_v2_enabled` 与 `docwise_weknora_vision_worker_enabled`，任一 false 只休眠不领取、
不退出、不报错；`stop_event` 置位后退出。

## 3. 行为与契约对照

| 要求 | 实现 |
|---|---|
| 原子领取 | 条件 UPDATE：`WHERE job_id=? AND attempts < max_attempts AND (status='queued' OR (status='running' AND lease_until < now))`，置 `status='running'`、`attempts=attempts+1`、`started_at`、`lease_until=now+lease`，`rowcount==1` 才认领；多 worker 抢占不双领 |
| 租约续期 / 回收 | 每个 region 前与终结前条件 UPDATE 续租；`run_once` 先回收：`running` 且 `lease_until < now` 且 `attempts >= max_attempts(3)` → `failed / error_code="worker_abandoned"`、`finished_at`、清 `lease_until`；未到上限可被重新 claim |
| 执行 | 按 `job.regions` 逐区调 `ingest_vision_region`（用户=`job.user_id`、目标文档/解析产物、page/bbox/kind 规格），复用 `persist_vision_drafts` 幂等落库；`bbox` 缺省时从 `ParseArtifact.pages` 尺寸推整页 bbox（推不出则 `None` 交给 `ingest_vision_region` 判定） |
| 固定模型 | 仅接受 `provider="zhipu"` 且 `model="glm-4v-flash"`；否则不调模型直接 `failed / invalid_request` |
| 预算 | `ingest` 返回 `status="budget_exceeded"`（或 `disabled`）→ 记录失败、立即停止后续区域；预算超限终态 `failed / error_code="budget_exceeded"` |
| 错误码归类 | `unavailable→provider_unavailable`、`timeout→provider_timeout`、`rate_limited→rate_limited`、`invalid_response/error→parse_failed`、`disabled→vision_disabled`、`budget_exceeded→budget_exceeded`、`invalid_request→invalid_request`；告警/错误摘要脱敏截断（去换行、抹掉疑似凭证、≤400 字） |
| 取消竞态 | 领取后（开始前）、每个 region 前、落库前（`before_persist` 回调）、终结前检查当前 status；已 `cancelled` → 停止后续、不写 `result`、不改状态；`ingest` 返回 `cancelled` 同样中止 |
| 终态保护 | 终结用条件 UPDATE（`WHERE job_id=? AND status='running' AND lease_until IS NOT NULL AND lease_until >= now`）；影响 0 行放弃覆盖；终态不可被覆盖；对终态 job 调 `process_job` 为空操作 |
| 部分成功 / 0 草稿 | 有成功有失败 → `partial`（`result` 记 `drafts/evidence_keys/table_keys/warnings/degraded/regions_*` 与 `failure_codes`）；全部成功 0 草稿 → 合法 `succeeded` 且 `result.warnings` 注明；全失败 → `failed` |
| 开关/安全 | 双开关任一 false：`run_once` 返回 `None` 不领取、`poll_forever` 只休眠；不打印 Key；不读主库（默认 `SessionLocal` 由调用方/测试配置决定）；不碰翻译 OCR |

`result` 形状（契约 §8.1 必含键 `{drafts, evidence_keys, table_keys, warnings, degraded}` 全含，
另附 `regions_total/regions_succeeded/regions_failed/failure_codes` 便于观测）。

## 4. 真实测试输出

```
$ python -m pytest tests/test_weknora_c_w3_vision_worker.py -q
50 passed, 1 warning in 3.17s

$ python -m pytest -q --basetemp=<workspace tmp>     # 全量后端，含 W3 新增
1469 passed, 2 warnings in 265.56s (0:04:25)         # 基线 1419 + 新增 50

$ python -m ruff check .
All checks passed!
```

说明：直接跑全量 pytest 时，默认临时目录清理触发环境 safe-delete 守卫（删 412 个 tmp 文件）导致进程以 1 退出、
摘要行缺失；改用工作区 `--basetemp` 后正常输出 `1469 passed`，测试本身全绿（两次运行进度均 100% 通过）。

新增 50 用例覆盖：双开关关闭不领取/默认开关为 false、无任务返回 None、原子领取与两线程并发不双领、
幂等重复 run、成功/0 草稿 succeeded/partial/全失败、表 key 记录、预算超限停止后续、视觉关闭停止、
固定 provider/model 校验、regions/bbox/kind 非法、artifact 缺失/显式 artifact_id/整页 bbox 推断、
queued 取消不领取、claim 后取消空操作、region 间取消、落库前取消（`before_persist` 真实
`ingest_vision_region` 路径，不落库）、终结前取消、终态条件 UPDATE 保护、终态 job 空操作、
租约续期与清理、过期租约重领、`attempts>=max` 置 `worker_abandoned`、有效租约不被抢、
queued 达上限不领取、处理中丢租约中止不写、ingest 抛异常收敛、告警脱敏（不泄漏 `sk-`）、
`poll_forever` 关闭休眠/开启处理/异常不退出/预设 stop 立即返回、真实 ingest 端到端（mock 视觉读与落库）。

## 5. 限制 / 未覆盖

- 本组只交付 worker 模块与单测；`worker.py`/`main.py` 的生命周期接线、默认关闭开关、优雅 stop 与重复启动防护由 A 在集成时完成（C 未改这些文件）；
- 真实视觉模型（`glm-4v-flash`）调用 0 次：全部单测 mock `ingest_vision_region`/视觉读与落库；`before_persist` 两用例走真实 `ingest_vision_region` 但视觉读与 `persist_vision_drafts` 均打桩；
- 预算计数本身由 `vision_read`/`vision_ingest` 既有实现负责，worker 只识别 `budget_exceeded` 并停止后续区域；
- `parse_artifact_id` 为空时取当前 `is_current=true` 中 `version` 最大者；若文档无解析产物按 `failed / artifact_missing` 收敛（不调模型）；
- 未做并发多进程真实压测（并发不双领由 SQLite 条件 UPDATE 语义 + 双线程测试覆盖）。

## 6. 回退方式

- revert `d950ef0` 与本交付单提交：删除 `vision_worker.py` 与测试文件，`vision_ingest.py` 的 `before_persist`
  可选参数回退（默认 None 时行为本来不变，保留也向后兼容）；无 DB 表结构/配置/依赖/路由变更；
- 因未挂路由、未改开关默认值（仍 `false`），回退不影响现有产品与翻译线。

## 7. 集成说明与回报

- 基线快进：`d9962ee` 为本分支祖先（`git merge-base --is-ancestor` 通过；未强推）；未合并 `main`、未自行并入集成分支；
- 提交：`d950ef0`（实现+测试）+ 文档提交（本交付单）；
- 推送：`origin` + `gitee` 的 `refactor/weknora-parser`（普通推送，不强推）；
- 子 Agent 使用数：**0**（本组峰值 0 ≤ 配额 1；全局 ≤4）；
- 模型调用量：DeepSeek **0**、`glm-4v-flash` **0**、HTTP **0**；
- 红线核对：主库 `docwise.db` sha256 `26faf405e192f157f6f820c0d409100f511913e4230bcce3b476cf05c76d219e` 未变；
  受保护文件 sha256 与集成基线一致（`test_agent_core.py` `a8387dd5…`、`style.css` `89d2fba7…`）；
  默认开关未改（`docwise_weknora_v2_enabled=false`、`docwise_weknora_vision_worker_enabled=false`）；
  泄漏扫描 0 命中；未触碰 `engine/**`、翻译线 OCR、共享/他人文件。
- 结论：**DONE**（等 A 集成）。
