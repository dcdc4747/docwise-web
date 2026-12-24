# D4 · Provider 故障降级与 DeepSeek JSON 稳定性交付说明

- 分支 / worktree：`stage1/d4-resilience` / `.stage1_worktrees/d4-resilience`（基线 `e671667`，契约 v1.1）
- 开关：`DOCWISE_STAGE1_PROVIDER_RESILIENCE`（默认 `false`：只尝试 1 次、不重试、不熔断）、`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR`（默认 `false`：坏 JSON 不重试）
- 结论：新增 `backend/app/providers/`（errors / resilience / json_contract / client），`llm.py` 统一经 Provider 层调用；429/5xx/401/超时/连接失败/坏 JSON 全部映射为统一异常与中文可读提示；重试有硬上限（默认 `1+retry`，retry≤5）；坏 JSON/缺字段/类型错/空答案抛 `ProviderBadResponseError`（不再静默空答案）；降级映射 `embed→fts_only` / `rerank→rrf` / `vision→text_only` / `chat→unavailable`；`runtime._human_error` 映射 ProviderError。**未改 `routers/ask.py` / `services/search.py`（B2 接线或 A 集成时接）**；全部测试 mock，0 真实外部/付费调用。

## 1. 交付文件

| 文件 | 说明 |
|---|---|
| `backend/app/providers/__init__.py` | 包导出 |
| `backend/app/providers/errors.py` | `ProviderError` 基类 + `ProviderConfigError / ProviderAuthError / ProviderRateLimitError / ProviderTimeoutError / ProviderServerError / ProviderConnectionError / ProviderBadResponseError / ProviderCircuitOpenError`、`from_status()` |
| `backend/app/providers/resilience.py` | `RetryPolicy`（指数退避 + 抖动 + 上限）、`CircuitBreaker`（按 provider+model，冷却后半开）、`call_with_retry`（有限重试）、`fallback_for(stage, exc)` 降级映射、`resilience_enabled()` |
| `backend/app/providers/json_contract.py` | `strip_code_fences` / `find_json_candidate` / `parse_json_object` / `validate_json_object`（围栏/前后文字/尾逗号/按字段抢救/必填与类型校验） |
| `backend/app/providers/client.py` | `chat` / `embed` / `rerank` 统一客户端 + `ProviderResponse`；只发 POST JSON，日志只记元信息 |
| `backend/app/llm.py` | `_chat` 走 `providers.chat`（超时 180s、retry=2）；`_extract_json` 走 `parse_json_object`（保留 `_salvage_fields` 截断抢救）；`answer_question` 严格校验 `{answer: str, source_block_ids: [str]}` 且拒绝空答案；`_chat_json` 在 `DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR=true` 时坏 JSON 只重试一次；`extract_understanding` 同样支持重试一次 |
| `backend/app/agent/runtime.py` | 仅 `_human_error` 增加 `ProviderError → user_message` 映射（函数内 import，最小改动） |
| `backend/tests/test_provider_errors.py` | 异常类型/状态码映射/降级矩阵/不泄漏 Key（5 用例） |
| `backend/tests/test_provider_retry.py` | 退避/有限重试/不重试项/开关关闭/熔断/`chat`/`embed`/`rerank` MockTransport/日志脱敏（17 用例） |
| `backend/tests/test_llm_json_strict.py` | JSON 解析与结构校验/坏 JSON 不空答案/repair 开关/仍有限/`_chat` 走 Provider（12 用例） |
| `backend/tests/test_degradation_paths.py` | DeepSeek 429/503/401/超时/坏 JSON 矩阵、有限次数、embed/rerank/vision 降级、`_human_error`、异常不返回半成品（12 用例） |
| `docs/stage1/D4_resilience.md` | 本说明 |

未改动：`routers/ask.py`、`services/search.py`、`retrieval.py`、`embeddings.py`、`config.py`、`main.py`、`models.py`、`db.py`、`docs/contracts/*`、`backend/.contract/api.json`、`frontend/**`、`engine/**`、受保护改动。

