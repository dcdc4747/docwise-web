# 接口契约 v1（冻结基线 + 新增端点）

> **冻结日期**：2026-10-14 ｜ **基线提交**：`main` @ `a998585`
> **性质**：**这份文件是接口的唯一权威**。前端可以对着它先写、用 mock；后端照它实现。
> **改这份文件 = 一次 PR**（改完要同步 `docs/ARCHITECTURE.md`）。
> **本文件的数字都是实测**：基线 23 个端点，逐个从 `backend/app/routers/*.py` 的装饰器抄下来的。

---

## 0. 通用约定（**所有端点都适用，不再逐条重复**）

| 项 | 约定 |
|---|---|
| **前缀** | 业务接口 `/api/...`；文件 `/files/...`。**新端点一律挂在 `/api/` 下** |
| **鉴权** | 除 `/api/health`、`/api/auth/register`、`/api/auth/login`、`/api/auth/demo-login` 外，**全部要求** `Authorization: Bearer <令牌>` |
| **归属** | 所有带 `{task_id}` 的端点先 `load_owned_task`——**不是本人一律 404**（不暴露"存在但无权限"） |
| **错误体** | FastAPI 默认 `{"detail": "<人话中文>"}`。**`detail` 必须是能给用户看的中文**，不许出现英文栈或字段名 |
| **时间** | 所有时间戳一律 **UTC + 带时区偏移**（`2026-10-14T03:40:10+00:00`），由 `app/timeutil.py::iso_utc` 产出。**前端按本地解析，不许再做时区补偿** |
| **枚举** | 小写下划线字符串；**不许在前端重新定义一套判断**（语言对、native、块类型都由后端给） |
| **404 / 401 / 403 分工** | 未登录 → **401**；登录了但不是本人 / 不存在 → **404**；是本人但无管理员权限 → **403** |
| **分页** | 本期**统一不分页**（数据量 ≤ 数百）。长列表见设计规范 §7.9：`≥50` 篇时才做"加载更多" |
| **新增字段** | **只许追加**，不许改名 / 改类型。前端必须容忍未知字段 |

---

## 1. 基线：现有 23 个端点（**不许改，只能加**）

### 1.1 健康检查（1）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 真检查（数据库 + 存储 + 引擎配置）。**无需鉴权**。响应含 `auth.demo_autologin`（决定登录页是否显示"演示一键进入"） |

### 1.2 账号（7）—— `routers/auth.py`，前缀 `/api/auth`

| # | 方法 | 路径 | 请求体 | 成功 | 失败 |
|---|---|---|---|---|---|
| 1 | POST | `/register` | `{username: 3–32, password: 8–128}` | **201** `{token, user}` | 400 校验失败 / **409 用户名已被占用** |
| 2 | POST | `/login` | `{username: 1–32, password: 1–128}` | 200 `{token, user}` | **401 用户名或密码不正确** / **403 账号已被停用** / **429 登录失败次数过多，请 N 秒后再试** |
| 3 | POST | `/demo-login` | 无 | 200 `{token, user}` | 404 演示登录未开启 / 演示账号不存在 |
| 4 | POST | `/logout` | 无 | **204** 无体 | — |
| 5 | GET | `/me` | — | 200 `user` | 401 |
| 6 | POST | `/password` | `{old_password, new_password: 8–128}` | **204** 无体 | 400 原密码不正确 / 校验失败 |
| 7 | POST | `/ticket` | `{task_id, scope: "files"\|"events"}` | 200 `{ticket, expires_in}` | 404 非本人 / 400 scope 非法 |

**`user` 对象**（`_serialize_user`，**实测只有 6 个字段**）：`{id, username, display_name, role: "user"|"admin", is_active, created_at}`

⚠️ **注意：`last_login_at` 在表里有（`users.last_login_at`），但 `_serialize_user` 没有带出来**。个人中心 ① 块要显示"上次登录"，所以 **M5 要给它补上**（见 §2.8 的 N28）——**这是"有地基没盖房"的第三处**，别以为已经能取到。

**⭐ 三条已有事实（别再造）**：
1. **首个注册账号自动成为管理员**（`is_first` 判断）。
2. **改密码不改动已有会话**——当前与其他设备继续有效。**这是有意为之**，别加"改密即踢设备"。
3. **`display_name` 字段在表里有、界面里 0 处使用** → 这就是个人中心 ① 块要补上的那个洞（见 `contracts/data-model.md` §1）。

### 1.3 管理后台（5）—— `routers/admin.py`，前缀 `/api/admin`（**全部要求 admin**）

| # | 方法 | 路径 | 请求体 / 查询 | 成功 |
|---|---|---|---|---|
| 1 | GET | `/users` | — | 200 用户列表 |
| 2 | GET | `/tasks` | `user_id?` `status?` `limit=100` | 200 任务列表 |
| 3 | POST | `/users/{user_id}/password` | `{new_password: 8–128}` | 200 |
| 4 | POST | `/users/{user_id}/active` | `{is_active: bool}` | 200 |
| 5 | POST | `/users/{user_id}/role` | `{role: "user"\|"admin"}` | 200 |

### 1.4 任务与理解层（10）—— `routers/tasks.py`，前缀 `/api/tasks`

| # | 方法 | 路径 | 请求 / 查询 | 成功 | 失败 |
|---|---|---|---|---|---|
| 1 | GET | `` | **无查询参数** | 200 **`Task[]`（裸数组，最多 50 条，新的在前）** | — |
| 2 | GET | `/{task_id}` | — | 200 `Task`（**含 `blocks[]` 与 `files_ready`，块类型当场算**） | 404 |
| 3 | POST | `/{task_id}/reading-position` | `{page: 1–100000}` | 200 | 404 |
| 4 | DELETE | `/{task_id}` | — | 200 | 404 |
| 5 | POST | `/{task_id}/retry` | — | 200 | 404 / **400 仅 failed/cancelled 可重试** |
| 6 | POST | `/{task_id}/cancel` | — | 200 | 404 |
| 7 | GET | `/{task_id}/events` | `?ticket=` | **text/event-stream** | 404 |
| 8 | POST | `/upload` | **multipart**：`file` + `tier` + `source_lang` + `target_lang` | **202** `Task` | 400 语言对非法 |
| 9 | GET / POST | `/{task_id}/understanding` | GET 读缓存 / POST 触发计算 | 200 `{status, guide, terms, error}` | 404 |

