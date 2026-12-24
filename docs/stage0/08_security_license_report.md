# 阶段0 · 0.8 安全 / 许可证只读审查报告

| 项 | 值 |
|---|---|
| 任务 | 阶段0 支线 0.8：安全 / 许可证只读审查（不改生产代码、不做修复、不提交 git） |
| 仓库 | `docwise-web`（工作区根 `工作区根`） |
| 分支 | `stage0-baseline`（本支线未提交任何内容；审查期间并行任务提交了 0.4） |
| 扫描时点 HEAD | 起始 `011d198`（跟踪 501）→ 终扫 `7fc2dec`（跟踪 **509**） |
| 工作区既有未提交改动 | `backend/tests/test_agent_core.py`、`frontend/src/style.css`（**未动、未暂存**） |
| 审查性质 | 只读静态扫描 + 只读对比公开上游元数据/源码；**未打开** `资料/API_KEY.env` 与 `backend/.env` 的值，**未改** `.env` 与任何生产代码 |
| 本支线付费 API 调用量 | **0 次**（无 DeepSeek / SiliconFlow / 智谱等付费调用；仅公开只读网络请求，见 §3） |

> **重大 AGPL 合规风险：是（见 §4 P0-AGPL-1 ~ P0-AGPL-3）。** 按任务要求，本支线**未自行修改任何代码或声明**，已完成只读取证并在此停下汇报，整改方案留待负责人 / 阶段1 决策。
> **主 Agent 复核（2026-12-24）**：已独立打开 `typesetting.py:502-504`、`NOTICE.md:28-38`、`docengine/__init__.py` 等核对，确认：嵌入的是有本地修改的 AGPL 衍生代码（BabelDOC 标注 0.2.33；PDFMathTranslate 标注 1.9.12 无发布/tag 快照）、水印/署名被置空且无逐文件修改声明、NOTICE 漏列 PyMuPDF 等。**当前不得声称已合规**；AGPL 事项列为待负责人单独拍板，本阶段不修复、不改生产代码。


---

## 0. 结论摘要（每条均可回溯到证据）

1. **嵌入事实与版本**：`engine/` 确实是上游 AGPL 代码的**本地改名副本**，不是外部包依赖。BabelDOC 标注 `0.2.33`（`engine/doclayout_engine/__init__.py:1`，与 PyPI sdist `babeldoc==0.2.33` 可逐文件核对）；PDFMathTranslate 标注 `1.9.12`（`engine/docengine/__init__.py:5`，与上游 GitHub `main` 当前 `pyproject.toml` 的 `version = "1.9.12"` 一致），但 **`pdf2zh==1.9.12` 不在 PyPI（最新仅 1.9.11）、GitHub 无 `v1.9.12` tag** → 实际嵌入的是 `main` 分支未发布快照，**无法定位到发布版/具体 commit**。
2. **与上游 diff（只读实测）**：BabelDOC 44 个 `.py` 中 41 个「仅改名后完全相同」，3 个有改动（+2/−36 行）；PDFMathTranslate 10 个 `.py` 中 5 个仅改名后完全相同，5 个有改动（+99/−267 行，另上游 `gui/backend/kernel/mcp_server/pdf2zh/text_spacing/ultrafast` 等模块已被删除）。不是「原样嵌入」，是**有本地修改的 AGPL 衍生代码**；修改点包括**主动删除上游署名/水印**与**删除 `__author__`**。
3. **最高风险是署名与许可证合规，而非代码功能**：`engine/doclayout_engine/document_il/midend/typesetting.py:502-504` 把上游 `add_watermark`（写入「本文档由 funstory.ai 的开源 PDF 翻译库 BabelDOC … 翻译」）改为**空实现**，`NOTICE.md:35` 与 `SECURITY.md:19` 均明文承认「移除页脚署名」；`engine/docengine/__init__.py` 删除了上游 `__author__ = "Byaidu"`；修改过的源文件**没有逐文件修改声明**（AGPL-3.0 §5(a)）；`engine/THIRD_PARTY/LICENSE-AGPL-3.0.txt` 是通用模板正文，缺少上游 LICENSE 附录里的具体版权行（上游 `LICENSE` 第 632-633 行有 `Copyright (C) 2024 <funstory.ai limited>`）。
4. **NOTICE 披露不完整**：`engine/THIRD_PARTY/NOTICE.md` 只列了 PDFMathTranslate、BabelDOC、CSL、citeproc-py，**漏列 PyMuPDF**——它是 AGPL-3.0/商业双许可（`engine/pyproject.toml:33` 钉 `pymupdf>=1.25,<1.25.3`，实际安装 `pymupdf==1.25.2`，dist-info `License: GNU AFFERO GPL 3.0`）；还漏列 `python-Levenshtein`（GPL-2.0-or-later）、`rapidocr-onnxruntime`（Apache-2.0）、`onnxruntime`（MIT）等需保留声明的传递组件。根 `LICENSE` 写 MIT + 边缘声明「engine 内为 AGPL」（`LICENSE:23-28`、`README.md:138-142`），但同一仓库直接分发 AGPL 衍生代码，**MIT 与 AGPL 的覆盖边界、网络服务 §13 义务需法务确认**。
5. **网络服务与分发现状**：`origin`（GitHub）/`gitee` 远端根路径只读 HEAD 均返回 200（公开可访问，源本身可取得）；但产品 UI/API 里**没有**「源代码 / 许可证 / 第三方声明」入口（`frontend/src`、`backend/app/routers` grep 无 AGPL/source offer）。工作区两个竞赛提交 zip（527/525 项）内**含 engine 源码 + `04_第三方授权声明` + AGPL 全文与 NOTICE**，未发现 `.env/.log/.db` 条目；但声明内容仍是当前这份**不完整 NOTICE**，并同样带删除署名的衍生代码。若对外分发/参赛提交，必须先修正声明。
6. **密钥面（未发现仓库内真实密钥）**：`git ls-files` 跟踪 509 个文件，逐文件扫描 508 个（文本 480 + 二进制 28 跳过；另 1 个未纳入为 >20MB/跳过）——**无 `sk-` 真实密钥、无 `Bearer` 字面量、无 `API_KEY=` 赋值、无私钥块**；全历史 `git log --all -G` 搜索 20+ 位 `sk-` 与 `DEEPSEEK_API_KEY=<值>` **0 命中**；历史上唯一被跟踪过的敏感名是 **0 字节** `temp_backend.log`（已在 `784b841` 移除并加 `*.log`）；`.env` / `API_KEY.env` **从未被跟踪**。
7. **但密钥卫生有 P0/P1 待办**：工作区根 `资料/API_KEY.env` 存在（仓库外、260 字节、权限 `-rw-r--r--`、mtime 2026-08-07），**本支线未打开、未读值、未入库**；`backend/.env` 权限也是 `644`。**基线报告 P0-3 已过时**：当前 `backend/.env` 有 8 个键（`DATABASE_URL / DEEPSEEK_API_KEY / DEEPSEEK_MODEL / DOCWISE_LEGACY_OWNER / DOCWISE_DEMO_AUTOLOGIN / SILICONFLOW_API_KEY / ZHIPU_API_KEY / DOCWISE_SECRET`），全部非空，其中三个密钥类长度 ≥32；但 `backend/app/config.py:69-73` 只声明了 `docwise_secret` 和 `deepseek_*`，**`SILICONFLOW_API_KEY` / `ZHIPU_API_KEY` 在生产后端没有任何读取点**（仅阶段0 实验脚本直接从 `.env` 读），`.env.example` 也没有这两键的占位（只有 `DEEPSEEK_*` 与 `DOCWISE_SECRET`，`.env.example:19-22,35-36`）。
8. **日志 / 本地数据**： ignored 的 `backend/data/logs/docwise.log*`（3 个文件共约 15.7 MB）**未命中** `sk-`、`Bearer`、`Authorization`、`API_KEY=`、邮箱、私钥；但含 **Windows 用户目录绝对路径 1006 处、内网 IP（192.168.x / 10.x）与 `testserver` 等 URL**；`backend/data/outputs/*/result.json` 命中 80 处邮箱（论文正文里的作者邮箱）与 DOI/出版商链接；`engine.log` 无密钥/路径命中。`backend/data/` 整体 160+ MB 上传原件 + 366 MB 产物 + 数据库，已忽略、未入库。
9. **仓库外工作区风险**：`temp/` 下有多套 Chrome/Chromium 用户配置（含 `History`、`Login Data`、`Cookies`、`Web Data`、`Local State`，仅见文件名未读内容）；`workspace 根 temp_api_test.py` 无硬编码密钥（只有 `http://127.0.0.1:8000`）；`_stage0_本地改动备份_20261224.patch` 只含两处既有改动与空日志，无密钥。**队友并行产出的未跟踪文件** `experiments/stage0/07_mcp/results/{mcp_poc_result,zotero_poc_result}.json` 含 **6 处本地 Windows 用户路径**（入库前需脱敏，已提醒）。
10. **第三方数据流**：生产代码真实外呼只有 **DeepSeek**（后端 `app/llm.py` + 引擎 `DeepseekTranslator`），以及 Agent 用户自带配置时指向用户选的 OpenAI 兼容端点（含预设 Zhipu/OpenAI/Qwen/Kimi/OpenRouter/本地）；**SiliconFlow 后端零代码**；**智谱在生产问答/视觉链路零代码**（仅 Agent 预设 base_url、引擎可选 Translator 类、阶段0 实验脚本已调用 `ZHIPU_API_KEY`）。前端**无 CDN、无外部字体、无第三方脚本、无统计埋点**；引擎首次运行/缓存缺失会从 HuggingFace / hf-mirror / ModelScope 下载字体与 ONNX 模型（本地缓存 `~/.cache/doclayout_engine`、`~/.cache/docengine`）。本支线 **0 付费 API**。

