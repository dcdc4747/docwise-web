# 阶段0 · 0.7 MCP / Zotero 可行性 PoC 报告

- 支线：阶段0 支线 C（0.7 MCP / Zotero PoC，只做 PoC，不接生产、不改生产代码/文档/脚本）
- 仓库：`docwise-web`（本地仓库），基线提交 `011d198`（`stage0-baseline`）
- 执行日期：2026-12-24
- 结论先行：
  1. **MCP 包装现有 ToolSpec 可行，且不需要改 `contracts.py / registry.py / runtime.py / routers`**。真正跑通：官方 MCP Python SDK `mcp==2.4.1` + stdio 客户端，调用真实只读 `ToolSpec` handler（只读数据库副本），`list_tools` / `call_tool` 均成功。
  2. **适配层选型很关键**：`MCPServer`（mcp 2.x 对 FastMCP 的改名）公开 API 由函数签名反推 schema，会丢 `additionalProperties: false` 并给可选参数加 `default: null`，导致**未知参数被静默放行**；改用低层 `Server` 的 `on_list_tools/on_call_tool` 直接透传 `ToolSpec.parameters` 可做到 **schema 1:1（0 diff）**，参数校验也严格。**建议阶段1采用低层透传方案**。
  3. **Zotero 只读导入路径可行但未做真实连接**：本机没有 `zotero.sqlite`、没有 Zotero 桌面端、环境变量无 `ZOTERO_* / PYZOTERO_*` 键。仅完成离线模拟（`pyzotero==1.18.0` + `httpx2.MockTransport` 3 次 GET、合成 SQLite 只读查询且写操作被拒），真实用户库连接数 = **0**，需用户授权后再验证。
  4. 建议阶段1：先落 **MCP 只读适配层（低层 Server 精确 schema + stdio + 白名单 + 服务端注入用户身份）**；Zotero 另起只读导入 spike，优先走本机 Zotero local API（需用户装有 Zotero 并显式开启），Web API Key 作为备选。

---

## 1. 实际读取的文件清单（只读）

生产代码/文档（未修改）：

| 文件 | 用途 |
|---|---|
| `docs/stage0/01_repo_baseline.md` §7 | Agent 体系现状（18 Pack/32 Tool/2 Scene、无 MCP） |
| `backend/app/agent/contracts.py` | `ToolContext / ToolResult / ToolSpec / Pack / Scene` 定义（`ToolSpec.parameters` 为 JSON Schema） |
| `backend/app/agent/registry.py` | `packs()/scenes()/tools_of()` 发现与白名单机制 |
| `backend/app/agent/runtime.py`（1-199 行） | `_to_tool`：ToolSpec → pydantic-ai Tool；同步 handler 丢线程池；`max_result_chars` 截断；`SessionLocal` 每次新建 |
| `backend/app/agent/scenes/read_ask.py` | 读懂场景的 pack 白名单与系统提示（只读工具语义） |
| `backend/app/agent/packs/library.py` | **PoC 选用的两个只读 ToolSpec：`search_library`、`read_blocks`** |
| `backend/app/agent/packs/tasks.py` | 备选只读工具（`list_tasks` / `get_understanding`），未纳入 PoC |
| `backend/app/agent/packs/terms.py` | 备选只读工具（`search_terms`），未纳入 PoC |
| `backend/app/agent/packs/_budget.py` | `read_blocks` 依赖的进程内 `ReadBudget` 缓存（发现跨调用影响） |
| `backend/app/agent/packs/biblio.py`（前 40 行） | 确认其它 pack 会 import fastapi，故 PoC 不走 registry 全量扫描 |
| `backend/app/services/search.py` | `search_blocks`（FTS5 trigram + 短 CJK LIKE）、`blocks_of` 的只读查询与用户归属过滤 |
| `backend/app/db.py` | `SessionLocal`、SQLite WAL PRAGMA |
| `backend/app/config.py`（前 80 行） | `DATABASE_URL` 配置与默认生产库路径 |
| `backend/pyproject.toml` | 生产依赖版本基线（pydantic-ai-slim 2.57.*、SQLAlchemy>=2.0） |