**`Task` 对象（列表与详情共用的部分）**：
```
id, filename, status, progress, tier, source_lang, target_lang, native,
created_at, stage, eta_seconds, elapsed_seconds, started_at, finished_at,
last_read_page, text_source
```
**仅在详情（`/{task_id}`）里追加**：`error_message, translated_path, dual_translated_path, blocks[], files_ready`

⚠️ **`GET /api/tasks` 没有查询参数、返回裸数组、最多 50 条、归档的不返回**（`archived_at` 非空即不列出——演示库策展用的"藏"，详情/下载/问答照旧可用）。**本期的 N8 就是给这个端点加参数**——加参数时**保持"返回裸数组"不变**（改形状会打断所有调用方）。

**⚠️ 三个已踩过坑的字段，别动语义**：
- `native`: `source_lang == target_lang` → 中文文献不翻译。**前端不许自己算**。
- `text_source`: `"text-layer"` / `"ocr"` / `null`。**`"ocr"` 时界面必须显示"文字由本地 OCR 识别，可能有个别错字"**。
- `last_read_page`: `null` = 没读过 → 显示「开始阅读」而不是「继续读」。**不假装记得**。

**`block` 对象**（`_serialize_block` + 分类结果）：
```
block_id, text, status, translated, error, layout,          ← 原始
type, region                                                 ← classify_blocks 当场算，不落库
```
`type ∈ {title, heading, caption, body}`；`layout` = `{unit_h, y0, page_h, x0, x1, y1} | null`。

### 1.5 文件（1）—— 在 `tasks.py` 里，**路径不在 `/files/` 下**

| 方法 | 路径 | 查询 | 说明 |
|---|---|---|---|
| **GET / HEAD** | `/api/tasks/{task_id}/files/{kind}` | `?ticket=` `&download=` | ⚠️ **`kind` 只有两个：`mono`（纯中文稿；中文文献时它就是原稿）/ `dual`（双语稿）**。`download=1` 时带 `Content-Disposition` 附件名 |

⚠️ **`kind` 没有 `original`**——中文文献的"原稿"就是 `mono`（`NativeEngine` 把原稿副本写进 `translated_path`）。**前端据此已经在做**：`isNativeTask ? '原文 PDF' : '纯中文 PDF'` 复用同一个 `mono`。**别新增第三种 kind。**
⚠️ **三种浏览器请求（进度推送 / PDF 预览 / 下载）带不了请求头，一律走 `?ticket=`**。

### 1.6 问答（1）—— `routers/ask.py`

| 方法 | 路径 | 请求体 | 成功 |
|---|---|---|---|
| POST | `/api/tasks/{task_id}/ask` | `{question: 1–1000, focus_block_ids: string[] (≤20, 可空)}` | 200 `{answer, source_block_ids, mode}` |

⚠️ **字段名是 `source_block_ids`，不是 `sources`**——已有人读错字段误报"0 出处"。
**`source_block_ids` 已经过后端校验**（只保留本任务真实存在的块），前端**不许再自己过滤**。

**2026-12-24 阶段1 追加（仅追加，不改既有字段；契约见 `docs/stage1/stage1_contract.md` §3.4）**：
- `mode` 枚举由 `{full_context, fts}` 扩为 **`{full_context, fts, hybrid}`**；
- 响应追加可选字段 `retrieval`（混合检索路径或降级时出现；`full_context` 可不带）：
  `{requested, used, degraded, fallback_reason, stages: [{name, ok, n_in, n_out, ms}], error}`；
  `used ∈ {full_context, hybrid_rerank, hybrid_rrf, fts}`；
- 降级诚实口径：embedding 失败回退 FTS 时 `mode="fts"` 且 `retrieval.degraded=true`；rerank 失败时 `used="hybrid_rrf"`；
- 不新增端点，端点总数不变。

---

## 2. ⭐ 新增端点（本期要做的，先冻结再动手）

> **命名规矩**：资源用复数名词（`collections` / `tags` / `materials` / `drafts`）；子资源挂父资源下；**动词一律避开**（用方法表达）。

### 2.1 知识库 · 集合（M1，4 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N1 | GET | `/api/collections` | — | `200 {items: [{id, name, parent_id, sort, doc_count, doc_count_deep}]}` |
| N2 | POST | `/api/collections` | `{name: 1–64, parent_id?: int\|null}` | `201 Collection` ｜ 400 重名（**同一父下不许同名**）/ 父不存在 |
| N3 | PATCH | `/api/collections/{id}` | `{name?, parent_id?, sort?}` | `200 Collection` ｜ **400 成环（不许把自己移进自己的后代）** |
| N4 | DELETE | `/api/collections/{id}` | — | `200 {deleted: true, moved_to_parent: n}` ｜**只删集合，不动文献** |

⭐ **两个计数都要给**（形态 §2.3 / R4）：`doc_count` = **直接成员数（主数，和删改语义一致）**；`doc_count_deep` = 含子集合的聚合数（**括号辅数**）。
⚠️ **语义定死（照抄 Zotero，别发明第三种）**：**子集合的文献不算在父集合里**。

