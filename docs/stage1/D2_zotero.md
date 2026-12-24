# D2 · Zotero 只读连接器交付说明（无授权条件下的阶段性交付）

- 分支 / worktree：`stage1/d2-zotero` / `.stage1_worktrees/d2-zotero`（基线 `e671667`，契约 v1.1）
- 开关：`DOCWISE_STAGE1_ZOTERO`（默认 `false`）、`DOCWISE_STAGE1_ZOTERO_MODE`（`local_api` 默认 / `web_api`）
- 凭据（A 预置，只读使用、不打印值）：`settings.zotero_api_key` / `zotero_library_id` / `zotero_library_type` / `zotero_local`
- 结论：**本机没有 Zotero 桌面端 / 本地库 / API Key，真实用户库连接数 = 0**；已交付只读连接器接口、配置校验、明确状态枚举（`disabled / not_configured / unauthorized / unavailable / mock / ok` + `provider: real|mock`）、显式 mock 适配器、只读策略、错误处理与路由（N47–N49，注册由 A 做）、契约测试；真实库验收清单见 §6。**未把 mock 计入真实成功率，未编造真实库检索结果，未声称真实连接完成。**

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `backend/app/connectors/__init__.py` | 包导出 |
| `backend/app/connectors/zotero.py` | `ZoteroConnector`（真实只读：local API / Web API 只读 Key）、`ConnectorStatus` / `ZoteroItem` / `ZoteroPage` / `ImportPreview` / `ImportResult`、`create_connector`、进程内去重记忆 |
| `backend/app/connectors/zotero_mock.py` | `MockZoteroConnector`：显式 `provider="mock"` / `state="mock"`，合成样本（每条 `source.mock=true`） |
| `backend/app/routers/connectors.py` | 预留端点 N47 `GET /api/connectors/zotero/status`、N48 `POST /api/connectors/zotero/preview`、N49 `POST /api/connectors/zotero/import`（**未在 `main.py` 注册**，由 A 注册并更新 `api.json`） |
| `backend/tests/test_zotero_connector.py` | 21 个用例：状态枚举、真实 provider（`httpx.MockTransport`）、只读 GET、错误映射、去重、mock 区分、路由形状与登录要求 |
| `docs/stage1/D2_zotero.md` | 本说明 |

未改动：`config.py`、`main.py`、`models.py`、`db.py`、`docs/contracts/*`、`backend/.contract/api.json`、`frontend/**`、`engine/**`、其他组文件、受保护改动。

## 2. 接口（契约 §7.1）

```python
class ZoteroConnector:
    def status(self) -> ConnectorStatus
    def list_items(self, *, limit: int = 100, cursor: str | None = None) -> ZoteroPage
    def search_metadata(self, query: str, *, limit: int = 50) -> ZoteroPage
    def preview_import(self, *, collection_key: str | None = None, limit: int = 50) -> ImportPreview
    def import_items(self, *, item_keys: list[str]) -> ImportResult
```

- `ConnectorStatus`：`{state, provider, mode, configured, library_id, last_error}`。
  - `state ∈ {disabled, not_configured, unauthorized, unavailable, mock, ok}`；`provider ∈ {real, mock}`。
  - 关闭 → `disabled`；`local_api` 未设 `ZOTERO_LOCAL=true` → `not_configured`；`web_api` 缺 Key/库 ID → `not_configured`；401/403 → `unauthorized`；未运行/超时/429/5xx/坏 JSON/未知模式 → `unavailable`（中文原因，**不含 Key/请求头**）。
- `ZoteroItem`：`key/item_type/title/creators/date/doi/url/publication_title/abstract_note/tags/collections/date_added/date_modified/attachments/dedupe_key/source`；`source = {provider, mode, library_id, item_key, retrieved_at}`（来源追踪）。
- 只读：真实适配器**只发 HTTP GET**（测试断言全部请求 `method=="GET"`、本地模式无 `Authorization` 头、Web 模式 `Bearer` 头且不出现在状态/错误文本）；不写 Zotero、不下载附件全文/笔记/批注；只取元数据 + 集合 + 附件元信息；列表过滤附件/笔记/批注条目。
- 去重键：`doi:<小写 DOI>`，无 DOI 用 `zotero:<item_key>`（契约 §7.1）。
- 导入流程：`preview_import`（只读预览）→ 用户显式调用 `import_items`；**阶段1不落库（契约 §12）**：`ImportResult.persisted=false`，`message` 明说“阶段1不落库：仅返回已校验导入结果”；去重记忆仅进程内按 `user_id` 分桶（重启清空），不写 DocWise 数据库。
- Mock：只有 `create_connector(mock=True)` 或 `DOCWISE_STAGE1_ZOTERO_MOCK=true` 才启用；输出恒带 `provider="mock"`、`state="mock"`、`source.mock=true`、`preview.warnings=["当前为 Mock 合成数据，不代表真实 Zotero 库"]`；不计入真实成功率。
- 开关关闭/未授权/不可用：所有方法返回对应状态与空结果，**不抛异常、不影响基础问答**。

## 3. 配置与启用说明

```bash
# 开关（默认关闭）
DOCWISE_STAGE1_ZOTERO=true
DOCWISE_STAGE1_ZOTERO_MODE=local_api        # local_api（默认）| web_api

# 方式 A：本机 Zotero 7+ local API（只读，无需 Key，数据不出本机）
#   1) 安装并运行 Zotero 7+，设置里开启“允许本机其他应用与 Zotero 通信”
#   2) 设置：
ZOTERO_LOCAL=true

# 方式 B：Zotero Web API 只读 Key（数据经 Zotero 服务器）
#   在 zotero.org/settings/keys 创建只读 Key，填到服务端环境（不要提交仓库）
DOCWISE_STAGE1_ZOTERO_MODE=web_api
ZOTERO_API_KEY=<只读 Key>
ZOTERO_LIBRARY_ID=<用户/群组库 ID>
ZOTERO_LIBRARY_TYPE=user                    # user（默认）| group

# 仅离线演示/测试（显式标记为 mock，不代表真实库）
DOCWISE_STAGE1_ZOTERO_MOCK=true
```

