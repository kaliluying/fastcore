"""Bounded, restartable execution; writes only run after explicit human approval."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager, nullcontext, suppress
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

import anyio
from langchain_core.messages import ToolMessage
from redis.asyncio import Redis
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.common.enums import RedisInitKeyConfig
from app.config.setting import settings
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session, execute_dml, supports_skip_locked
from app.core.dependencies import _build_permission_map, _check_token_online, _load_user_from_db
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.security import verify_session_credentials
from app.plugin.module_ai.config import settings as ai_settings
from app.plugin.module_ai.shared.model_runtime import prepare_tool_model

from .model import AgentApprovalModel as Approval
from .model import AgentEventModel as Event
from .model import AgentRunModel as Run
from .runtime_approval import (
    decide_approval_with_deps,
    find_approval_with_deps,
    propose_approval_with_deps,
    rejected_same_write_with_deps,
)
from .runtime_concurrency import (
    _acquire_agent_slot,
    _emit_event,
    _event_payload,
    _has_agent_capacity,
    _release_agent_slot,
    _try_acquire_agent_slot,
    get_agent_concurrency_stats,
    get_worker_wakeup,
    publish_run_event,
    reset_agent_concurrency,
    set_worker_wakeup,
    subscribe_run_events,
    wake_agent_worker,
)
from .runtime_constants import (
    _CHUNK_REDACT_TAIL_CHARS,
    _INTERNAL_DATASOURCE_REMINDER,
    _SHARED_SAFETY_RULES,
    ANALYSIS_INTERVAL,
    CHAT_AGENT_SYSTEM_PROMPT,
    LEASE_SECONDS,
    MAX_ANALYSIS_CHARS,
    MAX_ANALYSIS_UPDATES,
    MAX_ATTEMPTS,
    MAX_CONTEXT_CHARS,
    MAX_MODEL_CALLS,
    MAX_PREVIEW_CHANGES,
    MAX_PREVIEW_IDS,
    MAX_TOOL_CALLS,
    REJECTED,
    RUN_TIMEOUT,
    SYSTEM_PROMPT,
    TOOL_MESSAGES,
    EventCallback,
    RunStopped,
    _effective_allow_write_tools,
    _lease_seconds,
    _max_attempts,
    _max_model_calls,
    _max_tool_calls,
    _run_timeout,
    _stream_auth_interval,
    _worker_concurrency,
)
from .runtime_execution import ExecutionDeps, execute_run_with_deps, process_run_with_deps
from .runtime_streaming import (
    _estimate_chunk_chars,
    _extract_recent_user_queries,
    _safe_stream_prefix,
    _trace_metadata,
    assistant_message,
    bounded_preview,
    checkpoint,
    ensure_active_lease,
    request_analysis_with_deps,
    require_evidence_tools,
    resolve_available_tools_with_deps,
    response_text,
)
from .service import authorize_sources
from .tools import available_tools, permitted_tools, sanitized_arguments, validate_tool_arguments

__all__ = [
    "ANALYSIS_INTERVAL",
    "CHAT_AGENT_SYSTEM_PROMPT",
    "LEASE_SECONDS",
    "MAX_ANALYSIS_CHARS",
    "MAX_ANALYSIS_UPDATES",
    "MAX_ATTEMPTS",
    "MAX_CONTEXT_CHARS",
    "MAX_MODEL_CALLS",
    "MAX_PREVIEW_CHANGES",
    "MAX_PREVIEW_IDS",
    "MAX_TOOL_CALLS",
    "REJECTED",
    "RUN_TIMEOUT",
    "SYSTEM_PROMPT",
    "TOOL_MESSAGES",
    "EventCallback",
    "RunStopped",
    "_CHUNK_REDACT_TAIL_CHARS",
    "_INTERNAL_DATASOURCE_REMINDER",
    "_SHARED_SAFETY_RULES",
    "_acquire_agent_slot",
    "_build_permission_map",
    "_check_token_online",
    "_effective_allow_write_tools",
    "_emit_event",
    "_estimate_chunk_chars",
    "_event_payload",
    "_extract_recent_user_queries",
    "_has_agent_capacity",
    "_lease_seconds",
    "_load_user_from_db",
    "_max_attempts",
    "_max_model_calls",
    "_max_tool_calls",
    "_record",
    "_release_agent_slot",
    "_resolve_available_tools",
    "_resolve_tools",
    "_run_timeout",
    "_safe_stream_prefix",
    "_stream_auth_interval",
    "_trace_metadata",
    "_try_acquire_agent_slot",
    "_worker_concurrency",
    "ai_settings",
    "assistant_message",
    "async_db_session",
    "authorize_model_send",
    "authorize_sources",
    "available_tools",
    "bounded_preview",
    "checkpoint",
    "checkpoint_evidence_tools",
    "claim_run",
    "claim_specific_run",
    "decide_approval",
    "ensure_active_lease",
    "ensure_run_active",
    "execute_run",
    "find_approval",
    "get_agent_concurrency_stats",
    "initialize_agent_worker",
    "live_auth",
    "lock_active_run",
    "permitted_tools",
    "prepare_tool_model",
    "process_run",
    "propose_approval",
    "publish_run_event",
    "record",
    "rejected_same_write",
    "request_analysis",
    "require_evidence_tools",
    "reset_agent_concurrency",
    "response_text",
    "run_agent_stream",
    "sanitized_arguments",
    "subscribe_run_events",
    "supports_skip_locked",
    "validate_tool_arguments",
    "wake_agent_worker",
    "stop_agent_worker",
]

_workers: set[asyncio.Task[None]] = set()
_inline_tasks: set[asyncio.Task[None]] = set()
_redis: Redis | None = None


def _resolve_available_tools(
    run: Run,
    auth: AuthSchema,
    *,
    allow_write_tools: bool | None = None,
    recent_user_queries: Sequence[str] | None = None,
) -> dict[str, Any]:
    return resolve_available_tools_with_deps(
        run,
        auth,
        available_tools_fn=available_tools,
        allow_write_tools=allow_write_tools,
        recent_user_queries=recent_user_queries,
    )


def _resolve_tools(
    run: Run,
    auth: AuthSchema,
    *,
    allow_write_tools: bool | None = None,
    recent_user_queries: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    return _resolve_available_tools(
        run,
        auth,
        allow_write_tools=allow_write_tools,
        recent_user_queries=recent_user_queries,
    )


@asynccontextmanager
async def live_auth(run: Run, redis: Any, *, transaction: AsyncSession | None = None):
    await _check_token_online(redis, run.session_id)
    raw = await redis.get(f"{RedisInitKeyConfig.USER_SESSION.key}:{run.session_id}")
    if not raw:
        raise CustomException(msg="登录已失效，请重新登录后创建诊断任务", status_code=401)
    info = json.loads(raw)
    if info.get("user_id") != run.user_id:
        raise CustomException(msg="任务身份已失效", status_code=401)
    async with nullcontext(transaction) if transaction is not None else async_db_session() as db:
        user = await _load_user_from_db(db, user_id=run.user_id, populate_existing=transaction is not None)
        verify_session_credentials(info, user.id, user.password)
        permissions = _build_permission_map(user)
        if user.is_superuser is not True and "module_ai:chat:ws" not in permissions:
            raise CustomException(msg="诊断权限已失效", status_code=403)
        auth = AuthSchema(user=user, db=db, redis=redis, session_id=run.session_id, permission_map=permissions)
        await authorize_sources(auth, run, session_revalidated=True)
        if transaction is None:
            db.expunge_all()
            await db.rollback()
        yield auth


async def lock_active_run(db: AsyncSession, run: Run) -> Run:
    current = await db.scalar(select(Run).where(Run.run_id == run.run_id).with_for_update())
    return ensure_active_lease(current, run)


async def record(run: Run, kind: str, message: str, **kwargs: Any) -> Run:
    on_event = kwargs.pop("on_event", None)
    data = kwargs.get("data")
    async with async_db_session() as db:
        current, _ = await _record(db, run, kind, message, **kwargs)
    await _emit_event(on_event, current.run_id, _event_payload(current, kind, message, data))
    return current


async def _record(
    db: AsyncSession,
    run: Run,
    kind: str,
    message: str,
    *,
    data: dict[str, Any] | None = None,
    redis: Redis | None = None,
    evidence_tools: frozenset[str] = frozenset(),
    allow_write_tools: bool | None = None,
    **changes: Any,
) -> tuple[Run, AuthSchema | None]:
    """Fence checkpoints and tool admission with the current lease."""
    auth = None
    async with db.begin():
        current = await lock_active_run(db, run)
        tool_event = kind in {"tool_started", "tool_completed"}
        if tool_event or evidence_tools:
            # 用任务锁串行化取消与准入，并复用连接在锁内验权。
            async with live_auth(current, redis, transaction=db) as auth:
                tools = _resolve_tools(current, auth, allow_write_tools=allow_write_tools)
                if tool_event and (not data or data.get("name") not in tools):
                    action = "未执行查询" if kind == "tool_started" else "未保存查询结果"
                    raise CustomException(msg=f"工具权限已失效，{action}", status_code=403)
                require_evidence_tools(tools, evidence_tools)
            ensure_active_lease(current, run)
        if kind == "model_call":
            if current.model_calls >= _max_model_calls():
                raise CustomException(msg="已达到诊断模型调用上限，请缩小目标后重新创建任务")
            current.model_calls += 1
        if kind == "tool_started":
            if current.tool_calls >= _max_tool_calls():
                raise CustomException(msg="已达到诊断工具调用上限，请缩小目标后重新创建任务")
            current.tool_calls += 1
        for key, value in changes.items():
            setattr(current, key, value)
        current.last_seq += 1
        current.updated_at = datetime.now()
        db.add(Event(run_id=current.run_id, seq=current.last_seq, type=kind, message=message, data=data or {}))
        await db.flush()
        db.expunge_all()
        return current, auth


async def ensure_run_active(run: Run) -> None:
    """Perform the last persisted-state check immediately before a provider call."""
    async with async_db_session() as db:
        current = await db.scalar(select(Run).where(Run.run_id == run.run_id))
        ensure_active_lease(current, run)


async def authorize_model_send(
    run: Run,
    redis: Any,
    evidence_tools: frozenset[str],
    *,
    allow_write_tools: bool | None = None,
) -> None:
    async with async_db_session() as db, db.begin():
        current = await lock_active_run(db, run)
        async with live_auth(current, redis, transaction=db) as auth:
            require_evidence_tools(
                _resolve_tools(current, auth, allow_write_tools=allow_write_tools),
                evidence_tools,
            )
        ensure_active_lease(current, run)


async def claim_run(*, run_id: str | None = None) -> Run | None:
    now = datetime.now()
    available = or_(Run.status == "pending", (Run.status == "running") & (Run.lease_until <= now))
    async with async_db_session() as db, db.begin():
        stmt = select(Run).where(available)
        if run_id is not None:
            stmt = stmt.where(Run.run_id == run_id)
        stmt = stmt.order_by(Run.created_at).limit(1)
        if await supports_skip_locked(db):
            stmt = stmt.with_for_update(skip_locked=True)
        run = await db.scalar(stmt)
        if run is None:
            return None
        if run.attempts >= _max_attempts():
            failed_msg = "任务多次中断，已停止自动恢复，请重新创建任务"
            failed = await execute_dml(
                db,
                update(Run)
                .where(Run.run_id == run.run_id, available)
                .values(
                    status="failed",
                    error=failed_msg,
                    token=None,
                    lease_until=None,
                    last_seq=Run.last_seq + 1,
                    updated_at=now,
                )
                .execution_options(synchronize_session=False),
            )
            if failed.rowcount == 1:
                db.add(Event(run_id=run.run_id, seq=run.last_seq + 1, type="failed", message=failed_msg, data={}))
            return None
        token = uuid4().hex
        claimed = await execute_dml(
            db,
            update(Run)
            .where(Run.run_id == run.run_id, available)
            .values(
                status="running",
                token=token,
                lease_until=now + timedelta(seconds=_lease_seconds()),
                attempts=Run.attempts + 1,
                updated_at=now,
            )
            .execution_options(synchronize_session=False),
        )
        if claimed.rowcount != 1:
            return None
        await db.refresh(run)
        db.expunge(run)
        return run


async def claim_specific_run(run_id: str) -> Run | None:
    """立即认领指定任务，供统一对话 SSE 直连执行，避免等待后台轮询周期。"""
    return await claim_run(run_id=run_id)


async def checkpoint_evidence_tools(db: AsyncSession, run: Run, messages: list[Any]) -> frozenset[str]:
    saved_calls = {item.tool_call_id for item in messages if isinstance(item, ToolMessage)}
    if not saved_calls:
        return frozenset()
    # 读结果与 tool_completed 在同一事务保存；写结果和拒绝消息不产生该事件。
    completed = await db.scalars(select(Event.data).where(Event.run_id == run.run_id, Event.type == "tool_completed"))
    return frozenset(event["name"] for event in completed if event.get("call_id") in saved_calls)


async def find_approval(run_id: str, call_id: str) -> Approval | None:
    return await find_approval_with_deps(run_id, call_id, session_factory=async_db_session)


async def rejected_same_write(run_id: str, tool_name: str, arguments: dict[str, Any]) -> bool:
    return await rejected_same_write_with_deps(
        run_id,
        tool_name,
        arguments,
        session_factory=async_db_session,
    )


async def _late_live_auth(*args: Any, **kwargs: Any):
    async with live_auth(*args, **kwargs) as auth:
        yield auth


async def _late_lock_active_run(db: AsyncSession, run: Run) -> Run:
    return await lock_active_run(db, run)


async def _late_record(run: Run, kind: str, message: str, **kwargs: Any) -> Run:
    return await record(run, kind, message, **kwargs)


async def _late_record_in_tx(db: AsyncSession, run: Run, kind: str, message: str, **kwargs: Any):
    return await _record(db, run, kind, message, **kwargs)


async def _late_ensure_run_active(run: Run) -> None:
    await ensure_run_active(run)


async def _late_authorize_model_send(
    run: Run,
    redis: Any,
    evidence_tools: frozenset[str],
    *,
    allow_write_tools: bool | None = None,
) -> None:
    await authorize_model_send(run, redis, evidence_tools, allow_write_tools=allow_write_tools)


async def _late_checkpoint_evidence_tools(db: AsyncSession, run: Run, messages: list[Any]) -> frozenset[str]:
    return await checkpoint_evidence_tools(db, run, messages)


def _late_available_tools(run: Run, auth: AuthSchema) -> dict[str, Any]:
    return available_tools(run, auth)


def _late_permitted_tools(auth: AuthSchema) -> dict[str, Any]:
    return permitted_tools(auth)


async def _late_prepare_tool_model(auth: AuthSchema) -> Any:
    return await prepare_tool_model(auth)


async def _late_find_approval(run_id: str, call_id: str) -> Approval | None:
    return await find_approval(run_id, call_id)


async def _late_rejected_same_write(run_id: str, tool_name: str, arguments: dict[str, Any]) -> bool:
    return await rejected_same_write(run_id, tool_name, arguments)


async def _late_propose_approval(
    run: Run,
    redis: Any,
    spec: Any,
    call: dict[str, Any],
    *,
    evidence_tools: frozenset[str] = frozenset(),
    on_event: EventCallback | None = None,
) -> None:
    await propose_approval(run, redis, spec, call, evidence_tools=evidence_tools, on_event=on_event)


async def _late_request_analysis(run: Run, redis: Any, model: Any, messages: list[Any], definitions: list[Any], **kwargs: Any):
    return await request_analysis(run, redis, model, messages, definitions, **kwargs)


async def _late_execute_run(run: Run, redis: Any, **kwargs: Any) -> None:
    await execute_run(run, redis, **kwargs)


_LATE_LIVE_AUTH = asynccontextmanager(_late_live_auth)


async def propose_approval(
    run: Run,
    redis: Any,
    spec: Any,
    call: dict[str, Any],
    *,
    evidence_tools: frozenset[str] = frozenset(),
    on_event: EventCallback | None = None,
) -> None:
    await propose_approval_with_deps(
        run,
        redis,
        spec,
        call,
        session_factory=async_db_session,
        live_auth_fn=_LATE_LIVE_AUTH,
        lock_active_run_fn=_late_lock_active_run,
        available_tools_fn=_late_available_tools,
        permitted_tools_fn=_late_permitted_tools,
        evidence_tools=evidence_tools,
        on_event=on_event,
    )


async def decide_approval(auth: AuthSchema, run_id: str, approval_id: str, decision: str) -> dict[str, Any]:
    return await decide_approval_with_deps(
        auth,
        run_id,
        approval_id,
        decision,
        live_auth_fn=_LATE_LIVE_AUTH,
        available_tools_fn=_late_available_tools,
        checkpoint_evidence_tools_fn=_late_checkpoint_evidence_tools,
    )


async def request_analysis(
    run: Run,
    redis: Any,
    model: Any,
    messages: list[Any],
    definitions: list[Any],
    *,
    evidence_tools: frozenset[str] = frozenset(),
    on_event: EventCallback | None = None,
    allow_write_tools: bool | None = None,
):
    return await request_analysis_with_deps(
        run,
        redis,
        model,
        messages,
        definitions,
        live_auth_fn=_LATE_LIVE_AUTH,
        record_fn=_late_record,
        ensure_run_active_fn=_late_ensure_run_active,
        analysis_interval=ANALYSIS_INTERVAL,
        evidence_tools=evidence_tools,
        on_event=on_event,
        allow_write_tools=allow_write_tools,
    )


async def execute_run(
    run: Run,
    redis: Any,
    *,
    on_event: EventCallback | None = None,
    allow_write_tools: bool | None = None,
) -> None:
    deps = ExecutionDeps(
        session_factory=async_db_session,
        live_auth_fn=_LATE_LIVE_AUTH,
        record_fn=_late_record,
        record_in_tx_fn=_late_record_in_tx,
        ensure_run_active_fn=_late_ensure_run_active,
        authorize_model_send_fn=_late_authorize_model_send,
        checkpoint_evidence_tools_fn=_late_checkpoint_evidence_tools,
        available_tools_fn=_late_available_tools,
        prepare_tool_model_fn=_late_prepare_tool_model,
        find_approval_fn=_late_find_approval,
        rejected_same_write_fn=_late_rejected_same_write,
        propose_approval_fn=_late_propose_approval,
        request_analysis_fn=_late_request_analysis,
    )
    await execute_run_with_deps(
        run,
        redis,
        deps,
        on_event=on_event,
        allow_write_tools=allow_write_tools,
    )


async def process_run(
    run: Run,
    redis: Any,
    *,
    on_event: EventCallback | None = None,
    allow_write_tools: bool | None = None,
) -> None:
    await process_run_with_deps(
        run,
        redis,
        session_factory=async_db_session,
        execute_run_fn=_late_execute_run,
        record_fn=_late_record,
        on_event=on_event,
        allow_write_tools=allow_write_tools,
    )


async def run_agent_stream(
    run: Run,
    redis: Any,
    *,
    allow_write_tools: bool | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """在当前进程内执行已认领的任务并实时产出事件流，供统一对话 SSE 直连。"""
    user_id = int(run.user_id)
    effective_write = _effective_allow_write_tools(run, allow_write_tools)
    _acquire_agent_slot(user_id)
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=16)
    closed = False
    task: asyncio.Task[None] | None = None

    async def on_event(event: dict[str, Any]) -> None:
        if not closed:
            await queue.put(event)

    async def runner() -> None:
        try:
            await process_run(run, redis, on_event=on_event, allow_write_tools=effective_write)
        finally:
            if not closed:
                with suppress(asyncio.QueueFull):
                    queue.put_nowait(None)

    try:
        task = asyncio.create_task(runner(), name=f"chat-agent-{run.run_id[:8]}")
        _inline_tasks.add(task)
        task.add_done_callback(_inline_tasks.discard)
        while True:
            event = await queue.get()
            if event is None:
                break
            yield event
    finally:
        closed = True
        try:
            if task is not None and not task.done():
                task.cancel()
                with anyio.CancelScope(shield=True):
                    await asyncio.gather(task, return_exceptions=True)
        finally:
            _release_agent_slot(user_id)


async def _release_unstarted_claim(run: Run) -> None:
    """并发槽位暂满时释放本次认领并退回 attempts 计数，避免误耗恢复预算。"""
    with anyio.CancelScope(shield=True), suppress(Exception):
        async with async_db_session() as db, db.begin():
            await db.execute(
                update(Run)
                .where(Run.run_id == run.run_id, Run.token == run.token, Run.status == "running")
                .values(
                    status="pending",
                    token=None,
                    lease_until=None,
                    attempts=Run.attempts - 1 if run.attempts > 0 else 0,
                )
            )


async def _worker(redis: Any) -> None:
    while True:
        acquired_user_id: int | None = None
        try:
            if not _has_agent_capacity():
                await asyncio.sleep(0.2)
                continue
            claim = asyncio.create_task(claim_run())
            try:
                run = await asyncio.shield(claim)
            except asyncio.CancelledError:
                with suppress(Exception):
                    run = await claim
                    if run is not None:
                        async with async_db_session() as db, db.begin():
                            await db.execute(
                                update(Run)
                                .where(Run.run_id == run.run_id, Run.token == run.token)
                                .values(lease_until=datetime.now())
                            )
                raise
            if run is not None:
                user_id = int(run.user_id)
                if not _try_acquire_agent_slot(user_id):
                    await _release_unstarted_claim(run)
                    await asyncio.sleep(0.2)
                    continue
                acquired_user_id = user_id
                try:
                    await process_run(run, redis)
                finally:
                    _release_agent_slot(acquired_user_id)
                continue
        except Exception:
            logger.warning("诊断任务暂不可用，稍后重试；不记录目标、工具结果或认证信息")
        wakeup = get_worker_wakeup()
        if wakeup is not None:
            wakeup.clear()
            with suppress(TimeoutError):
                await asyncio.wait_for(wakeup.wait(), timeout=1.0)
        else:
            await asyncio.sleep(1)


async def initialize_agent_worker() -> None:
    global _redis
    if _workers:
        return
    async with async_db_session() as db:
        await db.execute(select(Run.run_id).limit(1))
    _redis = Redis.from_url(settings.REDIS_URI, decode_responses=True)
    set_worker_wakeup(asyncio.Event())
    for index in range(_worker_concurrency()):
        _workers.add(asyncio.create_task(_worker(_redis), name=f"diagnostic-agent-{index}"))


async def stop_agent_worker() -> None:
    global _redis
    tasks = (*_workers, *_inline_tasks)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    _workers.clear()
    _inline_tasks.clear()
    set_worker_wakeup(None)
    if _redis is not None:
        await _redis.aclose()
        _redis = None
