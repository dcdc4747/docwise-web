from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from pathlib import Path

from sqlalchemy import delete, select, update

from . import progress as progress_lib
from . import storage
from .db import SessionLocal
from .engine import (
    CancelToken,
    TaskState,
    Tier,
    TranslateRequest,
    TranslationResult,
    get_engine,
)
from .ledger import record_event
from .models import Task, TaskBlock, TaskHistory
from .timeutil import utc_now

logger = logging.getLogger(__name__)

# 空闲时也周期性刷新心跳；顺带扫表兜底，避免漏掉新建任务
HEARTBEAT_INTERVAL_SECONDS = 10.0
SWEEP_INTERVAL_SECONDS = 30.0
# 引擎跑的时候多久去 engine.log 捞一次真实进度（秒）
PROGRESS_POLL_SECONDS = 1.5
# 阶段文字（库里只存机器值，人话在前端拼）
STAGE_TRANSLATING = "translating"


def _status_value(status) -> str:
    return getattr(status, "value", status)


class TaskEventBus:
    """进程内任务状态发布/订阅，供 SSE 端点实时推送进度。

    单进程 worker 与 SSE 端点共享一个 bus：worker 在状态变化时 publish，
    SSE 端点 subscribe 到对应 task_id 并向下游推流。
    """

    def __init__(self) -> None:
        self._subscribers: dict[int, set[asyncio.Queue]] = {}

    def subscribe(self, task_id: int) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._subscribers.setdefault(task_id, set()).add(queue)
        return queue

    def unsubscribe(self, task_id: int, queue: asyncio.Queue) -> None:
        subs = self._subscribers.get(task_id)
        if subs is not None:
            subs.discard(queue)
            if not subs:
                self._subscribers.pop(task_id, None)

    async def publish(self, task_id: int, event: dict) -> None:
        for queue in list(self._subscribers.get(task_id, ())):
            await queue.put(event)


def _record_history(
    session, task_id: int, action: str, detail: str | None = None
) -> None:
    session.add(TaskHistory(task_id=task_id, action=action, detail=detail))