---

## 1. 范围与方法

- **只读**：所有仓库操作仅 `git ls-files/log/show/grep/diff`、只读 `Read`/`grep`/Python 只读脚本；**未**执行 `git add/commit/push`、未改 `.env`、未改生产代码、未安装依赖到生产环境、未跑端到端翻译。
- **脱敏**：所有扫描脚本只输出「文件:行号 + 类别 + 数量 + 长度/主机名等元数据」，不输出命中值；本报告不含任何 Key/secret/token 值。`.env` 只做「键名 + 是否非空 + 长度分桶」元数据检查。
- **上游对比**：从 PyPI 下载 `babeldoc-0.2.33` sdist（官方元数据 200），从 GitHub codeload 下载 `PDFMathTranslate` `main` 快照（`pyproject.toml` 版本 1.9.12）；解压到 `experiments/stage0/08_security/.tmp_upstream/` 做只读 diff 后**已删除该临时目录**（仅保留统计 JSON，未把上游源码留在工程内）。
- **口径**：沿用 `docs/stage0/01_repo_baseline.md` §17（2026-12-24 16:57 修订）：翻译线嵌入成熟开源，只读确认 + AGPL/署名核对；0.6.4 保留为问答解析对照；不改生产。OCR 两条线分开写：线①（翻译链路 OCR：`engine/docengine/ocr.py`、`rapidocr-onnxruntime`、`backend/scripts/ocr_blocks.py`）**冻结保留、未评估去留**；线②（问答/Agent 拆文档 OCR）当前代码不存在，不在本报告评估范围。

---

## 2. 实际读取 / 扫描清单

### 2.1 直接阅读的文件（人工/工具读取）

| 文件 | 读法 | 用途 |
|---|---|---|
| `docs/stage0/01_repo_baseline.md` | 全文 427 行 | 既有事实、P0-3/P0-4、§17 口径 |
| `engine/pyproject.toml` | 全文 50 行 | 引擎声明依赖（pymupdf / rapidocr / onnxruntime 等） |
| `engine/THIRD_PARTY/NOTICE.md` | 全文 63 行 | 第三方声明、修改说明、许可义务 |
| `engine/THIRD_PARTY/LICENSE-AGPL-3.0.txt` | 头尾 + 与上游 `LICENSE` diff | 许可证全文核对 |
| `engine/docengine/*.py`（10 文件，3448 行） | 头部/导入 + grep + 上游逐文件 diff | 嵌入代码、版本、修改点 |
| `engine/doclayout_engine/**/*.py`（44 文件，13072 行） | 文件清单 + 头部 grep + 上游逐文件 diff + 关键 hunk | 同上；`typesetting.py` 水印、资产 URL |
| `engine/doclayout_engine/assets/{assets.py,embedding_assets_metadata.py}` | grep/片段 | 运行时下载源（字体/模型） |
| `engine/run_translation.py` | 头部 60 行 + grep | 默认 service / 环境变量 / 调用关系 |
| `engine/csl/NOTICE.md` | 引用处 grep（未逐行） | CC BY-SA 声明位置 |
| `backend/pyproject.toml` | 全文 31 行 | 后端直接依赖 |
| `backend/.env.example` | 全文 36 行 | 配置占位与缺失键 |
| `.gitignore` | 全文 45 行 | 忽略规则与缺口 |
| `backend/app/config.py` | 全文 96 行 | Settings 字段、注入子进程环境 |
| `backend/app/agent/crypto.py` | 全文 67 行 | 自研 HMAC-CTR 加密实现 |
| `backend/app/llm.py` | 头部 1–100 行 + 关键行 grep | DeepSeek 出口、鉴权头、模型默认 |
| `backend/app/agent/config_store.py` | 1–240 行 | Provider 预设、密钥落库/掩码/回落 |
| `backend/app/routers/ask.py`、`backend/app/engine/open_source.py`、`backend/app/agent/runtime.py`、`backend/app/routers/agent.py` | 关键行 grep | 数据流、无 OCR 确认、密钥传参 |
| `LICENSE`、`README.md`（许可段）、`SECURITY.md` | 全文/关键段 | 项目许可与安全口径 |
| `frontend/package.json`、`frontend/index.html`、`frontend/src` 外部 URL grep | 全文/扫描 | 前端依赖、外部资源、CDN/字体 |
| `backend/.env` | **仅元数据**：键名、非空、长度分桶（未打印值） | 核对基线 P0-3 是否仍成立 |
| `资料/API_KEY.env` | **仅 `stat`**：文件名/大小/权限/mtime（**未打开、未读内容**） | P0-4 整改项 |
| 扫描脚本与结果 | 见 §2.3 | 脱敏证据 |

### 2.2 Git 跟踪统计与结构（终扫 `7fc2dec`）

| 项 | 实测 | 备注 |
|---|---|---|
| `git ls-files \| wc -l` | **509** | 起点 0.1 报告为 479；0.2/0.3/0.4 与 0.8a 增加后 509 |
| 顶层分布 | engine 74、backend 193、frontend 145、docs 45+、evals 7、experiments 18（0.4 后）、根文件 7、.github 7 等 | `git -c core.quotepath=false ls-files` 统计；业务代码集中 backend/app（99）/frontend/src（68）/tests（76+63） |
| 跟踪的敏感名候选 | 仅 `backend/.env.example`、`backend/scripts/backup_db.py`、`frontend/tests/css-tokens.test.js` | `git ls-files \| grep -Ei '(\.env\|\.log$\|API_KEY\|secret\|token\|\.pem$\|\.key$\|id_rsa\|\.db$\|\.sqlite\|backup\|\.zip$\|\.docx$\|\.pdf$\|\.patch$)'` |
| 被忽略的本地目录 | `AGENTS.md`、`backend/.env`、`backend/data/`、`docs/提交材料*/`、`engine/.venv*/`、`experiments/stage0/.venv/`、`frontend/dist/`、`frontend/node_modules/`、`*.log` | `git status --ignored --short` 实测 |
| 工作区既有未提交改动 | `M backend/tests/test_agent_core.py`、`M frontend/src/style.css` | 保持原样，未动、未提交 |
| 阶段0 新文件 | `evals/stage0/` 7 个 tracked；`experiments/stage0/` 18 个 tracked（含 0.4 并行提交）；`experiments/stage0/{05_hybrid,06a_vision,07_mcp,08_security}` 当前为 untracked | 逐文件扫描结果见 §2.3 / §7 |

### 2.3 自动扫描覆盖与结果文件（均在 `experiments/stage0/08_security/`）

