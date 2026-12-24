# D1 · MCP 生产接入（只读适配层）交付说明

- 分支 / worktree：`stage1/d1-mcp` / `.stage1_worktrees/d1-mcp`（基线 `stage1-implementation` @ `e671667`，契约 v1.1）
- 开关：`DOCWISE_STAGE1_MCP`（默认 `false`）；白名单 `DOCWISE_STAGE1_MCP_ALLOWED_TOOLS`（默认 `search_library,read_blocks`，**只能收窄**）
- 形态：**stdio 本地单用户**（远程 HTTP / 多用户认证不在阶段1承诺，未实现）
- 结论：低层 `mcp.server.lowlevel.Server` 原样透传 `ToolSpec.parameters`（schema 0 diff）；未知参数/缺必填/越界/类型错/冒充 `user_id` 全部 `isError=true`；只读白名单外（含写工具）不可见也不可调；`ReadBudget` 按会话 `session_id` 隔离（并发互不串扰，旧路径向后兼容）；超时/异常隔离；结构化截断保持合法 JSON；审计只记元信息不记参数值；stdio stdout 协议纯净（官方客户端端到端实测）。

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `backend/app/mcp/__init__.py` | 包导出（`is_enabled` / `McpAdapter` / `build_server` / `run_stdio` / `serialize_result`） |
| `backend/app/mcp/policy.py` | 只读安全清单（写死 `READONLY_SAFE_TOOLS`）、白名单收窄解析、`McpIdentity`（服务端身份注入）、scope 白名单键 |
| `backend/app/mcp/adapter.py` | 低层 `Server`（`on_list_tools`/`on_call_tool`）、`jsonschema` 严格校验、超时/异常隔离、结构化截断、审计挂钩 |
| `backend/app/mcp/audit.py` | 审计日志：`session_id/user_id/tool/ok/ms/arg_keys/error_code/truncated/result_chars`，**不记参数值/结果原文/密钥** |
| `backend/scripts/run_mcp_server.py` | stdio 入口；关闭时退出码 2 并提示；日志/错误只走 stderr |
| `backend/app/agent/packs/_budget.py` | **仅会话隔离**：`scope["session_id"]` 参与缓存键、加线程锁、`reset_session()`；不带 `session_id` 时口径不变 |
| `backend/pyproject.toml` | 新增 `mcp==2.4.1`（MIT）、`jsonschema>=4.26,<5`（MIT） |
| `backend/tests/test_mcp_schema_contract.py` | schema 1:1、`additionalProperties:false`、只读注解、写工具不可见、开关 |
| `backend/tests/test_mcp_unknown_args.py` | 未知参数拒绝、缺必填、越界、类型错、`user_id` 参数拒绝、校验失败不触达 handler |
| `backend/tests/test_mcp_budget_isolation.py` | 同会话重复读仍拦、跨会话隔离、4 会话并发隔离、跨用户不可达、`reset_session`、旧路径兼容 |
| `backend/tests/test_mcp_policy_audit.py` | 白名单收窄、身份注入、审计不泄漏参数值、结构化截断、超时、异常隔离、stdio 端到端（真实子进程 + 官方客户端） |

未改动：`agent/contracts.py`、`agent/registry.py`、`agent/runtime.py`、现有 routers、`config.py`、`main.py`、`.env.example`、`docs/contracts/*`、`backend/.contract/api.json`、`frontend/**`、`engine/**`、`test_agent_core.py`、`style.css`。

## 2. 接口与行为

### 2.1 启动（stdio）

```bash
# 环境变量（服务端配置，不是工具参数）
DOCWISE_STAGE1_MCP=true
DOCWISE_STAGE1_MCP_USER_ID=<正整数>          # 必填：服务端绑定用户
DOCWISE_STAGE1_MCP_SCOPE={"task_id": 28}     # 可选：只读上下文（只接受 task_id/draft_id）
DOCWISE_STAGE1_MCP_ALLOWED_TOOLS=search_library,read_blocks   # 可选：只能收窄

backend/.venv/Scripts/python.exe backend/scripts/run_mcp_server.py
```