class TranslationWorker:
    """单进程串行 worker：扫表恢复、行锁认领、线程池里跑引擎、落库并发布事件。

    串行处理避免 SQLite 写锁；并发多 worker 时靠"行锁认领"（UPDATE ... WHERE
    status='pending'）保证同一任务只被一个 worker 处理。
    韧性约定：**单个任务的任何异常都不得杀死循环**，异常如实落库并打日志。
    """

    def __init__(self, bus: TaskEventBus) -> None:
        self.bus = bus
        self._queue: asyncio.Queue[int] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._running = False
        self._last_heartbeat = time.monotonic()
        self._last_sweep = 0.0
        self.current_task_id: int | None = None
        # 正在处理的任务 → 取消信号（接口线程 cancel()，引擎线程轮询）
        self._cancel_tokens: dict[int, CancelToken] = {}
        # 解耦开启时：正在处理的任务 → TranslationJob id（默认关闭时恒为空）
        self._active_job_ids: dict[int, int] = {}

    # ---- 供健康检查读取的运行态 ----
    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    @property
    def heartbeat_age(self) -> float:
        """距上次心跳的秒数（越小越健康）。"""
        return time.monotonic() - self._last_heartbeat

    def is_alive(self) -> bool:
        return self._task is not None and not self._task.done()

    def _heartbeat(self) -> None:
        self._last_heartbeat = time.monotonic()

    def enqueue(self, task_id: int) -> None:
        self._queue.put_nowait(task_id)
        logger.info("任务入队：task_id=%s（队列长度 %s）", task_id, self.queue_size)

    def request_cancel(self, task_id: int) -> bool:
        """请求取消正在跑的任务；返回"是否需要等 worker 收尾"。

        只碰内存（Token 的 Event.set 是原子的），可从接口线程安全调用；
        真正落库为 cancelled 由 worker 在引擎停下来之后做，避免和
        completed/failed 的落库打架。
        """
        token = self._cancel_tokens.get(task_id)
        if token is None:
            return False
        token.cancel()
        logger.info("已发出取消信号：task_id=%s", task_id)
        return True

    @property
    def running_task_ids(self) -> list[int]:
        return list(self._cancel_tokens)

    async def start(self) -> None:
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("worker 已启动（单进程串行）")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("worker 已停止")

    async def _loop(self) -> None:
        # 启动即恢复：中断的 in_progress 拉回 pending，并拉起所有待处理任务
        await self._startup_pass()
        while self._running:
            try:
                task_id = await asyncio.wait_for(
                    self._queue.get(), timeout=HEARTBEAT_INTERVAL_SECONDS
                )
            except TimeoutError:
                # 空闲：刷新心跳，并按周期扫表兜底
                self._heartbeat()
                await self._periodic_sweep()
                continue
            except asyncio.CancelledError:
                return
            if not self._running:
                return
            self._heartbeat()
            self.current_task_id = task_id
            try:
                await self._process(task_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单任务异常不得杀死循环
                logger.exception("任务处理异常，循环继续：task_id=%s", task_id)
                self._fail_safely(task_id, f"内部错误：{exc}")
            finally:
                self.current_task_id = None
                self._heartbeat()

    async def _startup_pass(self) -> None:
        try:
            self._recover_interrupted()
            self._enqueue_pending()
            logger.info("worker 启动恢复完成：已拉起待处理任务")
        except Exception:  # noqa: BLE001 - 恢复失败也要让循环活着
            logger.exception("worker 启动恢复失败（将在周期扫表时重试）")

    async def _periodic_sweep(self) -> None:
        """空闲时的兜底扫表：把新出现的 pending 任务拉起来。

        认领（UPDATE ... WHERE status='pending'）是幂等的，重复入队不会重复执行。
        """
        if time.monotonic() - self._last_sweep < SWEEP_INTERVAL_SECONDS:
            return
        self._last_sweep = time.monotonic()
        try:
            self._enqueue_pending()
        except Exception:  # noqa: BLE001
            logger.exception("周期扫表失败（下轮重试）")

    def _fail_safely(self, task_id: int, error: str) -> None:
        """尽力把任务标记为失败——标记失败本身也不能再抛异常。"""
        try:
            self._persist_failure(task_id, error)
        except Exception:  # noqa: BLE001
            logger.exception("标记任务失败时又出错：task_id=%s", task_id)

    def _recover_interrupted(self) -> None:
        """把停在中途的 in_progress 任务回退为 pending，交由 worker 重新拉起。

        说明：阶段 1 引擎为一次性整体翻译，无法块级续跑；此处做到"任务级断点续跑"
        ——崩溃重启后任务不会卡死，会自动重新处理。
        """
        with SessionLocal() as session:
            result = session.execute(
                update(Task)
                .where(Task.status == TaskState.IN_PROGRESS.value)
                .values(
                    status=TaskState.PENDING.value,
                    progress=0.0,
                    stage=None,
                    eta_seconds=None,
                    started_at=None,
                    finished_at=None,
                    error_message=None,
                )
            )
            session.commit()
            if result.rowcount:
                logger.warning(
                    "恢复中断任务 %s 个（in_progress → pending）", result.rowcount
                )

    def _enqueue_pending(self) -> None:
        with SessionLocal() as session:
            ids = session.scalars(
                select(Task.id).where(Task.status == TaskState.PENDING.value)
            ).all()
        for task_id in ids:
            self.enqueue(task_id)

    def _claim(self, task_id: int) -> bool:
        """行锁认领：原子地把 pending -> in_progress，返回是否抢到。

        抢到才处理，避免重复执行；顺带清空旧块，保证重跑幂等。
        """
        with SessionLocal() as session:
            result = session.execute(
                update(Task)
                .where(
                    Task.id == task_id,
                    Task.status == TaskState.PENDING.value,
                )
                .values(
                    status=TaskState.IN_PROGRESS.value,
                    progress=0.0,
                    # 诚实进度（F 批）：记下真正开跑的时刻，前端据此走秒
                    stage=STAGE_TRANSLATING,
                    eta_seconds=None,
                    started_at=utc_now(),
                    finished_at=None,
                )
            )
            session.execute(delete(TaskBlock).where(TaskBlock.task_id == task_id))
            if result.rowcount == 1:
                _record_history(session, task_id, "started")
            session.commit()
            return result.rowcount == 1

    def _load_request(self, task_id: int) -> TranslateRequest | None:
        with SessionLocal() as session:
            task = session.get(Task, task_id)
            if task is None or not task.original_path:
                return None
            return TranslateRequest(
                source_path=Path(task.original_path),
                source_lang=task.source_lang,
                target_lang=task.target_lang,
                tier=Tier(task.tier),
                # 结果按任务落一个目录：删除任务时整体清理，不留散落文件
                output_dir=storage.outputs_dir(task_id),
            )

    def _run_engine(
        self, request: TranslateRequest, cancel: CancelToken
    ) -> TranslationResult:
        # 引擎调用为阻塞子进程，放线程池执行（见 _process 的 asyncio.to_thread）
        # 按"语言对 + 档位"选引擎：中文文献不翻译，走取字引擎（NativeEngine）
        engine = get_engine(request.tier, request.source_lang, request.target_lang)
        return engine.translate(request, cancel)

    async def _process(self, task_id: int) -> None:
        if not self._claim(task_id):
            logger.debug("任务已被认领或不存在，跳过：task_id=%s", task_id)
            return
        logger.info("开始处理任务：task_id=%s", task_id)
        # 认领后立刻登记取消信号：此刻起到引擎结束，用户点"取消"都能叫停
        token = CancelToken()
        self._cancel_tokens[task_id] = token
        job_id = self._decouple_begin(task_id) if self._decouple_enabled() else None

        try:
            await self._process_claimed(task_id, token, job_id=job_id)
        finally:
            self._cancel_tokens.pop(task_id, None)
            self._active_job_ids.pop(task_id, None)

    async def _process_claimed(
        self, task_id: int, cancel: CancelToken, *, job_id: int | None = None
    ) -> None:
        del job_id  # 任务级 id 已登记在 self._active_job_ids；保留参数位便于调用
        request = self._load_request(task_id)
        if request is None:
            self._persist_failure(task_id, "任务缺少 source_path，无法翻译")
            await self.bus.publish(
                task_id,
                {"type": "failed", "status": "failed", "progress": 0.0,
                 "error": "任务缺少 source_path，无法翻译"},
            )
            return

        await self.bus.publish(
            task_id,
            {
                "type": "status",
                "status": TaskState.IN_PROGRESS.value,
                "progress": 0.0,
                "stage": STAGE_TRANSLATING,
                "started_at": utc_now().isoformat(timespec="seconds"),
            },
        )
        started = time.monotonic()
        # 引擎跑的时候，另起一个任务定期把 engine.log 里的真实进度搬进库并推给前端
        watcher = asyncio.create_task(
            self._watch_progress(task_id, request.output_dir)
        )
        try:
            result = await asyncio.to_thread(self._run_engine, request, cancel)
        except Exception as exc:  # noqa: BLE001 - 引擎异常也如实落库并回传
            logger.exception("引擎执行失败：task_id=%s", task_id)
            if cancel.cancelled:
                self._persist_cancelled(task_id)
                await self.bus.publish(
                    task_id,
                    {"type": "cancelled", "status": "cancelled", "progress": 0.0,
                     "error": "已取消"},
                )
                return
            self._persist_failure(task_id, str(exc))
            await self.bus.publish(
                task_id,
                {
                    "type": "failed",
                    "status": "failed",
                    "progress": 0.0,
                    "error": str(exc),
                },
            )
            return
        finally:
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await watcher

        terminal = _status_value(result.status)
        if terminal == TaskState.CANCELLED.value:
            self._persist_cancelled(task_id)
        else:
            self._persist_result(task_id, result)
        # 任务可能在翻译途中被删掉：此时落库为空转，顺手把子进程留下的目录清掉
        self._cleanup_if_deleted(task_id, request)
        logger.info(
            "任务处理结束：task_id=%s status=%s 用时=%.1fs 块数=%s",
            task_id,
            terminal,
            time.monotonic() - started,
            len(result.blocks),
        )
        await self.bus.publish(
            task_id,
            {
                "type": terminal,
                "status": terminal,
                "progress": result.progress,
                "error": result.error,
            },
        )

    @staticmethod
    def _cleanup_if_deleted(task_id: int, request: TranslateRequest) -> None:
        try:
            with SessionLocal() as session:
                if session.get(Task, task_id) is not None:
                    return
            if request.output_dir is not None:
                storage.remove_dir(request.output_dir)
            logger.info("任务已被删除，清理其输出目录：task_id=%s", task_id)
        except Exception:  # noqa: BLE001 - 清理失败不影响主流程
            logger.exception("清理已删除任务的输出目录失败：task_id=%s", task_id)

    async def _watch_progress(self, task_id: int, output_dir: Path | None) -> None:
        """引擎跑的时候，定期把 engine.log 里的**真实**进度搬进库并推给前端。

        解析不出（引擎还没打进度条 / 换了输出格式）就什么都不做——宁可让前端显示
        "引擎还没报进度"，也不编一个百分比出来。进度只增不减：引擎分阶段重跑时
        进度条会回到 0，落库时取历史最大值，避免进度条来回跳。
        """
        if output_dir is None:
            return
        log_path = output_dir / "engine.log"
        best_percent = 0.0
        last_eta: int | None = None
        while True:
            await asyncio.sleep(PROGRESS_POLL_SECONDS)
            parsed = progress_lib.progress_from_log(log_path)
            if parsed is None:
                continue
            percent = max(best_percent, parsed.percent)
            if percent <= best_percent and parsed.eta_seconds == last_eta:
                continue
            best_percent = percent
            last_eta = parsed.eta_seconds
            if not self._persist_progress(task_id, percent, parsed.eta_seconds):
                return  # 任务已经不在跑了（取消/删除/已结束），收工
            await self.bus.publish(
                task_id,
                {
                    "type": "progress",
                    "status": TaskState.IN_PROGRESS.value,
                    "progress": percent,
                    "stage": STAGE_TRANSLATING,
                    "eta_seconds": parsed.eta_seconds,
                    "engine_done": parsed.done,
                    "engine_total": parsed.total,
                    "engine_rate": parsed.rate,
                },
            )

    def _persist_progress(
        self, task_id: int, progress: float, eta_seconds: int | None
    ) -> bool:
        """把进度落库；返回任务是否仍在进行中。"""
        try:
            with SessionLocal() as session:
                task = session.get(Task, task_id)
                if task is None or task.status != TaskState.IN_PROGRESS.value:
                    return False
                task.progress = progress
                task.eta_seconds = eta_seconds
                task.stage = STAGE_TRANSLATING
                session.commit()
            if self._decouple_enabled():
                job_id = self._active_job_ids.get(task_id)
                if job_id is not None:
                    try:
                        from .decouple.translation import TranslationBoundary

                        TranslationBoundary().update_progress(
                            job_id, max(0.0, min(1.0, float(progress))) * 100.0
                        )
                    except Exception:  # noqa: BLE001 - 进度落库失败不影响翻译
                        logger.exception(
                            "写解耦翻译进度失败：task_id=%s", task_id
                        )
            return True
        except Exception:  # noqa: BLE001 - 进度写不进去也不能影响翻译本身
            logger.exception("写进度失败：task_id=%s", task_id)
            return True

    # ---- 解耦翻译边界（默认关闭：以下方法一个都不会被调用） ----
    @staticmethod
    def _decouple_enabled() -> bool:
        from .config import settings

        return bool(getattr(settings, "docwise_decouple_enabled", False))

    def _decouple_begin(self, task_id: int) -> int | None:
        """解耦开启时：确保 Document/TranslationJob 存在并置 in_progress。

        只写 ``documents``（旧任务→文档身份映射，缺失时补齐）与 translation
        三表；**不写** Evidence/Chunk/Table/ParseArtifact。失败只记日志，不影响
        旧翻译链路。
        """
        try:
            from .decouple.translation import TranslationBoundary
            from .models import Document, Task

            with SessionLocal() as session:
                task = session.get(Task, task_id)
                if task is None or task.user_id is None:
                    return None
                doc = session.scalar(
                    select(Document).where(Document.legacy_task_id == task_id)
                )
                if doc is None:
                    doc = Document(
                        legacy_task_id=task_id,
                        user_id=task.user_id,
                        filename=task.filename,
                        source_path=task.original_path,
                        source_lang=task.source_lang or "en",
                        target_lang=task.target_lang or "zh",
                        status="active",
                        archived_at=task.archived_at,
                        deleted_at=task.deleted_at,
                        created_at=task.created_at or utc_now(),
                        updated_at=utc_now(),
                    )
                    session.add(doc)
                    session.commit()
                    session.refresh(doc)
                document_id = int(doc.document_id)
                tier = task.tier or "fast"
                source_lang = task.source_lang or "en"
                target_lang = task.target_lang or "zh"

            boundary = TranslationBoundary()
            job = boundary.create_job(
                document_id=document_id,
                legacy_task_id=task_id,
                tier=tier,
                source_lang=source_lang,
                target_lang=target_lang,
                engine="legacy-worker",
            )
            if job.status != "pending":
                job = boundary.reset_job(
                    job.translation_job_id,
                    tier=tier,
                    source_lang=source_lang,
                    target_lang=target_lang,
                    engine="legacy-worker",
                )
            running = boundary.mark_running(job.translation_job_id)
            self._active_job_ids[task_id] = running.translation_job_id
            return running.translation_job_id
        except Exception:  # noqa: BLE001 - 登记失败不影响翻译本身
            logger.exception(
                "解耦翻译任务登记失败（不影响翻译本身）：task_id=%s", task_id
            )
            return None

    def _record_decouple_result(
        self, task_id: int, result: TranslationResult
    ) -> None:
        """解耦开启时：把引擎结果登记为 TranslationArtifact/Binding（不写证据表）。"""
        try:
            from .decouple.translation import TranslationBoundary

            boundary = TranslationBoundary()
            job = boundary.get_job_by_legacy_task_id(task_id)
            if job is None:
                job_id = self._decouple_begin(task_id)
                if job_id is None:
                    return
                job = boundary.get_job(job_id)
            if job is None:
                return
            terminal = _status_value(result.status)
            if terminal == TaskState.COMPLETED.value:
                bindings = [
                    {
                        "evidence_key": f"ev:{job.document_id}:{block.block_id}",
                        "translated_text": block.translated,
                        "status": "ok",
                    }
                    for block in result.blocks
                    if block.translated
                ]
                boundary.complete_job(
                    job.translation_job_id,
                    translated_path=(
                        str(result.translated_path)
                        if result.translated_path
                        else None
                    ),
                    dual_path=(
                        str(result.dual_path) if result.dual_path else None
                    ),
                    bindings=bindings,
                )
            elif terminal == TaskState.CANCELLED.value:
                boundary.cancel_job(job.translation_job_id, result.error)
            else:
                boundary.fail_job(
                    job.translation_job_id,
                    result.error or "translation_failed",
                )
        except Exception:  # noqa: BLE001 - 翻译边界失败不影响旧链路落库
            logger.exception(
                "解耦翻译结果落库失败（不影响旧链路）：task_id=%s", task_id
            )

    def _record_decouple_terminal(
        self, task_id: int, error: str | None, *, cancelled: bool
    ) -> None:
        """解耦开启时：失败/取消只改 TranslationJob 状态，不级联任何证据。"""
        try:
            from .decouple.translation import TranslationBoundary

            boundary = TranslationBoundary()
            job = boundary.get_job_by_legacy_task_id(task_id)
            if job is None:
                return
            if cancelled:
                boundary.cancel_job(job.translation_job_id, error or "已取消")
            else:
                boundary.fail_job(
                    job.translation_job_id, error or "translation_failed"
                )
        except Exception:  # noqa: BLE001
            logger.exception(
                "解耦翻译失败状态落库失败（不影响旧链路）：task_id=%s", task_id
            )

    def _persist_result(self, task_id: int, result: TranslationResult) -> None:
        with SessionLocal() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            for block in result.blocks:
                session.add(
                    TaskBlock(
                        task_id=task_id,
                        block_id=block.block_id,
                        text=block.text,
                        status=block.status,
                        translated=block.translated,
                        error=block.error,
                        # 版面信号原样入库（没有就是 None）：判定规则将来改，
                        # 有信号的块一起受益，不用重跑引擎
                        layout=block.layout,
                    )
                )
            terminal = _status_value(result.status)
            task.status = terminal
            task.progress = result.progress
            task.error_message = result.error
            # 诚实性：记下这批字是文字层还是 OCR 认的（界面据此如实说明）
            task.text_source = result.mode
            # 版面区域（任务 A）：引擎带回来的每页类别 + 矩形，原样入库。
            # 与块 layout 一样**只存原始量**——分级规则将来改，老任务不用重跑。
            task.regions = result.regions
            # 文档结构（M6 / C1）：标题层级 + 参考文献条目，同样是引擎给的原始量。
            # **缺了就是 None**（老任务、引擎那条路还没接上），界面按既有行为退回。
            task.structure = result.structure
            task.translated_path = (
                str(result.translated_path) if result.translated_path else None
            )
            task.dual_translated_path = (
                str(result.dual_path) if result.dual_path else None
            )
            # 终态：不再有"阶段"与"预计剩余"，耗时由 started_at/finished_at 决定
            task.stage = None
            task.eta_seconds = None
            task.finished_at = utc_now()
            _record_history(session, task_id, terminal, result.error)
            session.commit()
            session.refresh(task)
            # 台账要用的值**先取好**（出了 with，task 就与会话脱钩了）
            owner_id = task.user_id
            blocks_total = len(result.blocks)
            blocks_translated = sum(1 for block in result.blocks if block.translated)
            pipeline_mode = result.mode

        if self._decouple_enabled():
            self._record_decouple_result(task_id, result)

        self._record_pipeline_events(
            task_id=task_id,
            owner_id=owner_id,
            terminal=terminal,
            mode=pipeline_mode,
            blocks_total=blocks_total,
            blocks_translated=blocks_translated,
            error=result.error,
        )
        # 阶段1 B1：开关打开时，新任务落库后自动回填源 PDF 文字层里缺失的块。
        # 默认关闭（零额外查询/零副作用）；失败只记日志，不影响任务终态。
        from .config import settings

        if settings.docwise_stage1_evidence_backfill:
            try:
                from .services.evidence_coverage import apply_backfill_blocks

                with SessionLocal() as backfill_session:
                    outcome = apply_backfill_blocks(task_id, db=backfill_session)
                logger.info(
                    "证据回填完成：task_id=%s inserted=%s skipped=%s reason=%s",
                    task_id,
                    outcome.get("inserted"),
                    outcome.get("skipped"),
                    outcome.get("reason"),
                )
            except Exception:  # noqa: BLE001 - 回填失败不得影响任务终态
                logger.exception("证据回填失败（不影响任务终态）：task_id=%s", task_id)

    @staticmethod
    def _record_pipeline_events(
        *,
        task_id: int,
        owner_id: int | None,
        terminal: str,
        mode: str | None,
        blocks_total: int,
        blocks_translated: int,
        error: str | None,
    ) -> None:
        """把「取字 / OCR / 翻译」这三件**真发生过**的事写进台账（M2 写 / M5 读）。

        ⚠️ 只记真实发生的事：

        - 没跑完（failed / cancelled）→ 写**未完成**，不写"翻译完成"；
        - 扫描件那条路写 `ocr`，文字层写 `extract`（`mode` 由引擎给，
          见 `TranslationResult`）；
        - **块级译文为 0 时不许写"翻译完成"**（中文文献本来就不翻译，
          只如实说这一篇没有块级译文）。
        """
        if not owner_id:
            return
        if terminal != TaskState.COMPLETED.value:
            record_event(
                user_id=owner_id,
                task_id=task_id,
                stage="translate",
                actor="api",
                tool="engine",
                summary=f"引擎处理未完成（{terminal}）：{error or '未给出原因'}",
                payload={"status": terminal, "mode": mode},
            )
            return

        if mode == "ocr":
            record_event(
                user_id=owner_id,
                task_id=task_id,
                stage="ocr",
                actor="local",
                tool="local-ocr",
                summary=f"OCR 识别：{blocks_total} 段（本地模型，离线）",
                payload={"blocks": blocks_total},
            )
        else:
            record_event(
                user_id=owner_id,
                task_id=task_id,
                stage="extract",
                actor="local",
                tool="text-layer",
                summary=f"抽取文字层：{blocks_total} 块",
                payload={"blocks": blocks_total},
            )

        if blocks_translated:
            record_event(
                user_id=owner_id,
                task_id=task_id,
                stage="translate",
                actor="api",
                tool="engine",
                summary=f"翻译完成：{blocks_translated}/{blocks_total} 块有译文",
                payload={"blocks": blocks_total, "translated": blocks_translated},
            )
        elif blocks_total:
            # ⚠️ 不写"翻译完成"、也不猜语言：只如实说这一篇没有块级译文
            record_event(
                user_id=owner_id,
                task_id=task_id,
                stage="extract",
                actor="local",
                tool="engine",
                summary=f"该篇未产生块级译文：{blocks_total} 块按原文入库",
                payload={"blocks": blocks_total, "translated": 0},
            )

    def _persist_failure(self, task_id: int, error: str) -> None:
        with SessionLocal() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            task.status = TaskState.FAILED.value
            task.progress = 0.0
            task.error_message = error
            task.stage = None
            task.eta_seconds = None
            task.finished_at = utc_now()
            _record_history(session, task_id, TaskState.FAILED.value, error)
            session.commit()
            owner_id = task.user_id

        if self._decouple_enabled():
            self._record_decouple_terminal(task_id, error, cancelled=False)

        # 台账：失败也要如实记（否则台账上会"看起来一切正常"）
        record_event(
            user_id=owner_id,
            task_id=task_id,
            stage="translate",
            actor="api",
            tool="engine",
            summary=f"处理失败：{error}",
            payload={"status": TaskState.FAILED.value},
        )

    def _persist_cancelled(self, task_id: int) -> None:
        """落库为"已取消"——取消不算失败，也不覆盖别的终态。"""
        with SessionLocal() as session:
            task = session.get(Task, task_id)
            if task is None:
                return
            task.status = TaskState.CANCELLED.value
            task.progress = 0.0
            task.error_message = "已取消"
            task.stage = None
            task.eta_seconds = None
            task.finished_at = utc_now()
            _record_history(session, task_id, TaskState.CANCELLED.value, "用户取消")
            session.commit()

        if self._decouple_enabled():
            self._record_decouple_terminal(task_id, "已取消", cancelled=True)


class VisionWorkerRuntime:
    """WeKnora v2 视觉补读 worker 的生命周期管理（A-W3 接线；默认关闭）。

    仅当 `docwise_weknora_v2_enabled` 与 `docwise_weknora_vision_worker_enabled`
    同时为 true 时才启动后台轮询线程；任一为 false 时 `start()` 直接返回 False
    （不建线程、不阻塞启动）。重复 `start()` 有防护，`stop()` 幂等且优雅退出。
    """

    def __init__(self, *, poll_interval: float = 2.0, lease_seconds: int = 120) -> None:
        self._poll_interval = poll_interval
        self._lease_seconds = lease_seconds
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None

    @staticmethod
    def _enabled() -> bool:
        from .config import settings

        return bool(
            getattr(settings, "docwise_weknora_v2_enabled", False)
            and getattr(settings, "docwise_weknora_vision_worker_enabled", False)
        )

    @property
    def running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive())

    def start(self) -> bool:
        """按开关启动轮询线程；已启动或开关关闭返回 False。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            if not self._enabled():
                return False
            try:
                from .decouple.vision_worker import VisionIngestWorker

                worker = VisionIngestWorker(
                    poll_interval=self._poll_interval,
                    lease_seconds=self._lease_seconds,
                )
                stop_event = threading.Event()
                thread = threading.Thread(
                    target=worker.poll_forever,
                    kwargs={"stop_event": stop_event},
                    name="weknora-vision-ingest-worker",
                    daemon=True,
                )
                thread.start()
            except Exception:  # noqa: BLE001 - 启动失败不能拖垮主服务
                logger.exception("视觉补读 worker 启动失败（忽略，不影响主服务）")
                return False
            self._stop_event = stop_event
            self._thread = thread
            logger.info("视觉补读 worker 已启动（轮询间隔 %.1fs）", self._poll_interval)
            return True

    def stop(self, timeout: float = 5.0) -> None:
        """通知轮询线程退出并等待收敛（幂等）。"""
        with self._lock:
            thread, stop_event = self._thread, self._stop_event
            self._thread = None
            self._stop_event = None
        if stop_event is not None:
            stop_event.set()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                logger.warning("视觉补读 worker 未在 %.1fs 内退出", timeout)