| 脚本/结果 | 覆盖 | 结果摘要（脱敏） |
|---|---|---|
| `scan_sensitive.py`（本支线新写，只输出位置+计数） | `tracked`：git 跟踪的 509 中 508 个（480 文本 + 28 二进制跳过；另 1 个未纳入） | `scan_tracked_result.json`：`url_host 3178/65 文件`、`email 26/9 文件`（CSL 元数据、规则注释、公开论文样本）、`authorization_header 6/5 文件`（均为代码/文档提及，无值）；**sk_like_token / sk_like_placeholder / api_key_assignment / bearer_token / private_key_block / ghp_or_aws 均为 0** |
| 同上 `log` 模式 | `backend/data/logs/`（3 个 log+轮转）+ `_历史归档/旧归档/日志与临时/` | `scan_logs_result.json`：文本 5 扫描 / 5 二进制跳过；命中 `url_host 59816`（`http://testserver` 58509、内网 `192.168.1.49` 820、`api.deepseek.com` 432 等主机计数）、`win_user_path 1006/3 文件`；**无 Key/Bearer/Authorization/邮箱/私钥** |
| 同上 `log` 模式 | `backend/data/outputs/`（96 个文本、77 二进制跳过，含 `engine.log` 与 `result.json`） | `scan_engine_logs_result.json`：只有 `email 80/19 文件`、`url_host 94/14 文件`（论文公开链接/DOI/邮箱），**无 Key/路径/Bearer**；`engine.log` 无命中 |
| 同上 `paths` 模式 | `experiments/stage0/` + `evals/stage0/`（排除 `.venv`） | `scan_stage0_dirs_result.json`：57 文本扫描；`url_host 378/18`、`email 15/4`（评测样本正文）、**`win_user_path 6/2`（`07_mcp/results/mcp_poc_result.json:22` 1 处、`zotero_poc_result.json:7,11,15,19,23` 5 处，未跟踪文件，入库前需脱敏）**；无 Key/Bearer |
| 临时脚本内联扫描 | `.env` 键名元数据、`资料/API_KEY.env` stat、`temp_api_test.py` 掩码扫描、`_stage0_本地改动备份_20261224.patch` 掩码扫描、两个提交 zip 名字过滤 | 见 §6 / §7 |
| `compare_upstream.py`（本支线新写） | 本地 `docengine` 10 文件 / `doclayout_engine` 44 文件 vs 上游 | `upstream_diff_summary.json`：见 §5 |

---

## 3. 实际运行命令与结果（脱敏）

> 所有命令均在 `docwise-web` 只读执行（除在 `experiments/stage0/08_security/` 写扫描脚本/结果与临时下载）。**未调用任何付费 API**。网络请求仅以下公开只读地址（无鉴权、无 Key）：

| # | 命令（摘要） | 结果 |
|---|---|---|
| 1 | `git status --short --branch` / `git log --oneline -5` / `git ls-files \| wc -l` | 初始 HEAD `011d198`、501 tracked、两处既有改动；并行 0.4 后 HEAD `7fc2dec`、509 tracked |
| 2 | `git ls-files \| grep -Ei '(\.env\|\.log$\|API_KEY\|secret\|token\|\.db$\|\.sqlite\|backup\|\.zip$)'` | 仅 `backend/.env.example`、`backend/scripts/backup_db.py`、`frontend/tests/css-tokens.test.js`（均非密钥） |
| 3 | `git status --ignored --short` | `.env`、`backend/data/`、`AGENTS.md`、`docs/提交材料/`、`.venv*/`、`node_modules/` 等均被忽略 |
| 4 | `git log --all --name-only --pretty=format: \| grep -Ei '(\.env\|API_KEY\|\.log$\|\.db$\|\.sqlite\|\.pem\|\.key)$'` | 历史仅 `backend/.env.example`、`temp_backend.log`（0 字节，`784b841` 移除） |
| 5 | `git log --all --oneline -G 'sk-[A-Za-z0-9_-]{20,}' -- .`；`... -G 'DEEPSEEK_API_KEY\s*=\s*[A-Za-z0-9_-]{12,}'` | 均 **0 命中** |
| 6 | `git diff -- backend/tests/test_agent_core.py`（脱敏） | 仅 `plain = "sk-<REDACTED>"` 占位串从 15 位改为 17 位（更明显占位），断言 `endswith("3456")` 仍通过；**非真实密钥** |
| 7 | Python 元数据检查 `backend/.env`（只输出键名/非空/长度分桶） | 8 键全部非空；`DEEPSEEK_API_KEY / SILICONFLOW_API_KEY / ZHIPU_API_KEY / DOCWISE_SECRET` 长度 ≥32；其余 `DATABASE_URL`（9–31）、`DEEPSEEK_MODEL`（9–31）、`DOCWISE_LEGACY_OWNER`（≤8）、`DOCWISE_DEMO_AUTOLOGIN`（≤8） |
| 8 | `stat` `../资料/API_KEY.env`（**未打开**） | `size=260 mode=-rw-r--r-- mtime=2026-08-07 12:19`；不在仓库内、未被跟踪 |
| 9 | `python experiments/stage0/08_security/scan_sensitive.py tracked > scan_tracked_result.json` | 480 文本 / 28 二进制；无真实密钥类命中（详见 §2.3） |
| 10 | `python experiments/stage0/08_security/scan_sensitive.py log backend/data/logs "../_历史归档/旧归档/日志与临时" > scan_logs_result.json` | 无密钥；仅主机/Windows 路径（详见 §2.3） |
| 11 | `python ... scan_sensitive.py log backend/data/outputs > scan_engine_logs_result.json` | 无密钥；仅论文公开邮箱/URL（详见 §2.3） |
| 12 | `python ... scan_sensitive.py paths experiments/stage0 evals/stage0 > scan_stage0_dirs_result.json` | 无密钥；`07_mcp` 未跟踪 JSON 含 6 处 Windows 用户路径 |
| 13 | `grep -rniE 'pdf2zh\|babeldoc\|byaidu\|awwaawwa\|funstory\|AGPL\|Copyright\|SPDX' engine/...` | 上游名称在源码中只剩资产 URL（`awwaawwa/BabelDOC-Assets` 等）与 NOTICE；`Copyright`/`AGPL` 只在 NOTICE/LICENSE；`SPDX` 0；`__author__` 0 |
| 14 | `curl -sS -m 25 https://pypi.org/pypi/{pdf2zh,pdfmathtranslate,babeldoc}/json`；`.../pypi/babeldoc/0.2.33/json` | `pdf2zh` 最新 **1.9.11**，无 1.9.12；`pdfmathtranslate` 404；`babeldoc==0.2.33` 存在（sdist 10,767,441 B） |
| 15 | `curl -sS https://api.github.com/repos/funstory-ai/BabelDOC/tags`；`...Byaidu/PDFMathTranslate/archive/refs/tags/v1.9.12.tar.gz`（-L，HEAD 风格探测）；`raw.githubusercontent.com/Byaidu/PDFMathTranslate/main/pyproject.toml` | BabelDOC tags 可列（当前最新 v0.8.2）；PDFMathTranslate `v1.9.12` **404**；`main` 的 `pyproject.toml` 写 `version = "1.9.12"`、`license = "AGPL-3.0"` |
| 16 | 下载 `babeldoc-0.2.33.tar.gz`（PyPI，10.7 MB）、`PDFMathTranslate-main.tar.gz`（codeload，5.9 MB）到 `.tmp_upstream/`，`tar xzf` + `compare_upstream.py` | `upstream_diff_summary.json`：见 §5；临时目录已删除 |
| 17 | `sha256sum` / `diff` 对比上游 `LICENSE` 与 `engine/THIRD_PARTY/LICENSE-AGPL-3.0.txt` | 本地为通用 AGPL 模板（附录占位符 `<one line…>`）；上游两份 LICENSE 在 632–633 行带 `BabelDOC … Copyright (C) 2024 <funstory.ai limited>` |
| 18 | `python` 扫描 `engine/.venv`（83 dist-info）、`backend/.venv`（57）、`experiments/stage0/.venv`（31）的 `METADATA` License | 见 §6；发现 `pymupdf==1.25.2` = GNU AFFERO GPL 3.0、`python-Levenshtein==0.27.5` = GPL-2.0-or-later、`rapidocr-onnxruntime==1.4.4` Apache-2.0、`onnxruntime==1.32.0` MIT |
| 19 | `curl -I https://github.com/dcdc4747/docwise-web`；`curl -I https://gitee.com/zouzhou4747/smart-reading` | 均 **HTTP 200**（只读探测远端公开可访问；源可取得，但无产品内入口） |
| 20 | Python `zipfile` 列两个工作区 zip 条目（仅名字，不读内容） | 527 / 525 项；含 engine 源码与 `NOTICE.md` / `LICENSE-AGPL-3.0.txt` / `CSL-NOTICE.md` 等；**未发现 `.env`、`API_KEY`、`.log`、`.db`、`.patch`、`node_modules`、`.venv` 条目** |
| 21 | `manifest`/发送链路检查：`grep` 外部 URL、CDN、字体、telemetry、服务类、密钥使用点 | 见 §4/§5 证据 |