### 2.2 知识库 · 文献归集与标签（M1，4 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N5 | PUT | `/api/tasks/{task_id}/collections` | `{collection_ids: int[]}` | `200 {collection_ids}`（**全量替换**，天然支持"一篇挂多个"） |
| N6 | GET | `/api/tags` | `?kind?` | `200 {items: [{id, name, kind, doc_count}]}` |
| N7 | PUT | `/api/tasks/{task_id}/tags` | `{tags: [{name, kind}]}` | `200 {tags}`（**按名字 upsert**；`kind ∈ {topic, method, status}`） |
| N8 | GET | `/api/tasks` | `?reading_status?` `&collection_id?` `&tag[]?` `&smart_id?` `&unfiled?` | 复用基线 #1，**追加五个查询参数** |

⚠️ **`reading_status` 是"属性"不是"归属"**——它是文献自己的状态（待读/在读/已读），**跟文献走**；集合是"人的组织"，**跟人走**（形态 §2.1 第 3 条）。所以它落 `tasks` 表列，**不落关联表**。

⭐ **N8 四个参数的口径（2026-10-16 补写；实现与前端 mock 逐字一致）**

原来只列了参数名、没定语义，前后端各写一套必然漂移。现在定死：

- 多条参数之间是 **AND（交集）**，不是并集；
- `reading_status ∈ {todo, reading, done}`，按 `tasks.reading_status` 精确匹配；
- `collection_id` 按**直接成员**算——**子集合的文献不算在父集合里**（与集合计数同一条语义，见数据模型契约 `Collection`）；
- `tag[]`（`?tag[]=A&tag[]=B`；手写成 `?tag=A` 也收）：**每个标签都要命中**；
- `smart_id`：套那条智能集合的 `query` 规则（§2.3 的 `field/op/value`）；
- ⭐ `unfiled=1`（**2026-10-17 新增**）：**只回没进任何集合的文献**——左栏「未归类」那一档，
  与 Zotero 的 Unfiled Items 是同一件事。⚠️ 与 `collection_id` 同时传没有意义
  （"既在 X 集合里又没进任何集合"），**照实回空**、不报错；
- ⭐ **响应追加 `tags: [str]`**（2026-10-18 新增，同为追加字段）：这篇当前有哪些标签。
  与 `collection_ids` 同一个理由——`PUT /api/tasks/{id}/tags`（N7）是**全量替换**，
  前端不先拿到「现在有哪些」，一编辑就会把别的标签全抹掉。列表与详情都带。
- ⭐ **响应追加 `collection_ids: [int]`**（同日新增，属"给基线响应加字段"，**不是新端点**）：
  这篇文献当前在哪些集合里。加它的原因很具体——`PUT /api/tasks/{id}/collections`（N5）是
  **全量替换**，前端不知道当前归属就发请求，会把已有归属悄悄抹掉；
  ⚠️ **查不到的 `smart_id` 返回空数组**，不报错——契约没为它定义错误，
  而"这条规则下没有你要的文献"本来就是合法结果；
- **一个参数都不传时，行为与以前完全一致**（裸数组、最多 50 条、`archived_at` 非空的不返回）；
- 归档的文献在**任何筛选下都不出现**（藏 ≠ 删）。

### 2.3 知识库 · 智能集合（M1，3 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N9 | GET | `/api/smart-collections` | — | `200 {items: [{id, name, query, count, builtin}]}` |
| N10 | POST | `/api/smart-collections` | `{name: 1–64, query}` | `201` ｜ 400 query 非法 |
| N11 | DELETE | `/api/smart-collections/{id}` | — | `200` ｜ **400 内置规则不许删** |

⭐ **`query` 是数据不是代码**（形态 §2.3 的"规则即数据"）：
```json
{"all": [{"field": "reading_status", "op": "eq", "value": "todo"}]}
```
- `field ∈ {reading_status, tag, collection, native, text_source}`；`op ∈ {eq, in, not_in}`。
- **内置三条**（随迁移脚本种下、`builtin: true`、**不可删**）：待读 / 在读 / 已读。
- **本期不做查询构建器**。第二档（"把当前筛选存为智能集合"）**要保留接口形状**：POST 同一个端点、传当前筛选序列化结果即可。
- **判据**：任何一条智能集合，**规则必须能在界面上显示出来**（悬停或点开显示"规则：状态 = 待读"），否则退化成硬编码。

### 2.4 素材卡（M2，3 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N12 | POST | `/api/materials` | `{task_id, block_id, note?}` | `201 Material` ｜ 404 块不存在 |
| N13 | GET | `/api/materials` | `?collection_id?` `&tag?` `&task_id?` | `200 {items: Material[]}` |
| N14 | DELETE | `/api/materials/{id}` | — | `200`（**软删 7 天**，见设计规范 §7.7） |

**`Material` 对象（⚠️ 快照，不是活引用）**：
```
id, text_quote, translated_quote, page, source_name, note,
task_id (可为 null), block_id, deleted_at, created_at
```
⭐⭐ **判据的根**：**`Material` 里的 `text_quote` / `translated_quote` / `page` / `source_name` 都是创建时深拷贝的**——所以"删掉源任务后素材卡仍显示出处"这条判据才成立。**`task_id` 只用于"回跳原文"，为 null 时界面必须诚实说明"源文献已删除，仅存快照"。**

### 2.5 问答落库与台账（M2-并，3 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N15 | POST | `/api/ask-logs` | `{task_id, question, answer, source_block_ids: string[]}` | `201 {id}`（**服务端存取，前端不许自己拼**） |
| N16 | GET | `/api/ask-logs` | `?task_id?` | `200 {items}` |
| N17 | GET / POST | `/api/memory-events` | GET 查（`?task_id?` `&layer?` `&limit?`）/ POST 由**服务端**在关键环节写 | `200 {items}` / `201` |

⚠️ **N17 的 POST 只给服务端内部用**（前端不该手工埋点）。前端能调的只有 GET。