依赖源码（安装后只读检查，帮助确认 API 行为）：

- `mcp==2.4.1`：`mcp/server/mcpserver/server.py`、`tools/base.py`、`tools/tool_manager.py`（FastMCP 已改名 `MCPServer`；`add_tool` 走 `Tool.from_function` 反推 schema）
- `pyzotero==1.18.0`：`_client.py`、`_decorators.py`、`_helpers.py`、`mcp_server.py`（自带 15 个工具的 MCP server，需 `PYZOTERO_LOCAL_API_KEY` 等本地授权）

只读环境检查（未改动）：

- 常见 Zotero 库路径：`%USERPROFILE%/Zotero/zotero.sqlite`、`Documents/Zotero`、`%APPDATA%/Zotero`、`%LOCALAPPDATA%/Zotero`、`~/.zotero/zotero/zotero.sqlite` → 均不存在。
- `where zotero`、`C:/Program Files/Zotero`、`C:/Program Files (x86)/Zotero` → 均未发现。
- 环境变量名检查：`ZOTERO_API_KEY / ZOTERO_LIBRARY_ID / ZOTERO_LIBRARY_TYPE / ZOTERO_LOCAL / PYZOTERO_LOCAL_API_KEY / PYZOTERO_LOCAL_SERVER_ID` 全部未设置（只记录键名，不读取/不输出值）。

---

## 2. 独立 venv 与安装包

- 位置：`experiments/stage0/07_mcp/.venv`（未安装到 `backend/.venv` 或 `experiments/stage0/.venv`）
- Python：3.13.14（独立 venv 环境，不写本机用户名/路径）
- pip：升级到 26.3.1
- 冻结清单：`experiments/stage0/07_mcp/requirements-freeze.txt`（40 行）

关键包（实际安装版本）：

| 包 | 版本 | 备注 |
|---|---|---|
| `mcp` | 2.4.1 | MIT；**2.x 中 `mcp.server.fastmcp` 已改名 `MCPServer`**，旧 import 直接抛迁移提示 |
| `mcp-types` | 2.4.1 | MIT |
| `pyzotero` | 1.18.0 | License-Expression: `BlueOak-1.0.0`；依赖 `httpx2`、`feedparser`、`bibtexparser`、`pylatexenc`、`cryptography`、`truststore`、`pywin32` 等 |
| `httpx2` | 2.18.2 | BSD（pyzotero 1.18 与 pydantic-ai 均用 httpx2 生态，非经典 httpx） |
| `pydantic` | 2.14.4 | MIT（生产 `.venv` 为 2.14.1，小版本差异） |
| `SQLAlchemy` | 2.1.10 | MIT（生产 `.venv` 为 2.0.51，跨 minor 差异，仅 PoC 使用） |
| `pydantic-settings` | 2.16.4 | PoC 为导入 `app.config` |
| `jsonschema` | 4.26.0 | 作为 mcp 传递依赖安装，低层适配器用于按 `ToolSpec.parameters` 校验 |

> 未做全量传递依赖许可证审计；上表为直接依赖的 metadata。阶段1若把 `pyzotero` 引入后端/随产品分发，需要确认 BlueOak-1.0.0 及传递依赖合规；`mcp` 为 MIT。

---

## 3. 实际运行命令

