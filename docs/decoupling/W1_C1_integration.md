# W1-C1 集成记录（A，2026-12-25）

- 集成分支：`refactor/decouple-integration`
- 集成前 HEAD：`0e71068c29f0c45f366fcd14cc0a8eff36091452`
- 合并方式：`--no-ff` 合并 `refactor/decouple-w1c1-parser`（HEAD `8dce112`，代码 `07382fa`）→ 合并提交 `94319db`；无冲突
- 未合并/未推送 `main`；主库未迁移；0 付费/免费模型调用；两处受保护改动未动

## 1. 核对结果

- 分支基于 `daaeb4c`，改动仅 C 独占：`backend/app/decouple/parsers/**`（新增 8 文件 + 改写 `__init__.py`）、`backend/app/services/structured_parser.py`（新增默认关闭 `extract_tables=False`）、`backend/tests/test_decouple_parser.py`、`docs/decoupling/C_W1C1_delivery.md`。
- 禁止项检查 clean：未改 `models.py/db.py/main.py/config.py/conftest.py/contracts.py/retrieval_service.py/parsers/base.py/services/retrieval.py/engine/**/routers/**/worker.py/frontend/**`、阶段0/1证据、两处受保护改动。
- `parsers/base.py` 未改（`Parser` 协议只读）；`VisionParser` 固定 `unavailable` 不调模型；`OcrParser` 复用阶段1本地 OCR 兜底，未改翻译线 OCR；解析器不写任何新表。
- C 的追加字段已由 A 确认（只追加，契约 §4 已记录）：`structure.tables`、`structure.headings[].page/anchor`、块 `markdown_anchor/level`、表格块字段、公式块 `latex/quality`、`pages[].formulas[].quality`。

## 2. 集成后回归

| 检查 | 结果 |
|---|---|
| 解耦新增测试（A+B+C+D） | **79 passed**（A 5 + B 17 + C 37 + D 20） |
| 后端全量 pytest | **1069 passed, 2 warnings**（247.96s；基线 995 + 37 + 17 + 20） |
| 前端 vitest | **64 files / 792 passed**（前端未改，回归确认） |
| 前端 `vite build` | **成功** |
| ruff（整个 backend） | **All checks passed** |
| 契约闸 | **90 = 90 = 90** |
| 泄漏扫描 | **656 文件 / 0 命中**（跳过二进制 29） |
| 受保护改动 | `test_agent_core.py` `6eeef0f3…`、`style.css` `d540f9cc…` 未变未提交 |
| 付费/免费模型调用 | **0 次** |

## 3. 与 C 交付单差异/说明

- 无阻断性不一致；C 自测 1032 passed（其基线 995+37）与合并后 1069（叠加 B 17 + D 20）一致。
- C 交付单称“5 个解析器满足 Parser 协议、base.py 只读未改”核对属实；`structured_parser.py` 默认行为不变（`extract_tables=False`），阶段1 解析测试通过。
- C 交付单提示 `structure["tables"]` 追加字段：A 确认保留，作为 W2-C1/B 的表格来源；B 的 `EvidenceBuilder.build(artifact, tables)` 可直接接收 `parsers.extract_tables(artifact)` 结果（W2-B1 接线时覆盖 C→B 端到端用例）。
- 真实扫描件 OCR / Docling / MinerU 子进程未复跑（C 已如实声明，单测覆盖路径）；`VisionParser` 仅占位，整篇视觉解析留后续波次。

## 4. 回退

- 回退合并：`git revert 94319db`；纯新增 + 默认关闭参数，无 schema/旧表/旧链路改动；默认 `DOCWISE_DECOUPLE_ENABLED=false` / `legacy`。