### 2.6 起草（M3，5 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N18 | GET / POST | `/api/drafts` | POST `{title: 1–200, template_id?}` | `200 {items}` / `201 Draft` |
| N19 | GET / PATCH / DELETE | `/api/drafts/{id}` | PATCH `{title?, body_md?, template_id?}` | `200 Draft` |
| N20 | POST | `/api/drafts/{id}/citations` | `{material_id, anchor: {block_id?, offset}}` | `201 Citation` ｜ 404 素材不存在 |
| N21 | GET / DELETE | `/api/drafts/{id}/citations` | — | `200 {items}`（每条带 `csl_json`）/ `200` |
| N31 | GET | `/api/drafts/{id}/bibliography` | `?style=apa｜ieee｜gb-t-7714-2015-numeric｜gb-t-7714-2015-author-date` | `200 Bibliography` ｜ 400 样式 key 非法 ｜ 404 草稿非本人 ｜ **503 引擎环境没配好** |

**`Draft` 对象**：`{id, title, body_md, template_id, updated_at, citations: Citation[]}`
**`Citation` 对象**：`{id, draft_id, material_id, order, csl_json, anchor}`

> **版本历史（3 条路由，清单里有、不另占 N 号）**：`GET /api/drafts/{id}/versions`（轻量列表，
> 每条 `{id, source, note, created_at, chars, title}`，**不带正文**）· `GET /api/drafts/{id}/versions/{version_id}`
> （详情，含 `body_md / body_html / title`，**只读回显、不自动应用**）· `POST .../restore`
> （回滚，**回滚前先把当前稿存一版 `source="restore"`**）。
> ⭐ **2026-11-17 起（W7）**：① **标题是稿子的一部分** —— `PATCH` 里改了标题也会记一版，
> 幂等规则由此变成"正文与标题**都**跟上一条相同时才不记"；② `restore` 会把**正文、版式、标题一起**
> 带回那一版（只回正文会出现"稿名是新的、内容是旧的"，用户说不清现在是哪一版）。
> `title` 一律是**当时的快照**，不是 `drafts` 的现值。保留最近 50 版。

**`Bibliography` 对象**：`{style, locale, entries: string[], item_texts: {id: 文本}, count, skipped: string[], styles: string[]}`。
⭐ 形状**由引擎返回、后端原样透传**（只**追加** `styles` 这份可用 key 清单）；**没有引文时回同形状的空表**
（不白跑引擎，但样式 key **仍然先校验**）。
⚠️ **503 不是"失败"，是"环境没配好"**（未配引擎 / 脚本不存在 / 起不来 / 超时 / 退出码非 0）——
**绝不返回半成品、也不假装格式化成功**；CSL 样式数据是第三方（**CC BY-SA 3.0**）数据，
**只存在于引擎侧，不进本仓库**。

⭐ **`csl_json` 在插入时就生成并落库**——它是 M4 格式检查的**唯一输入**（形态 §3.3："输入就是我们插入引文生成的 CSL-JSON，不接 Word、不做版面分析"）。**格式：CSL-JSON 1.0.2 单条 item**。

### 2.7 收口检查（M4，2 个）

| # | 方法 | 路径 | 请求体 | 响应 |
|---|---|---|---|---|
| N22 | POST | `/api/check` | `{draft_id, doc_text: string}` | `200 CheckReport` |
| N23 | GET | `/api/check/{run_id}` | — | `200 CheckReport`（供导出与刷新后回看） |
| **N43** | GET | `/api/check` | `?draft_id?` `&limit?`（上限 50） | `200 {items}`，每条只带摘要 | — |
> ⚠️ **2026-10-18 起 `DELETE /api/tasks/{id}` 是软删**：任务移入回收站（`tasks.deleted_at` 非空），文件与子表**都留着**，可用 N44 恢复；只有 N45 才真删。列表侧配合 N8 的新参数 `?trashed=1`（只看回收站；不传＝正常列表）。

| **N44** | POST | `/api/tasks/{id}/restore` | — | `200 {restored, was_trashed}`（幂等） | — |
| **N45** | DELETE | `/api/tasks/{id}/purge` | — | `200 {purged, irreversible}`；**不在回收站 → 400** | — |

**`CheckReport`**：
```json
{
  "run_id": 12,
  "ruleset_version": 1,
  "step": {"lang": "zh", "citation_style": "numeric|author-year|unknown"},
  "findings": [
    {"id": "f1", "kind": "missing_citation|term_inconsistent|format",
     "severity": "report|unknown",
     "sentence": "…", "reason": "命中词：研究表明；前方 8 字内无豁免词",
     "suggest": {"material_id": 7, "page": 2, "quote": "…"},
     "rule_ref": "§3.3 ②A 类"}
  ],
  "summary": {"reported": 0, "unknown": 0}
}
```
⚠️ **`unknown` 是一等公民**（诚实档）：**"未能识别引用制式"、"图注字号"这类输入里没有的信息，正确输出就是 `unknown`，不是硬猜、也不是静默跳过**。
⚠️ **不报百分比**——M4 的验收格式是「报出 N 处、人工判定 M 处成立」。
⚠️ **`ruleset_version`（2026-10-16 追加的字段）**：规则集改了它就 +1（规则表在 `backend/app/check/rules.py`）。
报告带着它，**旧报告仍能说清"按第几版规则跑的"**——所以它同时**单独存一列**在 `check_runs` 里，按版本统计时才筛得动。

### 2.8 我的数据与台账导出（M5，4 个）