```bash
# 1) 建独立 venv（在 experiments/stage0/07_mcp 下）
python -m venv .venv
.venv/Scripts/python.exe -m pip install --upgrade pip
.venv/Scripts/python.exe -m pip install mcp pyzotero "sqlalchemy>=2.0" "pydantic-settings>=2.6"
.venv/Scripts/python.exe -m pip freeze > requirements-freeze.txt

# 2) MCP ToolSpec -> MCP PoC（共跑 2 次，含一次补充探测）
cd experiments/stage0/07_mcp
PYTHONUTF8=1 .venv/Scripts/python.exe run_mcp_poc.py

# 3) Zotero 只读 PoC（成功跑 2 次；另 1 次因 fixture JSON 笔误在发起网络前失败，已修复重跑）
PYTHONUTF8=1 .venv/Scripts/python.exe zotero_readonly_poc.py

# 4) 只读查看生产库分布（sqlite3 mode=ro）与生产库 sha256 前后核对
```

未调用 DeepSeek 或任何付费 LLM/API；未写生产代码/文档/脚本；未执行 `git add/commit/push`。

---

## 4. PoC 代码与证据位置

| 路径（均在 `experiments/stage0/07_mcp/`） | 内容 |
|---|---|
| `mcp_toolspec_server.py` | 只读白名单 `search_library` / `read_blocks`；变体 A `build_mcpserver()`；变体 B `build_lowlevel_server()`；`invoke_spec()` 序列化 `ToolResult` + 截断；stdio 服务入口 |
| `run_mcp_poc.py` | 只读复制 DB 副本、基线 handler 调用、schema diff、MCPServer 参数校验探测、A/B 两套 stdio 客户端真实 `list_tools`/`call_tool`、生产库哈希核对 |
| `zotero_readonly_poc.py` | 本机 Zotero 探测、localhost API 尝试、1 次无 Key 外部探测、合成 SQLite 只读查询、pyzotero 离线 MockTransport 流程、pyzotero 内置 MCP 静态检查 |
| `fixtures/zotero_sample_fixture.json` | **合成样本**（明确标注 `_poc_note: SYNTHETIC FIXTURE`，非真实用户数据；library id 用 `poc-user-0001`） |
| `results/mcp_poc_result.json` | MCP PoC 总结果（样本、原始 ToolSpec、schema diff、基线输出、调用量、DB 未改动证明） |
| `results/mcp_list_tools.json` / `mcp_list_tools_mcpserver.json` / `mcp_list_tools_lowlevel_expected.json` | list_tools 输出 |
| `results/mcp_stdio_mcpserver.json` / `mcp_stdio_lowlevel.json` | 两种 stdio 服务完整会话结果 |
| `results/mcp_call_{mcpserver,lowlevel}_{search_library,read_blocks,invalid_limit,extra_arg}.json` | 8 次 stdio 工具调用结果（成功/错误面） |
| `results/mcp_inprocess_probes.json` | MCPServer 进程内 7 个参数校验探测 |
| `results/zotero_poc_result.json` | Zotero PoC 总结果（环境、真实探测、离线模拟、合成 SQLite、静态检查、调用量） |
| `requirements-freeze.txt` / `.gitignore` | 依赖冻结；`.gitignore` 排除 `.venv/`、`__pycache__` |
| `docs/stage0/07_mcp_zotero_poc_report.md` | 本报告 |

> `.venv` 约 105 MB，已用 `07_mcp/.gitignore` 排除，不应提交；`results/` 均为小 JSON（最大 `mcp_poc_result.json` 约 27 KB），无 Key、无大文件。

---

## 5. MCP PoC：结果、证据与问题

### 5.1 选用的两个真实只读 ToolSpec

| ToolSpec | 代码位置 | 只读依据 | PoC 样本参数 |
|---|---|---|---|
| `search_library` | `backend/app/agent/packs/library.py:80-100`（handler `_search_library`，`library.py:20`） | 只调 `search_service.search_blocks`（SELECT，按 `ctx.user_id` 收口） | `{"query": "生成式人工智能", "limit": 3}` |
| `read_blocks` | `backend/app/agent/packs/library.py:101-121`（handler `_read_blocks`，`library.py:37`） | 只调 `search_service.blocks_of`（SELECT + 归属校验） | `{"task_id": 28, "block_ids": ["p0_b1", "p0_b2"]}` |

