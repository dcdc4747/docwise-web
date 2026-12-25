# A-W4.6-3 最终集成、候选冻结与 8 题冒烟交付单（A，2026-12-26）

- 任务：W4.6 最终集成（C→B→A→D）+ 离线门禁 + 候选冻结 + 8 题冒烟（停在 30 题前）
- 分支：`refactor/weknora-agent-integration`
- **冻结候选代码 SHA：`581a074896b8678ca55a2ccad96ba748c0d59faa`**（已推 origin+gitee）
- 本交付单文档提交后 HEAD 仅文档变化；候选代码仍为 `581a074`
- 子 Agent：**0**（A=0）
- 外部调用：本轮集成/测试/重建 **DeepSeek 0、glm-4v-flash 0、bge-m3 HTTP 0**；shadow 3 次免费 rerank **1956 次 / 4,923,549 tokens**；**8 题冒烟 DeepSeek HTTP POST 10 次 / 20,728 tokens**（硬上限 16，未触闸；未跑 30/300）

## 1. 集成链（C→B→A→D，无冲突）

| 批次 | 来源 | 合并提交 | 说明 |
|---|---|---|---|
| C-W4.6-2 | `refactor/weknora-parser` @ `2d091f2`（基线 `c66d6c2`） | `8454a96` | `markdown_v2` 表题按同页显式表号唯一匹配补 `table_key`/`caption_of_node_id`；3 新用例 + 对接核对文档；仅 C 授权文件 |
| B-W4.6-2 | `refactor/weknora-retrieval` @ `fb83c1f`（基线 `b3d03c1`） | `13547fc` | R1 图表引用补充召回（候选→RRF→rerank，不直达 top8）；caption chunk 透传 `table_key/table_number/source_locator.caption_of_node_id`；`header_context` 进 `_embed_text`；2+4 新用例 + 交付单；仅 B 授权文件 |
| A 收口 | `581a074` | — | `DbRelationResolver` 确定性回退（figure_caption 同页编号匹配/编号过滤、table_caption 回退 ParsedTable/Evidence、neighbor node_id 索引+evidence 回退、source_id 经 Evidence legacy_block_id 映射、formula 同 heading_path）；`RetrievalHit` 正式字段对齐（`header_context/caption/caption_of_node_id/evidence_keys/node_ids` 在 `_build_hit` 直接填充）；新增回退测试 |
| D-W4.6-1 | `refactor/weknora-platform` @ `f5d0736`（`bd4d704`/`aee4e96`/`f5d0736`） | `3e9c086` | 前端消费冻结字段（`answer_status/claims/citation_check/json_status/request_count/qa_trace_id`，不展示 `qa_trace`）；12 新前端用例；仅 D 授权前端/文档 |

- 合并预检（临时 worktree：`0baa68c` + C + B）：无冲突，ruff 干净，契约闸 103=103=103，全量后端 1623 passed。
- 最终集成树全量（含 A 收口 + D）：**后端 1624 passed**（W4.6 基线 1587 + C-W4.6 10 + C-W4.6-2 3 + B-W4.6-2 6 + A-W4.6-1 16 + A 回退 2）；**前端 69 files / 865 passed** + `vite build` 成功；**ruff 干净**；**契约闸 103=103=103**；**泄漏扫描 841 文件 0 命中**；受保护两文件 `6eeef0f3…`/`d540f9cc…` 与主库 `26faf405…` 未变；默认开关全 false；未合并 main、未迁主库、未切开关、未动翻译 OCR/engine。

## 2. 候选冻结记录

- 代码 SHA：`581a074896b8678ca55a2ccad96ba748c0d59faa`
- 固定模型套装：`BAAI/bge-m3`（`embed-input-v2`）、`BAAI/bge-reranker-v2-m3`、`glm-4v-flash`、`deepseek-flash`（唯一付费）
- 冻结配置默认值：`docwise_qa_context_max_chars=12000`、`docwise_qa_context_item_max_chars=4000`、`docwise_qa_context_max_relations=6`、`docwise_qa_json_mode=True`、`docwise_qa_trace_enabled=False`、`docwise_stage1_hybrid_top_n=8`、`docwise_stage1_hybrid_rrf_k=60`、`docwise_stage1_deepseek_json_repair=True`；默认开关全 false / backend legacy（未改）
- 评测副本（全新复制基础库 → 候选代码重建一次）：`eval_db_1399_v2.db` sha256 `8b81adf73e0fd2b75b1ab6aa4e593c2f603cd185c0731f4f4dd82247557b02a8`、1218 块、chunk_hash `771851e1…`、FTS 2617；`eval_db_tables_v2.db` sha256 `8142fcb6b734e7cd63c1f541ffcd8eb060647db7c65c5c5047add3c3131c9bd3`、1232 块、chunk_hash `78d5a79e…`、FTS 2648；跨页合并 0、重复表块 0、重复 logical_key 0、orphan 0、warning 0；caption chunk 带 table_key 13/16（tables 副本）。

## 3. 最终候选 shadow（3 次全报，仅免费模型）

| 运行 | chunks_auto R@1 | R@3 | R@5 | R@8 | MRR@5 | nDCG@5 | degraded | legacy_auto R@5 |
|---|---|---|---|---|---|---|---|---|
| w46_1 | 0.7433 | 0.9067 | **0.9556** | 0.9639 | 0.8672 | 0.8808 | 0.0 | 0.9322 |
| w46_2 | 0.7400 | 0.9067 | **0.9556** | 0.9639 | 0.8655 | 0.8796 | 0.0 | 0.9339 |
| w46_3 | 0.7400 | 0.9033 | **0.9572** | 0.9639 | 0.8647 | 0.8798 | 0.0 | 0.9339 |