---

## 4. 发现项分级（P0 / P1 / P2）

### P0（需负责人在进入阶段1/对外分发前决策或处置）

| ID | 发现 | 证据 | 影响 / 建议方向 |
|---|---|---|---|
| **P0-AGPL-1** | **主动移除上游署名/水印，且衍生文件无逐文件修改声明、版权行缺失** | `engine/doclayout_engine/document_il/midend/typesetting.py:502-504`（`add_watermark` 空实现，docstring「本项目不写入任何第三方署名」）；`engine/THIRD_PARTY/NOTICE.md:35`；`SECURITY.md:19`；上游 `babeldoc-0.2.33/babeldoc/document_il/midend/typesetting.py:510` 原文水印；`engine/docengine/__init__.py` 对比上游少了 `__author__ = "Byaidu"`；本地所有 modified 源文件无「modified by / date」提示；`LICENSE-AGPL-3.0.txt` 为模板而非上游带版权行的 LICENSE | 违反/违反风险：AGPL-3.0 §5(a)（修改文件须带显著修改声明与日期）、§5(b)（保留版权/许可声明）、§7/§13「Appropriate Legal Notices」；对外分发和网络服务均暴露。**建议**：立即由负责人/法务评估；优先恢复产物署名或在 NOTICE+产品「关于/许可证」页明确归属与修改声明；在 modified 源文件头补修改说明与日期；补齐上游 LICENSE 版权行；如需去除水印须取得上游许可或书面确认（本支线未改任何代码） |
| **P0-AGPL-2** | **NOTICE 遗漏 PyMuPDF（AGPL-3.0/商业双许可）与其他需声明传递组件；仓库整体 MIT 与嵌入 AGPL 的边界未说清；网络服务无产品内源码/许可入口** | `engine/pyproject.toml:33`（`pymupdf>=1.25,<1.25.3`）；`engine/uv.lock`（`pymupdf==1.25.2`）；`engine/.venv/.../pymupdf-1.25.2.dist-info` `License: GNU AFFERO GPL 3.0`；`engine/THIRD_PARTY/NOTICE.md:9-27` 仅列两组件；`NOTICE.md:3-4` 称「唯一保留上游信息」；`LICENSE:23-28`、`README.md:138-142`；`frontend/src`/`backend/app/routers` 无 AGPL/source offer；上游 `babeldoc` 与 `pdf2zh` 实际都依赖 PyMuPDF | PyMuPDF 是 AGPL-3.0，被引擎代码直接 import（`engine/docengine/high_level.py`、`doclayout_engine` 多处），NOTICE 未披露；`python-Levenshtein==0.27.5` 元数据 `GPL-2.0-or-later`（`engine/uv.lock` + dist-info）也未列；`rapidocr-onnxruntime==1.4.4`（Apache-2.0，wheel 内含 3 个 ONNX 模型：det 4.7 MB / rec 10.9 MB / cls 0.6 MB）与 `onnxruntime==1.32.0`（MIT）未列；MIT 根许可与 AGPL 衍生代码同仓分发的关系需法务确认。**建议**：补全 NOTICE（含 PyMuPDF、python-Levenshtein、rapidocr/onnxruntime 及其许可证全文/链接）；明确「engine/ 及衍生部分为 AGPL-3.0，其余为 MIT」的隔离声明；AGPL §13 网络服务：确保源码获取方式（公开仓库链接/产品内「源代码与许可证」入口）；核对提交包内声明与仓库同步 |
| **P0-AGPL-3** | **嵌入版本不可追溯**：标注 PDFMathTranslate `1.9.12` 无 PyPI 发布、无 tag，只能对应上游 `main` 未发布快照；无法确定本地 diff 哪些是本地改动、哪些是上游漂移 | `engine/docengine/__init__.py:5`；上游 `PDFMathTranslate/main` `pyproject.toml` 版本 1.9.12（2026-12-24 拉取）；PyPI `pdf2zh` 最新 1.9.11、`v1.9.12` tag 404；`engine/run_translation.py:11` 称「实测兼容 1.9.11 与 1.9.12」；`upstream_diff_summary.json`（docengine 5 文件有 +99/−267 行差异） | AGPL 要求提供 Corresponding Source（含修改）；无 commit SHA 则上游对应源不可精确定位。**建议**：在 NOTICE 记录两个上游的精确 commit SHA + 拉取日期（如 BabelDOC `v0.2.33` tag commit、PDFMathTranslate 具体 main commit），锁定版本；如以 1.9.11/1.9.12 为基线，重新生成一次可复现 diff 并归档在 `engine/THIRD_PARTY/`（不写进本报告） |
| **P0-SECRET-1** | **工作区根存在明文文件名 `资料/API_KEY.env`（仓库外，未被跟踪，本支线未打开、未读值）**；`backend/.env` 亦为 644 权限 | `stat ../资料/API_KEY.env`：`size=260 mode=-rw-r--r-- mtime 2026-08-07`；`ls ../资料`；`stat backend/.env mode=-rw-r--r-- size=1466`；`.gitignore:1-2` 已忽略 `.env` | 虽不在仓库/历史上，但敏感文件与代码同盘且同用户可读；比赛/交付环境可能误打包。**建议**：移至仓库外加密位置或密钥管理工具；`chmod 600`（Windows 用 ACL 收紧）；不要截图/打包；如曾外传需评估轮换；`.gitignore` 增补 `.env.*`、`*API_KEY*`、`*.pem`、`*.key` |
| **P0-SECRET-2**（核对项，历史遗留已控制） | **仓库历史/当前均未发现真实密钥入库**（核对通过，但 `.env`/`API_KEY.env` 必须持续保持忽略） | §3 第 2/4/5 行；`scan_tracked_result.json`；`temp_backend.log` 仅 0 字节且已于 `784b841` 移除 | 无立即泄露；保留本项作为「已核实」记录。基线 P0-4 继续跟踪（见上） |

> 另：**基线 P0-3 已过时**——`backend/.env` 目前 8 键均非空（含 `SILICONFLOW_API_KEY` / `ZHIPU_API_KEY` / `DOCWISE_SECRET`）；但 `backend/app/config.py:69-73` 未声明 `siliconflow_api_key` / `zhipu_api_key`，`.env.example:19-22,35-36` 缺这两个占位。此状态不阻塞安全，但会造成「.env 有键、生产不读取」的误判，列入 P1-2。

### P1（工程债 / 隐私卫生，阶段0 只记录不改）