| # | 方法 | 路径 | 说明 |
|---|---|---|---|
| N24 | GET | `/api/me/storage` | `{total_bytes, by_kind: {uploads, outputs, backups, db}, location}` —— 个人中心 ③ 块的磁盘占用 |
| N25 | GET | `/api/me/export` | `?format=zip\|md` ｜ 一键导出全部数据（**流式，`text/event-stream` 不用**） |
| **N42** | GET | `/api/me/overview` | — | `200 {tasks, archived_tasks, blocks, materials, drafts, citations, check_runs}` | — |
| N26 | GET | `/api/me/ledger` | `?format=json\|csv\|md` —— **AI 使用台账**（数据源＝`memory_events`，与 N17 同源，**不是第二份数据**） |
| N27 | DELETE | `/api/me` | 删除账号与全部数据（**二次确认 + 引导先导出**，见设计规范 §7.7） |
| **N28** | **PATCH** | **`/api/me`** | `{display_name?: 1–64}` —— 个人中心 ① 块要改显示名（`users.display_name` 字段在表里有、界面里 0 处使用） |
| **N29** | **GET** | **`/api/me/sessions`** ｜ **DELETE `/api/me/sessions/{id}`** | 登录设备与会话列表 / **逐个吊销** —— 个人中心 ② 块 |
| **N30** | **GET** | **`/api/auth/me`**（**改基线响应，不改路径**） | **响应里追加 `last_login_at`** —— ① 块要显示"上次登录"。⚠️ **只许追加字段**（§0 已定：前端必须容忍未知字段，所以是安全的） |
| **N32** | **GET** | **`/api/tasks/{id}`**（**改基线响应，不改路径**） | **响应里追加 `structure`** —— C3 目录变树要用**引擎给的层级**。**原样透传 `tasks.structure`，后端不重算 `level`**（判级仍归 `blocktypes.py`）；只在**带 `blocks` 的详情响应**里给（列表不带，别把每篇的目录塞进列表）。老任务 / 扫描件 / 没跑过结构脚本的一律 `null` → 前端**退回平铺目录**（形状见数据模型契约 §1.2） |

⚠️ **N30 与 N32 是本清单里仅有的两处"改基线响应"**：两者都**只加字段、不改任何现有字段**，
符合 §0 的"只许追加"。（原来是"唯一一处"，2026-10-16 加了 N32 这处 —— **追加字段不是新端点**，别去动 `declared_endpoint_count`。）

⚠️ **N26 与 N17 的关系必须写清**：`memory_events` 是**唯一真源**，`/api/me/ledger` 只是**同源导出**。**不许做两份台账**——这正是形态 §6 把个人中心 ③④ 收口进 M5 的理由。

---

### 2.9 埋点 · 译文改动与块曝光（M2-并 / M5，**3 条路由**）

> **为什么有这一节**：官方核验 AI 工具使用时要看**人工筛选修改过程**与**学生团队的实质性贡献**。
> 在这一批之前，全库**没有任何"人对译文做了什么"的记录**——模型译完就是最终稿，
> 改没改过、谁改的、改成什么，都无从查起。
> 它同时是 M7 **句级纠错记忆的唯一来源**（数据模型 §2.9 的映射表）与个人中心 ④
> "哪些被人改过（可逐条看 diff）"的数据源。

| # | 方法 | 路径 | 请求 | 响应 | 错误 |
|---|---|---|---|---|---|
| **N33** | POST | `/api/block-edits` | `{task_id, block_id, before, after}` | `201 {id, block_id, edited}` | 404 别人的任务 / 块不在本任务；400 译文为空或**没变化**；503 写不进去 |
| **N33** | GET | `/api/block-edits` | `?task_id? &block_id? &limit?`（默认 500 / 上限 2000） | `200 {items: BlockEdit[]}` | 404 别人的任务 |
| **N34** | POST | `/api/block-exposures` | `{task_id, block_id, session_id, entered_at?, left_at?}` | `201 {id, created}` | 404 同上；503 写不进去 |

**`BlockEdit` 形状**：`id, task_id, block_id, before, after, text_hash, created_at`

三条口径（**别自己发明**）：

1. ⭐ **`text_hash` 由服务端算**（该块原文的 sha256）——不接受客户端传：
   否则"改的是哪一句"就成了别人说了算，这份留痕也就不再可信；
2. ⭐ **改动落库的同时把该块 `translated` 更新成 `after`**（用户改完就该一直是他的版本，
   刷新页面、下次打开阅读页都看到自己改的）；**模型那一版不丢**——它留在这一行的
   `before` 里，这正是"人改留痕"要的东西；
3. ⭐ **曝光幂等靠数据模型 §2.10 定死的唯一键** `(user_id, task_id, block_id, session_id)`：
   重复上报**不长新行**，只把 `left_at` 往后推（"这块看了更久"）；
   ⚠️ **台账一次会话只写一条**（不是每块一条）——一次精读 80 块写 80 条事件会把
   N17 台账（默认回 200 条）整个淹掉，那等于让"处理过程一屏"看不见别的事。

⚠️ **本轮只布埋点、不判"建 / 砍"**：观测期 ≥14 天且曝光块数 ≥500 之前一律"继续观测"；
引用"修改率"必须带前提——"**是在提供了编辑入口的条件下测的**"（入口本身会抬高修改率）。

---

### 2.10 记忆（M7，**5 条路由**）

> **⚠️ 这一节是"契约外的新东西"，动手前先说清它是什么。**
>
> **记忆 ≠ 台账**：台账是 `memory_events`（L0 环节流水，"几点几分做了什么"）；
> **记忆是结论**（"这个人习惯把 `chiral` 叫手性"）。两者不是一回事，**别互相替代**。
> 数据模型 §2.8 给 `memory_events` 留了 `layer = L0/L1/L2`，但**这一节没有走那条路**——
> 记忆要一条条看、一条条改、一条条删，塞进流水账的 JSON 里做不了界面（理由见 PR）。
>
> **记忆 ≠ 素材卡**：素材是"从文献里取出的证据"（有出处、有页码）；记忆是"这个人的说法与偏好"
> （没有出处，是习惯）。数据模型 §4 已写明别把素材当记忆存。
>
> ⚠️ **句级纠错记忆（D8 的第三类）不在这里**：它唯一的来源是 `block_edits`，
> 而那张表**现在 0 行**（没人点过"改译文"）。形态 §5 写死了前提——
> `观测期 ≥14 天 且 曝光块数 ≥500` 之前一律"继续观测"，**现在建就是空壳**。

