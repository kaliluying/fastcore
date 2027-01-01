"""Session list projection, detail hydration, citation permission filtering, and message formatting."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from copy import deepcopy
from datetime import datetime
from typing import Any

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException

from .crud import ChatSession, run_identifier


def _has_pending_approval_in_hydrated_run(agent_data: dict[str, Any] | None) -> bool:
    if not isinstance(agent_data, dict):
        return False
    if agent_data.get("access_denied") or agent_data.get("status") != "awaiting_approval":
        return False
    approvals = agent_data.get("approvals")
    if isinstance(approvals, list) and approvals:
        return any(isinstance(item, dict) and item.get("status") == "pending" for item in approvals)
    return True


def _unix_to_datetime(timestamp: int | None) -> str | None:
    if timestamp is None:
        return None
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError, OSError):
        return None


def _extract_messages(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    for run in runs or []:
        if not isinstance(run, dict):
            continue
        run_id = run_identifier(run)
        created_at = run.get("created_at")
        for index, msg in enumerate(run.get("messages", []) or []):
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            if role in ("user", "assistant"):
                entry: dict[str, Any] = {
                    # 旧记录的 runs 只有消息内容，用 run 级信息补出稳定 id 与时间。
                    "id": msg.get("id") or f"{run_id}-{index}",
                    "run_id": run_id,
                    "role": role,
                    "content": msg.get("content", ""),
                    "created_at": msg.get("created_at") or created_at,
                    "citations": msg.get("citations", []),
                }
                if role == "assistant":
                    for extra_key in (
                        "agent_run_id",
                        "agent_status",
                        "agent_run",
                        "agent_access_denied",
                        "agent_access_denied_reason",
                    ):
                        if extra_key in msg:
                            entry[extra_key] = msg[extra_key]
                messages.append(entry)
    return messages


def _format_session_list_item(session: ChatSession, *, has_pending_approval: bool = False) -> dict[str, Any]:
    """会话列表轻量投影：跳过全量 Agent 事件/审批/引用水合，避免 N+1 查询风暴。"""
    session_dict = session.to_dict()
    session_data = session_dict.get("session_data") or {}
    raw_runs = session_dict.get("runs") or []
    safe_runs: list[dict[str, Any]] = []
    message_count = 0
    for run in raw_runs:
        if not isinstance(run, dict):
            continue
        run_copy = {key: value for key, value in run.items() if key != "messages"}
        safe_messages: list[dict[str, Any]] = []
        for msg in run.get("messages", []) or []:
            if not isinstance(msg, dict):
                continue
            if msg.get("role") in ("user", "assistant"):
                message_count += 1
            safe_messages.append({key: value for key, value in msg.items() if key != "citations"})
        run_copy["messages"] = safe_messages
        safe_runs.append(run_copy)
    session_dict["runs"] = safe_runs
    session_name = session_data.get("session_name") if session_data else None
    result: dict[str, Any] = {
        **session_dict,
        "id": session_dict.get("session_id"),
        "title": session_name or session_dict.get("session_id", "")[:8] or "未命名会话",
        "created_time": _unix_to_datetime(session_dict.get("created_at")),
        "updated_time": _unix_to_datetime(session_dict.get("updated_at")),
        "message_count": message_count,
        "messages": [],
        "has_pending_approval": has_pending_approval,
        "team_name": None,
    }
    summary = session_dict.get("summary")
    if summary:
        result["summary"] = summary.get("summary") if isinstance(summary, dict) else str(summary)
    return result


async def format_session_data_with_deps(
    session: ChatSession,
    auth: AuthSchema | None = None,
    *,
    hydrate_agent_runs_fn: Callable[..., Awaitable[dict[str, dict[str, Any]]]],
    accessible_kb_ids_fn: Callable[..., Awaitable[Any]],
) -> dict[str, Any]:
    """Hydrate session detail with agent runs, runtime-log guards, and KB citation filtering."""
    session_dict = session.to_dict()
    session_data = session_dict.get("session_data") or {}
    runs = session_dict.get("runs") or []
    has_pending_approval = False
    if auth:
        runs = deepcopy(runs)
        agent_run_ids = [
            str(run["agent_run_id"])
            for run in runs
            if isinstance(run, dict) and isinstance(run.get("agent_run_id"), str) and run["agent_run_id"]
        ]
        hydrated_runs: dict[str, dict[str, Any]] = {}
        if agent_run_ids and getattr(auth, "db", None) is not None and getattr(auth, "user", None) is not None:
            hydrated_runs = await hydrate_agent_runs_fn(
                auth,
                session.session_id,
                run_ids=agent_run_ids,
            )

        citation_access: dict[tuple[int, ...], bool] = {}
        for run in runs:
            if not isinstance(run, dict):
                continue
            run["run_id"] = run_identifier(run)
            agent_run_id = run.get("agent_run_id")
            agent_data = hydrated_runs.get(agent_run_id) if isinstance(agent_run_id, str) else None
            if agent_data is not None:
                run["agent_run"] = agent_data
                run["agent_status"] = agent_data.get("status")
                if _has_pending_approval_in_hydrated_run(agent_data):
                    has_pending_approval = True

            for message in run.get("messages", []) or []:
                if not isinstance(message, dict):
                    continue
                if message.get("role") == "assistant" and isinstance(agent_run_id, str) and agent_run_id:
                    message["agent_run_id"] = agent_run_id
                    if agent_data is not None:
                        message["agent_status"] = agent_data.get("status")
                        message["agent_run"] = agent_data
                        if agent_data.get("access_denied"):
                            message["content"] = ""
                            message["citations"] = []
                            message["agent_access_denied"] = True
                            message["agent_access_denied_reason"] = agent_data.get("access_denied_reason")
                            continue
                        message["agent_access_denied"] = False
                        if run.get("contains_runtime_logs") or not message.get("content"):
                            message["content"] = agent_data.get("result") or ""
                        if agent_data.get("citations") and (
                            run.get("contains_runtime_logs") or not message.get("citations")
                        ):
                            message["citations"] = list(agent_data["citations"])
                        continue
                    if run.get("contains_runtime_logs"):
                        message["content"] = ""
                        message["citations"] = []
                        message["agent_access_denied"] = True
                        message["agent_access_denied_reason"] = "关联的运行日志诊断记录不可访问"
                        continue

                citations = message.get("citations", []) or []
                base_ids = list(
                    {
                        citation["knowledge_base_id"]
                        for citation in citations
                        if isinstance(citation, dict) and citation.get("knowledge_base_id")
                    }
                )
                access_key = tuple(sorted(base_ids))
                if access_key not in citation_access:
                    try:
                        await accessible_kb_ids_fn(
                            auth.model_copy(update={"check_data_scope": True}),
                            base_ids,
                        )
                        citation_access[access_key] = True
                    except CustomException:
                        citation_access[access_key] = False
                if not citation_access[access_key]:
                    message["citations"] = []
        session_dict["runs"] = runs
    messages = _extract_messages(runs)
    for msg in messages:
        created_at = msg.pop("created_at", None)
        msg["created_time"] = _unix_to_datetime(created_at)
    session_name = session_data.get("session_name") if session_data else None

    result: dict[str, Any] = {
        **session_dict,
        "id": session_dict.get("session_id"),
        "title": session_name or session_dict.get("session_id", "")[:8] or "未命名会话",
        "created_time": _unix_to_datetime(session_dict.get("created_at")),
        "updated_time": _unix_to_datetime(session_dict.get("updated_at")),
        "message_count": len(messages),
        "messages": messages,
        "has_pending_approval": has_pending_approval,
    }

    result["team_name"] = None
    summary = session_dict.get("summary")
    if summary:
        result["summary"] = summary.get("summary") if isinstance(summary, dict) else str(summary)
    return result
