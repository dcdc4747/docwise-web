"""FastAPI 入口：建库建表、启动 worker、健康检查、CORS、挂载各路由与前端产物。

E 批起任务路由已拆到 `app/routers/tasks.py`，这里只留"启动/运维/健康检查"。

初始化顺序（lifespan）：建目录 → 建表补列 → 建 FTS → 注入引擎环境变量 →
清过期会话/票据 → 归属存量任务 → 回收磁盘 → 起 worker。
"""

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import inspect, select, text

from . import storage, webapp
from .config import _to_env, settings
from .db import Base, SessionLocal, engine, ensure_fts
from .logging_setup import setup_logging
from .models import Task, User
from .routers.admin import router as admin_router
from .routers.agent import router as agent_router
from .routers.ask import router as ask_router
from .routers.auth import router as auth_router
from .routers.bibliography import router as bibliography_router
from .routers.block_events import router as block_events_router
from .routers.check import router as check_router
from .routers.chunks import router as chunks_router
from .routers.collections import router as collections_router
from .routers.collections import task_router as collections_task_router
from .routers.connectors import router as connectors_router
from .routers.decouple import router as decouple_router
from .routers.draft_export import router as draft_export_router
from .routers.drafts import router as drafts_router
from .routers.ledger import router as ledger_router
from .routers.materials import router as materials_router
from .routers.me import router as me_router
from .routers.memory import router as memory_router
from .routers.smart_collections import router as smart_collections_router
from .routers.tags import router as tags_router
from .routers.tags import task_router as tags_task_router
from .routers.tasks import router as tasks_router
from .routers.vision import router as vision_router
from .routers.vision_jobs import router as vision_jobs_router
from .timeutil import utc_now
from .worker import TaskEventBus, TranslationWorker, VisionWorkerRuntime

setup_logging()
logger = logging.getLogger(__name__)

# worker 心跳超过这个秒数视为不健康（循环卡死或已被杀）
WORKER_HEARTBEAT_STALE_SECONDS = 60.0


def _inject_engine_env() -> None:
    """把 .env 里的引擎/DeepSeek 配置注入环境，供 worker 子进程读取。

    不覆盖已显式设置的环境变量（$env: 优先级高于 .env）。
    """
    for key, value in _to_env().items():
        if value and not os.environ.get(key):
            os.environ[key] = value