数据安全处理：生产库 `backend/data/docwise.db` 仅以 `mode=ro` 只读连接做 SQLite backup 到系统临时目录副本；PoC 全部在副本上执行，结束后删除副本。生产库 sha256 前后均为 `201757fb23a6b48a65daa1f7b20b455e1f715046cf3521e3629db5697d3313ab`，size/mtime 也一致（见 `results/mcp_poc_result.json` 的 `production_db_untouched`）。

### 5.2 真实调用结果

**基线（直接调用 ToolSpec.handler）**：

- `search_library` 返回 3 条真实命中（`task_id=38, <样例文档>, p0_b2/p2_b37/p5_b3`），`note="只显示前 3 条，可能还有更多"`。
- `read_blocks` 返回 `task_id=28` 的 `p0_b1`、`p0_b2` 原文段落。

**stdio MCP 客户端**（官方 `mcp.ClientSession` + `stdio_client`，服务为独立子进程）：

| 模式 | list_tools | 成功调用 | 失败面 |
|---|---|---|---|
| A：`MCPServer` 公开 API | 2 个工具，`inputSchema` 有 diff（见 5.3），`annotations.readOnlyHint=true` | `search_library`、`read_blocks` 均 `isError=false`，返回与基线一致的 JSON 文本（377 / 223 字符） | `limit=99` → `isError=true`（pydantic 校验错误）；**`bogus` 多余参数被静默接受**（ok=true） |
| B：低层 `Server` 透传 schema | 2 个工具，`inputSchema` 与 `ToolSpec.parameters` **完全相等（0 diff）**，description/annotations 一致 | 同上，结果文本与 A 一致 | `limit=99` → `isError=true`：`参数校验失败：99 is greater than the maximum of 10`；`bogus` → `isError=true`：`参数校验失败：Additional properties are not allowed ('bogus' was unexpected)` |

**进程内 MCPServer 探测（7 次）**：缺必填 `query`、`limit=99`、`limit="abc"`、未知工具名均抛 `ToolError`；多余参数 `bogus=123` 返回正常结果（被忽略）。→ 根因就是推导 schema 丢失 `additionalProperties: false` 且 pydantic 默认忽略额外字段。

### 5.3 Schema 一致性（原始 `ToolSpec.parameters` vs MCP `inputSchema`）

- **`search_library`（MCPServer 自动推导，4 条 diff）**：
  1. `limit` 多出 `"default": null`；
  2. `task_id` 多出 `"default": null`；
  3. `additionalProperties` 从 `false` 变为缺失（记录为 mismatch + top_level_missing 两条）。
  - `type/description/minimum/maximum/required` 均一致；`outputSchema` 已通过 `structured_output=False` 关闭。
- **`read_blocks`（MCPServer 自动推导，3 条 diff）**：`block_ids` 多 `"default": null`；`additionalProperties: false` 丢失（两条记录）。
- **低层 `Server` 透传**：两个工具均 `equal=true`、0 diff（`schema_compare.*.lowlevel_exact.equal = true`，`mcp_stdio_lowlevel.json` 中 `inputSchema == spec.parameters`）。

### 5.4 MCP 遇到的问题/风险（实测）