## 2. 接口（契约 §8.1）

```python
from app.providers import (
    chat, embed, rerank,                     # 统一调用
    ProviderError, ProviderConfigError, ProviderAuthError, ProviderRateLimitError,
    ProviderTimeoutError, ProviderServerError, ProviderConnectionError,
    ProviderBadResponseError, ProviderCircuitOpenError,
    call_with_retry, RetryPolicy, CircuitBreaker, fallback_for, parse_json_object,
)

chat(messages, *, model, max_tokens=2000, temperature=0.2, timeout=60.0, retry=2,
     json_mode=False, provider="deepseek", base_url=None, api_key=None, transport=None) -> ProviderResponse
embed(texts, *, model, timeout=30.0, retry=2, provider="siliconflow", ...) -> list[list[float]]
rerank(query, docs, *, model, timeout=30.0, retry=2, provider="siliconflow", ...) -> list[float]
```

- 错误分类：`401/403 → ProviderAuthError`（不重试）；`429 → ProviderRateLimitError`（可重试，带 `retry_after`）；`5xx → ProviderServerError`（可重试）；超时 → `ProviderTimeoutError`（可重试）；连接失败 → `ProviderConnectionError`（可重试）；`400/4xx → ProviderBadResponseError(code="bad_request")`（不重试）；非 JSON/结构不符/缺字段/类型错 → `ProviderBadResponseError`（不重试）；熔断打开 → `ProviderCircuitOpenError`。
- 重试策略：仅 429/5xx/超时/连接失败；`call_with_retry` 总尝试次数有硬上限（`max_attempts = 1 + retry`，`retry` 上限 5）；指数退避 `base_delay * 2^(n-1)` 上限 8s + 25% 抖动；开关关闭时 `attempts=1`（与现网一致，不重试不熔断）。
- 熔断：按 `(provider, model)` 连续可重试失败 3 次 → 打开 30s（快速失败，不发起请求）；冷却结束半开，成功即清零。
- JSON：`parse_json_object(text, *, required=(), types=None, salvage=None)`；失败抛 `ProviderBadResponseError`（`ValueError` 子类，兼容旧捕获）。`llm.answer_question` 要求 `answer` 非空 str 且 `source_block_ids` 为 list；否则抛错（**不返回空答案**）。
- 降级映射（`fallback_for(stage, exc)`，供 B2/C2/A 接线）：`chat → unavailable`；`embed → fts_only`（`mode="fts"`、`degraded=true`）；`rerank → rrf`（`used="hybrid_rrf"`）；`vision → text_only`（`visual_unavailable`）。
- 日志：只记 `provider/model/code/status/attempts/elapsed_ms`，不记 Key/Authorization/提示词/响应原文。

## 3. 降级矩阵（D4 负责部分 + 接线归属）

| 依赖 | 失败 | D4 行为（已测） | 上层接线（归属） |
|---|---|---|---|
| DeepSeek 问答 | 429/5xx/401/超时/坏 JSON | 统一异常 + 中文提示；有限重试；坏 JSON 抛错 | `routers/ask.py` 捕获 `ProviderError` → 503/中文提示（B2/A；D4 未改 ask.py） |
| SiliconFlow embedding | 429/5xx/超时/坏 JSON/无 Key | `ProviderRateLimitError/.../ProviderConfigError`；`fallback_for("embed") == "fts_only"` | B2 检索管线捕获后回退 FTS5（`mode="fts"`, `degraded=true`） |
| SiliconFlow rerank | 429/5xx/超时/坏 JSON | 同上；`fallback_for("rerank") == "rrf"` | B2 检索管线回退 RRF 顺序 |
| 智谱视觉 | 429/超时/坏 JSON | `fallback_for("vision") == "text_only"` | C2 跳过视觉、保留文本/OCR，标 `visual_unavailable` |
| 引擎翻译 | — | 未触碰 | 不在本次范围 |