- 关闭（`DOCWISE_STAGE1_MCP=false`）时脚本拒绝启动（退出码 2，stderr 提示），不启动服务、不影响基础问答。
- 未配 `DOCWISE_STAGE1_MCP_USER_ID` 时拒绝启动（身份不能由客户端传）。
- stdout 只走 MCP JSON-RPC；日志只挂 stderr。

### 2.2 工具与返回

- 工具：`search_library`、`read_blocks`（来自 `app.agent.packs.library` 的真实只读 `ToolSpec`）。
- `list_tools`：`inputSchema` 与 `ToolSpec.parameters` **逐字段相等**；`annotations.read_only_hint=true / destructive_hint=false / open_world_hint=false`。
- 返回文本：`{data, note, summary, truncated}` 合法 JSON；超过 `max_result_chars`（默认取 `ToolSpec.max_result_chars`，可用适配器参数覆盖）时**结构化截断**：列表优先保留前缀（`note` 注明保留条数），否则逐级收缩字符串字段，最后回退最小合法 JSON；任何情况 `truncated=true` 且 JSON 合法。
- 错误（`isError=true`，中文可读，不含 SQL/栈/路径/Key）：
  - 未知工具/不在白名单：`未知工具或不在只读白名单内：<name>`
  - 参数带 `user_id`：`参数校验失败：不接受 user_id（用户身份由服务端注入）`
  - schema 校验失败：`参数校验失败：<字段/原因>`（如 `Additional properties are not allowed ('bogus' was unexpected)`）
  - 超时：`工具执行超时（<N> 秒），已中止本次调用`（默认取 `ToolSpec.timeout_ms` = 20s）
  - 内部异常：`工具执行失败（内部错误已隔离），请检查参数或稍后重试`（只记 `error_type`，不记异常文本）

### 2.3 身份与预算隔离

- `user_id` 由 `DOCWISE_STAGE1_MCP_USER_ID` 注入 `ToolContext`，工具参数不接受 `user_id`；跨用户读不到别人的块（`search_service` 的归属过滤保持生效）。
- 每个 `McpAdapter` 实例一个 `session_id`（stdio 一次连接 = 一个进程 = 一个会话），写入 `ToolContext.scope["session_id"]`；`_budget.py` 缓存键变为 `("session", session_id, user_id, kind, task_id, draft_id)`；**不带 `session_id` 的旧路径保持 `(user_id, kind, task_id, draft_id)` 原口径**。
- 同一会话内重复读仍被拦（"已经读过"）；不同会话/并发调用互不串扰；`reset_session(session_id)` 可清单个会话预算。

### 2.4 审计

- logger：`app.mcp.audit`，INFO 行：`mcp_call session=… user=… tool=… ok=… ms=… arg_keys=… error_code=… truncated=…`。
- 只记参数**键名**（`arg_keys`）与元信息，不记参数值/结果原文/密钥。
- 错误码：`unknown_tool` / `forbidden_arg` / `validation_error` / `timeout` / `handler_error`。

### 2.5 证据约束

- MCP 返回只是工具输出，**不等同于已核验知识库证据**；`instructions` 已声明；适配层不写库、不绕过 `search_service` 的 `user_id` 归属与归档/回收站过滤。
- 未改引用验证/数字绑定/拒答逻辑（本模块不涉及问答链）。

## 3. 测试命令与真实结果

```bash
cd .stage1_worktrees/d1-mcp/backend
# 主仓 .venv python（D1 按 A 批准在其中安装了 mcp==2.4.1、jsonschema==4.26.0）
PY="D:/新建文件夹/docwise-web项目/docwise-web/backend/.venv/Scripts/python.exe"
"$PY" -m ruff check .        # All checks passed!
"$PY" -m pytest tests/test_mcp_*.py -q   # 36 passed
"$PY" -m pytest -q            # 791 passed, 2 warnings in 79.13s
```