1. **mcp 2.x API 迁移**：`from mcp.server.fastmcp import FastMCP` 直接报错，提示已改名 `MCPServer`（`mcp.server.mcpserver`）。若文档/示例写 FastMCP，需固定 `mcp<2` 或按 2.x 写法。PoC 使用 2.4.1 实测 API。
2. **自动 schema 保真度不足**：`MCPServer.add_tool` 只能传函数，无法直接传 `Tool`/JSON Schema；导致上述 diff 与“未知参数静默忽略”。低层 `Server(on_list_tools=..., on_call_tool=...)` + `jsonschema` 校验可 1:1，但需自己写参数校验和错误映射（PoC 已给出可运行样板）。
3. **异步/同步**：`ToolSpec.handler` 同步且内部用 SQLAlchemy Session；低层回调里用 `asyncio.to_thread(invoke_spec, ...)` 执行，每次新建 `SessionLocal`，避免阻塞事件循环与跨线程 Session。`MCPServer` 对同步函数自动处理，但 PoC 仍通过 `invoke_spec` 新建 Session。
4. **身份与权限层缺失（必须阶段1解决）**：PoC 的 `user_id=1` 来自服务端进程环境变量 `DOCWISE_POC_USER_ID`，不从 MCP 参数接收；`scope` 同样来自服务端配置。**生产必须从已认证会话/令牌取用户**；stdio 单用户可绑定本机配置，远程 HTTP 必须加认证。工具可见性靠适配器硬编码只读白名单（`ALLOWED_READONLY_TOOLS`），`readOnlyHint` 只是提示、不是强制。
5. **结果协议差异**：runtime 只把 `data`（截断后 `str(data)`）回给模型；PoC 为保留信息返回 `{data, note, summary}` JSON 并在 `max_result_chars` 截断。阶段1需定稿 MCP 侧返回结构（是否保留 note/summary、截断是否保持 JSON 完整）。
6. **进程内 `ReadBudget` 跨调用串扰（实测）**：同一进程先直接调用 `read_blocks`，第二次再读同段落到 `data=[], note="这次要读的段都已经读过了…"`（`_budget.py` 按 `(user_id, kind, task_id, draft_id)` 缓存 10 分钟，不区分 MCP 会话）。长驻 MCP 进程若服务多个会话，会把“上一次会话读过的段落”算进预算；阶段1需按 MCP session/conversation 隔离或显式重置。单独 stdio 子进程（每次会话新进程）未触发该问题。
7. **测试环境/依赖差异**：PoC venv 用 SQLAlchemy 2.1.10 / pydantic 2.14.4，生产为 2.0.51 / 2.14.1；脚本 import 的是真实 `app.agent.packs.library`、`app.services.search`、`app.models`，但完整后端未在 PoC venv 启动（缺 fastapi 等，未装，避免扩大依赖）。阶段1需在真实后端依赖组合下复测。

---

## 6. Zotero 只读导入 PoC：结果与证据

### 6.1 真实 vs 模拟划分（明确声明）

| 项目 | 性质 | 结果 |
|---|---|---|
| 本机 `zotero.sqlite` / Zotero 桌面端检测 | 真实检测 | **未发现**；`any_local_db_found=false`，未安装 Zotero |
| 环境变量 `ZOTERO_* / PYZOTERO_*` | 真实检测（只看键名） | 全部未设置；无任何 Key |
| 本机 Zotero local API `GET http://127.0.0.1:23119/api/users/0/items` | 真实本地连接尝试 | `ConnectError [WinError 10061] 目标计算机积极拒绝`（预期，无 Zotero 运行） |
| 外部 `GET https://api.zotero.org/users/0/items?limit=1&format=json&locale=en-US` | **真实外网**，未带 Key | HTTP **400 Invalid user ID**（`pyzotero.errors.UnsupportedParamsError` 包装）；验证网络可达与未授权错误形态 |
| `pyzotero` 只读方法 `items()/collections()/children()` | **离线模拟**：`httpx2.MockTransport` + 合成 JSON | 3 次 GET（URL 见下），全部解析成功：2 items、1 collection、1 attachment child；无 Authorization 头 |
| SQLite 只读导入 SQL | **离线模拟**：临时合成 `zotero.sqlite`（最小 schema 子集） | 2 条文献、3 条作者、1 集合 2 关联、1 附件；`mode=ro + query_only=ON` 下写操作被拒：`attempt to write a readonly database` |
| 真实用户 Zotero 库 | 未连接 | **`real_zotero_library_connections = 0`**；结果文件顶部有免责声明，不冒充真实库 |