| ID | 发现 | 证据 | 建议 |
|---|---|---|---|
| P1-1 | ** ignored 本地日志含本地用户名路径与内网 IP**：`backend/data/logs/docwise.log*` 共 15.7 MB，`win_user_path 1006`、`url_host 59816`（含 `192.168.1.49/147`、`10.x`、`testserver`） | `scan_logs_result.json`；`backend/data/logs/docwise.log:843` 等 | 日志已在 `.gitignore`（`*.log`）；建议定期轮转/清理、避免把日志拷出/提交；若对外提交日志需先脱敏；不要原样打包 `backend/data/` |
| P1-2 | **密钥与配置不同步**：`.env` 已补 3 个键且非空，但 `config.py` 无 `siliconflow_api_key`/`zhipu_api_key` 字段；`.env.example` 无这两个占位；阶段0 脚本直接读 `backend/.env` | `backend/app/config.py:69-73`；`backend/.env.example:19-22,35-36`；`experiments/stage0/{visual_probe.py:81,probe_t5.py:41,generate_text_items.py:234,judge_baseline.py:20-24,run_ask_baseline.py:142-144}` | 0.9 接入 Provider 时统一补 Settings 字段与 `.env.example` 注释占位（只写变量名/示例，不写真实值）；`DOCWISE_SECRET` 已非空，保持现状 |
| P1-3 | **阶段0 未跟踪文件含本地路径**：`experiments/stage0/07_mcp/results/mcp_poc_result.json:22`（1 处）、`zotero_poc_result.json:7,11,15,19,23`（5 处）含 Windows 用户目录路径 | `scan_stage0_dirs_result.json` | 入库前替换为 `<USER_HOME>` / 相对路径；其他 stage0 结果（`evals/stage0/*`）只含 `D01–D15` 别名 + sha256 + 公开论文正文，无 Key/本地路径（邮箱为公开论文作者邮箱，`02_eval_set_samples.jsonl:279` 等） |
| P1-4 | **工作区 `temp/` 有多套 Chromium 配置**（`History`、`Login Data`、`Network/Cookies`、`Web Data`、`Local State` 等，10+ profile 目录；仅列文件名未读内容） | `find temp -maxdepth 4 ...` | 不在仓库内但属敏感本地数据；建议移出工作区/清理；勿打包进提交材料 |
| P1-5 | **自研可逆加密未变**：HMAC-SHA256-CTR + 16B nonce/tag，无第三方审计；`.env` 已有 `DOCWISE_SECRET`，落库开启 | `backend/app/agent/crypto.py:1-9,37-61`；`backend/app/agent/config_store.py`（`key_cipher`/`key_hint`）；`routers/agent.py:170`（台账不记 key） | 保持「只写不读 + 末四位掩码 + 责任声明」；若面向多用户/公网部署，阶段1 评估 KMS/成熟 AEAD（AES-GCM/ChaCha20-Poly1305）替代自研 |
| P1-6 | **`.gitignore` 缺口**：仅忽略精确 `.env`，未忽略 `.env.*`、`*API_KEY*`、`*.pem`、`*.key`、`*.sqlite*`、`*.bak`（`data/` 外） | `.gitignore:1-8,28` | 补规则并加 pre-commit/CI secret scan（如 gitleaks）防回归；当前 `git status --ignored` 显示 `.env` 已被忽略 |
| P1-7 | **`.env` 与 `资料/API_KEY.env` 权限 644**（Windows 本机 ACL 未核） | `stat` 结果 | 收紧 ACL；`资料` 目录建议移出项目目录 |
| P1-8 | **日志/结果里的论文作者邮箱**：`backend/data/outputs/**/result.json` 80 处（公开论文正文），`evals/stage0` 样本 15 处 | `scan_engine_logs_result.json`、`scan_stage0_dirs_result.json` | 如需公开评测集/结果，确认仅为公开论文正文内容，避免混入本地用户数据 |
| P1-9 | **`experiments/stage0/.venv`（未跟踪）安装 `pymupdf 2.3` / `pymupdf4llm 2.3`**（元数据：`Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`；`pymupdf4llm` license UNKNOWN） | `engine` venv 扫描、`experiments` venv 扫描 | 仅本地实验环境；若 0.6.4 对照使用并纳入分发，须在 NOTICE 一并披露 AGPL 组件；不要提交 `.venv` |

### P2（卫生 / 一致性，不阻塞）

| ID | 发现 | 证据 |
|---|---|---|
| P2-1 | 测试占位串曾被入库（当前 HEAD 中为 15 位 `sk-` 开头的明显占位值，非真实密钥；工作区已改为更明显占位，长度 17，未提交） | `backend/tests/test_agent_core.py:112`；§3 第 6 行；`_stage0_本地改动备份_20261224.patch` 亦含旧占位串（无真实值） |
| P2-2 | NOTICE 称「本目录是唯一保留上游信息的地方」，但 `engine/doclayout_engine/assets/embedding_assets_metadata.py:13-35` 仍保留 `awwaawwa/BabelDOC-Assets`、`RapidAI/RapidOCR` 等上游账号/仓库 URL；`engine/run_translation.py:11` 注释仍提 1.9.11/1.9.12 | `embedding_assets_metadata.py:13-35`；`NOTICE.md:3-4`；§3 第 13 行 |
| P2-3 | `NOTICE.md` 称「移除 GitHub 直连上游，仅保留模型与字体的镜像地址」，但残留 `raw.githubusercontent.com/tesseract-ocr/...`（`high_level.py` tessdata）与 HuggingFace 原站地址（属于「镜像」之一，不算直连上游仓库，但表述可更精确） | `embedding_assets_metadata.py`；`grep` 结果中的 `raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/{filename}` |
| P2-4 | `.env.example` 注释写 `DEEPSEEK_MODEL=deepseek-chat`，`llm.py:75` 默认兜底 `deepseek-chat`；阶段0 基线与实验实际用 `deepseek-flash`（`run_ask_baseline.py:144`）——属 0.9 契约对齐项，非安全 | `.env.example:21`；`backend/app/llm.py:75`；`run_ask_baseline.py:144` |
| P2-5 | 跟踪的 24 张 `docs/screenshots/` 截图未做视觉/OCR 检查（可能含界面文字/路径）；`backend/data/_probe390.html` 等历史本地文件未读 | 本支线未核（不做猜测） |

---

## 5. AGPL 专项核对（实际嵌入版本、依赖、上游 diff、义务）

### 5.1 嵌入组件与声明位置

| 项 | 声明值 | 核对结果 |
|---|---|---|
| PDFMathTranslate（`pdf2zh`） | `1.9.12`（NOTICE `:13-17`） | 本地 `docengine/__init__.py:5` 为 `1.9.12`；上游 `main` `pyproject.toml` 当前是 `1.9.12`，但 **PyPI 最新 1.9.11、无 `v1.9.12` tag** → 属 `main` 未发布快照，**无精确 commit**（未核实到具体 SHA） |
| BabelDOC | `0.2.33`（NOTICE `:23-27`） | 本地 `doclayout_engine/__init__.py:1` 为 `0.2.33`；PyPI `babeldoc==0.2.33` sdist 存在，逐文件对比成功；代码基线为 `v0.2.33` 发布版 |
| 目录规模 | — | `engine/docengine/` 10 个 `.py` 共 **3448 行**（含 `converter.py` 534、`translator.py` 1205、`high_level.py` 540、`pdfinterp.py` 366、`doclayout.py` 223、`ocr.py` 161）；`engine/doclayout_engine/` 44 个 `.py` 共 **13072 行**；`engine/` 其余（run 脚本等 4 个）约 1350 行；合计 58 个 `.py` / **17881 行**（修正基线「docengine 11 文件约 4809 行」的口径：4809 未复现，实际 docengine 3448 行、doclayout_engine 13072 行） |
| 本地修改点（NOTICE 声明 vs 实测） | NOTICE `:31-38` 列 6 项，日期 2026-11-16 | 1 重命名：✅（`docengine` / `doclayout_engine`，含导入改写）；2 删除未使用模块：✅（上游 `gui.py/backend.py/mcp_server.py/pdf2zh.py/kernel/*/ultrafast.py/text_spacing.py`、BabelDOC `tools/*` 等本地不存在）；3 移除页脚署名：✅（`typesetting.py:502-504` 空实现，但这是 **P0 风险点**）；4 缓存目录中性名：✅（`~/.cache/docengine`、`~/.cache/doclayout_engine`、`~/.config/engine`，`docengine/config.py:28`、`docengine/cache.py:94`、`doclayout_engine/const.py:8`）；5 移除 GitHub 直连：✅ 修改了 `embedding_assets_metadata.py`（删了 `github` URL 与 `# from …` 注释），但 HF/ModelScope 地址中仍有上游账号名；6 文案中性化：大体完成（仍有 P2-2 残留） |

### 5.2 与上游逐文件对比（`upstream_diff_summary.json`，统计口径：先把 `docengine→pdf2zh`、`doclayout_engine→babeldoc`、`engine_errors→BabelDOCException` 做仅重命名归一化，再 diff）

| 组件 | 本地 `.py` | 匹配上游 | 归一化后完全相同 | 有改动 | 行数变化 |
|---|---|---|---|---|---|
| BabelDOC `0.2.33` → `doclayout_engine` | 44 | 44（异常模块名映射后） | **41** | **3**：`const.py`（删 1 行 `print("not in git repo")`）、`assets/embedding_assets_metadata.py`（删 3 行 GitHub URL/来源注释）、`document_il/midend/typesetting.py`（**+2/−32：`add_watermark` 改为空实现并加中文 docstring**） | +2 / −36 |
| PDFMathTranslate `main(1.9.12)` → `docengine` | 10 | 10 | **5**：`cache.py`、`converter_docx.py`、`doclayout.py`、`ocr.py`、`pdfinterp.py` | **5**：`__init__.py`（删 `__author__ = "Byaidu"`）、`config.py`（缓存/配置路径中性化 `:28`）、`converter.py`（删 `text_spacing` 导入与 `add_cjk_latin_spacing` 调用、删 perf/并行池逻辑）、`high_level.py`（+53/−213：删 `ultrafast`/perf/并行路径、改变 OCR 调用位置等）、`translator.py`（+41/−25：Google 翻译改为 `requests` 直连 `translate.google.com/m`；DeepL/Ollama/Xinference/Azure/Tencent SDK 改按需导入；删 `no_cache` 等） | +99 / −267 |

