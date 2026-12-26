"""任务路由（E 批从 main.py 拆出）。

包含：上传 / 列表 / 详情 / 文件 / 进度推送 / 理解层 / 删除·重试·取消。

约定（见 docs/ARCHITECTURE.md「关键观察」）：

- 所有"按任务"的接口都要 `load_owned_task` 校验归属，**非本人 404**；
- 浏览器发起的三种请求（EventSource / iframe 预览 / `<a download>`）带不了请求头，
  鉴权走 `get_user_for_files` / `get_user_for_events`（接受 `?ticket=`）；
- 任务终态有四个：completed / failed / cancelled / pending·in_progress（进行中）。
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .. import progress, storage
from ..blocktypes import classify_blocks
from ..deps import (
    get_current_user,
    get_db,
    get_user_for_events,
    get_user_for_files,
    load_owned_task,
)
from ..engine import TaskState, Tier, is_native_pair
from ..ledger import record_event
from ..llm import extract_understanding, normalize_guide_sources
from ..memory import enrich, resolve_active
from ..models import (
    AuthTicket,
    Material,
    SmartCollection,
    Tag,
    Task,
    TaskBlock,
    TaskCollection,
    TaskHistory,
    TaskTag,
    TaskUnderstanding,
    User,
)
from ..timeutil import iso_utc, utc_now

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

# 当前支持的语言标记（归一化后校验）。
# zh → zh 表示"中文文献：不翻译，直接进理解层"（走取字引擎，见 engine/registry.py）。
ALLOWED_LANGS = {"en", "zh"}

# 终态：到了这里就没有"取消 / 重试"的余地了（failed/cancelled 可以重试）
TERMINAL_STATES = {
    TaskState.COMPLETED.value,
    TaskState.FAILED.value,
    TaskState.CANCELLED.value,
}
ACTIVE_STATES = {TaskState.PENDING.value, TaskState.IN_PROGRESS.value}
RETRYABLE_STATES = {TaskState.FAILED.value, TaskState.CANCELLED.value}


def _status_value(status) -> str:
    return getattr(status, "value", status)


def _block_source(block: TaskBlock, task: Task | None) -> str:
    """块来源（契约 §1.4）：layout.source 优先；否则按任务属性推导，不猜。"""
    layout = block.layout
    if isinstance(layout, dict):
        source = layout.get("source")
        if isinstance(source, str) and source:
            return source
    if task is not None:
        if task.text_source == "ocr":
            return "ocr"
        if is_native_pair(task.source_lang, task.target_lang):
            return "text-layer"
    return "engine"


def _serialize_block(block: TaskBlock, task: Task | None = None) -> dict:
    source = _block_source(block, task)
    return {
        "block_id": block.block_id,
        "text": block.text,
        "status": _status_value(block.status),
        "translated": block.translated,
        "error": block.error,
        # 版面信号原样带出去（2026-09-30 起的契约）：三条取字路各自填自己摸得到的，
        # 老任务是 null。**判定不在这里做**——见下面 `classify_blocks` 的批处理。
        "layout": block.layout,
        # 阶段1 追加字段（契约 §1.4）：来源与证据状态（只追加，不改既有字段）。
        # 未经核验一律 unverified；OCR 块如实标 ocr_unverified。
        "source": source,
        "evidence_status": "ocr_unverified" if source == "ocr" else "unverified",
    }


def _task_files(task: Task) -> dict[str, bool]:
    """结果文件是否就绪（供前端一次取全，省掉额外的 HEAD 探测请求）。"""
    return {
        "mono": bool(task.translated_path and Path(task.translated_path).exists()),
        "dual": bool(
            task.dual_translated_path and Path(task.dual_translated_path).exists()
        ),
    }


def _elapsed_seconds(task: Task) -> float | None:
    """已耗时：从真正开跑算起；跑完就停在 finished_at（F 批"诚实进度"）。"""
    if task.started_at is None:
        return None
    end = task.finished_at or utc_now()
    return max(0.0, (end - task.started_at).total_seconds())


def _queue_position(db: Session, task: Task) -> int | None:
    """排队中：前面还有几篇（正在跑的那篇也算在前面）。非排队返回 None。"""
    if _status_value(task.status) != TaskState.PENDING.value:
        return None
    ahead = db.scalar(
        select(func.count())
        .select_from(Task)
        .where(Task.status == TaskState.PENDING.value, Task.id < task.id)
    )
    running = db.scalar(
        select(func.count())
        .select_from(Task)
        .where(Task.status == TaskState.IN_PROGRESS.value)
    )
    return int(ahead or 0) + int(running or 0)


def _engine_progress(task: Task) -> dict | None:
    """引擎自报的进度（直接读 engine.log 尾部解析）。

    只有"正在跑"的任务才有意义；解析不出返回 None——前端据此显示
    "引擎还没报进度"，而不是编一个百分比。
    """
    if _status_value(task.status) != TaskState.IN_PROGRESS.value:
        return None
    log_path = storage.OUTPUTS_DIR / str(task.id) / "engine.log"
    parsed = progress.progress_from_log(log_path)
    if parsed is None:
        return None
    return {
        "done": parsed.done,
        "total": parsed.total,
        "percent": parsed.percent,
        "eta_seconds": parsed.eta_seconds,
        "rate": parsed.rate,
    }


def _serialize_task(
    task: Task,
    blocks: list[TaskBlock] | None = None,
    collection_ids: list[int] | None = None,
    tags: list[str] | None = None,
) -> dict:
    data = {
        "id": task.id,
        "filename": task.filename,
        "status": _status_value(task.status),
        "progress": task.progress,
        "tier": task.tier,
        # 语言对 + "不翻译"标记：让前端知道该显示双语对照还是只显示原文，
        # 而不是让前端再实现一遍中文判断（口径只留一处）
        "source_lang": task.source_lang,
        "target_lang": task.target_lang,
        "native": is_native_pair(task.source_lang, task.target_lang),
        # 时间戳一律按 UTC 输出、**带时区**（口径见 app/timeutil.py）：
        # 库里 `created_at` 是 SQLite `func.now()`（UTC），原来不带时区输出，
        # 前端按本地解析 → 列表页的"上传时间"整体差一个时区（实测显示"8 小时前"）。
        "created_at": iso_utc(task.created_at),
        # 诚实进度：阶段 + 已耗时 + 引擎自报剩余（都不编造，没有就是 null）
        "stage": task.stage,
        "eta_seconds": task.eta_seconds,
        "elapsed_seconds": _elapsed_seconds(task),
        "started_at": iso_utc(task.started_at),
        "finished_at": iso_utc(task.finished_at),
        # 阅读位置记忆：null 表示没读过（前端据此显示「开始阅读」而不是「继续读」）
        "last_read_page": task.last_read_page,
        # ⭐ 归属（N5 是**全量替换**，前端必须先知道当前在哪几个集合里，
        # 否则一发请求就把别人的归属抹了）。没归集就是空数组。
        "collection_ids": collection_ids or [],
        # ⭐ 标签（与 collection_ids 同理：N7 是**全量替换**，不给当前标签，
        #    前端一边编辑就把别人的标签全抹了）。没标签就是空数组。
        "tags": tags or [],
        # 诚实性：这批字是文字层抽的还是 OCR 认的（扫描件要在界面上说清楚）
        "text_source": task.text_source,
        # 回收站（2026-10-18）：非空 = 已删除（软删）。
        # 回收站列表靠它显示"什么时候删的"。
        "deleted_at": iso_utc(task.deleted_at),
    }
    if blocks is not None:
        data["error_message"] = task.error_message
        data["translated_path"] = task.translated_path
        data["dual_translated_path"] = task.dual_translated_path
        # 结构（M6 / C1 的列 → 详情带出去，C3 目录变树要用）：
        # **原样透传、后端不重算 level**（判级仍归 blocktypes.py）。
        # 老任务 / 扫描件 / 没跑过结构脚本的一律 None
        # → 前端据此退回平铺目录，**一屏都不许空**。
        data["structure"] = task.structure
        data["blocks"] = classify_blocks(
            [_serialize_block(block, task) for block in blocks],
            # 版面区域（任务 A）：按坐标把"这块落在模型框的哪个区域里"贴上来。
            # 老任务没有（NULL），分级自动退回文字形状 + 字号。
            regions=task.regions,
        )
    return data


def _serialize_understanding(
    u: TaskUnderstanding | None, block_ids: list[str] | None = None
) -> dict:
    if u is None:
        return {"status": "pending", "guide": None, "terms": [], "error": None}
    guide = json.loads(u.guide_json) if u.guide_json else None
    if guide is not None and block_ids:
        guide = normalize_guide_sources(guide, block_ids)
    return {
        "status": u.status,
        "guide": guide,
        "terms": json.loads(u.terms_json) if u.terms_json else [],
        "error": u.error,
    }


def _task_block_ids(db: Session, task_id: int) -> list[str]:
    """任务的全部块编号（给导读出处做 bN → pX_bN 归一化用）。"""
    return [
        str(bid)
        for bid in db.scalars(
            select(TaskBlock.block_id).where(TaskBlock.task_id == task_id)
        ).all()
        if bid
    ]


def _sse_event(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _record_history(
    session: Session, task_id: int, action: str, detail: str | None = None
) -> None:
    session.add(TaskHistory(task_id=task_id, action=action, detail=detail))


def _purge_task_children(session: Session, task_id: int) -> None:
    """删任务前先删子表——**数据库外键没开级联**，不手工删会留一堆垃圾行。"""
    session.execute(delete(TaskBlock).where(TaskBlock.task_id == task_id))
    session.execute(delete(TaskHistory).where(TaskHistory.task_id == task_id))
    session.execute(
        delete(TaskUnderstanding).where(TaskUnderstanding.task_id == task_id)
    )
    session.execute(delete(AuthTicket).where(AuthTicket.task_id == task_id))


@router.get("")
def list_tasks(
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    reading_status: Annotated[str | None, Query()] = None,
    collection_id: Annotated[int | None, Query()] = None,
    tag: Annotated[list[str] | None, Query()] = None,
    tag_bracket: Annotated[list[str] | None, Query(alias="tag[]")] = None,
    smart_id: Annotated[int | None, Query()] = None,
    unfiled: Annotated[bool, Query()] = False,
    trashed: Annotated[bool, Query()] = False,
):
    """当前登录用户自己的任务（最多 50 条，新的在前）。

    **归档的不返回**（`archived_at` 非空＝演示库策展时藏起来的）：列表里只放能代表产品的
    文献，早期那些没有块级译文/没有版面信号的老任务不摆出来误导人。详情、下载、问答照旧
    可用——**藏不等于删**，随时能恢复（见 `scripts/curate_demo_library.py`）。

    ⭐ **N8：这条基线端点上的四个筛选参数**（契约 §2.2）。
    **不传参数＝与以前同一条请求**，所以筛选条接上来之后老调用方一行都不用改。

    - `reading_status`：`todo` / `reading` / `done`
      （它就是「我今天该读什么」那三个入口的数据源）；
    - `collection_id`：**直接成员**（子集合的文献不算在父集合里——
      与集合计数同一条语义，见 `Collection`）；
    - `tag[]`（`?tag[]=A&tag[]=B`，手写成 `?tag=A` 也收）：
      **每个标签都要命中（AND）**；
    - `smart_id`：套那条智能集合的 `query` 规则
      （**规则即数据**；三种 `op` 见 `_match_condition`）；
    - `unfiled`：**只回没进任何集合的**（左栏「未归类」那一档）；
    - `trashed`：**只看回收站**（`deleted_at` 非空的，按删除时间新→旧）。
      不传＝正常列表（不含回收站）；两个世界互斥。
      与 `collection_id` 同时传没有意义（"既在 X 集合里又没进任何集合"）→ 照实回空。

    多条参数之间是 **AND**（交集）。
    ⚠️ **查不到的 `smart_id` 返回空数组**，不报错——契约没为它定义错误，
    而"这条规则下没有我要的文献"本来就是合法结果（与前端 mock 同一条口径）。
    """
    # ⭐ 回收站与正常列表**互斥**（2026-10-18）：
    # 正常列表既不含归档（策展藏起来的）也不含已删除（回收站里的）。
    if trashed:
        stmt = select(Task).where(
            Task.user_id == user.id, Task.deleted_at.is_not(None)
        )
    else:
        stmt = select(Task).where(
            Task.user_id == user.id,
            Task.archived_at.is_(None),
            Task.deleted_at.is_(None),
        )
    if reading_status:
        stmt = stmt.where(Task.reading_status == reading_status)
    if collection_id is not None:
        stmt = stmt.where(
            Task.id.in_(
                select(TaskCollection.task_id).where(
                    TaskCollection.collection_id == collection_id
                )
            )
        )
    names = [name for name in ((tag or []) + (tag_bracket or [])) if name]
    if names:
        for name in names:
            stmt = stmt.where(
                Task.id.in_(
                    select(TaskTag.task_id)
                    .join(Tag, Tag.id == TaskTag.tag_id)
                    .where(Tag.user_id == user.id, Tag.name == name)
                )
            )

    if unfiled:
        # ⚠️ 用 NOT IN 子查询而不是 outer join：一件文献可以进多个集合，
        # join 会把同一篇扩成多行（去重又要再加一层），NOT IN 语义最直白。
        stmt = stmt.where(
            Task.id.not_in(select(TaskCollection.task_id))
        )

    rows = list(db.scalars(stmt.order_by(Task.id.desc())).all())

    if smart_id is not None:
        rule = db.scalars(
            select(SmartCollection).where(
                SmartCollection.id == smart_id, SmartCollection.user_id == user.id
            )
        ).first()
        if rule is None:
            return []
        context = _rule_context(db, [task.id for task in rows])
        rows = [task for task in rows if _matches_smart_rule(task, rule.query, context)]

    if trashed:
        rows.sort(
            key=lambda task: (task.deleted_at or utc_now(), task.id), reverse=True
        )
    page = rows[:50]
    memberships: dict[int, list[int]] = {}
    tag_names: dict[int, list[str]] = {}
    if page:
        ids = [task.id for task in page]
        for task_id, collection_id in db.execute(
            select(TaskCollection.task_id, TaskCollection.collection_id).where(
                TaskCollection.task_id.in_(ids)
            )
        ).all():
            memberships.setdefault(task_id, []).append(collection_id)
        # ⭐ 标签也要批量取：前端靠它渲染标签 chips、并按"当前 + 新"发 N7
        for task_id, name in db.execute(
            select(TaskTag.task_id, Tag.name)
            .join(Tag, Tag.id == TaskTag.tag_id)
            .where(TaskTag.task_id.in_(ids))
        ).all():
            tag_names.setdefault(task_id, []).append(name)
    return [
        _serialize_task(
            task,
            collection_ids=memberships.get(task.id, []),
            tags=tag_names.get(task.id, []),
        )
        for task in page
    ]


def _rule_context(db: Session, task_ids: list[int]) -> dict[str, dict[int, list]]:
    """规则里可能用到的"集合成员 / 标签"一次取齐（别在每行上各查一次）。"""
    tags: dict[int, list[str]] = {}
    collections: dict[int, list[int]] = {}
    if task_ids:
        for task_id, name in db.execute(
            select(TaskTag.task_id, Tag.name)
            .join(Tag, Tag.id == TaskTag.tag_id)
            .where(TaskTag.task_id.in_(task_ids))
        ).all():
            tags.setdefault(task_id, []).append(name)
        for task_id, cid in db.execute(
            select(TaskCollection.task_id, TaskCollection.collection_id).where(
                TaskCollection.task_id.in_(task_ids)
            )
        ).all():
            collections.setdefault(task_id, []).append(cid)
    return {"tag": tags, "collection": collections}


def _rule_value(task: Task, field: str, context: dict[str, dict[int, list]]):
    """规则里的 `field` → 这篇文献的实际值（与接口输出同一个口径，别各写一套）。"""
    if field == "tag":
        return context["tag"].get(task.id, [])
    if field == "collection":
        return context["collection"].get(task.id, [])
    if field == "native":
        return is_native_pair(task.source_lang, task.target_lang)
    if field == "reading_status":
        return task.reading_status
    if field == "text_source":
        return task.text_source
    return None


def _match_condition(actual, op: str, expected) -> bool:
    """一条规则条件的判定（与前端 mock 的 `matchCondition` 逐字一致）。

    `actual` 是列表（tag / collection）时按**成员**算，否则按值比。
    未知 `op` 一律**不匹配**——"宁可少给，不给错"：规则是数据，
    写错一条不该把不相干的文献筛进来。
    """
    if op == "eq":
        return expected in actual if isinstance(actual, list) else actual == expected
    wanted = expected if isinstance(expected, list) else [expected]
    if isinstance(actual, list):
        hit = any(value in actual for value in wanted)
    else:
        hit = any(actual == value for value in wanted)
    if op == "in":
        return hit
    if op == "not_in":
        return not hit
    return False


def _matches_smart_rule(task: Task, query, context: dict[str, dict[int, list]]) -> bool:
    """`{"all": [{field, op, value}, …]}`：条件之间是 AND（形状冻结在模型里）。"""
    conditions = (query or {}).get("all") or []
    return all(
        _match_condition(
            _rule_value(task, item.get("field"), context),
            item.get("op"),
            item.get("value"),
        )
        for item in conditions
    )


@router.get("/{task_id}")
def get_task(
    task_id: int,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """任务详情：块 + 结果文件就绪状态 + 导读/术语状态（供工作台一次取全）。"""
    task = load_owned_task(db, user, task_id)

    blocks = db.scalars(
        select(TaskBlock).where(TaskBlock.task_id == task.id).order_by(TaskBlock.id)
    ).all()
    # 详情也要带标签与集合归属：编辑面板是"看当前、再改"，缺一个就会把已有标签/归属抹掉
    detail_tags = [
        name
        for (name,) in db.execute(
            select(Tag.name)
            .join(TaskTag, TaskTag.tag_id == Tag.id)
            .where(TaskTag.task_id == task.id)
        ).all()
    ]
    detail_collections = [
        cid
        for (cid,) in db.execute(
            select(TaskCollection.collection_id).where(
                TaskCollection.task_id == task.id
            )
        ).all()
    ]
    data = _serialize_task(
        task, blocks, collection_ids=detail_collections, tags=detail_tags
    )
    understanding = db.scalars(
        select(TaskUnderstanding).where(TaskUnderstanding.task_id == task.id)
    ).first()
    data["files_ready"] = _task_files(task)
    data["understanding_status"] = (
        understanding.status if understanding is not None else "pending"
    )
    # 诚实进度：排队位置 + 引擎自报的分页进度（都可能是 null，前端得认）
    data["queue_position"] = _queue_position(db, task)
    data["engine_progress"] = _engine_progress(task)
    return data


class ReadingPositionRequest(BaseModel):
    """读到第几页（1 起数）。"""

    page: int = Field(ge=1, le=100_000)


@router.post("/{task_id}/reading-position")
def save_reading_position(
    task_id: int,
    body: ReadingPositionRequest,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """记住"读到第几页"（形态：L1 卡片显示「上次读到第 X 页」，进来跳回原处）。

    只写这一个字段，**不碰任务状态机**——阅读位置是体验数据，与 worker 无关，
    所以它走接口层、不进事件总线，也不需要 SSE。
    """
    task = load_owned_task(db, user, task_id)
    task.last_read_page = body.page
    db.commit()
    return {"last_read_page": task.last_read_page}


@router.delete("/{task_id}")
def delete_task(
    task_id: int,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """**删除 = 进回收站**（软删）：文件、子表、素材卡关联都留着，能恢复。

    ⭐ 2026-10-18 改的：以前这里连磁盘产物一起真删，**手滑一次就没了**。
    现在只有「彻底删除」（`DELETE /api/tasks/{id}/purge`）才真删。
    正在跑的任务会先叫停（否则 worker 还在写，恢复出来是个半成品）。
    """
    task = load_owned_task(db, user, task_id)
    worker = getattr(request.app.state, "worker", None)
    was_running = bool(worker is not None and worker.request_cancel(task_id))

    task.deleted_at = utc_now()
    db.commit()
    logger.info(
        "移入回收站：task_id=%s filename=%s（运行中=%s）",
        task_id,
        task.filename,
        was_running,
    )
    return {
        "deleted": task_id,
        "was_running": was_running,
        "trashed": True,
        "restorable": True,
    }


@router.post("/{task_id}/restore")
def restore_task(
    task_id: int,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """从回收站恢复（清 `deleted_at`）。不在回收站里也算成功（幂等）。"""
    task = load_owned_task(db, user, task_id)
    was_trashed = task.deleted_at is not None
    if was_trashed:
        task.deleted_at = None
        db.commit()
    logger.info("从回收站恢复：task_id=%s（原来在回收站=%s）", task_id, was_trashed)
    return {"restored": task_id, "was_trashed": was_trashed}


@router.delete("/{task_id}/purge")
def purge_task(
    task_id: int,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """**彻底删除**（不可恢复）：子表 + 磁盘产物一起清。

    ⚠️ 只允许对**回收站里的**任务做（`deleted_at` 非空）；不在回收站 → 400，
    免得有人拿这个端点绕过"先删除、再彻底删除"的两步确认。
    """
    task = load_owned_task(db, user, task_id)
    if task.deleted_at is None:
        raise HTTPException(
            status_code=400, detail="先移入回收站，再彻底删除（两步确认）"
        )

    paths = {
        "original_path": task.original_path,
        "translated_path": task.translated_path,
        "dual_path": task.dual_translated_path,
    }
    filename = task.filename
    # ⭐ 素材卡是**快照**：源文献被彻底删掉后卡要活着，只把 `task_id` 脱开（置 null），
    # **绝不级联删卡**——这是 M2 的验收判据（契约 §2.4：删掉源任务后素材卡仍显示
    # `source_name` / `page` / `text_quote`）。SQLite 外键没开级联，不显式脱开就会
    # 留一个指向已删任务的悬空值，界面上"回跳原文"会变成死链。
    db.execute(update(Material).where(Material.task_id == task_id).values(task_id=None))
    _purge_task_children(db, task_id)
    db.delete(task)
    db.commit()

    storage.remove_task_files(task_id, **paths)
    logger.info("彻底删除：task_id=%s filename=%s", task_id, filename)
    return {"purged": task_id, "irreversible": True}


@router.post("/{task_id}/retry")
def retry_task(
    task_id: int,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """重试失败/已取消的任务：清掉旧块与旧产物，重新排进队列（历史记录保留）。"""
    task = load_owned_task(db, user, task_id)
    status = _status_value(task.status)
    if status not in RETRYABLE_STATES:
        raise HTTPException(
            status_code=409,
            detail=f"任务当前状态是 {status}，只有失败或已取消的任务可以重试",
        )

    db.execute(delete(TaskBlock).where(TaskBlock.task_id == task_id))
    db.execute(delete(TaskUnderstanding).where(TaskUnderstanding.task_id == task_id))
    task.status = TaskState.PENDING.value
    task.progress = 0.0
    task.error_message = None
    task.translated_path = None
    task.dual_translated_path = None
    # 诚实进度：重排队等于回到"还没开跑"，计时与进度一起清干净
    task.stage = None
    task.eta_seconds = None
    task.started_at = None
    task.finished_at = None
    _record_history(db, task_id, "retry", "用户重试")
    db.commit()
    db.refresh(task)

    # 清掉上一轮的产物（要赶在 worker 重新落盘之前）
    storage.remove_dir(storage.OUTPUTS_DIR / str(task_id))
    logger.info("重试任务：task_id=%s", task_id)
    request.app.state.worker.enqueue(task.id)
    return _serialize_task(task)


@router.post("/{task_id}/cancel")
async def cancel_task(
    task_id: int,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """取消任务：跑着的叫停子进程（worker 收尾落库），排队中的直接置为已取消。"""
    task = load_owned_task(db, user, task_id)
    status = _status_value(task.status)
    if status not in ACTIVE_STATES:
        raise HTTPException(
            status_code=409, detail=f"任务当前状态是 {status}，无法取消"
        )

    worker = getattr(request.app.state, "worker", None)
    if worker is not None and worker.request_cancel(task_id):
        # 正在跑：交给 worker 收尾（它会 terminate 子进程并发 cancelled 事件）
        return {"id": task_id, "status": "cancelling"}

    # 排队中：条件更新（只有还是 pending 才改），避免和 worker 认领打架
    result = db.execute(
        update(Task)
        .where(Task.id == task_id, Task.status == TaskState.PENDING.value)
        .values(
            status=TaskState.CANCELLED.value,
            progress=0.0,
            error_message="已取消",
            stage=None,
            eta_seconds=None,
            finished_at=utc_now(),
        )
    )
    if result.rowcount == 0:
        # 刚好被 worker 认领了：再试一次叫停
        if worker is not None and worker.request_cancel(task_id):
            return {"id": task_id, "status": "cancelling"}
        raise HTTPException(status_code=409, detail="任务状态已变化，请刷新后重试")

    _record_history(db, task_id, TaskState.CANCELLED.value, "用户取消（排队中）")
    db.commit()
    if worker is not None:
        await worker.bus.publish(
            task_id,
            {
                "type": TaskState.CANCELLED.value,
                "status": TaskState.CANCELLED.value,
                "progress": 0.0,
                "error": "已取消",
            },
        )
    logger.info("取消排队中的任务：task_id=%s", task_id)
    return {"id": task_id, "status": TaskState.CANCELLED.value}


@router.api_route("/{task_id}/files/{kind}", methods=["GET", "HEAD"])
def get_task_file(
    task_id: int,
    kind: str,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_user_for_files)],
    download: bool = False,
):
    """返回结果文件（mono 纯中文 / dual 双语 PDF）供预览与下载。

    鉴权：Bearer，或 `?ticket=`（浏览器发起的 iframe/下载带不了请求头）。
    """
    task = load_owned_task(db, user, task_id)
    if kind not in ("mono", "dual"):
        raise HTTPException(status_code=400, detail="未知文件类型")

    raw = task.translated_path if kind == "mono" else task.dual_translated_path
    path = Path(raw) if raw else None
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="结果文件不存在")

    if download:
        stem = Path(task.filename).stem or "result"
        return FileResponse(
            path,
            media_type="application/pdf",
            filename=f"{stem}_{kind}.pdf",
        )
    return FileResponse(path, media_type="application/pdf")


@router.get("/{task_id}/events")
async def task_events(
    task_id: int,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_user_for_events)],
):
    """SSE 推送：实时进度；前端也可轮询 GET /api/tasks/{id} 兜底。

    鉴权：Bearer，或 `?ticket=`（EventSource 带不了请求头）。
    """
    task = load_owned_task(db, user, task_id)

    initial_status = _status_value(task.status)
    initial_progress = task.progress or 0.0
    initial_error = task.error_message
    bus = request.app.state.event_bus
    queue = bus.subscribe(task_id)

    async def stream():
        try:
            yield _sse_event(
                {
                    "type": initial_status,
                    "status": initial_status,
                    "progress": initial_progress,
                    "error": initial_error,
                }
            )
            if initial_status in TERMINAL_STATES:
                return
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield _sse_event(event)
                if event.get("type") in TERMINAL_STATES:
                    return
        except asyncio.CancelledError:
            pass
        finally:
            bus.unsubscribe(task_id, queue)

    return StreamingResponse(stream(), media_type="text/event-stream")


@router.post("/upload", status_code=202)
async def create_task_upload(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
    file: UploadFile = File(...),
    tier: str = Form("fast"),
    source_lang: str = Form("en"),
    target_lang: str = Form("zh"),
):
    """前端上传 PDF：保存文件后创建异步翻译任务（归属当前登录用户），返回任务卡。"""
    filename = Path(file.filename or "upload.pdf").name
    if file.content_type != "application/pdf" and not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="仅支持 PDF 文件")
    # 扩展名与 Content-Type 都能伪造（把 txt 改名叫 .pdf 就是 202 入队，再等引擎报
    # "Failed to open stream"）。这里校验文件头：真 PDF 一定以 `%PDF-` 开头。
    head = await file.read(5)
    await file.seek(0)
    if not head.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail="这不是有效的 PDF：文件内容不是 PDF（可能只是改了扩展名）",
        )
    try:
        tier_value = Tier(tier).value
    except ValueError:
        raise HTTPException(status_code=400, detail=f"未知档位：{tier}") from None

    # 语言对：zh→zh 表示"中文文献，不翻译，直接进理解层"（走取字引擎）。
    # 归一化后再校验，避免 "ZH " 这种写法把中文文献误判成翻译任务。
    source_lang = (source_lang or "").strip().lower() or "en"
    target_lang = (target_lang or "").strip().lower() or "zh"
    if source_lang not in ALLOWED_LANGS or target_lang not in ALLOWED_LANGS:
        raise HTTPException(
            status_code=400,
            detail=f"暂不支持的语言对：{source_lang} → {target_lang}"
            f"（当前支持 {'/'.join(sorted(ALLOWED_LANGS))}）",
        )

    upload_dir = storage.uploads_dir()
    dest = upload_dir / f"{uuid4().hex}_{filename}"
    dest.write_bytes(await file.read())

    task = Task(
        user_id=user.id,
        filename=filename,
        original_path=str(dest),
        source_lang=source_lang,
        target_lang=target_lang,
        tier=tier_value,
        status=TaskState.PENDING.value,
        progress=0.0,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    logger.info("收到上传：%s（%s，task_id=%s）", filename, tier_value, task.id)
    request.app.state.worker.enqueue(task.id)
    return _serialize_task(task)


@router.get("/{task_id}/understanding")
def get_understanding(
    task_id: int,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """返回导读/术语表状态（惰性按需生成；未生成返回 pending）。"""
    load_owned_task(db, user, task_id)
    u = db.scalars(
        select(TaskUnderstanding).where(TaskUnderstanding.task_id == task_id)
    ).first()
    return _serialize_understanding(u, _task_block_ids(db, task_id))


@router.post("/{task_id}/understanding", status_code=200)
def compute_understanding(
    task_id: int,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(get_current_user)],
):
    """惰性生成导读/术语表：先取；未生成/失败则调用 LLM 抽取并缓存。幂等。"""
    load_owned_task(db, user, task_id)

    u = db.scalars(
        select(TaskUnderstanding).where(TaskUnderstanding.task_id == task_id)
    ).first()
    if u is not None and u.status == "ready":
        return _serialize_understanding(u, _task_block_ids(db, task_id))

    blocks = db.scalars(
        select(TaskBlock).where(TaskBlock.task_id == task_id).order_by(TaskBlock.id)
    ).all()
    items = [
        (b.block_id, b.translated or b.text)
        for b in blocks
        if (b.translated or b.text)
    ]
    if not items:
        raise HTTPException(status_code=400, detail="该任务没有可提炼的文本")

    if u is None:
        u = TaskUnderstanding(task_id=task_id)
        db.add(u)
    u.status = "pending"
    u.error = None
    db.commit()

    try:
        # M7 记忆的「请求前注入」：这个人固定的译名/引用格式带上（没有记忆时为空串，
        # 行为与之前一字不差）。⚠️ 只影响用词，不改出处口径——见 app/memory.py 的护栏。
        mem = resolve_active(db, user.id)
        hint = enrich(mem["terms"], mem["cite"], "\n".join(text for _, text in items))
        result = extract_understanding(items, memory_hint=hint)
        u.guide_json = json.dumps(
            {
                k: result.get(k)
                for k in (
                    "research_question",
                    "method",
                    "conclusion",
                    "innovation",
                    "contribution",
                )
            },
            ensure_ascii=False,
        )
        u.terms_json = json.dumps(result.get("terms", []), ensure_ascii=False)
        u.status = "ready"
        u.error = None
    except Exception as exc:  # noqa: BLE001 - 失败降级为"暂无导读"，不影响主任务
        u.guide_json = None
        u.terms_json = None
        u.status = "failed"
        u.error = str(exc)
    db.commit()
    # 台账（M2 写 / M5 读）：导读与术语是**发往云端模型 API** 的那条路 → `actor=api`。
    # ⚠️ 这是"生成了一次"的事件：命中缓存（`status == ready` 的早退）不写，
    # 所以重复点开术语页签不会把台账灌满重复事件。
    if u.status == "ready":
        try:
            terms_count = len(json.loads(u.terms_json or "[]"))
        except (TypeError, ValueError):
            terms_count = 0
        record_event(
            user_id=user.id,
            task_id=task_id,
            stage="understanding",
            actor="api",
            tool="model-api",
            summary=f"生成导读与术语表：5 个字段、{terms_count} 条术语",
            payload={"terms": terms_count},
        )
    else:
        record_event(
            user_id=user.id,
            task_id=task_id,
            stage="understanding",
            actor="api",
            tool="model-api",
            summary=f"理解层失败：{u.error or '未给出原因'}",
            payload={"status": u.status},
        )
    return _serialize_understanding(u, [b.block_id for b in blocks])