- 新增 36 用例全过；全量 791 passed（基线 755 + 36）；`ruff check .` 覆盖整个 backend（含 `scripts/`）干净。
- 真实 stdio 端到端：`test_stdio_client_lists_and_calls_tools_with_pure_stdout` 用官方 `mcp` 客户端连真实子进程（`run_mcp_server.py`），完成 `initialize / list_tools / call_tool`；`list_tools` 2 个工具、`inputSchema.additionalProperties=false`；未知参数 `bogus` → `is_error=true` 且含 `Additional properties`；合法 `search_library` → `data[0].block_id == "p0_b1"`、`truncated=false`。
- 依赖安装记录（主仓 `backend/.venv`，A 批准）：`mcp==2.4.1`、`mcp-types==2.4.1`、`jsonschema==4.26.0`、`mcp` 传递依赖（`PyJWT 2.15.1`、`cryptography 51.0.1`、`cffi 2.1.1`、`pycparser 3.12`、`pywin32 312`、`attrs 26.1.0`、`jsonschema-specifications 2025.9.1`、`referencing 0.37.0`、`rpds-py 2026.9.1`、`sse-starlette 4.0.1`）；未安装 `fastmcp`；未升级/降级已有包（dry-run 核对）。许可：`mcp` MIT、`jsonschema` MIT、`PyJWT` MIT、`cryptography` Apache-2.0/BSD、`cffi` MIT、`pycparser` BSD-3-Clause、`attrs` MIT、`rpds-py` MIT、`referencing` MIT、`sse-starlette` BSD-3-Clause、`pywin32` PSF。

## 4. 失败样例（实测）

| 输入 | 结果 |
|---|---|
| `search_library {"query":"方法","bogus":123}` | `isError=true`，`参数校验失败：Additional properties are not allowed ('bogus' was unexpected)` |
| `search_library {}` | `isError=true`，缺必填 `query` |
| `search_library {"query":"方法","limit":99}` | `isError=true`，`99 is greater than the maximum of 10` |
| `search_library {"query":"方法","limit":"abc"}` | `isError=true`，类型校验失败 |
| `search_library {"query":"方法","user_id":2}` | `isError=true`，`不接受 user_id（用户身份由服务端注入）` |
| `memory_write {...}` | `isError=true`，`未知工具或不在只读白名单内：memory_write` |
| handler 抛 `RuntimeError("SELECT ... sk-secret ... C:\\Users\\bob")` | `isError=true`，只回通用中文错误，文本不含 `SELECT/sk-secret/Users/RuntimeError/Traceback` |
| handler 睡眠 0.4s、超时 30ms | `isError=true`，`工具执行超时（0.03 秒），已中止本次调用` |
| `DOCWISE_STAGE1_MCP=false` 启动脚本 | 退出码 2，stderr `MCP 未启用…`，stdout 为空 |

## 5. 回滚

1. 紧急关闭：`DOCWISE_STAGE1_MCP=false`（默认即关闭；关闭后脚本拒绝启动，基础问答零影响）。
2. 代码回滚：`git revert <D1 commit>`；删除 `backend/app/mcp/`、`backend/scripts/run_mcp_server.py`、4 个 `test_mcp_*.py`，还原 `_budget.py` 与 `pyproject.toml`。
3. 依赖回滚：从 `pyproject.toml` 去掉 `mcp`/`jsonschema` 即可（无数据库/数据迁移，零 schema 变更）。

## 6. 未解决问题 / 备注

- **`uv.lock` 未更新**：本机无 `uv`，按 A 回复在交付单注明，由 A 集成时用 `uv lock` 更新。
- 远程 HTTP/多用户认证、OAuth/令牌**未实现**（不在阶段1承诺）；当前仅 stdio 本地单用户 + 服务端配置绑定身份。
- 可选工具 `list_tasks` 未开放（需 A 批准后加入 `policy.READONLY_SAFE_TOOLS`）。
- `run_mcp_server.py` 的 `DOCWISE_STAGE1_MCP_*` 额外环境变量（`USER_ID`/`SCOPE`/`SCENE_ID`）是模块内读取，未写入 `config.py`（A 独占）。
- 审计日志的密钥/路径脱敏依赖 D3 `app/redact.py`（尚未合入本分支）；D1 已保证不记参数值与异常文本，D3 合入后由 `logging_setup` 统一兜底。
- 超时采用 `asyncio.wait_for(to_thread(...))`：调用方按时返回，但被超时的同步 handler 线程无法强制终止（Python 限制），会自行跑完；不影响结果返回与隔离。
- 需要外部账号/凭据：**否**（0 次外部调用、0 次付费调用）。