| # | 方法 | 路径 | 请求 | 响应 | 错误 |
|---|---|---|---|---|---|
| **N35** | GET | `/api/memories` | `?kind? &enabled? &limit?`（默认 500 / 上限 2000） | `200 {items: MemoryItem[], counts, enabled_counts}` | 400 `kind` 不认 |
| **N36** | POST | `/api/memories` | `{kind, source, target, enabled?}` | `201 {item, created}` | 400 空 source/target 或 `kind` 不认；503 写不进去 |
| **N37** | PATCH | `/api/memories/{id}` | `{target?, enabled?}` | `200 {item}` | 404 别人的或不存在；400 两个字段都不给 / target 空；503 |
| **N38** | DELETE | `/api/memories/{id}` | — | `200 {deleted, id}` | 404 同上；503 |
| **N39** | GET | `/api/memories/resolve` | — | `200 {terms, cite, counts}` | — |

**`MemoryItem` 形状**：`id, kind, source, target, hits, enabled, created_at, updated_at`

六条口径（**别自己发明**）：

1. ⭐ **`kind` 只有两种**：`term`（术语/译名偏好：`source` = 原文里的词，`target` = 这个人习惯的译法）、
   `cite`（引用习惯：`source` **固定归一成 `default`**，`target` = 习惯的引文格式标识如 `author-year` / `numeric`）。
   ⚠️ `cite` 的 source 归一化是**故意的**——引用习惯是"一条默认格式"，不该堆出两条。
2. ⭐ **按 `(user_id, kind, source)` 幂等**：同一个人同一个词再存一次是**改**（覆盖 `target`），
   不堆第二行——否则"同一句话两个说法"当场自相矛盾。注意 `cite` 的 source 恒为 `default`，
   所以**引用习惯天然只有一条**。
3. ⭐ **改说法不许把 `hits` 清零**：`hits` 是"这条真被用上过几次"的账，不是这条记录的年龄。
   **`hits` 唯一的用处是让用户看出哪条真在起作用**——界面上**如实显示**，
   **不许当成"聪明度"吹**（那不实）。
4. ⭐ **`resolve` 只回启用的**（`enabled=false` 不注入），**取过的条目 `hits += 1`**。
   它的语义就是"要拿去用了"，所以计数在这里；调用方**别把它当普通列表接口反复调**。
   计数写失败**不影响本次注入**（不能因为记不上账就把记忆丢了）。
5. ⭐ **`counts` 用全量、`items` 才受筛选影响**：否则界面上"术语习惯 12 条"与列表里的条数
   会互相矛盾。
6. ⭐ **能改、能停用、能真删**（形态 §六"可看可删可下钻"）：
   `enabled=false` 是"先别用，但别丢"；`DELETE` 是**真删**。
   ⚠️ **记忆不是留痕**——留痕（`block_edits` / `memory_events`）不许删，
   而记忆是用户自己的偏好，**他说删就该真删掉**。
   ⚠️ **系统不许背着人改**：只有用户自己（或他明确点头的动作）能写这张表，
   **自动学习不在这条链的范围里**。

⚠️ **记忆挂在用户身上，不挂任务**（表里**没有 `task_id`**）：源文献删了，记忆还在——
它是"这个人的习惯"，不是"这篇文献的属性"。

⚠️ **注入（`_enrich()` 那一步）到这一步为止还没接**：`resolve` 已经把数据备好了，
把它喂给哪条链路要单独定（见下一条"还没做的"）。
（**2026-10-17 补记**：注入已经接了，问答与导读两条链路都会带上它，见 `app/memory.py`。）

### 2.11 个人偏好（F 卡，**2 条路由**）

> **⚠️ 这一节也是"契约外的新东西"**：`N40 / N41` 是 2026-10-17 新加的，
> 原来偏好**只活在本机 `localStorage.docwise_prefs`**，换设备就没了
> （`useReader.js` 里那句注释写的就是这件事）。
>
> **偏好 ≠ 记忆**：偏好是**界面怎么表现**（默认读法 / 默认档位 / 字号 / 动效）；
> 记忆（§2.10）是**跨文献的用法说法**（术语怎么叫、引用什么格式）。两张表、两套端点，**别合并**。

| # | 方法 | 路径 | 请求 | 响应 | 错误 |
|---|---|---|---|---|---|
| **N40** | GET | `/api/me/preferences` | — | `200 {prefs}`（**没存过回 `{}`，不是 404**） | — |
| **N41** | PUT | `/api/me/preferences` | `{prefs: {...}}` | `200 {prefs, updated_at}` | 400 非标量值 / 键太多 / 包太大 |

五条口径（**别自己发明**）：

1. ⭐ **整包覆盖（PUT 语义）**：请求里没给的键就是**不要了**。
   想改一项也得把整包发上来——前后端都照这个口径，别一边 merge 一边覆盖。
2. ⭐ **一个用户一行**（`user_prefs.user_id` unique）：有就改、没有就建，
   免得留下两行"谁的偏好算数"说不清。
3. ⭐ **值只能是 JSON 标量**（`bool / int / float / str / null`），键 1–64 字、最多 32 项、整包 ≤8KB。
   嵌套结构**直接 400**（否则"整包存 JSON"迟早变成一个能塞任意东西的口袋）。
4. ⭐ **服务端是权威，`localStorage` 是缓存**：阅读页要**同步**读偏好（等不了网络往返），
   所以缓存必须留；但**取到服务端那份就以它为准**。
   ⚠️ **一次性迁移**：服务端空、本机**真存过** → 把本机那份推上去（老用户不许被"升级清空"）。
5. ⭐ **注销账号要连偏好一起删**（`user_id` unique，留着就是一条永远对不上人的孤儿行）。

**`prefs` 这一版只认四个键**（前端只写这四个；读到不认识的值一律回落默认，不猜）：

