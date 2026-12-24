# D3 · 安全加固（密钥保护 / 日志脱敏 / 泄漏扫描）交付说明

- 分支 / worktree：`stage1/d3-security` / `.stage1_worktrees/d3-security`（基线 `e671667`，契约 v1.1）
- 开关：`DOCWISE_STAGE1_LOG_REDACT`（默认 `true`，纯防御性，不改变业务行为）
- 结论：日志/异常栈/uvicorn/httpx 日志经 handler 级 Filter 统一脱敏（Authorization/Bearer/`sk-*`/kv 字段/JSON 敏感字段/URL 凭据/本地用户名路径/已配置密钥值精确替换）；新增 `scan_secrets.py`（`git ls-files -z` 口径）对本分支 worktree 扫描 **554 个文件、0 命中**；`.env` 未被跟踪；加密沿用 `agent/crypto.py`（HMAC-CTR + 完整性标签，密钥在环境变量、密文在库，二者分离）；`ResolvedConfig` 的 `api_key` 不进 `repr`。**未处置 AGPL 问题、未声称合规。**

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `backend/app/redact.py`（新） | 脱敏纯函数：`redact_text` / `redact_structure` / `secret_values` / `is_redaction_enabled` / `SecretRedactingFilter` |
| `backend/app/logging_setup.py` | `setup_logging` 给所有 handler 挂 `SecretRedactingFilter`（幂等，不改 handler 数量） |
| `backend/app/agent/crypto.py` | 补密钥管理说明（保存/轮换/恢复/边界）；加密格式不变、兼容旧密文 |
| `backend/app/agent/config_store.py` | `ResolvedConfig.api_key` 设 `repr=False` + `safe_dict()`（Key 只留末四位掩码）；无 secret 拒绝落库的错误文案不变且不含 Key |
| `backend/scripts/scan_secrets.py`（新） | 泄漏扫描 CLI：`--repo` / `--json` / `--include-untracked`；退出码 0 干净 / 1 有发现 / 2 用法或非仓库根 |
| `backend/tests/test_security_redaction.py`（新） | 脱敏纯函数、日志 Filter（msg/args/异常栈/开关关闭）、`setup_logging` 幂等挂 Filter、crypto 往返/篡改/错误密钥/掩码、`ResolvedConfig` 隐藏 Key、无 secret 拒绝且不回显 Key |
| `backend/tests/test_secret_scan.py`（新） | `git ls-files -z` 中文文件名、已跟踪泄漏检出、`.env` 跟踪检出、占位符忽略、二进制跳过、未跟踪默认不扫、CLI 退出码、输出不含原文 |
| `docs/stage1/D3_security.md` | 本说明 |

未改动：`.env`（未读取值、未改写、未提交）、`main.py`、`config.py`、`models.py`、`db.py`、`docs/contracts/*`、`backend/.contract/api.json`、`frontend/**`、`engine/**`、其他组文件、受保护改动。

## 2. 密钥保护策略

- **仓库与提交**：`.env` 在 `.gitignore` 中（未被 `git ls-files` 跟踪）；仓库/提交/测试夹具/文档零真实 Key（扫描验证）；`.env.example` 只有键名占位（A 维护）。
- **运行期读取**：三把 Key（`DEEPSEEK_API_KEY` / `SILICONFLOW_API_KEY` / `ZHIPU_API_KEY`）与 `DOCWISE_SECRET`、`ZOTERO_API_KEY` 只从 `settings`（环境变量 / `.env`）读取；**不回显、不写日志、不写库、不进异常文本**；本模块未读取/打印任何 Key 值。
- **用户模型 Key 落库**：沿用 `agent/crypto.py`（HMAC-SHA256 keystream + 16 字节 nonce + 16 字节 HMAC 标签；密文 `base64url(nonce|tag|cipher)` 存 `user_llm_configs.key_cipher`）。无 `DOCWISE_SECRET` → `config_store.save` 抛 `RuntimeError` 明确拒绝（"服务端没有配置 DOCWISE_SECRET，不能安全保存密钥…"），不引入明文存储路径。
- **API 响应**：`public_view` 只返回 `key_set` 与 `key_hint`（`…` + 末四位）；`ResolvedConfig.api_key` 不进 `repr`，`safe_dict()` 只给掩码。
- **密钥与密文分离**：`DOCWISE_SECRET` 只在服务端 `.env`/环境变量；密文在数据库；两者不在同一文件/目录。**不得把 secret 写进仓库、前端、备份参数或日志**。