- **中位 R@5 = 0.9556（区间 0.9556–0.9572）≥ 0.9472**（相对 W4.5 0.9522 +0.0034）；确定性阶段三次一致：`chunks_fts 0.8311`、`chunks_auto_rrf 0.9306`。
- 表格题三次均 **26/26、mean_rank 1.00、串表 0、degraded 0**。
- 免费模型调用：rerank 3×652=1956 次 / 4,923,549 tokens；bge-m3 HTTP 0（磁盘缓存命中）；DeepSeek 0。

## 4. 8 题冒烟（最终候选 `581a074`，生产 `/ask` 解耦链路 + debug trace）

- 固定 8 题：评测集前 8 条 `S02-001`～`S02-008`（D1/D2）；DB 为评测副本临时拷贝 `smoke_db.db`；进程内启用解耦 chunks 路径（不落盘、不改默认配置）；配置基线核对一致。
- 预算：**DeepSeek HTTP POST 10 次 / 16 上限**（未触闸）；tokens **20,728**（prompt 11,579 / completion 9,149）；**stopped_reason=null**；8/8 题返回 HTTP 200 且 `qa_trace` 字段完整（trace_id/query_analysis/retrieval/context_pack/model/answer/citation_check 齐备）。

| 题 | doc | HTTP 次数 | answer_status | json_status | request_count | citation_check | claims(supported/weak/unsupported) | 备注 |
|---|---|---|---|---|---|---|---|---|
| S02-001 | D1 | 1 | partial | ok | 1 | unsupported | 2/0/1 | 上下文 15 块/6170 字 |
| S02-002 | D1 | 1 | partial | ok | 1 | unsupported | 1/0/1 | |
| S02-003 | D1 | 1 | answered | ok | 1 | supported | 2/0/0 | |
| S02-004 | D1 | 1 | insufficient_evidence | ok | 1 | supported | 2/0/0 | 模型诚实说明文本缺符号 |
| S02-005 | D2 | 1 | insufficient_evidence | ok | 1 | unsupported | 0/0/1 | 模型诚实拒答 |
| S02-006 | D2 | 2 | **error** | **failed** | 2 | unsupported | 0/0/1 | 两次均 JSON 解析失败（completion 各 1500，疑似 max_tokens 截断） |
| S02-007 | D2 | 1 | partial | ok | 1 | unsupported | 0/0/2 | |
| S02-008 | D2 | 2 | **error** | **failed** | 2 | unsupported | 0/0/1 | 两次均 JSON 解析失败（completion 各 1500，疑似截断） |

- 汇总：answered 1、partial 3、insufficient_evidence 2、error 2；json_status ok 6 / failed 2（非连续，未触发连续失败停止条件）；citation_check supported 2 / unsupported 6；trace 8/8 完整；未跑判定/30/300。
- 输出：`.weknora_w4_eval/out/smoke/w46_smoke_20261226_033456.json`。

## 5. 冒烟暴露的问题（停下汇报，待指示；未改候选代码）

1. **2/8 题 JSON 两次失败（S02-006、S02-008）**：两次 completion 均 1500（`answer_question` max_tokens=1500），疑似长答案/claims 输出被截断导致 bad_json，修复重试同样截断。影响：`answer_status="error"`、无答案。建议（待批准后实施）：提高问答 max_tokens 或收紧输出长度提示/分字段输出；修后需重新冻结候选并重跑冒烟（会额外消耗 DeepSeek 额度，需批准）。
2. **引用支持判定跨语言偏严**：6/8 题 `citation_check=unsupported` 主要因中文 claim 与英文原文无 ASCII 词项重合（如 S02-001/002/007），并非答案错误；数字/表号校验正常。建议后续支持校验结合译文/规范化数字与实体映射（需设计，不属单题补丁）。
3. **trace 统计字段缺陷**：`context_pack.stats` 中 `n_direct/n_focus/n_relation/n_parent/n_neighbor` 恒为 0（计数键名 `n_<role>` 未与 role 名匹配；`n_blocks/used_chars/n_dedup/n_truncated/n_excluded` 正常）。属 A 的 `ContextPacker` 计数 bug，修复会改变代码 SHA，需随问题 1 一并重新冻结并复测。
4. 其他：`S02-004/005` 为模型诚实拒答（上下文未含所需符号/公式，与 C 审计一致：旧语料无公式节点/无图块）；smoke 脚本未单独统计免费 rerank token（日志显示 8 次 rerank HTTP）。

## 6. 限制与回退

- 未合并 `main`、未迁主库（`26faf405…`）、未切默认开关、未动 `test_agent_core.py`/`style.css`/翻译 OCR/`engine/**`；子 Agent 0；未跑 30/300 题。
- 回退：候选分支各提交可单独 revert（C `8454a96`、B `13547fc`、A `581a074`、D `3e9c086`）；无 DB schema/迁移/开关变更；旧路径默认开关关闭时不受影响。
- 下一步（等助手下令）：是否先修问题 1（JSON 截断）与问题 3（trace 统计）→ 重新冻结/复测冒烟 → 再启动 30 题（硬上限 75 次/8 万 tokens）与 300 题（≤700 次/85 万 tokens）。
