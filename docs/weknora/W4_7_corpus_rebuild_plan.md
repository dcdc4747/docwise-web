# W4.7 评测副本语料重建方案与干跑结果（A，2026-12-26）

> 结论：**停在方案汇报，未执行重建、未改任何评测库/主库**。现有工具在 D4 整篇解析时触发 C 组 `structured_parser.py` 子进程 runner 的 Unicode 代理字符写入异常（C 独占文件），且新语料会改变块编号/表结构，需先解决该 bug 并确认金标重映射口径后再重建。

## 1. 副本来源 / 目标 / 哈希 / 回滚

| 项 | 内容 |
|---|---|
| 只读基础库（源） | `.w2_a_verify/eval_db_1399_a.db` sha256 `2dc3c362b2d8f8f90027b104284e136049f281779064e5c542558fa998b81e9e`；`.w2_a_verify/eval_db_tables_a.db` sha256 `592b055d4e45f0fc55f798a764790eb8ea08b0e057144bb5b7c1cfe0e4fb289e`（**只读，不改**） |
| 当前集成 shadow 副本（旧语料 w4-v2-rebuild） | `.weknora_w4_eval/eval_db_1399_w47int.db`、`eval_db_tables_w47int.db`（本次集成复核用；未做新 PDF 重抽） |
| 计划目标副本（新目录，尚未创建） | `.weknora_w4_eval/w47_corpus/eval_db_1399_w47corpus.db`、`eval_db_tables_w47corpus.db`（从基础库全新复制，不叠加旧 g2） |
| 源 PDF 映射（按 eval set `doc_sha256` 匹配，只读） | 15/15 全部命中：D1 `test_samples/chem_arXiv_2609.37896v1.pdf`（uploads 同 sha）；D2 `test_samples/math_arXiv_2609.38101v1.pdf`；D3 `uploads/4542e5eb…_2610.28599v1.pdf`；D4 `uploads/bae9380b…_GS-PI_SA2026.pdf`；D5 `test_samples/stage0_vision_quicktest/样本/英文PDF/pdf_arxiv_02.pdf`；D6 `uploads/0a992af3…_pdf_EBSCO_04.pdf`；D7 `test_samples/…/复杂/complex_万方_01.pdf`；D8 `uploads/2898d520…_pdf_AnimalFarm_03.pdf`；D9 `uploads/3c138f77…_scan-en-paper.pdf`；D10 `uploads/39573ad4…_scan-cn-notice2.pdf`；D11 `uploads/162094f0…_pdf_EBSCO_05.pdf`；D12 `uploads/2ebd23e9…_pdf_sample_01.pdf`；D13 `uploads/73c80f70…_cn_paper.pdf`；D14 `test_samples/…/干净/clean_万方_01.pdf`；D15 `test_samples/…/干净/clean_万方_02.pdf` |
| 回滚 | 目标为新目录副本，删除 `.weknora_w4_eval/w47_corpus/` 即可；基础库/当前副本/主库 `docwise.db`（`26faf405…`）均不写；无 schema/迁移/开关变化 |

## 2. 计划流程（只写仓库外评测副本，不改共享/worker/base protocol）

1. 从基础库全新复制到目标副本（不复制含旧 g2 的库）。
2. 对 15 篇源 PDF 逐篇 `structured_parser.parse_document(pdf, engine="pymupdf", extract_tables=True)`（设置 `DOCWISE_STAGE1_STRUCTURED_PARSER_PYTHON` 指向主仓只读 `engine/.venv` 解释器；不调用任何模型）。
3. `stage1_adapter.build_artifact_from_stage1` 生成 `parse_artifact.v2`（含 pages/formulas/tables/structure）；落新 `ParseArtifact`（version+1、is_current；旧 artifact 置 False+superseded_at）。
4. `EvidenceBuilder().build(art, [])` + `chunk_store.persist_evidence`；`generation.build_generation(...)` 构建新 generation（g2）并激活 `documents.active_generation`；不调用 embedding（后续由 shadow 免费 BGE 计算缓存）。
5. 校验：公式节点保留原文+LaTeX（抽查 D1 p2 的 `EJK`/`τ:=Bt/ℏ`、D2 p4/p11 公式）、D4 p8 Table 1 7×14 与 Table 3 5×4 表体、块数/表数变化、跨页/串表/孤儿检查。
6. 验证通过后才允许：重新做金标映射（见 §4）→ shadow（免费 BGE）→ 12 题 A/B 单变量对照 → 300 题另行批准。

## 3. 干跑结果（只读解析，未写任何库）

15 篇源 PDF 试跑 `parse_document(engine="pymupdf", extract_tables=True)`：

