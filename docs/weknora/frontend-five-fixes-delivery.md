# 前端五项单对话修复交付单（2026-12-26）

> 分支：`refactor/weknora-agent-integration`；开工 HEAD：`1fa27f6`。
> 范围：纯前端展示层与前端测试 + 本单文档/截图。契约 / SSE / `backend/` / `engine/` / `test_agent_core.py` / 翻译 OCR 脚本 / `frontend/src/style.css` **0 行改动**（样式只改组件内 `<style>`）；未合并 main、未迁主库、未切默认开关、未删数据、未调模型。

## 1. 接手核对与测试环境隔离

- 集成工作树 `.weknora_worktrees/integration` 开工时工作树干净、HEAD = `1fa27f6`；主 checkout（`stage1-implementation`）里别人的未提交改动（`test_agent_core.py` / `style.css`）**未碰**。
- **端口串线发现**：机器上 `5173` 的 Vite 进程实测返回的是**未排序旧版** `blockLabel.js`（另一工作树代码）；`8000` / `8011` 后端 CWD 指向 `rework-d/backend`（其库 `verify.db`）。为在不干扰其它对话服务的前提下验收本分支，另起隔离服务：
  - 前端：`5185`（本集成工作树 Vite dev，代理到 `8021`）
  - 后端：`8021`（本集成工作树 `app.main`，数据库为 `temp/rework_d/verify.db` 的一致性备份副本 `temp/fe5_verify.db`）
- 隔离服务在交付后**保留运行**，供直接打开 `http://127.0.0.1:5185/` 复核本分支。

## 2. 五项逐项修法与真机复验（1920×1080 与 1624×940）

| # | 问题 | 根因与修法 | 1920 实测 | 1624 实测 |
|---|---|---|---|---|
| 1 | 写作页右栏拖宽后撤销/重做图标被纸面上沿半遮裁切 | 原按钮用字符 `↶`/`↷`，在当前字体下只画出一截极细弧线、无外框，紧贴纸面上沿视觉上就像半遮；`.we-bar` 默认可被 flex 纵向压缩、无层叠保护。改为清晰内联 SVG 箭头（图片按钮缺字形的 `🖼` 一并换 SVG），`.we-bar` 加 `flex:0 0 auto; position:relative; z-index:3`，按钮加白底细边框与 `inline-flex` 居中（`WriteEditor.vue` scoped style） | 真实鼠标拖分隔条到最大 `--helper-w=700`：工具条底 151 = 纸面容器顶 151（`noOverlap=true`），撤销/重做均在工具条内、中心命中自身、SVG 图标无字符文本 | 拖到最大 `--helper-w=652`：工具条折 2 行高 69，底 181 = 纸面顶 181，撤销/重做 `inBar=true`、`centerHit=true`（截图 `1-write-toolbar-*.png`） |
| 2 | 内部文案外露 | ① 记忆页去掉「按形态 §5 的规矩…空壳」（`memoryText.js`）；② 连接器 `last_error` 统一经 `connectorErrorText` 去掉 `ZOTERO_LOCAL=true` 等环境变量名（`stage1Status.js`）；③ 块/视觉页去掉 `（error_code）`、`（status）`、`（active）`、`fresh/stale`、`ready/deferred/skipped`、`reindex`、`旧版块` 字样；`errorText` 优先用中文错误码映射且不拼 `（code）`；④ 处理过程 `<pre>` 不再 `JSON.stringify(payload)`，改走白名单中文映射 `payloadDetailText`（藏 `session_id`/`block_id`/`called_model`，「冒烟测试」串不上屏）；台账 `toolText('engine')` 改「翻译处理」、`STAGE_TEXT.ocr` 改「扫描件识别」；⑤ 写作引用页 `DOCWISE_ENGINE_PYTHON` 与「排版由引擎…」改人话；⑥ 详情弹窗 `TaskPanels` 改「第 X 页 · 第 N 块」+ 中文状态、去「排查用」、错误人话；⑦ 过滤开发者测试备注（素材 `materialNoteText`、修订 `revisionNoteText`，**不改库只过滤显示**）；⑧ 顺带修好手动输入文档编号查块管理的兜底（`WeKnoraView` 按当前编号拉 `/api/tasks/{id}` 并带序号防竞态，不再只限阅读上下文） | 记忆/个人中心/处理过程展开全部明细/材料/引用页 SUS 词表 **0 命中**；`/weknora` 手输 `56` 显示 **183 块只读分块**、无 `document_not_found`；详情弹层 183 卡 **0 张**含 `p0_b`/`success`/``/控制符 | 同 1920 全过（截图 `2-process-expanded-*`、`2-weknora-chunks56-*`） |
| 3 | 视觉页双空状态同时出现两句没有任务 | 原页同时渲染三处：`当前没有进行中的任务。`（轮询提示）+ `还没有视觉补读任务…`（列表空态）+ `从左侧选一个任务查看详情。`（右详情列空态）。修：轮询提示仅在有任务时出现；`jobs` 为空时不渲染右侧详情列，布局收成单列（`VisionJobsPanel.vue` scoped style） | 空态节点 `1`、详情空态 `0`、轮询提示 `0`，整页只剩一句空态（截图 `3-vision-single-empty-*.png`） | 同 1920（`1 / 0 / 0`） |
| 4 | 段落精读第 11 页后图块回跳第 1/3/4 页且图注重复 | 双因：① 旧环境未排序（端口串线）+ 排序只看页码把视觉块堆页尾；② 无译文块回退 `main=原文` 后模板仍按全篇 `hasBlockTranslations` 再印一遍 `.en` 原文 → 同段英文显示两遍。修：`buildParagraphRows` 页码优先用 `layout.page`、同页按 `layout.y0` 归位（无 `y0` 保持原序，页分隔每页一次）；`ReadView` 桌面/手机 `.en` 均改为 `v-if="blockHasTranslated(row.block)"`（`blockLabel.js` / `useReader.js` / `ReadView.vue`） | task 56 共 **11 页**、`numericPages` 0..10 严格单调唯一、`doubled=0`；第 11 页图内 PSNR 标签回到页首图注上方，Fig.12 只出现一次。task 51 共 **16 页** 0..15 单调唯一 | 同 1920（截图 `4-read56-lastpage-*.png`） |
| 5 | 公式符号缺失成空缺、块详情乱码 | ① 回填块中 TeX 符号字体控制码（`\x00`–`\x15`）浏览器零宽不可见，看着像“公式符号空位”且造成黏连乱码；② `` 替换符、数学字母 Unicode（`𝑖/𝜅` 等缺字形显示空白方框）放大乱码。新建纯函数 `textClean.js`：用原 PDF 渲染逐式核对过的定界符映射还原（`0x00/01` `()`、`0x02/03` `[]`、`0x06/07` `⌈⌉`、`0x10/11` `[]`、`0x12/13` `()`、`0x14/15` `[]`，以及 `Í`（0xCD）→ `∑`），清其余 C0/C1 控制符与 ``；**只对数学字母/连字/兼容汉字区间做 NFKC**（保留中文全角标点与 `−` 等符号）。接入段落精读、详情弹窗、块列表/详情、素材卡、视觉结果摘要 | task 56 原乱码块现渲染：`clocali=[Iv★(πv★(xi)) ∥oi]∈R3+32.(2)`、`Ldistill =1Nv∑pwp∑Nvv=1∑p∈{a,r,m}...`；全篇 **0 块**含控制符或 ``；未改动 engine/OCR，未用正则硬补原本已被引擎剥掉的 `=` 等字符 | 同 1920 |