### 2.1 本地配置加密的保存 / 轮换 / 恢复（如实说明）

- **保存**：`DOCWISE_SECRET` 放服务端环境变量（或 `.env`，`.gitignore` 排除、建议权限仅服务账号可读）；用户 Key 经 `encrypt(plain, secret)` 后只写 `key_cipher`，明文只在请求内存短暂存在。
- **轮换**：更换 `DOCWISE_SECRET` 后旧密文 `decrypt` 返回 `None`（当作"未配置"，不崩）；如需保留旧数据：先用旧 secret 解密 → 新 secret 重新加密回写 → 再替换环境变量（一次性运维脚本，不在本模块自动执行）。本方案不引入 KMS/主密钥托管等无法安全恢复的复杂机制。
- **恢复**：`DOCWISE_SECRET` 丢失则密文不可解（设计如此，无后门）；让用户重新填写 Key 即可恢复。
- **边界（诚实声明）**：这是 stdlib 自研可逆加密，不是经审计的 KMS/HSM；防"直接翻数据库看到明文"，不防"拿到进程内存与 secret 的人"。默认策略仍是不落库。

### 2.2 配置文件权限建议

- `backend/.env`：仅服务运行账号可读（Windows：去掉 `Users`/`Everyone` 继承，只保留当前服务账号与 Administrators；Linux：`chmod 600`，属主为服务账号）；不要放进共享目录/网盘同步/前端构建产物。
- `backend/data/`（SQLite 库与日志）：仅服务账号可读写；日志轮转沿用 `RotatingFileHandler`（5MB×3）。
- 备份/导出包：不包含 `.env`；`资料/API_KEY.env`（仓库外明文文件）建议迁移到密钥管理工具或至少限制权限并尽快轮换。

## 3. 日志脱敏实现

- `redact_text(text)` 规则（顺序执行，只替换敏感片段，保留模型名/状态码/耗时/重试/降级标记等诊断信息）：
  1. 当前进程已配置密钥值（`secret_values()`，长度 ≥8）精确替换为 `***`；
  2. `Bearer <token>` → `Bearer ***`；
  3. `Authorization` / `Proxy-Authorization` / `X-Api-Key` / `X-Auth-Token` / `Api-Key` 头 → `***`；
  4. `sk-<12+>` → `sk-***`；
  5. URL query 中 `token/ticket/api_key/apikey/access_token/auth/signature/sig/key` → `***`；
  6. JSON 敏感字段 `api_key/apikey/access_token/refresh_token/secret/password/authorization` → `***`；
  7. `*_API_KEY / ACCESS_TOKEN / SECRET / PASSWORD / PASSWD / TOKEN / TICKET` 的 `k=v` / `k: v` → `***`；
  8. 本地路径用户名：`C:\Users\<name>` → `C:\Users\<USER>`（正/反斜杠）、`/home/<name>` → `/home/<USER>`、`/Users/<name>` → `/Users/<USER>`。
- `redact_structure(obj)`：递归脱敏 dict/list 中键名含 `secret/password/token/authorization/api_key/key_cipher` 的值。
- `SecretRedactingFilter`：挂在 handler 上（`setup_logging` 给文件与控制台 handler 都挂，幂等）；处理 `record.msg/args`、`exc_info` 异常栈、`stack_info`；脱敏自身异常时保守替换为占位文本，不让日志炸掉。开关 `DOCWISE_STAGE1_LOG_REDACT=false` 时原样放行（默认 `true`）。
- 覆盖范围：经 root 传播的应用日志、`uvicorn` / `uvicorn.access` / `httpx` 日志（它们都走 root handler）；不改变日志格式与轮转。

## 4. 泄漏扫描（`backend/scripts/scan_secrets.py`）