离线 MockTransport 记录到的请求（均为 `GET`、无鉴权头）：

- `https://api.zotero.org/users/poc-user-0001/items`
- `https://api.zotero.org/users/poc-user-0001/collections`
- `https://api.zotero.org/users/poc-user-0001/items/ABCD1234/children`

### 6.2 读取范围与输出

- 文献元数据：`key/itemType/title/creators/date/publicationTitle/volume/issue/pages/DOI/url/abstractNote/tags/collections/dateAdded/dateModified`（fixture 字段；真实库还包含更多字段）。
- 集合：`key/name/numItems/parentCollection`。
- 子项/附件：`key/itemType/title/contentType/linkMode/filename/parentItem`。
- SQLite 路径说明：合成库仅建了 `items/itemTypes/fields/itemData/itemDataValues/creators/itemCreators/creatorTypes/collections/collectionItems/itemAttachments/deletedItems` 最小子集；**不是真实 Zotero schema 的完整版本**，附件 `linkMode` 真实库为整数枚举（0=imported_file 等），合成 SQL 已按此建模并输出整数。真实库还涉及 `itemNotes`、`itemAnnotations`、`tags/itemTags`、`deletedItems`、全文/附件物理文件路径（storage）等，未验证。

### 6.3 额外发现：pyzotero 1.18.0 自带 MCP server

静态检查 `pyzotero/mcp_server.py`（未启动、未调用）发现内置 `MCPServer("zotero")`，暴露 15 个工具：`search, get_item, get_children, list_collections, list_tags, get_fulltext, get_notes, get_annotations, export_bibtex, find_duplicates, find_by_citation_key, find_related, get_citations, get_references, search_semantic_scholar`。它通过本机 Zotero local API 访问，读不需要 Key，写需要 `PYZOTERO_LOCAL_API_KEY`（由 `authorize_local` 写入本机授权文件/环境变量）；静态文本中存在写方法调用迹象（`has_write_calls_static_hint=true`），且部分工具会访问 Semantic Scholar 外部服务。**启示**：阶段1可评估“直接复用/封装 pyzotero 自带 MCP”还是“自研只读适配器”；若复用必须做工具白名单、禁用写工具与外部 Semantic Scholar 调用，并核实其鉴权/隐私行为。

### 6.4 Zotero 导入的授权、隐私与失败点

- **本地 SQLite 直读**：无需 API Key，但需用户本机存在 `zotero.sqlite`，且 Zotero 运行时库可能被锁/WAL 写入；必须 `mode=ro`、只读副本或 `immutable` 方式；schema 随 Zotero 版本变化，需按版本做兼容与只读校验；附件全文不在 SQLite 内（只有 storage 路径），需用户授权读取附件目录。
- **Local API（pyzotero `local=True`，`127.0.0.1:23119/api`）**：需 Zotero 桌面端 7+ 运行并开启本地 API（“Allow other applications on this computer to communicate with Zotero”）；读操作不需要 Key，写操作需 `authorize_local` 生成 `PYZOTERO_LOCAL_API_KEY`；数据不出本机（`trust_env=False`，不走代理）。需用户明确开启与授权，PoC 无法在本机验证（未安装）。
- **Web API（`https://api.zotero.org`）**：私有用户库必须提供用户的 Zotero API Key（只读权限即可）；Key 需用户自行在 zotero.org/settings/keys 创建，**不得落日志/进 git**；请求带 `Authorization: Bearer <key>` 到 Zotero 服务器；受 API 限流（429，pyzotero 自带 backoff），大批量条目需分页/增量 `since`；本 PoC 仅做 1 次无 Key 探测，未验证带 Key 行为。
- **隐私/数据范围**：只应读取用户明确勾选的库/集合/条目；默认只取元数据（题名/作者/年份/DOI/集合/附件元信息），不默认下载附件全文、笔记、批注；写入 DocWise 本地库前需明确“导入”动作与去重键（建议 DOI + Zotero item key）。
- **失败点**：Zotero 未运行/local API 未开启（已实测连接拒绝）；无 Key 访问私有库（应返回 403/401，未实测带 Key）；条目字段类型多样（`itemType` 不同字段集合不同）；附件链接模式多样（imported_file / linked_file / linked_url）；中文作者/机构作者（`fieldMode=1` 单字段名）；大于 100 条分页；API 版本/字段变更。

