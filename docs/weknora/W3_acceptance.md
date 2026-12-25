# W3 集成验收报告（A，2026-12-25）

- 结论：**W3 INTEGRATED**（2026-12-25 22:40 D-W3-2 前端补齐并合入后转正；B-W3-1 / C-W3-1 / D-W3-1 / D-W3-2 与 A 侧挂载/接线全部合入集成分支并通过门禁）。
- 集成分支：`refactor/weknora-agent-integration`
- 合并链（W3）：
  - B-W3-1：`f5b57fa`（merge `2886799` = `1e3d8d4` + `2886799`；旧 A 已完成本地合并，本次核实树与 B 分支一致后验收并推送）
  - D-W3-1：`c365f17`（merge `a646a68` = `c9937d1` + `6a8ee5d` + `a646a68`）
  - A 挂载 + 契约：`1b6fb27`（`main.py` 挂载 chunks/vision_jobs/decouple；`api.json` 90→103；`docs/contracts/api.md` §2.13；A 集成冒烟 4 用例）
  - C-W3-1：`1fd4243`（merge `0bdc2b5` = `d950ef0` + `0bdc2b5`）
  - A 视觉 worker 生命周期接线：`6ee066a`（`VisionWorkerRuntime` + lifespan 启停 + 4 用例）
  - W3 验收文档 + 契约 §17 + W4 开工令：`9440ab1`
  - D-W3-2：`0b4ec8d`（merge `c5c618d` = `52ab186` + `8bf2d6a` + `c5c618d`；前端块管理/视觉任务界面 + API 封装 + 25 用例）
  - W3 转正 / W4 生效提交随后（最终 HEAD 见推送消息）
- 未合并 `main`；未迁移主库；默认开关保持 `false`；未调用 DeepSeek / glm-4v-flash；未触碰两处受保护改动、翻译线 OCR、`engine/**`。

## 1. 全量回归（集成 HEAD，W3 波末）

| 检查 | 结果 |
|---|---|
| 后端全量 pytest | **1531 passed, 2 warnings**（313.68s）= W2 基线 1419 + B 16 + D 38 + C 50 + A 8 |
| ruff（整个 backend） | All checks passed |
| 前端 vitest | **67 files / 840 passed**（W3 基线 66/815 + D-W3-2 25）；`vite build` 成功 |
| 契约闸 | **103 = 103 = 103**（13 条 anchors = 12 新端点 + `GET /api/decouple/status`） |
| 泄漏扫描（提交后复扫） | **0 命中**（767 文件，复扫结果为准） |
| 两处受保护改动 | 集成分支相对 W2 基线未触碰；主工作树 `test_agent_core.py` sha256 `6eeef0f3…`、`style.css` `d540f9cc…` 与记录一致 |
| 主库 | `docwise.db` sha256 `26faf405e192…` **未变** |
| 默认开关 | `docwise_weknora_v2_enabled=false`、`docwise_weknora_vision_worker_enabled=false`、`docwise_decouple_enabled=false`、backend=`legacy` |
| 模型调用 | DeepSeek **0**、glm-4v-flash **0**（测试全 mock）；免费模型仅 A 指标复核使用，见 §3 |

## 2. 各交付复核结论

- **B-W3-1**：`result_to_ask_retrieval` 旧 6 键不变 + v2 标记时追加 4 键；`_ask_decoupled` 传 `include_parent=True, max_parent_chars=4000`；`compose_hit_context` 按 §16.2 组装父块上下文；`search_library` 父块 snippet 与出处不变；fixture 真实 v2 全链路 6 用例 + 10 用例。旧测试零改动。**无需返工**（一条非阻塞观察：`_hit_from_chunk` 会把 chunk 的 generation/chunker_version 带入命中，W4 重建真实 v2 代后需留意旧代 g1 命中形状）。
- **D-W3-1**：新增 `routers/chunks.py`（8 端点）+ `routers/vision_jobs.py`（4 端点）+ 38 用例；检查顺序（401→404→开关 409→未迁移 409→422→业务）、错误体 `{detail,error_code}`、facade 调用、reindex 三态、视觉幂等/取消/开关门控与交付单一致。**无需返工**。接受其限制：4 个写路由手写 JSON 校验（OpenAPI 无 requestBody schema）；视觉游标 `base64url(job:<id>)`；表缺失时单任务 404 / 列表 409 `not_migrated`。
- **C-W3-1**：新增 `vision_worker.py`（claim/租约/续租/回收 abandoned/取消竞态/终态条件 UPDATE/幂等/预算/错误码归类/脱敏）+ `vision_ingest.py` 可选 `before_persist` 回调（默认 None，旧行为不变）+ 50 用例。**无需返工**。A 已完成生命周期接线（见 §4）。
- **D-W3-2（前端块管理/视觉任务界面）**：**已交付并合入**（`0b4ec8d` merge `c5c618d`）：新增 `weknoraApi.js`（12 端点封装，`{detail,error_code}` 兼容旧 `{detail}`）、`weknoraText.js`、`ChunkAdminPanel.vue`、`VisionJobsPanel.vue`、`WeKnoraView.vue`（`#/weknora`）；最小扩展 `App.vue`/`router.js`/`ReadView.vue`（共 +21 行）；新增 25 vitest 用例；未改 `style.css`；前端全量 67 files/840 passed + build 成功。**无需返工**。接受其限制：文档编号手输（无 task_id→document_id 映射）、视觉开关靠 409 `vision_disabled` 识别、块列表游标栈不跳页、未做真实浏览器 E2E 冒烟。