| 键 | 取值 | 作用 |
|---|---|---|
| `defaultView` | `blocks` / `mono` / `dual` | 打开文献时的默认读法（v1 的 `pdf` 档在 v2 没有对应模式，已去掉） |
| `tier` | `fast` / `medium` | 上传卡的默认档位（精档已从界面撤下） |
| `readingSize` | `small` / `normal` / `large` | 阅读区字号缩放 |
| `reducedMotion` | `true` / `false` | "动效跟随系统" |

---

### 2.12 阶段1 新增端点（2026-12-24；视觉补读 N52，Zotero N53–N55 预留）

> ⚠️ **N 号说明**：`N46–N51` 已被既有 Agent 端点占用（见 `backend/.contract/api.json` 的 `/api/agent/*` 条目），阶段1 从 **N52** 起排，避免撞号。

| # | 方法 | 路径 | 请求 | 响应 | 状态 |
|---|---|---|---|---|---|
| **N52** | POST | `/api/tasks/{task_id}/vision-read` | `{page(1起), block_ids[]?, bbox[4]?, question, reason?}`（契约 `docs/stage1/stage1_contract.md` §4） | `200 VisionResult`；`status="unavailable"` 时 `503`（体仍为 `VisionResult`）；非本人 `404` | **已实现**（C2，默认关闭 `DOCWISE_STAGE1_VISION_READ=false`，关闭时 200 + `status="disabled"`、零外部请求） |
| N53 | GET | `/api/connectors/zotero/status` | — | `ConnectorStatus`（含 `provider: real|mock`） | **已实现**（D2，默认关闭 `DOCWISE_STAGE1_ZOTERO=false`；需登录） |
| N54 | POST | `/api/connectors/zotero/preview` | `{collection_key?, limit?}` | `ImportPreview` | **已实现**（D2，只读 GET；不写库） |
| N55 | POST | `/api/connectors/zotero/import` | `{item_keys[]}` | `ImportResult`（`persisted=false`） | **已实现**（D2，阶段1不落库；mock 显式标注） |

- `VisionResult` 字段与状态枚举见契约 §4；失败 `text=""`、中文 `error`、`evidence_status="unverified"`、不伪造视觉证据。
- 新端点必须先更新本节与 `backend/.contract/api.json`（anchors + `declared_endpoint_count`），否则契约闸会红。

---

### 2.13 WeKnora v2 · 块管理 / 视觉补读任务 / 解耦状态（W3，2026-12-25；13 条路由）

> 详细语义与错误码以 `docs/contracts/weknora-agent-v2.md` §8.3 / §9 / §15.6 / §15.7 / §15.8 / §16.2 为准；D-W3-1 交付单（`docs/weknora/D_W3_1_delivery.md`）含逐端点错误码表。
> 业务错误体统一 `{"detail": "<中文人话>", "error_code": "<code>"}`；仅所有者可见，非本人与不存在一律 404（不暴露存在性）。
> 检查顺序：认证 401 → 文档/块 404 → 开关 409（`feature_disabled` / `vision_disabled`）→ 表/列缺失 409 `not_migrated` → 校验 422 → 业务。

| # | 方法 | 路径 | 说明 |
|---|---|---|---|
| W3-1 | GET | `/api/chunks` | 块列表（`document_id` 必填；`generation/chunk_type/status/page/limit/cursor`）→ `{items,next_cursor,generation}` |
| W3-2 | GET | `/api/chunks/{chunk_key}` | 块详情（`?generation=` 可访问历史代） |
| W3-3 | GET | `/api/chunks/{chunk_key}/revisions` | 修订历史（按 revision 倒序，`?limit` 1–200） |
| W3-4 | PATCH | `/api/chunks/{chunk_key}` | 编辑块 `{text,note?,expected_revision?,reindex=true}` → `{chunk,reindex:{synced,index_state,embedding_status}}` |
| W3-5 | POST | `/api/chunks/{chunk_key}/rollback` | 回滚到更早修订 `{revision,expected_revision?}` → `{chunk,reindex}` |
| W3-6 | POST | `/api/chunks/{chunk_key}/lock` | 锁定/解锁 `{locked:bool}` → `RetrievalChunk` |
| W3-7 | POST | `/api/chunks/{chunk_key}/archive` | 软归档 → `RetrievalChunk`（status=archived） |
| W3-8 | POST | `/api/chunks/{chunk_key}/restore` | 恢复归档 → `RetrievalChunk`（status=active） |
| W3-9 | POST | `/api/vision/ingest-jobs` | 提交视觉补读任务 `{document_id,parse_artifact_id?,regions[1–20],idempotency_key?}` → 202 queued（幂等重复 200 原 job）；provider/model 固定 `zhipu`/`glm-4v-flash` |
| W3-10 | GET | `/api/vision/ingest-jobs` | 本人视觉任务列表（不受开关门控；`?document_id/status/limit/cursor`）→ `{items,next_cursor}` |
| W3-11 | GET | `/api/vision/ingest-jobs/{job_id}` | 视觉任务详情（不受开关门控；非本人/不存在 404 `job_not_found`） |
| W3-12 | POST | `/api/vision/ingest-jobs/{job_id}/cancel` | 取消 queued/running → cancelled；终态 409 `job_terminal`；不受开关门控 |
| W3-13 | GET | `/api/decouple/status` | 解耦只读状态（`contract_version`/`schema_versions`/开关生效值；无鉴权、无敏感信息） |

- 开关：`docwise_weknora_v2_enabled=false`（默认）时块管理全部 409 `feature_disabled`、视觉 POST 409 `vision_disabled`（GET/cancel 仍可读/取消既有任务）。
- 契约闸：`backend/.contract/api.json` 的 `declared_endpoint_count` 同步 90 → **103**（13 条 anchors = 12 新端点 + `/api/decouple/status`）。

---

## 3. 端点总账（**用来对进度，不许在这里算差值**）

