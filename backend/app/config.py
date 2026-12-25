from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from .engine.paths import FAST_SCRIPT, engine_python

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "docwise.db"


class Settings(BaseSettings):
    database_url: str = f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"

    # 翻译引擎（快/中档）与 DeepSeek 服务配置。从 .env 读取；会在启动时注入环境，
    # 使 worker 的子进程能读到（DOCWISE_ENGINE_* / DEEPSEEK_*）。
    #
    # ⭐ 默认值全部指向**仓库内置**的 `engine/`，不依赖任何外部克隆或绝对路径：
    #    引擎解释器 = engine/.venv，脚本 = engine/run_translation.py。
    #    装引擎只做一件事：`uv sync --project engine`（见 README）。
    # 显式配置环境变量时仍然以环境变量为准（换地方放引擎的老用法不被破坏）。
    docwise_engine_python: str | None = engine_python()
    docwise_engine_script: str | None = (
        str(FAST_SCRIPT) if FAST_SCRIPT.exists() else None
    )
    docwise_engine_service: str | None = "deepseek"
    # 中档：**保持默认不配**，从而回退到快档（与内置引擎之前的默认行为一致）；
    # 想用中档再显式配这三个变量（脚本是 engine/run_translation_medium.py）。
    docwise_engine_medium_python: str | None = None
    docwise_engine_medium_script: str | None = None
    docwise_engine_medium_service: str | None = None
    # 参考文献格式化脚本（N31）：**不设默认值**——沿用既有推导规则
    # （按 `DOCWISE_ENGINE_SCRIPT` 所在目录找 `run_bibliography.py`）。引擎内置后，
    # 那个目录就是 `engine/`，自然命中；显式配置时仍以配置为准。
    docwise_engine_bibliography_script: str | None = None
    # 前端跨域白名单追加项（逗号分隔，如手机真机访问 http://192.168.1.5:5173）；
    # 默认已允许本地开发端口（5173/4173）。**同源部署（后端托管前端产物）用不上
    # CORS**，这里只在"前端与后端不同源"时才需要。
    docwise_cors_origins: str | None = None
    # 同源部署：由后端托管前端构建产物，一个地址同时提供页面与接口。
    # 是否托管；关掉就只提供 API（本地 vite dev 时无所谓）。
    docwise_serve_frontend: bool = True
    # 前端产物目录；留空 = 自动找 <仓库根>/frontend/dist。
    # 相对路径按仓库根解析（不是当前工作目录）。
    docwise_frontend_dist: str | None = None
    # 论文问答"全量入上下文"的字符数阈值：译文总字符数超过它时，
    # 降级为 FTS5 词法检索兜底（控制在上下文窗口与单问成本内）。
    docwise_ask_full_context_max_chars: int = 300_000
    # 导读/术语送进 LLM 的字符数预算：超了就按"均匀抽样"压缩（首尾都留）。
    # 坑：56 页中文文献抽出 1489 块，整篇喂进去后输出被截断、导读失败。
    # 修法三件一起：抽样 + 输出限额 + 截断抢救。
    docwise_understanding_max_chars: int = 60_000
    # 导读/术语单次回复的最大 token：给小了会在 terms 中途被截断（上面那个坑的直接原因）
    docwise_understanding_max_tokens: int = 4000

    # ---- W4.6 问答主链路（契约 §19；默认值冻结，不随开关变化）----
    docwise_qa_context_max_chars: int = 12000
    docwise_qa_context_item_max_chars: int = 4000
    docwise_qa_context_max_relations: int = 6
    docwise_qa_trace_enabled: bool = False
    docwise_qa_json_mode: bool = True
    docwise_qa_answer_max_tokens: int = 2000

    # ---- 账号体系 ----
    # 会话有效期（天）：登录签发的令牌多久过期（访问时滑动续期）
    docwise_session_days: int = 30
    # 存量无主任务（user_id 为空）归属给哪个账号；不配则只在日志里提示
    docwise_legacy_owner: str | None = None
    # 打开后登录页出现「演示账号一键进入」（仅演示环境开，默认关）
    docwise_demo_autologin: bool = False
    # 演示账号用户名（配合上一项使用）
    docwise_demo_username: str = "demo"
    # 同一用户名 + IP 连续登录失败上限（超过锁 5 分钟）
    docwise_login_max_attempts: int = 5

    # Agent（用户自带模型）的密钥加密口令。**没有它就不许落库**（见 agent/crypto.py）。
    # 换掉它 = 之前存的密钥解不开（会当作"没配"，不会崩）。
    docwise_secret: str | None = None

    deepseek_api_key: str | None = None
    deepseek_model: str | None = None
    deepseek_base_url: str | None = None

    # ---- 阶段1 外部免费资源（B2 混合检索 / C2 视觉补读）----
    # 只读环境变量，不落日志、不回显；未配置时由各模块走降级/不可用状态。
    siliconflow_api_key: str | None = None
    siliconflow_base_url: str = "https://api.siliconflow.cn/v1"
    zhipu_api_key: str | None = None
    zhipu_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    # Zotero 只读连接器（D2）：无凭据时连接器如实返回 not_configured，不影响基础问答
    zotero_api_key: str | None = None
    zotero_library_id: str | None = None
    zotero_library_type: str = "user"
    zotero_local: bool = False

    # ---- 阶段1 模块开关（负责人 2026-12-25 拍板：已验收模块全部启用）----
    # 契约见 docs/stage1/stage1_contract.md §11。任一模块异常可单独置 false 回退，
    # 无需改代码；各组只读，不得自行改本文件。
    docwise_stage1_evidence_backfill: bool = True
    docwise_stage1_hybrid_retrieval: bool = True
    docwise_stage1_hybrid_embedding_model: str = "BAAI/bge-m3"
    docwise_stage1_hybrid_rerank_model: str = "BAAI/bge-reranker-v2-m3"
    docwise_stage1_hybrid_timeout_seconds: float = 10.0
    docwise_stage1_hybrid_top_n: int = 8
    docwise_stage1_hybrid_rrf_k: int = 60
    docwise_stage1_vision_read: bool = True
    docwise_stage1_vision_model: str = "glm-4v-flash"
    docwise_stage1_structured_parser: bool = True
    docwise_stage1_structured_parser_engine: str = "pymupdf"
    docwise_stage1_mcp: bool = True
    docwise_stage1_mcp_allowed_tools: str = "search_library,read_blocks"
    # Zotero 开关启用但本机无授权时如实返回 not_configured，不假装连上。
    docwise_stage1_zotero: bool = True
    docwise_stage1_zotero_mode: str = "local_api"
    # 日志脱敏是纯防御性改动，保持默认开。
    docwise_stage1_log_redact: bool = True
    docwise_stage1_provider_resilience: bool = True
    docwise_stage1_deepseek_json_repair: bool = True

    # ---- 解耦重构 v1（负责人 2026-12-25 拍板：默认关闭/legacy，旧链路不变）----
    # 验收后逐级切 dual / chunks；详见 docs/contracts/decoupling-v1.md。
    docwise_decouple_enabled: bool = False
    docwise_decouple_retrieval_backend: str = "legacy"

    # ---- WeKnora-style Agent/Q&A v2（默认全关；契约 weknora-agent-v2.md §10）----
    # 主库迁移与默认开关切换必须等负责人单独批准；各组不得改默认值。
    docwise_weknora_v2_enabled: bool = False
    docwise_weknora_vision_worker_enabled: bool = False
    docwise_weknora_chunker_version: str = "weknora-chunker-2.0.0"
    docwise_embedding_input_version: str = "embed-input-v2"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


settings = Settings()


def _to_env() -> dict[str, str]:
    """把 .env 里的引擎/服务配置映射成环境变量名→值（供启动时注入）。"""
    return {
        "DOCWISE_ENGINE_PYTHON": settings.docwise_engine_python,
        "DOCWISE_ENGINE_SCRIPT": settings.docwise_engine_script,
        "DOCWISE_ENGINE_SERVICE": settings.docwise_engine_service,
        "DOCWISE_ENGINE_MEDIUM_PYTHON": settings.docwise_engine_medium_python,
        "DOCWISE_ENGINE_MEDIUM_SCRIPT": settings.docwise_engine_medium_script,
        "DOCWISE_ENGINE_MEDIUM_SERVICE": settings.docwise_engine_medium_service,
        "DOCWISE_ENGINE_BIBLIOGRAPHY_SCRIPT": (
            settings.docwise_engine_bibliography_script
        ),
        "DEEPSEEK_API_KEY": settings.deepseek_api_key,
        "DEEPSEEK_MODEL": settings.deepseek_model,
        "DEEPSEEK_BASE_URL": settings.deepseek_base_url,
    }