def _ensure_schema() -> None:
    """为已存在的 SQLite 库补上新增列（create_all 只建表、不改表）。"""
    if not str(engine.url).startswith("sqlite"):
        return
    inspector = inspect(engine)
    tables = inspector.get_table_names()
    if "tasks" not in tables:
        return
    existing = {col["name"] for col in inspector.get_columns("tasks")}
    additions = {
        "user_id": "INTEGER",
        "source_lang": "VARCHAR(16) DEFAULT 'en'",
        "target_lang": "VARCHAR(16) DEFAULT 'zh'",
        "tier": "VARCHAR(16) DEFAULT 'fast'",
        "translated_path": "VARCHAR(1024)",
        "dual_translated_path": "VARCHAR(1024)",
        # F 批（诚实进度）：阶段 + 引擎自报剩余 + 起止时间
        "stage": "VARCHAR(16)",
        "eta_seconds": "INTEGER",
        "started_at": "DATETIME",
        "finished_at": "DATETIME",
        # 形态（阅读位置记忆）：上次读到第几页，用于「继续读」跳回原处
        "last_read_page": "INTEGER",
        # 诚实性：这批字是文字层还是 OCR 认的（扫描件要在界面上说清楚）
        "text_source": "VARCHAR(16)",
        # 任务 A（2026-10-01）：引擎带回来的**版面区域**（每页的类别 + 矩形），
        # 供块分级"按坐标贴类别"用；老任务为 NULL，分级自动退回文字形状 + 字号
        "regions": "JSON",
        # M6 / C1（2026-10-15）：引擎侧结构解析器带回来的**文档结构**
        # （标题层级 + 参考文献条目），只存原始量；老任务为 NULL，界面退回现有行为
        "structure": "JSON",
        # 演示库策展（2026-10-08）：非空 = 不在库里显示（数据不删，详情照旧可访问）
        "archived_at": "DATETIME",
        # B1（形态 v2，2026-10-14）：阅读状态（todo / reading / done）——
        # 「待读 / 在读 / 已读」三个入口的数据源。
        # DDL 必须与 `models.Task.reading_status` 生成的建表语句一致
        # （`tests/test_migration_v2_schema.py` 钉的就是这条一致性）。
        "reading_status": "VARCHAR(16) DEFAULT 'todo' NOT NULL",
        # 回收站（2026-10-18）：非空 = 已删除（软删）。
        # 与 `models.Task.deleted_at` 必须一致。
        "deleted_at": "DATETIME",
    }
        # task_blocks 的补列：版面信号（2026-09-30）。
        # 老任务为 NULL，分级器自动退回文字形状。
    block_additions = {"layout": "JSON"}
    with engine.begin() as conn:
        for column, ddl in additions.items():
            if column not in existing:
                conn.execute(text(f"ALTER TABLE tasks ADD COLUMN {column} {ddl}"))
        conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_tasks_user_id ON tasks (user_id)")
        )
        conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_tasks_reading_status "
                "ON tasks (reading_status)"
            )
        )
        if "task_blocks" in tables:
            block_existing = {
                col["name"] for col in inspector.get_columns("task_blocks")
            }
            for column, ddl in block_additions.items():
                if column not in block_existing:
                    conn.execute(
                        text(f"ALTER TABLE task_blocks ADD COLUMN {column} {ddl}")
                    )
        # 富文本源（2026-10-19）：写作页换成 TipTap 之后，逐段字号/行距只能存 HTML。
        # 老库补列，`body_md` 继续当派生视图（引文/提纲/导出/AI 锚点都还读它）。
        for table in ("drafts", "draft_versions"):
            if table not in tables:
                continue
            columns = {col["name"] for col in inspector.get_columns(table)}
            if "body_html" not in columns:
                conn.execute(
                    text(f"ALTER TABLE {table} ADD COLUMN body_html TEXT")
                )
        # 每板块换模型（2026-10-19）：老库补列；空 = 跟随全局模型
        if "user_llm_configs" in tables:
            llm_columns = {
                col["name"] for col in inspector.get_columns("user_llm_configs")
            }
            if "scene_models" not in llm_columns:
                conn.execute(
                    text("ALTER TABLE user_llm_configs ADD COLUMN scene_models TEXT")
                )


def _assign_legacy_tasks() -> None:
    """把没有主人的老任务归属给指定账号（DOCWISE_LEGACY_OWNER）。

    不配该变量时只打日志提示——否则这些任务加完鉴权后就没人看得见了。
    """
    with SessionLocal() as session:
        orphans = session.scalars(select(Task).where(Task.user_id.is_(None))).all()
        if not orphans:
            return
        owner = (settings.docwise_legacy_owner or "").strip()
        if not owner:
            logger.warning(
                "有 %s 条无主任务（user_id 为空），未配置 DOCWISE_LEGACY_OWNER，"
                "登录后没人能看到它们",
                len(orphans),
            )
            return
        user = session.scalars(select(User).where(User.username == owner)).first()
        if user is None:
            logger.warning(
                "DOCWISE_LEGACY_OWNER=%s 账号不存在，%s 条无主任务仍未归属",
                owner,
                len(orphans),
            )
            return
        for task in orphans:
            task.user_id = user.id
        session.commit()
        logger.info("已把 %s 条无主任务归属给账号 %s", len(orphans), owner)