- 路由端点（N47–N49）需 A 在 `main.py` 注册 `app.routers.connectors.router` 并更新 `backend/.contract/api.json` 后生效；未注册前只走服务层。
- 本机当前状态：无 `zotero.sqlite`、无 Zotero 桌面端、无 `ZOTERO_*` 凭据 → 启用后真实连接器会如实返回 `not_configured`（local 缺 `ZOTERO_LOCAL` / web 缺 Key 与库 ID）。

## 4. 测试命令与真实结果

```bash
cd .stage1_worktrees/d2-zotero/backend
PY="D:/新建文件夹/docwise-web项目/docwise-web/backend/.venv/Scripts/python.exe"
"$PY" -m ruff check .                          # All checks passed!
"$PY" -m pytest tests/test_zotero_connector.py -q   # 21 passed, 1 warning in 0.81s
"$PY" -m pytest -q                             # 见交付单（全量回归）
```

- 21 个用例覆盖：关闭零网络请求；local/web 未配置状态；`unauthorized`；`unavailable`（连接拒绝/超时/429/500/坏 JSON/结构不符/未知模式）；真实 provider 元数据解析与来源追踪；仅 GET；Key 不泄漏；预览与导入去重（DOI + item_key、按用户分桶）；未连接时不伪造成功；本地检索；mock 显式标记且不计真实；`create_connector` 默认真实、仅显式/环境变量启用 mock；路由 3 个端点形状 + 未登录 401。
- 外部调用：**0 次真实网络请求**（全部用 `httpx.MockTransport` 离线模拟）；付费调用 0 次。

## 5. 失败样例（实测）

| 场景 | 结果 |
|---|---|
| 开关关闭 | `state=disabled, provider=real, configured=false`；`list_items/preview/import` 均为 `disabled`，0 请求 |
| `local_api` 未设 `ZOTERO_LOCAL=true` | `state=not_configured`，`last_error` 提示设置 `ZOTERO_LOCAL=true` |
| `web_api` 缺 Key/库 ID | `state=not_configured`，提示需要只读 `ZOTERO_API_KEY` 与 `ZOTERO_LIBRARY_ID` |
| Web 401/403 | `state=unauthorized`，`last_error` 只含状态码，不含 Key |
| 本地连接被拒 / 超时 / 429 / 500 | `state=unavailable`，中文原因；`list_items()` 返回空列表 |
| 200 但非 JSON / 非数组 | `state=unavailable`，`last_error` 提示 JSON/结构异常 |
| 未连接时调 `import_items` | `state=not_configured`，`accepted=[]`，`persisted=false`，`message` 明说“未连接真实 Zotero 库” |
| mock 导入 | `provider=mock, state=mock, persisted=false`，每条 `source.provider=mock` |

## 6. 真实授权后需要执行的验收清单（未执行，当前 `real_zotero_library_connections = 0`）

1. 本机安装/启动 Zotero 7+ 并开启本地 API（或配置只读 Web API Key + 库 ID），设置 `DOCWISE_STAGE1_ZOTERO=true`。
2. `GET /api/connectors/zotero/status` 返回 `state=ok, provider=real`（不是 `mock`/`not_configured`）；记录 `library_id`、`mode`。
3. `preview`（可带 `collection_key`）返回真实条目：抽查 3 条核对题名/作者/年份/DOI 与原库一致；确认附件只返回元信息、未下载全文；确认 `source.retrieved_at/item_key/library_id` 可回溯。
4. `import` 显式导入 2 条 → `accepted` 与预览一致、`persisted=false`；重复调用同一条 → 落入 `skipped_duplicates`。
5. 权限边界：确认全程仅 GET（抓包/日志核对）；错误场景（错误 Key→`unauthorized`、停掉 Zotero→`unavailable`）文案无 Key/路径泄漏。
6. 记录真实调用次数与限流情况（429 退避/重试），并把结果写入 `docs/stage1/acceptance.md`；在完成前不得宣称“真实连接完成”。

## 7. 回滚

- 紧急关闭：`DOCWISE_STAGE1_ZOTERO=false`（默认关闭；关闭时 0 网络请求，基础问答零影响）。
- 代码回滚：`git revert <D2 commit>`（删除 `backend/app/connectors/`、`backend/app/routers/connectors.py`、`backend/tests/test_zotero_connector.py`）。
- 路由未注册前对现网零影响；若 A 已注册，回滚时一并移除 `main.py` 注册与 `api.json` 对应条目（由 A 操作）。
- 无数据库/数据变更（不落库），无需数据回滚。

## 8. 未解决问题

- 真实 Zotero 库连接未验证（无本机 Zotero、无 Key）；真实库 schema/分页/429 行为待授权后按 §6 验收。
- `import_items` 阶段1不落库（无合适表且契约 §12 禁止 schema 变更）；持久化方案需 A 另行裁决（新表/落 `materials` 等）。
- `list_collections()` 只在 mock 适配器提供合成集合；真实连接器集合信息通过条目 `collections` 字段返回，独立集合接口待需要时补。
- 未引入 `pyzotero`（避免新增 BlueOak-1.0.0 及传递依赖）；只用后端已有 `httpx` 发只读 GET。
