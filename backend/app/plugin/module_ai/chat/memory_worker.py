"""聊天的记忆提取发件箱：按用户顺序调度，校验来源后原子写入记忆。"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta
from time import monotonic
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.v1.module_system.user.model import UserModel
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session, execute_dml
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_ai.config import async_validate_model_base_url
from app.plugin.module_ai.config import settings as ai_settings
from app.plugin.module_ai.memory.public import MemoryExtractor, MemoryService, has_extractable_user_statement

from .model import ChatSessionModel
from .model import MemoryExtractionJobModel as Job
from .model_config_service import get_active_chat_model_config, load_runtime_chat_model_config
from .rag import get_cached_chat_model
from .tracing import ai_trace, llm_trace_config
from .usage import usage_context

MEMORY_WORKERS = 4
MEMORY_TIMEOUT_SECONDS = 90
MEMORY_LEASE_SECONDS = 120
MEMORY_POLL_SECONDS = 1
MEMORY_MAX_ATTEMPTS = 3
CONFIG_REFRESH_TTL_SECONDS = 5.0
_workers: set[asyncio.Task] = set()
_wake: asyncio.Event | None = None
_stopping = False
_last_config_refresh_at = 0.0
_config_refresh_lock: asyncio.Lock | None = None


def _get_config_refresh_lock() -> asyncio.Lock:
    global _config_refresh_lock
    if _config_refresh_lock is None:
        _config_refresh_lock = asyncio.Lock()
    return _config_refresh_lock


def _parse_numeric_user_id(raw_user_id: Any) -> int | None:
    text = str(raw_user_id or "").strip()
    if text.isdigit():
        return int(text)
    return None


def _next_quota_reset_time() -> datetime:
    """计算次日 00:05（Asia/Shanghai）对应的本地 naive 时间，供配额耗尽任务安全延后。"""
    tz = ZoneInfo("Asia/Shanghai")
    now_sh = datetime.now(tz)
    next_day = (now_sh + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
    return next_day.astimezone().replace(tzinfo=None)


async def _refresh_chat_model_config(*, force: bool = False) -> None:
    """多 Worker 部署下加锁低频刷新持久化聊天模型配置，避免惊群与长期沿用旧地址或旧 API Key。"""
    global _last_config_refresh_at
    now = monotonic()
    if not force and _last_config_refresh_at > 0 and now - _last_config_refresh_at < CONFIG_REFRESH_TTL_SECONDS:
        return
    async with _get_config_refresh_lock():
        now = monotonic()
        if not force and _last_config_refresh_at > 0 and now - _last_config_refresh_at < CONFIG_REFRESH_TTL_SECONDS:
            return
        try:
            async with async_db_session() as db:
                await load_runtime_chat_model_config(AuthSchema(db=db, check_data_scope=False))
                await db.rollback()
            _last_config_refresh_at = monotonic()
        except Exception as exc:
            logger.warning("记忆提取刷新模型配置失败，暂用当前缓存配置: error_type={}", type(exc).__name__)


async def get_dead_memory_job_count() -> int:
    """统计处于死信状态的记忆提取任务数量，便于运维监控。"""
    async with async_db_session() as db:
        count = await db.scalar(select(func.count(Job.id)).where(Job.status == "dead"))
        return int(count or 0)


async def cleanup_dead_memory_jobs(*, retention_days: int = 30) -> int:
    """清理超过保留期的死信记忆提取任务，防止队列长期堆积。"""
    cutoff = datetime.now() - timedelta(days=max(1, retention_days))
    async with async_db_session() as db, db.begin():
        result = await execute_dml(
            db,
            delete(Job).where(Job.status == "dead", Job.available_at < cutoff),
        )
        return int(result.rowcount or 0)


def wake_memory_worker() -> None:
    if _wake is not None:
        _wake.set()


async def _finish_sql(operation):
    """先等待短 SQL 事务结束，再向上传播工作任务取消。"""
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with suppress(Exception):
            await task
        raise


async def claim_memory_job() -> Job | None:
    now = datetime.now()
    older = aliased(Job)
    # 每个用户仅允许执行最早的未完成轮次，跨进程也遵循此约束。
    no_older = (
        ~select(older.id)
        .where(
            older.user_id == Job.user_id,
            older.id < Job.id,
            older.status == "pending",
        )
        .exists()
    )
    available = (
        Job.status == "pending",
        Job.available_at <= now,
        or_(Job.lease_until.is_(None), Job.lease_until <= now),
    )
    async with async_db_session() as db, db.begin():
        job = await db.scalar(select(Job).where(*available, no_older).order_by(Job.id).limit(1))
        if job is None:
            return None
        user_id = job.user_id
        numeric_user_id = _parse_numeric_user_id(user_id)
        if numeric_user_id is None:
            logger.warning("记忆提取任务包含非法 user_id，已直接标记 dead: job_id={}", job.id)
            await execute_dml(
                db,
                update(Job)
                .where(Job.id == job.id, Job.status == "pending")
                .values(
                    status="dead",
                    token=None,
                    lease_until=None,
                    error_message="invalid_user_id",
                )
                .execution_options(synchronize_session=False),
            )
            return None
        # 较晚提交的旧任务可能在新任务已被认领后才可见。
        # 通过用户行锁串行化认领，并使用当前加锁读取，避免读取过期快照。
        await db.execute(
            update(UserModel)
            .where(UserModel.id == numeric_user_id)
            .values(
                id=UserModel.id,
                updated_time=UserModel.updated_time,
            )
        )
        job = await db.scalar(
            select(Job)
            .where(Job.user_id == user_id, Job.status == "pending")
            .order_by(Job.id)
            .limit(1)
            .with_for_update()
        )
        running = await db.scalar(
            select(Job.id)
            .where(
                Job.user_id == user_id,
                Job.lease_until > now,
            )
            .limit(1)
            .with_for_update()
        )
        if (
            job is None
            or running is not None
            or job.available_at > now
            or (job.lease_until is not None and job.lease_until > now)
        ):
            return None
        token = uuid4().hex
        claimed = await execute_dml(
            db,
            update(Job)
            .where(
                Job.id == job.id,
                *available,
            )
            .values(
                token=token,
                lease_until=now + timedelta(seconds=MEMORY_LEASE_SECONDS),
                attempts=Job.attempts + 1,
            )
            .execution_options(synchronize_session=False),
        )
        if claimed.rowcount != 1:
            return None
        await db.refresh(job)
        # 即使部署环境在提交时使 ORM 状态过期，此数据对象仍须可读。
        db.expunge(job)
        return job


async def _source_exists(db: AsyncSession, job: Job) -> bool:
    numeric_user_id = _parse_numeric_user_id(job.user_id)
    if numeric_user_id is None:
        return False
    return (
        await db.scalar(
            select(ChatSessionModel.id).where(
                ChatSessionModel.session_id == job.session_id,
                ChatSessionModel.user_id == job.user_id,
                ChatSessionModel.is_deleted.is_(False),
                select(UserModel.id).where(UserModel.id == numeric_user_id, UserModel.is_deleted.is_(False)).exists(),
            )
        )
        is not None
    )


async def _apply_job(job: Job, actions) -> dict[str, int]:
    empty_stats = {"saved": 0, "deleted": 0, "conflicts": 0, "limit_skipped": 0, "sensitive_skipped": 0}
    async with async_db_session() as db, db.begin():
        owned = await execute_dml(
            db,
            update(Job)
            .where(
                Job.id == job.id,
                Job.token == job.token,
                Job.lease_until > datetime.now(),
            )
            .values(lease_until=Job.lease_until),
        )
        if owned.rowcount != 1:
            return empty_stats
        stats = empty_stats
        if await _source_exists(db, job):
            svc = MemoryService.for_user(db, job.user_id)
            await svc.apply_extracted_actions(
                actions,
                job_created_at=getattr(job, "created_at", None),
                max_memories=ai_settings.AI_MEMORY_MAX_PER_USER,
            )
            stats = dict(svc.last_apply_stats)
        # 任务完成与全部记忆写入共用一次提交，避免响应丢失后重复执行操作。
        await db.execute(delete(Job).where(Job.id == job.id, Job.token == job.token))
        return stats


async def process_memory_job(job: Job) -> None:
    try:
        numeric_user_id = _parse_numeric_user_id(job.user_id)
        if numeric_user_id is None:
            logger.warning("记忆提取任务 user_id 非法，直接标记 dead: job_id={}", job.id)
            await _finish_sql(_mark_job_dead(job, error_message="invalid_user_id"))
            return
        async with (
            asyncio.timeout(MEMORY_TIMEOUT_SECONDS),
            ai_trace(
                "ai_memory_extraction",
                run_type="chain",
                inputs={"job_id": job.id, "message_chars": len(job.user_message or "")},
                tags=["ai_memory", "background"],
                metadata={"session_id": job.session_id, "run_id": job.run_id},
            ) as trace_run,
        ):
            active, existing = await _finish_sql(_load_memories(job))
            if not active:
                await _finish_sql(_apply_job(job, []))
                if trace_run is not None:
                    trace_run.end(outputs={"skipped": True, "reason": "source_inactive", "action_count": 0})
                return
            if not has_extractable_user_statement(job.user_message):
                await _finish_sql(_apply_job(job, []))
                if trace_run is not None:
                    trace_run.end(
                        outputs={"skipped": True, "reason": "no_extractable_user_statement", "action_count": 0}
                    )
                return
            await _refresh_chat_model_config()
            await async_validate_model_base_url(get_active_chat_model_config().base_url)
            with (
                usage_context(numeric_user_id, "memory"),
                llm_trace_config(
                    run_name="memory_extract_llm",
                    tags=["ai_memory", "llm"],
                    metadata={"session_id": job.session_id, "run_id": job.run_id},
                ),
            ):
                extractor = MemoryExtractor(chat_model=get_cached_chat_model())
                actions = await extractor.extract_actions(
                    user_message=job.user_message,
                    assistant_response="",
                    existing_memories=existing,
                )
            apply_stats = await _finish_sql(_apply_job(job, actions))
            if trace_run is not None:
                trace_run.end(
                    outputs={
                        "skipped": False,
                        "action_count": len(actions),
                        "raw_actions": extractor.last_stats.get("raw", 0),
                        "rejected_actions": extractor.last_stats.get("rejected", 0),
                        "sensitive_rejected": extractor.last_stats.get("sensitive_rejected", 0),
                        **apply_stats,
                    }
                )
    except asyncio.CancelledError:
        # 优雅停机/重启释放租约并退回 attempts，避免发布抖动误耗重试预算。
        await _finish_sql(_retry_job(job, immediate=True, refund_attempt=True))
        raise
    except CustomException as exc:
        err_code = exc.data.get("error_code") if isinstance(exc.data, dict) else None
        if exc.status_code == 429 and err_code == "ai_daily_quota_exceeded":
            next_reset = _next_quota_reset_time()
            logger.warning("记忆提取因每日配额耗尽延后至次日: job_id={} error_code={}", job.id, err_code)
            await _finish_sql(
                _retry_job(job, defer_until=next_reset, refund_attempt=True, error_hint="ai_daily_quota_exceeded")
            )
            return
        if exc.status_code == 429 and err_code == "ai_rate_limited":
            retry_after = int(exc.data.get("retry_after") or 60) if isinstance(exc.data, dict) else 60
            defer_at = datetime.now() + timedelta(seconds=max(5, min(retry_after, 300)))
            logger.warning("记忆提取触发 QPS 限流，延后重试: job_id={} error_code={}", job.id, err_code)
            await _finish_sql(
                _retry_job(job, defer_until=defer_at, refund_attempt=True, error_hint="ai_rate_limited")
            )
            return
        err_hint = f"{type(exc).__name__}:{err_code or exc.status_code}"
        logger.warning("记忆提取失败，任务保留待重试: job_id={} error={}", job.id, err_hint)
        await _finish_sql(_retry_job(job, error_hint=err_hint))
    except Exception as exc:
        err_hint = type(exc).__name__
        logger.warning("记忆提取失败，任务保留待重试: job_id={} error_type={}", job.id, err_hint)
        await _finish_sql(_retry_job(job, error_hint=err_hint))


async def _load_memories(job: Job):
    async with async_db_session() as db, db.begin():
        owned = await db.scalar(
            select(Job.id).where(
                Job.id == job.id,
                Job.token == job.token,
                Job.lease_until > datetime.now(),
            )
        )
        if owned is None:
            return False, []
        active = await _source_exists(db, job)
        existing = (
            await MemoryService.for_user(db, job.user_id).get_active_memories(
                limit=ai_settings.AI_MEMORY_MAX_PER_USER
            )
            if active
            else []
        )
        return active, existing


async def _mark_job_dead(job: Job, *, error_message: str) -> None:
    async with async_db_session() as db, db.begin():
        await db.execute(
            update(Job)
            .where(Job.id == job.id, Job.token == job.token)
            .values(
                status="dead",
                token=None,
                lease_until=None,
                error_message=error_message[:255],
            )
        )


async def _retry_job(
    job: Job,
    *,
    immediate: bool = False,
    defer_until: datetime | None = None,
    refund_attempt: bool = False,
    error_hint: str | None = None,
) -> None:
    if defer_until is not None:
        available_at = defer_until
        terminal = False
    else:
        delay = 0 if immediate else min(300, 2 ** min(job.attempts, 8))
        available_at = datetime.now() + timedelta(seconds=delay)
        terminal = not immediate and not refund_attempt and job.attempts >= MEMORY_MAX_ATTEMPTS
    next_attempts = max(0, job.attempts - 1) if refund_attempt else job.attempts
    err_msg = None
    if terminal:
        err_msg = f"记忆提取失败，已达到最大重试次数（{error_hint}）" if error_hint else "记忆提取失败，已达到最大重试次数"
    elif error_hint:
        err_msg = f"pending_retry:{error_hint}"[:255]
    async with async_db_session() as db, db.begin():
        await db.execute(
            update(Job)
            .where(Job.id == job.id, Job.token == job.token)
            .values(
                status="dead" if terminal else "pending",
                token=None,
                lease_until=None,
                attempts=next_attempts,
                available_at=available_at,
                error_message=err_msg,
            )
        )


async def _run_worker() -> None:
    wake = _wake
    if wake is None:
        raise RuntimeError("记忆任务队列未初始化")
    while not _stopping:
        try:
            claim = asyncio.create_task(claim_memory_job())
            try:
                job = await asyncio.shield(claim)
            except asyncio.CancelledError:
                with suppress(Exception):
                    job = await claim
                    if job is not None:
                        await _finish_sql(_retry_job(job, immediate=True, refund_attempt=True))
                raise
            if job is not None:
                await process_memory_job(job)
                continue
        except Exception:
            logger.warning("记忆任务队列暂不可用，稍后重试")
        try:
            await asyncio.wait_for(wake.wait(), timeout=MEMORY_POLL_SECONDS)
        except TimeoutError:
            pass
        wake.clear()


async def initialize_memory_worker() -> None:
    global _wake, _stopping
    if _workers:
        return
    async with async_db_session() as db:
        await db.execute(select(Job.id).limit(1))
    _wake = asyncio.Event()
    _stopping = False
    for index in range(MEMORY_WORKERS):
        task = asyncio.create_task(_run_worker(), name=f"memory-extraction-{index}")
        _workers.add(task)


async def stop_memory_extraction() -> None:
    global _wake, _stopping
    _stopping = True
    tasks = tuple(_workers)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _workers.clear()
    _wake = None