> **可归因性限制（未核实）**：由于 1.9.12 无发布/tag，上游 `main` 在 2026-12-24 拉取时可能已领先于嵌入时点；上表 PDFMathTranslate 的差异可能混有「上游后续改动」与「本地修改」，**不能全部归为本地改动**。BabelDOC 因为对标发布版 `0.2.33`，归因可靠。另：`engine/doclayout_engine/document_il/doclayout_engine_exception/engine_errors.py` 为本地重命名文件（上游 `babeldoc_exception/BabelDOCException.py`）。

### 5.3 AGPL-3.0 义务对照（仅事实与风险，不构成法律意见）

| 义务/场景 | 现状 | 风险 |
|---|---|---|
| §5(a) 修改文件须带显著修改声明与日期 | 仅 `NOTICE.md` 汇总一段（日期 2026-11-16）；所有被改源文件无修改标注 | **不合规风险高（P0-AGPL-1）** |
| §5(b) 保留版权、许可与免责声明 | NOTICE 保留两组件名称/版权/链接 + AGPL 全文；但删除了 `__author__`、水印，`LICENSE-AGPL-3.0.txt` 非上游原样（缺附录版权行） | **高风险（P0-AGPL-1）** |
| §5 / §6 衍生+组合作品按 AGPL 提供源代码 | 仓库源码公开（GitHub/Gitee 200），提交 zip 内含 engine 源码 + AGPL 文本；但根 `LICENSE` 写 MIT + 边界说明，未明确「哪些文件是 AGPL 衍生」、未提供完整第三方声明（漏 PyMuPDF） | **中高风险（P0-AGPL-2/3）** |
| §13 网络交互：远程用户须被提供 Corresponding Source | 后端作为网络服务运行翻译/问答；产品 UI/API **无**源代码/许可入口；仅 README 有链接；仓库公开可取得源 | **风险（P0-AGPL-2）**；若仓库转私有或部署到不公开源码的环境则直接不满足 |
| 分发（竞赛 zip / 部署包） | 两个 zip 含 engine + `04_第三方授权声明`（NOTICE/AGPL/CSL），未见 `.env`/`.db`/`.log`；但声明不完整、且产物主动去除上游署名 | **中高风险**；提交前需同步修正声明、评估水印处理 |
| 与快速/中档翻译功能的关系（产品层） | `backend/app/engine/registry.py` → `OpenSourceEngine` 子进程跑 `engine/run_translation.py`；`tier=fast/medium` 默认走嵌入引擎，故网络服务核心翻译功能**依赖 AGPL 程序** | 不能用「工具脚本隔离」规避 AGPL；按网络服务/分发评估 |

---

## 6. 许可证清单（主要依赖与传递关键组件）

> 版本来自 `engine/uv.lock`（85 包）/ `backend/uv.lock` / `frontend/package.json` 与实际安装 `dist-info`、`node_modules/*/package.json` 的 `License` 字段。`UNKNOWN` 表示元数据未声明，需人工核 LICENSE 文件；非法律意见。

### 6.1 仓库自身与嵌入的“源码级”第三方

| 组件 | 版本（实测） | 位置 | 许可证 | 义务/现状 |
|---|---|---|---|---|
| docwise-web 自身 | 0.1.0 / 1.0.0 | 全仓 | MIT（`LICENSE:1-21`），声明 engine/csl 除外（`:23-28`） | 与 AGPL 嵌入部分同仓分发，覆盖边界需明确（P0-AGPL-2） |
| PDFMathTranslate（`docengine`） | 标注 1.9.12（main 快照） | `engine/docengine/` | **AGPL-3.0** | 已声明；缺精确 commit（P0-AGPL-3）；修改声明不足（P0-AGPL-1） |
| BabelDOC（`doclayout_engine`） | 0.2.33 | `engine/doclayout_engine/` | **AGPL-3.0** | 已声明；水印被移除（P0-AGPL-1） |
| CSL 样式/locales | 4 个 `.csl` + 2 个 locales | `engine/csl/` | CC BY-SA 3.0 | 已声明（`NOTICE.md:40-49`、`engine/csl/NOTICE.md`）；原样保留（需保留内嵌作者元数据，未逐行核） |
| citeproc-py | 0.12.3 | `engine/uv.lock` | BSD-2-Clause-Views | 已声明（`NOTICE.md:51-57`） |

### 6.2 引擎运行依赖（`engine/uv.lock` + `engine/.venv` 83 dist-info）

| 组件 | 版本 | 许可证（dist-info/lock 元数据） | 备注 |
|---|---|---|---|
| **PyMuPDF** | **1.25.2** | **GNU AFFERO GPL 3.0 / Artifex 商业双许可** | **AGPL，未列入 NOTICE（P0）**；`pyproject.toml:33` |
| **python-Levenshtein** | 0.27.5 | **GPL-2.0-or-later** | **GPL，未列入 NOTICE**；与 AGPLv3 的组合兼容性需法务确认 |
| rapidocr-onnxruntime | 1.4.4 | Apache-2.0 | 线① OCR；**未列入 NOTICE**；wheel 内置 3 个 ONNX 模型（`rapidocr_onnxruntime/models/`：det 4.7 MB、rec 10.9 MB、cls 0.6 MB），模型权重原始许可未独立核（模型来自 RapidOCR/PaddleOCR，需保留其声明） |
| onnxruntime | 1.32.0 | MIT | 未列入 NOTICE |
| onnx | 1.23.2 | Apache-2.0 | — |
| opencv-python-headless | 5.0.0.93 | Apache-2.0 | — |
| pikepdf | 10.18.2 | MPL-2.0 | 文件级 copyleft；未列入 NOTICE |
| certifi / orjson / tqdm | 2026.10.23 / 3.13.0 / 4.70.1 | MPL-2.0（orjson: MPL-2.0 AND (Apache-2.0 OR MIT)；tqdm: MPL-2.0 AND MIT） | 未列入 NOTICE |
| openai / httpx / requests / tenacity / huggingface-hub | 3.51.0 / 0.28.1 / 2.34.2 / 9.2.1 / 2.4.0 | Apache-2.0 / BSD-3-Clause / Apache-2.0 / Apache-2.0 / Apache-2.0 | — |
| pdfminer-six（钉死） | 20250416 | MIT | — |
| fonttools / python-docx / numpy / pillow / scikit-image / shapely / pyclipper / pyyaml / tiktoken / freetype-py / rich / msgpack / bitstring 等 | 见 `engine/uv.lock` | MIT / BSD / Apache / MIT-CMU / PSF 等宽松许可 | 少数 dist-info 为 `UNKNOWN`（colorama、freetype-py、jinja2、markdown-it-py、mdurl、peewee、socksio）——实际多为其项目 LICENSE 文件声明，**未逐包核 LICENSE 文件** |

### 6.3 后端运行依赖（`backend/pyproject.toml` + `backend/.venv` 57 dist-info）

| 组件 | 解析版本 | 许可证 |
|---|---|---|
| fastapi / starlette / uvicorn | 0.141.1 / 1.3.1 / 0.54.0 | MIT / BSD-3-Clause / BSD-3-Clause |
| sqlalchemy / pydantic / pydantic-settings / pydantic-core | 2.0.51 / 2.14.1 / 2.14.2 / 2.50.1 | MIT |
| pydantic-ai-slim[openai]（含 pydantic-graph、openai 3.35.1） | 2.57.0 | MIT / MIT / Apache-2.0 |
| httpx（+ httpcore、h11、anyio） | 0.28.1 | BSD-3-Clause（h11 MIT、anyio MIT） |
| python-multipart | 0.0.32 | Apache-2.0 |
| certifi（传递） | 2026.10.18 | MPL-2.0 |
| 其他传递（opentelemetry-api、click、idna、sniffio、typing_extensions 等） | — | Apache-2.0 / BSD / MIT / PSF-2.0 |

> **结论**：后端依赖树（57 dist-info）**无 AGPL/GPL/LGPL**；唯一需注意的是 MPL-2.0 的 certifi（文件级 copyleft，正常动态依赖可接受）。`backend/pyproject.toml` 未直接依赖 `pymupdf`，符合「PyMuPDF 只在引擎侧」的隔离约定。

### 6.4 前端依赖（`frontend/package.json` + `node_modules`）