---

## 7. 调用量与资源记录（不含任何密钥）

| 类别 | 次数/说明 |
|---|---|
| 依赖安装（PyPI） | 2 次 pip 网络访问：`pip install --upgrade pip`（1 次）+ `pip install mcp pyzotero "sqlalchemy>=2.0" "pydantic-settings>=2.6"`（1 次，冻结清单共 40 条包记录）。仅包下载，无付费 API。 |
| MCP PoC 本地运行 | 成功运行 2 次（最终证据为第 2 次）。最终运行计数：直接 handler 3 次、进程内 MCP 调用 7 次、stdio 会话 2 个、stdio `list_tools` 2 次、stdio `call_tool` 8 次（4 成功 + 4 错误面）、外部网络 0、LLM 0。两次累计：直接 handler 5、进程内 14、stdio 会话 4、list_tools 4、call_tool 12。 |
| Zotero PoC 本地/网络 | 成功运行 2 次（另 1 次因 fixture 笔误在本地 JSON 解析失败，0 网络）。最终证据运行：本机 local API 尝试 1 次（拒绝）、外部无 Key GET 1 次（400）、MockTransport 离线请求 3 次（不算真实网络）、合成 SQLite 写入尝试 1 次（被拒）。两次成功运行累计：**外部 api.zotero.org 请求 2 次**（均 `GET /users/0/items?limit=1...`，均 400），本机 localhost 尝试 2 次（均拒绝），**带 API Key 的真实 Zotero 请求 0 次**，真实用户库连接 0 次。 |
| LLM/DeepSeek | 0 次；无 token 消耗 |
| 失败案例 | ① mcp 2.x 中 `mcp.server.fastmcp` 已移除（改 `MCPServer`）；② MCPServer 自动推导 schema 丢 `additionalProperties:false` 且静默接受多余参数；③ 进程内 `ReadBudget` 使第二次同段读取被拦；④ Zotero local API 连接被拒（本机无 Zotero）；⑤ 无 Key 的 Zotero API 探测返回 400 Invalid user ID（预期，非真实库）；⑥ fixture JSON 曾因手工替换 library id 引号导致解析失败，修复后未复发（不影响最终证据）。 |

---

## 8. 未核实事项与风险