| 文档 | 状态 | 页数 | 新 blocks | 新 formulas | 新 tables | 旧 corpus blocks（w47int 重建） | 备注 |
|---|---|---|---|---|---|---|---|
| D1 | ok | 17 | 397 | 83 | 0 | 212 | p2 公式节点含 `p1_b7/p1_b12/p1_b13/p1_b15/p1_b16` 等，原文+LaTeX 保留 |
| D2 | ok | 16 | 268 | 1 | 0 | 183 | |
| D3 | ok | 24 | 296 | 1 | 17 | 163（tables 15 caption） | 新表 17 |
| **D4** | **error** | 0 | 0 | 0 | 0 | 108 | 整篇失败；单页定位 **p4**（tables=True）失败，p8 单页成功（tables 7×14、5×4） |
| D5 | ok | 14 | 314 | 12 | 27 | 140 | |
| D6 | ok | 5 | 37 | 0 | 0 | 41 | |
| D7 | ok | 8 | 170 | 8 | 0 | 21 | 块数大增（旧语料仅 21） |
| D8 | ok | 3 | 91 | 1 | 0 | 12 | 块数大增 |
| D9 | ok | 5 | 42 | 0 | 0 | 46 | 扫描件 OCR 耗时 49s |
| D10 | ok | 8 | 65 | 0 | 0 | 72 | 扫描件 OCR 耗时 42s |
| D11 | ok | 10 | 96 | 0 | 0 | 110 | |
| D12 | ok | 1 | 22 | 0 | 0 | 20 | |
| D13 | ok | 8 | 250 | 0 | 0 | 257 | |
| D14 | ok | 2 | 54 | 0 | 0 | 9 | 块数大增 |
| D15 | ok | 1 | 28 | 0 | 0 | 5 | 块数大增 |

- D4 p8 单页（tables=True）实测：`status=ok`，表 2 张 = **7×14** 与 **5×4**（与 C 交付一致），warning 含 `duplicate_header`（表头重复提示，C 已知多级表头补值）。
- D4 整篇（extract_tables=False）`status=ok` 11 页；整篇（extract_tables=True）失败；单页仅 p4 失败。

## 4. 阻塞与风险（需 C 修复 / 负责人裁决后才能重建）

1. **阻塞（C 独占文件 bug）**：D4 p4 开启 `extract_tables=True` 时，`structured_parser.py` 内嵌 PyMuPDF runner 写出 JSON 失败：
   `UnicodeEncodeError: 'utf-8' codec can't encode characters ... surrogates not allowed`（`runner.py` 的 `Path(a.output).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")`；D4 p4 文本/表格单元含孤立代理字符）。
   - 最小修复（C 侧，1 行级）：runner 输出改 `ensure_ascii=True`（或对文本做代理字符清洗/替换后再写）；主进程 `json.loads` 后再按需清洗，确保落库文本无孤立代理。
   - A 不越权改 `app/services/structured_parser.py`（C 独占）；需 C 提交修复或负责人授权 A 改。
2. **公式文本控制符**：D1 p2 公式 `p1_b16` 的 `text` 仍含 `\x00/\x01`（`=\x00⟨ζX⟩…\x01`）；C 称已剥离控制符，但干跑显示 `text` 字段仍残留，需 C 核对（可能只清洗了 LaTeX/`_math_text` 路径），否则新语料/引用校验会带入控制符。
3. **块编号与金标映射变化**：新解析块数大幅变化（D1 212→397、D5 140→314、D7 21→170、D8 12→91、D14 9→54、D15 5→28 等），旧 eval set 的 `block_ids`/`evidence_keys`（如 `p1_b16`、`p4_b0`、`p12_b9001`）按旧语料编号；新语料下**必须按 page + `anchor_quote` 重新映射金标**，并重建 `table_recheck_d3.json` 的 expected_body（否则 shadow R@5/表格 26/26 不可比，会假跌/假升）。
4. **对 12 题 A/B 单变量口径的影响**：新语料下 A/B 两臂必须使用**同一新语料副本**，仍只差 A 侧改动（单变量成立）；但与 W4.6/W4.5 的 12 题/300 题历史数字不可直接横比（语料变了），需在新语料上另立基线；12 题题号/参考答案不变，但引用校验的 source id 映射需按新语料重算。
5. **扫描件（D9/D10）**：新解析仍走 OCR（耗时 ~42–49s/篇），文本质量与原语料差异需抽查；D7 乱码/字符损坏 2 题不在本次重建解决范围。
6. **未执行**：未创建目标副本、未写任何 DB、未调用模型；本方案不改变当前集成 shadow 结果（旧语料 `w47int_1`：R@5 0.9572、表格 26/26、串表 0）。

## 5. 放行条件（建议）

1. C 修复 D4 runner 代理字符写出 bug（及确认公式 `text` 控制符清洗）并提交；
2. A 在隔离副本执行重建（`.weknora_w4_eval/w47_corpus/`），验证 15/15 成功、公式/表体保留、块数变化记录、无孤儿/串表；
3. A 重新映射 300 题金标与 26 表格 expected_body（按 page+anchor_quote，不手改题目/答案），并在新语料上跑 shadow 复核（免费 BGE）与表格 26/26 串表 0；
4. 以上全绿后，再由助手按授权决定 12 题 A/B（≤48 POST/6 万 tokens）与是否重跑 300 题（300 题锁定不刷分）。
