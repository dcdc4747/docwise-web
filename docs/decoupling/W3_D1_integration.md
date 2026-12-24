# W3-D1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`5a5d54ee1a7c1a61ac78302c86e95d1b2e7c16c8`
- 合并方式：`--no-ff` 合并 `refactor/decouple-w3d1-translation-lifecycle`（HEAD `aba8e0e`，代码 `3f5568d`）→ 合并提交 `adb6ca7`
- 未合并/未推送 `main`；主库未迁移；0 模型调用；两处受保护改动未动

## 1. 核对结果

- 分支基于 `5a5d54e`；16 个改动文件均在 A 为 W3-D1 授权的 D 单写范围：`worker.py`、`agent/runtime.py`、`routers/agent.py`、`agent/packs/{cite,figures,materials,outline,translate}.py`、`decouple/adapters/{agent_adapter,api_adapter}.py`、`decouple/translation.py`、3 个后端测试、`frontend/tests/stage1-chunks.test.js`、交付单。
- 禁止项检查 clean：未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/**/services/retrieval.py/engine/**/frontend/src/**/style.css/mock/contract.js/routers/decouple.py`、B/C 独占文件、阶段0/1证据、两处受保护改动。
- `worker.py`：默认 `DOCWISE_DECOUPLE_ENABLED=false` 时所有新增分支不执行，旧落库/台账/回填路径不变；开启时经 `TranslationBoundary` 写 translation 三表与映射行，**不写** evidence_items/retrieval_chunks/tables/parse_artifacts；失败/取消不级联证据。
- 5 个 packs 已无 `TaskBlock`/`search_blocks` 直读（仅注释提及），全部经 `agent_adapter` → `RetrievalService`；`/api/agent/chat*` 仅解耦开启且有真实检索时追加可选 `retrieval/evidence/chunks`，旧字段不变；前端生产代码未改。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 全部解耦测试（A+B+C+D） | **192 passed** |
| 后端全量 pytest | **1182 passed, 2 warnings**（132.32s；基线 1169 + D3 13） |
| 前端 vitest | **65 files / 800 passed**（+1 流式 final 消费用例） |
| 前端 `vite build` | **成功** |
| ruff（整个 backend） | **All checks passed** |
| 契约闸 | **90 = 90 = 90**（`routers/decouple.py` 未挂载） |
| 泄漏扫描 | **678 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交 |
| 模型调用 | DeepSeek 0 / 免费 0 |

## 3. 验收结论与是否需要 D 返工

- **通过，无需 D 返工。** 与交付单一致，无阻断性差异。
- 已知限制（接受，记为后续 W4/切换事项）：① worker 开启时仍维护旧 `tasks/task_blocks` 兼容层并可能补建 `documents` 映射行（不写证据表；W4 切主链路后可停写）；② `translate.request_retranslate` 仍置旧任务队列；③ packs 读块排除归档/回收站（契约 §9 口径，较旧 `blocks_of` 唯一有意收紧）；④ `/api/agent/chat*` 中间流式帧不追加可选字段（仅 `final`）；⑤ `routers/decouple.py` 未挂载。
- 给 D 的反馈：无需返工；W4 可接文档 purge 清理 translation 产物/绑定（不级联证据）与 `routers/decouple.py` 挂载（需 A 同步 api.json/api.md）。

## 4. 对 B/C 后续集成的基线说明

- 最新集成 HEAD（本记录提交后）为 `refactor/decouple-integration` 最新提交（含 W3-D1 `adb6ca7`）。
- B 的 `W2-B1-fix`（`evidence_builder.py/indexer.py/retrieval_backend.py`）与 C 的 `W3-C1`（`parsers/**`、`structured_parser.py`、`vision_read.py`）与 W3-D1 改动文件**无重叠**；可继续在各自基于 `5a5d54e` 的分支上开发，交付后 A 合并到最新 HEAD（必要时先 merge 最新集成 HEAD 再交付）；若涉及 `worker.py`/`agent/**`/`routers/agent.py` 等 D 独占文件需先与 A 确认。