| 分组 | 基线 | 新增 | 合计 |
|---|---|---|---|
| 健康检查 | 1 | 0 | 1 |
| 账号 | 7 | 0 | 7 |
| 管理后台 | 5 | 0 | 5 |
| 任务与理解层 | **10** | 3（N5/N7/N8 的查询参数） | 13 |
| 文件（**在 `tasks.py` 里，路径不在 `/files/` 下**） | 1 | 0 | 1 |
| 问答 | 1 | 3（N15–N17） | 4 |
| 知识库（集合/标签/智能集合） | 0 | 11（N1–N11） | 11 |
| 素材卡 | 0 | 3（N12–N14） | 3 |
| 起草 | 0 | 4（N18–N21） | 4 |
| 参考文献格式化 | 0 | 1（N31） | 1 |
| 收口检查 | 0 | 2（N22–N23） | 2 |
| 我的数据 | 0 | 5（N24–N27 + N28） | 5 |
| 个人中心 ②（会话） | 0 | 2（N29） | 2 |
| 埋点（译文改动 / 块曝光） | 0 | 3（N33 ×2 + N34） | 3 |
| 记忆（M7，**契约外的新东西**） | 0 | 5（N35–N39） | 5 |
| 个人偏好（F 卡，**契约外的新东西**） | 0 | 2（N40–N41） | 2 |
| 概览（N42）与检查历史（N43） | 0 | 2 | 2 |
| 基线响应追加字段 | **2**（N30 / N32，**都不是新端点**） | 0 | **2** |
| **合计** | **25** | **38** | **58** |

⚠️ **上表只作历史对照，别拿它当"现在有多少个端点"**：`N` 号一批批加上来之后各分组的引用会滞后，
**真实条数以契约闸的输出为准**——`backend/scripts/check_contract.py` 会打出
"锚点 N 个全部在 / 代码里共 M 个 = 声明的 M 个"。**人算就会错，所以这里不写死新数字。**

⚠️ **基线是 25 个，不是 23 个。** 这个数我手数错过两次，所以**现在由代码说话**：`25` 是
`backend/scripts/check_contract.py --print` 打出来的真实路由条数，并且已经钉进
`backend/.contract/api.json` 的 `declared_endpoint_count`——**以后这个数不对，CI 会红**。
（第一版按分组估算写 23，漏了 `/api/tasks/{id}/files/{kind}`；第二版按装饰器数出 24；
真实是 25。**手数三次错三次，这就是要上机器闸的理由。**）

⚠️ **N8 是"给基线端点加参数"、N30 是"给基线响应加字段"——两者都不是新端点**，上表按"受影响的端点"计，**别把它们与 N5/N7 相加去凑总数**（**人算就会错**，所以这里只列行数，不出现跨栏相加的数字）。
**新增端点号从 N1 一路排到 N45**（其中 **N8 是加参数、N30/N32 是改基线响应**，这三处不是新端点；
**N33 是两条路由共用一个号**，与 N17/N29 同一写法）。**N 号一旦发布不许复用**——取消了就在本表标注"已取消"，号留着。

⚠️ **N35–N39 是"契约外的新东西"**：它不属于当初冻死的四批范围，是 M7 记忆落地时**新开的**。
按本文件 §5 的规矩，**新端点必须先写进这里与 `.contract/api.json`，代码里才允许出现**——
契约闸（`test_no_undeclared_routes`）会让"偷偷加端点"直接红。

---

## 3.5 ⭐ 机器闸：契约与代码的一致性检查（**2026-10-14 新增**）

**人读的契约会漂移，机器不会。** 所以本契约在 `backend/` 下配了一份机器可读清单：

| 文件 | 作用 |
|---|---|
| `backend/.contract/api.json` | **anchors**（冻死的路由，一个个手写）+ `declared_endpoint_count` + `expected_new` |
| `backend/scripts/check_contract.py` | 比对清单与代码；`--print` 打真实路由、`--print-all` 连非 /api 的一起打（排查用） |
| `backend/tests/test_contract.py` | 把它挂进 `pytest`，这样 CI 不用另加 step 也能守 |

```bash
cd backend
python scripts/check_contract.py     # 通过 → 0；不一致 → 1
```

**它守三件事（三种漂移各一条）**：

1. **锚点删了/改名了/换方法了** → 红（契约不允许悄悄改）；
2. **代码里冒出契约没声明的路由** → 红（新端点必须先写进契约，前端才有得对）；
3. **端点总数对不上声明** → 红（⚠️ **这条是故意冗余的**：上面两条只比对"声明过的"，
   新增端点如果不写进清单，前两条会**静默通过**——没人声明它，自然既不缺也不多余）。

**加端点的正确动作**：先改本契约 → 改 `api.json` 的 `anchors` 与 `declared_endpoint_count` → 再写代码。

---

## 4. 前端 mock 约定（**契约先行靠它**）

前端在后端实现之前就能写，靠的是一个**单文件 mock**：`frontend/src/mock/contract.js`

```js
// 只 mock 新增的 N1–N29 与 N30 追加的字段；基线 23 个已经能用真的
export function mockFetch(path, options) { /* 返回 {status, body} */ }
```
- **开关**：`localStorage.docwise_mock === '1'` 时 `apiUrl()` 出的请求走 mock；**默认关闭**。
- **mock 必须与本文档的响应形状逐字段一致**——**mock 写错 = 契约失效**。所以 **mock 由写契约的人（R-契约）维护，不由使用方各自改**。

---

## 5. 改这份文件的规矩

1. **加字段**：直接加 + 在本文档标注日期。**前端必须已经能容忍未知字段**（所以不会坏）。
2. **改字段名 / 改语义 / 删字段**：**开 PR 说明理由 + 同步 `docs/ARCHITECTURE.md` + 通知所有人**——这是会打断别人分支的改动。
3. **实现与本文档不一致时**：**以文档为准改代码**；如果确实是文档错了，**先改文档再改代码**（同一条 PR 里都行），别让两边长期不一致。