def _reclaim_disk() -> None:
    """启动时回收磁盘：孤儿结果目录 + 陈旧的引擎临时目录。

    只删"不属于任何任务"的目录——任务还在（哪怕失败）就绝不动它的产物，
    用户可能正要下载。清理本身失败不影响启动。
    """
    try:
        with SessionLocal() as session:
            known = set(session.scalars(select(Task.id)).all())
        orphans = storage.cleanup_orphan_outputs(known)
        temps = storage.cleanup_engine_temp_dirs()
        if orphans or temps:
            logger.info(
                "启动磁盘回收：孤儿结果目录 %s 个、陈旧引擎临时目录 %s 个",
                orphans,
                temps,
            )
    except Exception:  # noqa: BLE001 - 清理失败不能让服务起不来
        logger.exception("启动磁盘回收失败（忽略，不影响启动）")


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.DATA_DIR.mkdir(parents=True, exist_ok=True)
    storage.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    storage.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    _ensure_schema()
    ensure_fts()
    _inject_engine_env()
    with SessionLocal() as session:
        from .auth import purge_expired

        purge_expired(session)
    _assign_legacy_tasks()
    _reclaim_disk()
    if settings.docwise_demo_autologin:
        logger.warning(
            "DOCWISE_DEMO_AUTOLOGIN 已开启：登录页可一键进入演示账号 %s（仅演示开）",
            settings.docwise_demo_username,
        )
    # 每个应用生命周期新建独立 worker/事件总线，避免 asyncio.Queue 跨事件循环绑定。
    app.state.event_bus = TaskEventBus()
    app.state.worker = TranslationWorker(app.state.event_bus)
    await app.state.worker.start()
    # WeKnora v2 视觉补读 worker（默认关闭；双开关同 true 才起后台线程，不阻塞启动）
    app.state.vision_worker = VisionWorkerRuntime()
    app.state.vision_worker.start()
    yield
    app.state.vision_worker.stop()
    await app.state.worker.stop()


app = FastAPI(title="docwise-web", version="0.1.0", lifespan=lifespan)


def _cors_origins() -> list[str]:
    """跨域白名单：默认本地开发端口（Vite 5173 / preview 4173），
    可用 DOCWISE_CORS_ORIGINS（逗号分隔）追加手机真机访问等来源。"""
    origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ]
    extra = settings.docwise_cors_origins or ""
    origins += [item.strip() for item in extra.split(",") if item.strip()]
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Agent（契约 §2.10 / N46–N50）。⚠️ 同样必须在 webapp.mount_frontend 之前。
app.include_router(agent_router)
app.include_router(ask_router)
app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(tasks_router)
# 起草与引文（契约 §2.6 / N18–N21）。
# ⚠️ **必须写在 `webapp.mount_frontend(app)` 之前** —— Starlette 按注册顺序匹配，
# 写在挂载之后会被静态文件吃成 404（`test_same_origin` 有结构断言盯着）。
app.include_router(drafts_router)
# 稿子的 .md / .docx 导出（用户要「能交稿」）。同样必须在 mount_frontend 之前。
app.include_router(draft_export_router)
# 收口检查（契约 §2.7 / N22–N23）。同样**必须在 `webapp.mount_frontend(app)` 之前**。
app.include_router(check_router)
# 素材卡（契约 §2.4 / N12–N14）。同样**必须在 `webapp.mount_frontend(app)` 之前**。
app.include_router(materials_router)
# 台账（契约 §2.5 / N15–N17）。同样**必须在 `webapp.mount_frontend(app)` 之前**。
app.include_router(ledger_router)
# 我的数据与个人中心（契约 §2.8 / N24–N29）。同理。
app.include_router(me_router)
# 参考文献格式化（契约 §2.6 / N31）。同理**必须在 `webapp.mount_frontend(app)` 之前**。
app.include_router(bibliography_router)
# 知识库（契约 §2.1–§2.3 / N1–N7、N9–N11）。同理。
# ⚠️ 集合与标签各有两个 router：一个挂自己那组资源，
# 一个挂 `/api/tasks/{id}/...` 的归集端点。
app.include_router(collections_router)
app.include_router(collections_task_router)
app.include_router(tags_router)
app.include_router(tags_task_router)
app.include_router(smart_collections_router)
# 埋点 1：译文改动与块曝光（契约 §2.9–§2.10 / N33–N34）。同样在挂载之前。
app.include_router(block_events_router)
# 记忆（M7）：跨文献的用法偏好（术语/译名偏好、引用习惯）。**契约外的新端点**，
# 见 `routers/memory.py` 顶部那三条口径。同样在挂载之前。
app.include_router(memory_router)
# 受控视觉补读（阶段1 / C2，契约 §4 / N52）。默认关闭；关闭时路由返回
# status=disabled（200），不渲染、不发外部请求。同样必须在挂载前端之前。
app.include_router(vision_router)
# Zotero 只读连接器（阶段1 / D2，契约 §7 / N53–N55）。默认关闭；无授权时如实
# 返回 not_configured/disabled，不影响基础问答。同样必须在挂载前端之前。
app.include_router(connectors_router)
# WeKnora v2 块管理（8 端点）、视觉补读任务（4 端点）、解耦状态（1 端点）。
# 默认关闭 docwise_weknora_v2_enabled；关闭时如实 409 feature_disabled/vision_disabled。
# 同样必须在挂载前端之前。
app.include_router(chunks_router)
app.include_router(vision_jobs_router)
app.include_router(decouple_router)


