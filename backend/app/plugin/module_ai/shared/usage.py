"""独立于聊天和会话事务，统计每次服务商调用尝试。"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, date, datetime
from functools import wraps
from time import monotonic
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import async_db_session, execute_dml
from app.core.exceptions import CustomException
from app.core.http_limit import get_redis_client, memory_fallback_hit
from app.core.logger import logger
from app.plugin.module_ai.config import settings as ai_settings

from .usage_model import AiUsageDailyModel, AiUsageQuotaModel, AiUsageRecordModel

_usage_owner: ContextVar[tuple[int, str] | None] = ContextVar("ai_usage_owner", default=None)
_before_send: ContextVar[Callable[[], Awaitable[None]] | None] = ContextVar("ai_before_send", default=None)

AI_QPS_WINDOW_SECONDS = 60
_AI_QPS_INCR_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
local ttl = redis.call('TTL', KEYS[1])
if count == 1 or ttl == -1 then
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1]))
    ttl = tonumber(ARGV[1])
end
return {count, ttl}
"""
_last_qps_warn_at: float = 0.0
_QPS_WARN_INTERVAL_SECONDS = 30.0


def _ai_qps_key(user_id: int) -> str:
    digest = hashlib.sha256(str(int(user_id)).encode("utf-8")).hexdigest()
    return f"ai:qps:{digest}"


def _warn_qps_fallback(message: str, exc: BaseException | None = None) -> None:
    global _last_qps_warn_at
    now = monotonic()
    if now - _last_qps_warn_at < _QPS_WARN_INTERVAL_SECONDS:
        return
    _last_qps_warn_at = now
    if exc is not None:
        logger.warning("{}: {}: {}", message, type(exc).__name__, exc)
    else:
        logger.warning("{}", message)


def _get_qps_redis() -> Any | None:
    return get_redis_client()


async def _incr_ai_qps_counter(redis: Any, key: str, seconds: int) -> tuple[int, int]:
    """原子执行 INCR 并在首次或 ttl==-1 时补齐 EXPIRE，避免永久锁死用户。"""
    try:
        result = await redis.eval(_AI_QPS_INCR_SCRIPT, 1, key, str(seconds))
        if isinstance(result, (list, tuple)) and len(result) == 2:
            return int(result[0]), int(result[1])
    except Exception as exc:
        err_text = str(exc).lower()
        unsupported = isinstance(exc, (AttributeError, NotImplementedError, TypeError)) or (
            "unknown command" in err_text and "eval" in err_text
        )
        if not unsupported:
            raise

    # 兼容不支持 Lua eval 的轻量测试替身（如未装 lupa 的 fakeredis）。
    count = int(await redis.incr(key))
    ttl = -1
    if hasattr(redis, "ttl"):
        raw_ttl = await redis.ttl(key)
        if isinstance(raw_ttl, int):
            ttl = raw_ttl
    if count == 1 or ttl == -1:
        await redis.expire(key, seconds)
        ttl = seconds
    return count, ttl


def _raise_ai_rate_limited(retry_after: int) -> None:
    seconds = max(1, int(retry_after))
    retry_after_str = str(seconds)
    raise CustomException(
        msg="AI 调用过于频繁，请稍后重试",
        status_code=429,
        data={
            "error_code": "ai_rate_limited",
            "Retry-After": retry_after_str,
            "retry_after": seconds,
        },
        headers={"Retry-After": retry_after_str},
    )