## 3. 门禁

- 前端全量 vitest：**78 files / 966 passed**（基线 77 / 952 → +1 测试文件 `frontend-five-fixes.test.js` 14 条新用例）。
- 构建：`vite build` **成功**；`dist/pdfjs/pdf.worker.min.mjs`（1,375,838 B）正常产出。
- 敏感信息扫描：`backend/scripts/scan_secrets.py --repo .` → **895 文件 / 0 命中**。
- 真机验证报告：14 项检查点 **14 PASS / 0 FAIL**；截图 **10 张**在 `docs/weknora/screenshots/frontend-five-fixes/`。

### 更新的既有断言（全部是钉住旧内部外露文案的用例，逐处注明）

- `app.smoke.test.js`：失败卡 `'翻译引擎出错…'` → `'翻译没有完成，重新翻译通常可解决'`。
- `frontend-round2.test.js`：`toolText('engine')` → `'翻译处理'`；曝光摘要 → `'开始记录本次阅读的阅读位置'`。
- `knowledge-fill.test.js`：503 测试桩改带 `DOCWISE_ENGINE_PYTHON` 的真实错误串，断言人话且不含环境变量名/`引擎`。
- `process-view.test.js`：明细断言 `"blocks": 42` → `处理块数：42`。
- `stage1-service-status.test.js` / `stage1-status.test.js`：mock 标签改「演示模式（非真实连接）」不含 `Mock`；连接器错误断言不含 `ZOTERO_LOCAL`。
- `upgrade-rework.test.js`：静态源码断言同步到 `:legacy-document-id="legacyDocumentId"`、`apiJson(\`/api/tasks/${docId}\`)` 与 `分块列表 {{ legacyCount }} 块（只读）`。
- `upgrade-w1.test.js` / `weknora-admin.test.js`：错误提示断言不再要求附 `revision_conflict` / `job_terminal`；`fresh/stale/ready/deferred/skipped` 改断中文标签；`queued/failed/cancelled/provider_timeout` 括号代码断言改为「中文在、英文码不在」。

## 4. 遗留与边界（如实）

1. **引擎侧已剥除的符号无法在前端凭空造回**：部分走翻译引擎的块/旧素材引文中，像 `Ax=b` 的 `=` 在引擎 `clean()` 去 `{vN}` 占位符时已被后端/引擎剥掉（原文里只剩空格）。本轮禁区不改 `engine/`、翻译脚本、契约，前端只做**残留字符解码、NFKC 与空白收拢**，不做正则猜补 `=`。要根治需后续在引擎/解析侧放行文本符号或保留公式占位映射。
2. **`5173` 端口仍是别的旧服务**：为避免干扰其它对话，本轮没有动 `5173`/`8000` 上的进程。若在 `5173` 上复验本分支改动，必须先把该端口指向 `refactor/weknora-agent-integration` 的新代码；直接复核本单成果请用 `http://127.0.0.1:5185/`。
3. **`layout.y0` 是块顶近似行高排序**：视觉块按 `y0` 归位后落在本页真实纵向位置；极端情况下多栏并排的小标签与图注 `y0` 接近时按原数组顺序稳定排序，不会跨页或重复。
4. **用户自己的草稿/版本标题**：数据库里历史遗留的草稿标题（如「图片测试稿」）属于真实业务数据，按「不删数据」原则原样保留在草稿选择器，未做隐藏。