def _database_writable() -> tuple[bool, str | None]:
    """真写一次数据库来判定可写（此前只读挂载时健康检查仍报"已连接"）。"""
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS _health_probe ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL)"
                )
            )
            conn.execute(
                text("INSERT INTO _health_probe(ts) VALUES (:ts)"),
                # 口径与全库一致：UTC（见 app/timeutil.py）。这条只是写探针的痕迹，
                # 不给人看。
                {"ts": utc_now().isoformat(timespec="seconds")},
            )
            conn.execute(
                text(
                    "DELETE FROM _health_probe WHERE id NOT IN "
                    "(SELECT MAX(id) FROM _health_probe)"
                )
            )
        return True, None
    except Exception as exc:  # noqa: BLE001 - 健康检查本身不能抛异常
        return False, str(exc)


@app.get("/api/health")
def health(request: Request):
    """真健康检查：数据库可写？worker 还活着（心跳新鲜）？队列里排了几篇？"""
    db_ok, db_error = _database_writable()

    worker = getattr(request.app.state, "worker", None)
    heartbeat_age = worker.heartbeat_age if worker is not None else None
    worker_ok = bool(
        worker is not None
        and worker.is_alive()
        and heartbeat_age is not None
        and heartbeat_age < WORKER_HEARTBEAT_STALE_SECONDS
    )

    checks = {"database": db_ok, "worker": worker_ok}
    payload = {
        "status": "ok" if all(checks.values()) else "degraded",
        "service": "docwise-web",
        "version": "0.1.0",
        "checks": checks,
        "queue_size": worker.queue_size if worker is not None else None,
        "running_task_id": worker.current_task_id if worker is not None else None,
        "worker_heartbeat_age": (
            round(heartbeat_age, 1) if heartbeat_age is not None else None
        ),
        # 公开的登录选项（供登录页显示"演示账号一键进入"，不含任何敏感信息）
        "auth": {
            "demo_autologin": bool(settings.docwise_demo_autologin),
            "session_days": settings.docwise_session_days,
        },
        # 阶段1 功能开关（只读、公开、无敏感信息；前端据此决定是否显示入口/降级提示）
        "features": {
            "stage1_evidence_backfill": bool(settings.docwise_stage1_evidence_backfill),
            "stage1_hybrid_retrieval": bool(settings.docwise_stage1_hybrid_retrieval),
            "stage1_vision_read": bool(settings.docwise_stage1_vision_read),
            "stage1_structured_parser": bool(
                settings.docwise_stage1_structured_parser
            ),
            "stage1_mcp": bool(settings.docwise_stage1_mcp),
            "stage1_zotero": bool(settings.docwise_stage1_zotero),
            "stage1_provider_resilience": bool(
                settings.docwise_stage1_provider_resilience
            ),
            "stage1_deepseek_json_repair": bool(
                settings.docwise_stage1_deepseek_json_repair
            ),
        },
    }
    if db_error:
        payload["database_error"] = db_error
    return payload


# 同源部署（后端托管前端产物）：**必须放在文件最后**——Starlette 按注册顺序匹配，
# 挂在 "/" 的静态托管写在前面会把后面定义的路由（含 /api/health）一起吃掉。
# 产物不存在时它自己跳过并打日志，不影响"只跑 API"的开发态。
webapp.mount_frontend(app)
