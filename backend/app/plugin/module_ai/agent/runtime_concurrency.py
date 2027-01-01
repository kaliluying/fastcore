"""In-process concurrency slots, worker wakeup, and real-time event pub/sub."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from typing import Any

from app.core.exceptions import CustomException
from app.plugin.module_ai.config import settings as ai_settings

from .model import AgentRunModel as Run
from .runtime_constants import EventCallback

_worker_wakeup: asyncio.Event | None = None
_run_subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}
_active_global: int = 0
_active_by_user: dict[int, int] = {}


def set_worker_wakeup(event: asyncio.Event | None) -> None:
    """Set or clear the shared worker wakeup event."""
    global _worker_wakeup
    _worker_wakeup = event


def get_worker_wakeup() -> asyncio.Event | None:
    """Return the shared worker wakeup event if initialized."""
    return _worker_wakeup


def has_run_subscribers(run_id: str) -> bool:
    """Check whether any in-process listener is subscribed to the run."""
    return run_id in _run_subscribers


def _has_agent_capacity() -> bool:
    max_global = int(ai_settings.AI_MAX_CONCURRENT_GLOBAL)
    return not (max_global > 0 and _active_global >= max_global)


def _try_acquire_agent_slot(user_id: int) -> bool:
    """非阻塞尝试占用并发槽位，供后台 worker 使用（无槽位时让出而非丢弃）。"""
    try:
        _acquire_agent_slot(user_id)
        return True
    except CustomException:
        return False


def _acquire_agent_slot(user_id: int) -> None:
    """非阻塞原子准入检查：全局与单用户并发均通过后才占位，避免排队堆积内存。"""
    global _active_global
    max_global = int(ai_settings.AI_MAX_CONCURRENT_GLOBAL)
    max_per_user = int(ai_settings.AI_MAX_CONCURRENT_PER_USER)
    if max_global > 0 and _active_global >= max_global:
        raise CustomException(
            msg="当前 AI 并发请求已满，请稍后重试",
            status_code=429,
            data={"error_code": "agent_concurrency_limited", "Retry-After": "5", "retry_after": 5},
            headers={"Retry-After": "5"},
        )
    user_active = _active_by_user.get(user_id, 0)
    if max_per_user > 0 and user_active >= max_per_user:
        raise CustomException(
            msg="您当前并发进行的 AI 任务过多，请等待完成后重试",
            status_code=429,
            data={"error_code": "agent_user_concurrency_limited", "Retry-After": "5", "retry_after": 5},
            headers={"Retry-After": "5"},
        )
    _active_global += 1
    _active_by_user[user_id] = user_active + 1


def _release_agent_slot(user_id: int) -> None:
    """严格归还并发占位；用户计数归零时移除键，防止字典泄漏。"""
    global _active_global
    if _active_global > 0:
        _active_global -= 1
    remaining = _active_by_user.get(user_id, 0) - 1
    if remaining > 0:
        _active_by_user[user_id] = remaining
    else:
        _active_by_user.pop(user_id, None)


def get_agent_concurrency_stats() -> dict[str, Any]:
    """返回当前进程内 Agent 并发占用快照（用于诊断与测试断言）。"""
    return {"active_global": _active_global, "active_by_user": dict(_active_by_user)}


def reset_agent_concurrency() -> None:
    """重置进程内 Agent 并发计数（主要用于测试隔离）。"""
    global _active_global
    _active_global = 0
    _active_by_user.clear()


@asynccontextmanager
async def subscribe_run_events(run_id: str) -> AsyncGenerator[asyncio.Queue[dict[str, Any]], None]:
    """订阅单个任务的进程内实时事件，避免 SSE 轮询延迟。"""
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
    subscribers = _run_subscribers.setdefault(run_id, set())
    subscribers.add(queue)
    try:
        yield queue
    finally:
        subscribers.discard(queue)
        if not subscribers:
            _run_subscribers.pop(run_id, None)


def publish_run_event(run_id: str, event: dict[str, Any]) -> None:
    """非阻塞向当前进程内订阅者广播事件。"""
    subscribers = _run_subscribers.get(run_id)
    if not subscribers:
        return
    for queue in tuple(subscribers):
        with suppress(asyncio.QueueFull):
            queue.put_nowait(event)


def wake_agent_worker() -> None:
    """唤醒后台诊断/Agent 轮询协程，减少审批恢复等待。"""
    if _worker_wakeup is not None:
        _worker_wakeup.set()


def _event_payload(current: Run, kind: str, message: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "seq": current.last_seq,
        "type": kind,
        "message": message,
        "data": data or {},
        "run_id": current.run_id,
        "status": current.status,
        "created_at": current.updated_at.astimezone().isoformat(),
    }
    if kind in {"succeeded", "failed", "cancelled", "awaiting_approval", "approval_required"}:
        payload["chat_session_id"] = current.chat_session_id
        payload["chat_run_id"] = current.chat_run_id
        payload["use_runtime_logs"] = current.use_runtime_logs
        if current.langsmith_run_id:
            payload["langsmith_run_id"] = current.langsmith_run_id
    if kind == "succeeded":
        payload["result"] = current.result
        payload["citations"] = current.citations
        payload["langsmith_run_id"] = current.langsmith_run_id
    elif kind == "failed":
        payload["error"] = current.error
    return payload


async def _emit_event(on_event: EventCallback | None, run_id: str, payload: dict[str, Any]) -> None:
    publish_run_event(run_id, payload)
    if on_event is not None:
        await on_event(payload)