async def enforce_ai_qps_limit(user_id: int) -> None:
    """在扣减 DB 自然日配额前校验按用户维度的分钟级 QPS 限流。"""
    limit = int(ai_settings.AI_QPS_LIMIT_PER_MIN)
    if limit <= 0:
        return
    seconds = AI_QPS_WINDOW_SECONDS
    key = _ai_qps_key(user_id)
    redis = _get_qps_redis()
    if redis is None:
        _warn_qps_fallback("AI QPS 限流未获取到 Redis 客户端，切换进程内有界内存兜底")
        allowed, retry_after_ms = memory_fallback_hit(key, limit, seconds)
        if not allowed:
            _raise_ai_rate_limited((retry_after_ms + 999) // 1000)
        return
    try:
        count, ttl = await _incr_ai_qps_counter(redis, key, seconds)
        if count > limit:
            _raise_ai_rate_limited(ttl if ttl > 0 else seconds)
    except CustomException:
        raise
    except Exception as exc:
        _warn_qps_fallback("AI QPS 限流 Redis 异常，切换进程内有界内存兜底", exc)
        allowed, retry_after_ms = memory_fallback_hit(key, limit, seconds)
        if not allowed:
            _raise_ai_rate_limited((retry_after_ms + 999) // 1000)


@contextmanager
def usage_context(user_id: int, purpose: str = "chat", *, before_send: Callable[[], Awaitable[None]] | None = None):
    token = _usage_owner.set((int(user_id), purpose))
    guard_token = _before_send.set(before_send)
    try:
        yield
    finally:
        _before_send.reset(guard_token)
        _usage_owner.reset(token)


def track_chat_usage(function):
    @wraps(function)
    async def wrapped(self, *args, **kwargs):
        with (
            usage_context(self.auth.user.id)
            if getattr(getattr(self.auth, "user", None), "id", None) is not None
            else nullcontext()
        ):
            return await function(self, *args, **kwargs)

    return wrapped


def track_stream_usage(function):
    @wraps(function)
    async def wrapped(self, *args, **kwargs):
        with (
            usage_context(self.auth.user.id)
            if getattr(getattr(self.auth, "user", None), "id", None) is not None
            else nullcontext()
        ):
            iterator = function(self, *args, **kwargs)
            try:
                async for item in iterator:
                    yield item
            finally:
                await iterator.aclose()

    return wrapped


def usage_day() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


async def reserve_call(config: Any, purpose: str) -> tuple[int, int, date]:
    owner = _usage_owner.get()
    if owner is None:
        raise CustomException(msg="模型调用缺少用户身份", status_code=403)
    user_id, scope = owner
    await enforce_ai_qps_limit(user_id)
    day = usage_day()
    async with async_db_session() as db, db.begin():
        # 在保存点内尝试创建；唯一键使并发的首次调用串行执行。
        try:
            async with db.begin_nested():
                db.add(AiUsageDailyModel(user_id=user_id, day=day, calls=0))
                await db.flush()
        except IntegrityError:
            pass
        limit = select(AiUsageQuotaModel.daily_limit).where(AiUsageQuotaModel.user_id == user_id).scalar_subquery()
        result = await execute_dml(
            db,
            update(AiUsageDailyModel)
            .where(
                AiUsageDailyModel.user_id == user_id,
                AiUsageDailyModel.day == day,
                or_(limit.is_(None), AiUsageDailyModel.calls < limit),
            )
            .values(calls=AiUsageDailyModel.calls + 1),
        )
        if result.rowcount != 1:
            raise CustomException(
                msg="今日 AI 调用额度已用完，请联系管理员",
                status_code=429,
                data={"error_code": "ai_daily_quota_exceeded"},
            )
        record = AiUsageRecordModel(
            user_id=user_id,
            day=day,
            started_at=datetime.now(UTC).replace(tzinfo=None),
            protocol=config.protocol,
            model=config.model,
            purpose=scope if scope != "chat" else purpose,
            status="pending",
        )
        db.add(record)
        await db.flush()
        return record.id, user_id, day


async def refund_call(user_id: int, day: date) -> None:
    """仅在确认尚未向供应商发出请求（如 before_send 拦截）时退回预扣的当日次数。"""
    try:
        async with asyncio.timeout(3), async_db_session() as db, db.begin():
            await execute_dml(
                db,
                update(AiUsageDailyModel)
                .where(
                    AiUsageDailyModel.user_id == user_id,
                    AiUsageDailyModel.day == day,
                    AiUsageDailyModel.calls > 0,
                )
                .values(calls=AiUsageDailyModel.calls - 1),
            )
    except Exception:
        logger.warning("AI 用量预扣回滚失败；不记录用户信息或认证信息")


def provider_tokens(message: Any) -> dict[str, int | None]:
    """使用 SDK 规范化元数据或服务商汇总值；缺失值保持未知。"""
    usage = getattr(message, "usage_metadata", None)
    if not usage:
        metadata = getattr(message, "response_metadata", {}) or {}
        usage = metadata.get("token_usage") or metadata.get("usage") or {}

    def token(*names):
        for name in names:
            value = usage.get(name)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
        return None

    return {
        "input_tokens": token("input_tokens", "prompt_tokens"),
        "output_tokens": token("output_tokens", "completion_tokens"),
        "total_tokens": token("total_tokens"),
    }


async def finish_call(record_id: int, started: float, status: str, response: Any) -> None:
    try:
        async with asyncio.timeout(3), async_db_session() as db, db.begin():
            await db.execute(
                update(AiUsageRecordModel)
                .where(AiUsageRecordModel.id == record_id)
                .values(
                    status=status, latency_ms=max(0, round((monotonic() - started) * 1000)), **provider_tokens(response)
                )
            )
    except Exception:
        # 保留预留记录并显示为待完成，避免丢失已计费的调用尝试。
        logger.warning("AI 用量结果写入失败，已保留预留记录；不记录模型响应或认证信息")


@asynccontextmanager
async def provider_call(config: Any, purpose: str) -> AsyncGenerator[dict[str, Any], None]:
    record_id, user_id, day = await reserve_call(config, purpose)
    started = monotonic()
    outcome: dict[str, Any] = {"response": None}
    status = "failed"
    should_refund = False
    try:
        # Quota reservation may block; recheck admission before the SDK sees the prompt.
        if (before_send := _before_send.get()) is not None:
            try:
                await before_send()
            except BaseException:
                should_refund = True
                raise
        yield outcome
        status = "succeeded"
    except (asyncio.CancelledError, GeneratorExit):
        status = "cancelled"
        raise
    finally:
        if should_refund:
            refund_task = asyncio.create_task(refund_call(user_id, day))
            try:
                await asyncio.shield(refund_task)
            except asyncio.CancelledError:
                await refund_task
                raise
        task = asyncio.create_task(finish_call(record_id, started, status, outcome["response"]))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise


async def usage_summary(user_id: int, day: date) -> dict[str, Any]:
    async with async_db_session() as db:
        limit = await db.scalar(select(AiUsageQuotaModel.daily_limit).where(AiUsageQuotaModel.user_id == user_id))
        calls = (
            await db.scalar(
                select(AiUsageDailyModel.calls).where(
                    AiUsageDailyModel.user_id == user_id, AiUsageDailyModel.day == day
                )
            )
            or 0
        )
        rows = (
            (
                await db.execute(
                    select(
                        AiUsageRecordModel.model,
                        AiUsageRecordModel.protocol,
                        AiUsageRecordModel.purpose,
                        AiUsageRecordModel.status,
                        func.count().label("calls"),
                        func.sum(AiUsageRecordModel.input_tokens).label("input_tokens"),
                        func.sum(AiUsageRecordModel.output_tokens).label("output_tokens"),
                        func.sum(AiUsageRecordModel.total_tokens).label("total_tokens"),
                        func.count(AiUsageRecordModel.total_tokens).label("known_usage_calls"),
                        func.avg(AiUsageRecordModel.latency_ms).label("latency_ms"),
                    )
                    .where(AiUsageRecordModel.user_id == user_id, AiUsageRecordModel.day == day)
                    .group_by(
                        AiUsageRecordModel.model,
                        AiUsageRecordModel.protocol,
                        AiUsageRecordModel.purpose,
                        AiUsageRecordModel.status,
                    )
                )
            )
            .mappings()
            .all()
        )
        return {
            "user_id": user_id,
            "day": day.isoformat(),
            "timezone": "Asia/Shanghai",
            "calls": calls,
            "daily_limit": limit,
            "remaining": max(0, limit - calls) if limit is not None else None,
            "items": [dict(row) for row in rows],
        }


async def set_quota(user_id: int, daily_limit: int | None) -> None:
    async with async_db_session() as db, db.begin():
        try:
            async with db.begin_nested():
                db.add(AiUsageQuotaModel(user_id=user_id, daily_limit=daily_limit))
                await db.flush()
        except IntegrityError:
            await db.execute(
                update(AiUsageQuotaModel).where(AiUsageQuotaModel.user_id == user_id).values(daily_limit=daily_limit)
            )