1. **未连接任何真实用户 Zotero 库**：未验证真实 `zotero.sqlite` 版本/表结构、真实 local API 行为、真实 Web API Key 权限（只读 Key）与限流分页；也未验证附件全文读取（PDF 路径/下载）。
2. **未在真实后端依赖环境中运行**：PoC venv 与 `backend/.venv` 的 SQLAlchemy / pydantic 小版本不同；未装 fastapi 等，未跑后端测试；未验证与 `pydantic-ai` runtime 同进程或并存的兼容性（MCP 作为独立进程/适配层时无直接冲突，但依赖共存需确认）。
3. **未验证远程传输与认证**：只测 stdio 本地单用户；未测 streamable HTTP/SSE、OAuth/令牌、多用户隔离、工具可见性按用户/场景（Scene.packs 白名单）动态下发、审计日志、速率限制。PoC 的 `user_id=1` 是写死配置，**绝不可直接用于生产**。
4. **未验证其他 MCP 客户端**：只用官方 `mcp` 2.4.1 Python 客户端做了 `initialize/list_tools/call_tool`；未测 Claude Desktop/Cursor 等客户端；未测 `mcp<2` 旧 FastMCP 兼容路径。
5. **Zotero 数据合规/隐私**：未评估用户授权 UI、数据最小化策略、第三方依赖许可（pyzotero BlueOak-1.0.0 及传递依赖）法务口径；未评估写回（本 PoC 明确不写）。
6. **工具白名单与只读性**：PoC 靠硬编码两个工具；阶段1若从 `registry` 动态发现工具，必须过滤掉写工具（如 `memory_write`、`format` 等），并检查所有工具 handler 是否真的只读；`readOnlyHint` 仅提示，不能作为安全边界。
7. **输出截断**：PoC 截断整段 JSON 文本，可能产生不完整 JSON；生产需改为结构化截断/明确 `truncated` 标记（与 runtime 的截断口径对齐需产品确认）。
8. **文件名/路径安全**：`MCPServer` 自动 schema 不能保证 `additionalProperties:false`；低层方案需继续处理 `pattern`/`maxLength` 等约束和错误信息脱敏（不要把内部异常/SQL 细节暴露给远端客户端）。

---

## 9. 阶段1建议

**推荐顺序：先做 MCP 只读适配层，再做 Zotero 导入 spike；两者解耦。**

1. **第一步（最高优先级，1-2 天可落地）**：新增独立 MCP 适配模块（不碰 `contracts/registry/runtime/routers`）：
   - 用低层 `mcp.server.lowlevel.Server` + `on_list_tools/on_call_tool`，`input_schema=spec.parameters`（已证 0 diff），用 `jsonschema` 按原 schema 校验参数（拒绝未知字段/越界/错误类型）；
   - 只读工具白名单显式列出（从已实测的 `search_library`、`read_blocks` 开始，再评估 `list_tasks`，禁止写工具）；
   - 用户身份与 `scope` 由服务端启动配置/认证会话注入，工具参数不接受 `user_id`；stdio 单用户模式先跑通，远程 HTTP 认证后置；
   - `ToolResult` 输出结构定稿（建议 `{data, note, summary, truncated}`，截断不破坏 JSON）；
   - 处理 `ReadBudget` 跨会话串扰：按 MCP session/会话 id 隔离，或只读 MCP 通道不复用对话预算；
   - 依赖：`mcp`（MIT）固定版本并记录；不需要引入 `fastmcp` 旧包；如用 FastMCP 写法需 pin `mcp<2`，但更推荐 2.x 低层。
2. **第二步（Zotero 只读 spike，需用户在场/授权）**：
   - 首选 **本机 Zotero local API**（用户安装 Zotero 桌面端并开启“允许本机其他应用通信”；`Zotero(library_id="0", library_type="user", local=True)` 只读方法），数据不出本机、无需 Web API Key；若不可行再走 **Web API 只读 Key**（用户自行创建只读 Key，存服务端加密配置，不落日志）；
   - 只读取元数据 + 集合 + 附件元信息，不默认下载全文/笔记/批注；先做“预览导入列表 → 用户确认 → 写入 DocWise 本地库”的只读导入流程，去重键建议 `DOI + zotero_item_key`；
   - 不要直接暴露 pyzotero 自带的 15 工具 MCP server（含写方法/外部 Semantic Scholar），如复用需白名单裁剪与安全审查；
   - 真实库验证项：Zotero 常见版本 schema、分页（>100 条）、429 限流、附件多种 linkMode、机构作者、中文编码。
3. **准入阶段1的结论**：**建议进入阶段1**（MCP 适配层可行性已被实测证明；Zotero 只读路径结构可行但需真实用户库/授权后补验证）。若阶段1必须依赖真实 Zotero 数据，请先安排一次带用户授权的本机 Zotero local API 联调，再决定是否把 Zotero 纳入阶段1交付范围。