| 组件 | 版本 | 许可证 |
|---|---|---|
| vue / @vue/test-utils | 3.5.41 / 2.5.0 | MIT |
| naive-ui | 2.44.1 | MIT |
| @tiptap/*（8 个包） | 3.32.0 | MIT |
| marked / turndown | 18.1.1 / 7.2.4 | MIT |
| **pdfjs-dist** | 4.10.38 | **Apache-2.0**（需保留 LICENSE/NOTICE；`frontend/dist` 未入库） |
| vite / vitest / @vitejs/plugin-vue / happy-dom | 8.2.0 / 5.0.0 / 6.0.8 / 20.14.5 | MIT |

前端直接依赖无 GPL/AGPL/LGPL；未对 `pdfjs-dist` 包内 cmaps/wasm 做逐文件许可审计（未核实，但整体包声明 Apache-2.0）。

### 6.5 阶段0 实验环境（未被跟踪）

`experiments/stage0/.venv`（31 dist-info，`.gitignore` 覆盖）：`pymupdf==2.3`（Dual Licensed - AGPL-3.0 or Artifex Commercial）、`pymupdf4llm==2.3`（license 元数据 UNKNOWN）、`pymupdf_layout==2.3`（UNKNOWN）——仅本地实验；若产物/环境进入提交包需同样披露 AGPL。

---

## 7. 第三方数据流清单（按代码事实）

### 7.1 已存在 / 生产代码可触发

| # | 方向 | 目的地 | 触发与代码位置 | 发送内容 | 状态 |
|---|---|---|---|---|---|
| 1 | 后端 → DeepSeek | `https://api.deepseek.com/chat/completions`（可由 `DEEPSEEK_BASE_URL` 覆盖） | `backend/app/llm.py:25,65-87`（`Authorization: Bearer …` 仅从 `settings.deepseek_api_key` 取；唯一模型出口）；调用方包括问答 `backend/app/routers/ask.py:164`、导读/术语等 `llm.py` 函数 | 论文块文本 / 问题 / 提示词；不发送用户 API Key 以外凭据 | **已接入**；默认模型写死兜底 `deepseek-chat`（`llm.py:75`） |
| 2 | 引擎子进程 → DeepSeek | `https://api.deepseek.com/v1` | `engine/docengine/translator.py:1009-1035`（`DeepseekTranslator`）；`run_translation.py:580` 默认 `--service deepseek`；后端 `config.py:81-96` 注入 `DEEPSEEK_*` → `open_source.py:134-141` 子进程环境 | 待翻译段落文本 | **已接入**（翻译线默认） |
| 3 | 后端 Agent → 用户配置的 OpenAI 兼容端点 | 预设：DeepSeek/OpenAI/Qwen(DashScope)/Moonshot/Zhipu/OpenRouter/本地 Ollama；`agent/config_store.py:19-44`；实际请求 `agent/runtime.py:188`（`OpenAIProvider(base_url=cfg.base_url, api_key=cfg.api_key)`） | 用户配置了 `user_llm_configs`（`DOCWISE_SECRET` 加密落库）或请求临时带 key；无用户配置时回落服务端默认 DeepSeek（`config_store.py:215-224`） | 用户提问/工具上下文 | **已接入（可选，用户自带）**；智谱在此仅是预设 `base_url`，服务端 `.env` 的 `ZHIPU_API_KEY` **不被此处读取** |
| 4 | 引擎（可选 Translator 类） | `translator.py` 内保留 20+ 服务端类：Google/Bing/DeepL/DeepLX/Ollama/Xinference/OpenAI/Azure/ModelScope/**Zhipu**/**SiliconFlow**/302/Gemini/Tencent/AnythingLLM/Dify/Argos/Grok/Groq/DeepSeek/MiniMax/OpenAI-like/Qwen-MT | `engine/docengine/translator.py:158-1170`（如 `ZhipuTranslator:587-610`、`SiliconTranslator:632-659`） | 仅当 `--service` 或环境变量选中时才会调用 | **代码存在、生产未启用**（后端默认 `deepseek`，`config.py:25`；无 UI/API 切换） |
| 5 | 引擎运行时资源下载 | `huggingface.co` / `hf-mirror.com` / `modelscope.cn`（字体、DocLayout-YOLO ONNX、RapidOCR 表格检测 det ONNX）：`engine/doclayout_engine/assets/embedding_assets_metadata.py:13-35`；`assets.py:94-101,189-228`；tiktoken 缓存见同文件 `TIKTOKEN_CACHES` | 首次运行或 `~/.cache/doclayout_engine` 缓存缺失时；本地已有缓存则不下载 | 仅 GET 下载模型/字体文件，不上传文档 | **已接入（首次/清缓存时）**；无用户数据出境 |
| 6 | 引擎（潜在 URL 下载） | 任意 URL（`requests.get(file)`） | `engine/docengine/high_level.py:445-459` | 若输入 file 是 http(s) URL 则下载 PDF | **代码存在，后端包装未使用**（`run_translation.py` 传本地路径） |
| 7 | 引擎 OCR/版面 | **本地进程**（`rapidocr_onnxruntime`、`onnxruntime`） | `engine/docengine/ocr.py`、`engine/doclayout_engine/docvision/{doclayout.py,table_detection/rapidocr.py}`、`backend/scripts/ocr_blocks.py:303,307`（`extract_blocks.py:220-226`、`run_translation.py:503-511` 调用） | 不发送外部网络 | **已接入（线①，冻结保留）** |
| 8 | 问答线 OCR | 无（`backend/app/routers/ask.py` 只有 FTS/全量上下文/LLM，无 OCR 调用） | `ask.py:41-164` grep 无 `ocr/rapidocr` | — | **线② 当前不存在实现**；两条线运行独立（无相互 import/调用；引擎仅由翻译/中文取字任务触发） |

### 7.2 阶段0 实验脚本（非生产、未跟踪部分）

| 脚本 | 读取的 Key（从 `backend/.env` 运行时读取，无硬编码） | 外部端点 | 说明 |
|---|---|---|---|
| `experiments/stage0/visual_probe.py:81`（及 `probe_t5.py:41`） | `ZHIPU_API_KEY` | 智谱 `glm-4v-flash` 视觉接口 | 0.2 视觉探测已发生调用（非本支线；本支线未调用） |
| `generate_text_items.py:234`、`judge_baseline.py:20-24`、`run_ask_baseline.py:142-144`（`DEEPSEEK_MODEL=deepseek-flash`）、`build_t5_items.py:44`、`generate_ocr_items.py:31` | `DEEPSEEK_API_KEY` | `api.deepseek.com` | 0.2/0.3 评测生成与判分；usage 汇总在 `experiments/stage0/eval300_usage_summary.json`、`eval_baseline_usage_summary.json`（已入库，含 token 用量，不含 Key） |
| 扫描结果 | 无硬编码 Key；`sk-`/`Bearer`/私钥 0 命中 | — | `scan_stage0_dirs_result.json` |

### 7.3 前端 / 浏览器

| 项 | 实测 | 证据 |
|---|---|---|
| 第三方脚本 / 埋点 | 无（无 analytics/posthog/sentry/gtag/umami） | `git grep -nIiE 'posthog\|sentry\|telemetry\|analytics\|umami\|matomo\|google-analytics\|gtag'` 仅命中 lock 文件与文档 |
| CDN / 外部字体 | **无**；`index.html` 仅本地 `/favicon.svg`、`/icons/icon-192.png`、`/manifest.webmanifest`、inline SVG、`/src/main.js`；CSS 无 `@font-face` / `fonts.googleapis` / `cdn.*` / `unpkg` | `frontend/index.html`；`git grep` 0 命中 |
| 运行时外部请求 | 仅同源 `/api`（`frontend/src/api.js`）；外部 URL 只出现在占位符/模板文本（`AgentSettings.vue:204` 示例 `https://api.deepseek.com/v1`、`writeTemplates.js:124` DOI 说明、`api.js:5-6` 注释内网示例） | §3 第 21 行 |
| 第三方链接 | 无用户点击外链型第三方资源；文档/技能里的 bilibili/腾讯云等为文本内容，不上报数据 | `url_host` 统计（tracked） |

### 7.4 未接入 / 仅配置存在

- **SiliconFlow**：`backend/.env` 有 `SILICONFLOW_API_KEY`（非空），但 `config.py`、`llm.py`、`routers`、`agent` 均无读取/调用；仅引擎 `SiliconTranslator` 类存在但后端未启用。→ **未接入**。
- **智谱（生产视觉/问答）**：`backend/.env` 有 `ZHIPU_API_KEY`（非空）；生产代码仅 Agent 预设 `zhipu` base_url；`llm.py` 不读；`ask.py` 无视觉调用；仅阶段0 实验脚本已调用。→ **生产未接入，实验已用**。
- **DeepSeek model 口径**：后端兜底 `deepseek-chat`（`llm.py:75`），基线用 `deepseek-flash` 覆盖；属 0.9 对齐项。