## 3. 指标复核（同语料同脚本；A 独立复跑，集成 HEAD）

- 语料/脚本：`.w2_a_verify/`（v2 schema 已迁移副本 `eval_db_1399_a.db` / `eval_db_tables_a.db`，仓库外，不碰主库）；脚本 `run_a_verify_eval.py` 沿用 `run_w4a1_eval.py` 口径。
- W3 波末三次有效运行（`w3a_final1/2/3`）：

| 运行 | 阶段 | R@1 | R@3 | R@5 | MRR@5 | nDCG@5 | degraded |
|---|---|---|---|---|---|---|---|
| #1 | chunks_auto | 0.7467 | 0.9133 | **0.9472** | 0.8663 | 0.8779 | 0.0 |
| #2 | chunks_auto | 0.7500 | 0.9133 | **0.9472** | 0.8680 | 0.8791 | 0.0 |
| #3 | chunks_auto | 0.7467 | 0.9117 | **0.9472** | 0.8663 | 0.8778 | 0.0 |
| 三次 | chunks_auto_rrf（强制降级） | 0.6372 | 0.8600 | 0.9311 | 0.7922 | 0.8181 | 1.0 |
| 三次 | chunks_fts | 0.5572 | 0.7539 | 0.8228 | 0.6991 | 0.7202 | 0.0 |

- **中位 R@5 = 0.9472**（≥ 0.9472 门槛）；三次全部达标，无单题抖动。B 集成阶段三次（`w3a_b*`）为 0.9456 / 0.9472 / 0.9472（中位 0.9472；0.9456 为已披露的 `S02-232` 重排抖动）。
- 26 表格题：三次均 **26/26、mean_rank 1.00、串表 0、degraded 0**。
- embedding 缓存：三次均 `persisted_all=true`，`query_embed_calls_sum=26`、`cache_hits_sum=4680`、`cache_misses_sum=0`、`embedded_texts_sum=0`。
- 免费模型调用量（W3 波末 3 次合计）：bge-m3 HTTP **0 次 / 0 tokens**（磁盘缓存命中 82,652/次）；rerank 3×652 = **1,956 次 / 4,519,692 tokens**（每次 1,506,564）；DeepSeek **0**、glm-4v-flash **0**。（连同 B 集成阶段 3 次，W3 A 侧共 6 次运行：rerank 3,912 次 / 9,039,384 tokens，bge-m3 HTTP 0。）

## 4. 功能验收核对（开工令 §6）

1. **路由与契约**：13 端点全部挂载并逐条写入 `api.json`/`api.md` §2.13；契约闸 103=103=103；A 冒烟测试断言主 app openapi 含全部 13 条。
2. **权限/错误码**：D 38 用例覆盖 401、404 隐藏所有权、409 各码与 422；C 50 用例覆盖视觉任务全状态机（queued→running→succeeded/partial/failed/cancelled、终态不可覆盖、取消竞态、租约/abandoned、幂等）。
3. **worker 默认关闭**：`VisionWorkerRuntime`（`worker.py`）仅在 `docwise_weknora_v2_enabled` 且 `docwise_weknora_vision_worker_enabled` 同 true 时启动 daemon 轮询线程；默认 false 不建线程、不阻塞启动；重复 `start()` 返回 False；`stop()` 幂等 join；启动异常不拖垮主服务；lifespan 启停已接。A 4 用例覆盖。
4. **Q&A/Agent**：v2 命中父块上下文生效、旧响应兼容（B 16 用例 + 全量 1531 回归）。
5. **块编辑/回滚**：编辑/回滚后 FTS 生效、embedding 三态（ready/deferred/skipped）不 500（B E2E + D 路由测试）。

## 5. 遗留与阻塞

1. ~~D-W3-2 前端未交付~~ → **已解除**（2026-12-25 22:40 合入 `0b4ec8d`，W3 转 `INTEGRATED`）。D-W3-2 已知限制（见 §2）不阻塞 W4。
2. 已知限制（接受，不阻塞）：4 个写路由无 requestBody schema；视觉游标格式；`_hit_from_chunk` 旧代命中形状（W4 重建 v2 代时复核）；D-W3-2 前端限制（文档编号手输、视觉开关靠 409 识别、游标栈不跳页、无真实浏览器 E2E）。
3. **W4 前置清单**：副本迁移演练（仓库外副本，主库零写入）→ 真实 15 文档重建 v2 parse/chunk 代 → shadow 对比（legacy vs chunks，≥3 次中位数 + 区间 + 同轮 legacy 对照）→ 严格通过率评测（**批量 DeepSeek 先报量等批准**）→ 申请主库迁移与默认开关切换（另行批准，W4 不自动执行）。