```bash
cd .stage1_worktrees/d3-security/backend
PY="D:/新建文件夹/docwise-web项目/docwise-web/backend/.venv/Scripts/python.exe"
"$PY" scripts/scan_secrets.py --repo "D:/新建文件夹/docwise-web项目/.stage1_worktrees/d3-security"
# 扫描文件 554 个（跳过二进制 28、超大 0）；发现 0 处   （退出码 0）
```

- 口径：`git ls-files -z`（`-z` 保证中文/空格文件名原样解析）；`--include-untracked` 可加扫未跟踪未忽略文件；校验 `--repo` 为仓库根。
- 规则：`sk-*` Token、`Bearer`、AWS AccessKey、GitHub PAT、Google API Key、`Authorization` 头、`*_API_KEY=...`、`DOCWISE_SECRET=...`、JSON 敏感字段、被跟踪的 `.env` 文件。
- 占位符/示例值（`placeholder/example/dummy/fake/mock/redacted/xxxx/***/<>/换成/replace/change`、本地测试弱口令 `e2e-/test-/demo-/local-`）不报；二进制（前 4KB 含 NUL）跳过；>2MB 跳过并计数。
- 输出只含规则名/文件/行号/掩码 `*** (len=N)`，**绝不输出密钥原文**。
- 对 `stage1-implementation` 基线 + D3 新文件扫描结果：**0 命中**；`.env` 未被跟踪；`git diff` 中无 `.env`/Key（见交付单）。

## 5. 测试命令与真实结果

```bash
cd .stage1_worktrees/d3-security/backend
PY="D:/新建文件夹/docwise-web项目/docwise-web/backend/.venv/Scripts/python.exe"
"$PY" -m ruff check .                          # All checks passed!
"$PY" -m pytest tests/test_security_redaction.py tests/test_secret_scan.py -q  # 19 passed
"$PY" -m pytest -q                             # 774 passed, 2 warnings in 65.30s
"$PY" scripts/scan_secrets.py --repo <d3 worktree>   # 发现 0 处，退出码 0
```

## 6. 失败样例（实测）

| 输入 | 输出 |
|---|---|
| `Authorization: Bearer fake-token-1234567890 status=429` | `Authorization: *** status=429`（保留状态码） |
| `DEEPSEEK_API_KEY=fake-value-1234567890` | `DEEPSEEK_API_KEY=***` |
| `https://api.example.org/v1/items?token=fake-token-value&limit=5` | `…?token=***&limit=5` |
| `File C:\Users\alice\docs\a.pdf` | `File C:\Users\<USER>\docs\a.pdf` |
| 日志带异常栈含 Key/路径 | 栈保留 `Traceback`/`RuntimeError`，Key 与用户名被替换 |
| `DOCWISE_STAGE1_LOG_REDACT=false` | 日志原样输出（开关可关） |
| `DOCWISE_SECRET` 未配置时保存用户 Key | `RuntimeError` 提示缺 `DOCWISE_SECRET`，错误文本不含 Key |
| 扫描仓库含被跟踪 `.env` / 泄漏文件 | 退出码 1，命中只显示掩码，不显示原文 |

## 7. 回滚

- 紧急关闭：`DOCWISE_STAGE1_LOG_REDACT=false`（日志恢复原样；不影响业务）。
- 代码回滚：`git revert <D3 commit>`；删除 `app/redact.py`、`scripts/scan_secrets.py`、两个测试文件，还原 `logging_setup.py` / `crypto.py` / `config_store.py`。
- 加密格式未变：已落库密文无需迁移/回滚；无数据库 schema 变更。

## 8. 未解决问题

- **AGPL 合规问题（阶段0 0.8 报告）仍由负责人单独拍板**：本任务未处置、未声称合规。
- `资料/API_KEY.env` 是仓库外明文文件（阶段0 发现），不在本任务权限内；建议迁移/限权/轮换（见 §2.2）。
- `DOCWISE_SECRET` 轮换需一次性重加密运维脚本（本次只给流程，不自动执行）。
- Windows 下 `.env` 的 ACL 需运维手工设置（代码只给建议）。
- 扫描器对 `password` 字段按 ≥12 字符判定，极短弱口令不报（已知边界）。