---

## 8. 失败案例 / 未核实事项（不用猜测代替结论）

1. **PDFMathTranslate 1.9.12 精确来源未核实**：PyPI 无 1.9.12、GitHub 无 `v1.9.12` tag；只能确认与 `main` 当前 `pyproject.toml` 的版本号一致。因此与上游 `main` 的 diff 可能含上游后续改动，**本地改动/上游漂移未能完全区分**（未取得嵌入当时的 commit）。
2. **`资料/API_KEY.env` 内容未核实**（按任务约束未打开）；只能确认存在、大小、权限、不在仓库/历史。无法判断里面是真实 Key、测试 Key 或占位值；也无法确认是否曾出现在工作区其他文件/截图中。
3. **`.env` 值未核实**（仅键名/非空/长度分桶），无法确认 Key 是否有效、是否与前员工/共享账号相关；`DEEPSEEK_MODEL` 实际值未读（是否 `deepseek-flash` 未核实）。
4. **`docs/screenshots/` 24 张跟踪截图、工作区 `作品完整包` 内文档/截图、`temp/` 下 Chromium 配置内容未做内容审计**（只看文件名/条目）；可能含本地路径或界面痕迹。
5. **`backend/data/docwise.db` 内容未扫描**（避免读取用户论文/配置）；仅从基线知 `user_llm_configs` 只有 `key_cipher/key_hint`（自研加密）——无法证明库内一定无明文密钥（属未核实，建议负责人用脱敏脚本自查）。
6. **归档旧日志 `.dsh-*.log`** 被扫描器按二进制跳过（5 个 binary skipped），未逐字确认是否含路径/密钥。
7. **上游模型/字体许可未独立核实**：`rapidocr-onnxruntime` 的 3 个 ONNX 模型、`DocLayout-YOLO` ONNX（`wybxc/...`）、BabelDOC 字体（`awwaawwa/BabelDOC-Assets`）实际权重/字体许可条款未逐一核对，仅核到 Python 包元数据（Apache-2.0 / MIT）与 README 声明。
8. **UNKNOWN 许可元数据包**（engine：colorama、freetype-py、jinja2、markdown-it-py、mdurl、peewee、socksio；experiments：pymupdf4llm、pymupdf_layout）未逐包读 LICENSE 文件；结论按「可能宽松，待核」处理。
9. **提交包声明同步性未核实**：只检查了两个 zip 的条目名，未逐字 diff `04_第三方授权声明/NOTICE.md` 与仓库当前 `engine/THIRD_PARTY/NOTICE.md`；`作品完整包/` 目录内同为旧拷贝，若已提交需复核。
10. **GitHub Dependabot 36 条漏洞告警**（基线 P0-7）未在本支线重新拉取/逐条对照；GitHub API 需认证，未做。
11. **AGPL 法律结论未核实**：本报告是工程合规风险清单，不构成律师意见；水印移除、MIT/AGPL 组合、GPL-2.0-or-later（python-Levenshtein）与 AGPLv3 兼容性需法务确认。
12. **基线口径偏差**：`docs/stage0/01_repo_baseline.md:33,329` 称 `.env` 仅 5 键且缺 `DOCWISE_SECRET/SILICONFLOW_API_KEY/ZHIPU_API_KEY`——**当前实测已补齐为 8 键（全部非空）**；基线 `:200` 称 docengine 11 文件约 4809 行——**实测 10 文件 3448 行**（doclayout_engine 44 文件 13072 行）。建议在阶段1 汇总时注明口径更新（本报告不修改基线文件）。

---

## 9. 对阶段1 的建议（是否建议进入阶段1）

**建议进入阶段1，但将 AGPL 合规整改列为阶段1 的 P0 前置/并行项；在未整改前不要对外商业分发或把竞赛提交包定稿。**

优先顺序：

1. **P0 合规（法务 + 维护者）**：
   - 补齐 `engine/THIRD_PARTY/NOTICE.md`：增加 **PyMuPDF（AGPL-3.0/商业双许可，1.25.2）**、`python-Levenshtein`（GPL-2.0-or-later）、`rapidocr-onnxruntime`（Apache-2.0 + 内置 ONNX 模型来源）、`onnxruntime`（MIT）及其他需署名/许可全文的传递组件；附许可证全文或链接。
   - 在 NOTICE 记录两个上游的**精确 commit SHA + 日期**（PDFMathTranslate 1.9.12 对应 main commit；BabelDOC v0.2.33 tag commit），消除版本不可追溯。
   - 恢复/补充署名与修改声明：至少在每个被改源文件头加「modified by docwise-web, date, summary」，恢复上游 LICENSE 附录版权行；对 `add_watermark` 空实现做**法务确认或恢复署名/在产品「关于/许可证」页显著归属**；不要仅依赖 `SECURITY.md` 的「已移除」表述。
   - 明确许可边界：根 LICENSE / README / NOTICE 写清「`engine/docengine`、`engine/doclayout_engine` 及其衍生修改为 AGPL-3.0；`engine/csl` 为 CC BY-SA 3.0；其余为 MIT」；AGPL §13 网络服务提供产品内「源代码/许可证」入口（可指向公开仓库对应 commit）。
   - 同步修正两个竞赛提交 zip / `作品完整包` 的 `04_第三方授权声明` 并重新打包。
2. **P0/P1 密钥与隐私卫生**：
   - `资料/API_KEY.env` 移出项目目录/加密保管，`backend/.env` 与 `资料` 收紧权限；评估是否需要轮换已有 Key（若曾截图/传阅）。
   - `.gitignore` 增补 `.env.*`、`*API_KEY*`、`*.pem`、`*.key`、`*.sqlite*`、`*.bak`；CI 增加 secret scanning（pre-commit + GitHub Actions）。
   - 清理/轮转 `backend/data/logs/*` 与 `temp/` 下 Chromium profiles；入库前脱敏 `experiments/stage0/07_mcp/results/*.json` 的 6 处 Windows 路径。
3. **P1 配置对齐（与 0.9 合并）**：
   - `config.py`/`.env.example` 补 `SILICONFLOW_API_KEY`、`ZHIPU_API_KEY` 占位说明（真实值只留 `.env`）；智谱视觉接入时走统一 Provider/密钥层，不新增散落读取。
   - 测试占位串统一用明显假值（例如 `unit-test-placeholder-key` 之类非真实前缀），并在 CI 中验证 secret scanner 通过。
4. **持续核对**：上游升级前重跑 `experiments/stage0/08_security/compare_upstream.py`（需自行下载对应上游源码）并更新 NOTICE/diff 记录；对 PDFMathTranslate 改用可定位的 commit 而非浮动版本号。

---

## 10. 本支线交付物与自证

| 文件 | 说明 |
|---|---|
| `docs/stage0/08_security_license_report.md` | 本报告（唯一自有报告） |
| `experiments/stage0/08_security/scan_sensitive.py` | 只读脱敏扫描脚本（跳过 `.env`/`API_KEY.env`，只输出位置/计数） |
| `experiments/stage0/08_security/compare_upstream.py` | 上游逐文件对比脚本（只输出统计，不复制上游源码） |
| `experiments/stage0/08_security/scan_tracked_result.json` | 跟踪文件脱敏扫描结果 |
| `experiments/stage0/08_security/scan_logs_result.json` | 本地日志（`backend/data/logs` + 旧归档）脱敏扫描结果 |
| `experiments/stage0/08_security/scan_engine_logs_result.json` | `backend/data/outputs` 脱敏扫描结果 |
| `experiments/stage0/08_security/scan_stage0_dirs_result.json` | `experiments/stage0` + `evals/stage0` 脱敏扫描结果 |
| `experiments/stage0/08_security/upstream_diff_summary.json` | BabelDOC 0.2.33 / PDFMathTranslate main 对比统计 |

- **未修改**：任何生产代码、`.env`、`.env.example`、`.gitignore`、`engine/`、`backend/`、`frontend/`；**未提交 git**；两处既有未提交改动保持原样。
- **付费 API 调用**：0（无 DeepSeek / SiliconFlow / 智谱调用）；外网仅 PyPI/GitHub/Gitee 公开只读请求。
- **临时文件**：上游下载解压目录 `.tmp_upstream/` 已在本支线内清理，未留在工程中。