所有降级路径都不绕过引用校验/数字绑定/拒答规则（D4 未改 `ask.py` 的 `_keep_known_sources` 等校验；`answer_question` 异常路径直接抛错，不产生半成品答案）。

## 4. 测试命令与真实结果

```bash
cd .stage1_worktrees/d4-resilience/backend
PY="D:/新建文件夹/docwise-web项目/docwise-web/backend/.venv/Scripts/python.exe"
"$PY" -m ruff check .                          # All checks passed!
"$PY" -m pytest tests/test_provider_errors.py tests/test_provider_retry.py \
  tests/test_llm_json_strict.py tests/test_degradation_paths.py -q   # 46 passed, 1 warning in 0.90s
"$PY" -m pytest -q                             # 801 passed, 2 warnings in 58.02s
```

- 新增 46 用例全过；全量 801 passed（基线 755 + 46）；`ruff check .` 整个 backend 干净。
- 外部调用：**0 次真实请求、0 次付费调用**（全部 `httpx.MockTransport` 或假 `_chat`）。

## 5. 失败样例（实测）

| 场景 | 结果 |
|---|---|
| DeepSeek 429（resilience 开，retry=2） | 共 3 次请求后抛 `ProviderRateLimitError`，中文“模型服务限流（429）…”；不再重试 |
| DeepSeek 503 | 3 次请求后抛 `ProviderServerError`；开关关闭时只 1 次请求 |
| DeepSeek 401 | 1 次请求即抛 `ProviderAuthError`（不重试） |
| 超时 / 连接拒绝 | `ProviderTimeoutError` / `ProviderConnectionError`；错误文本不含 Key |
| 响应非 JSON / 缺 `choices` | `ProviderBadResponseError`，不重试，不返回半成品 |
| `answer_question` 模型输出非 JSON | 抛 `ProviderBadResponseError`（不再是 `{"answer": ""}` 空答案） |
| 缺 `source_block_ids` / 空 `answer` / 类型错 | 抛 `ProviderBadResponseError(code="schema_invalid")` |
| JSON repair 开：坏 JSON 后好 JSON | 共 2 次调用后成功；两次都坏 → 2 次后抛错（有限） |
| 熔断：连续 2 次失败（阈值 2） | 第 3 次直接 `ProviderCircuitOpenError`，不发请求；冷却后可恢复 |
| embed/rerank 失败 | `fallback_for` 分别返回 `fts_only` / `rrf` |

## 6. 回滚

- 紧急关闭：`DOCWISE_STAGE1_PROVIDER_RESILIENCE=false`（只 1 次尝试、不重试/不熔断）、`DOCWISE_STAGE1_DEEPSEEK_JSON_REPAIR=false`（坏 JSON 不重试）；默认即关闭。
- 代码回滚：`git revert <D4 commit>`；删除 `backend/app/providers/`、4 个测试文件，还原 `llm.py`、`runtime.py`（`_human_error` 一处）。
- 无数据库 schema/数据变更，无需数据回滚。

## 7. 未解决问题

- `routers/ask.py` 的异常捕获与 HTTP 503 映射未在本分支实现（按契约归 B2 / A 集成接线）；当前 `ask.py` 调 `answer_question` 若抛 `ProviderError` 仍会冒泡为 500，需 B2/A 接住并转中文 503/降级提示。
- 视觉（C2）/ embedding / rerank 的管线回退逻辑由 B2/C2 实现；D4 已提供统一异常与 `fallback_for()` 映射，未改它们文件。
- 未做真实 DeepSeek/SiliconFlow 故障注入（按约束 0 付费调用、全部本地 mock）；如要做真实小样本验证需先报预算审批。
- `_extract_json` 截断抢救后不强制校验导读五字段齐全（保持既有导读行为；问答 schema 已严格校验）。
