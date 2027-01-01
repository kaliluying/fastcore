"""Streaming event projection and non-stream aggregation helpers for ChatService."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from typing import Any, cast

from app.core.exceptions import CustomException

from .event_projection import APPROVAL_EVENT_STATUS, AgentEventProjection


async def stream_agent_run_events(
    *,
    auth: Any,
    run_id: str,
    after_seq: int,
    stream_events_fn: Callable[..., AsyncGenerator[dict[str, Any], None]],
    crud_cls: Callable[[Any], Any],
    should_persist: bool,
    get_db: Callable[[], Any | None],
) -> AsyncGenerator[dict[str, Any], None]:
    """重放并实时跟随单个 Agent 任务事件流，用于审批后恢复续流与断线重连。"""
    projection = AgentEventProjection(
        agent_run_id=run_id,
        structured=True,
        started_stage="analyzing",
        last_seq=max(0, after_seq),
    )

    async with aclosing(stream_events_fn(auth, run_id, after_seq=after_seq)) as events:
        async for raw_event in events:
            event_type = projection.observe(raw_event)

            if event_type in {"started", "recovering"}:
                for event in projection.stage_events(raw_event, event_type):
                    yield event
                continue

            if event_type == "model_call":
                for event in projection.stage_events(raw_event, event_type):
                    yield event
                continue

            if event_type == "tool_started":
                for event in projection.tool_started(raw_event):
                    yield event
                continue

            if event_type == "tool_completed":
                for event in projection.tool_completed(raw_event):
                    yield event
                continue

            if event_type == "analysis":
                for event in projection.analysis_events(raw_event):
                    yield event
                continue

            if event_type == "chunk":
                for event in projection.chunk_events(raw_event):
                    yield event
                continue

            if event_type == "approval_required":
                approval_event = projection.approval_required_event(raw_event)
                if approval_event is not None:
                    yield approval_event
                yield projection.done_event(
                    "awaiting_approval",
                    session_id=raw_event.get("chat_session_id"),
                    run_id=raw_event.get("chat_run_id"),
                )
                return

            if event_type in APPROVAL_EVENT_STATUS:
                for event in projection.approval_resolved_events(raw_event, event_type):
                    yield event
                continue

            if event_type == "succeeded":
                final_result = projection.succeeded_result(raw_event, use_streamed_chunks=False)
                final_citations = projection.succeeded_citations(raw_event, [])
                if not final_result.strip():
                    yield cast(
                        "dict[str, Any]",
                        projection.empty_result_event("AI 服务没有返回内容，请检查模型配置后重试。"),
                    )
                    return
                chat_session_id = raw_event.get("chat_session_id")
                use_runtime_logs = bool(raw_event.get("use_runtime_logs"))
                if chat_session_id and should_persist:
                    changed = await crud_cls(auth).update_agent_run_crud(
                        session_id=str(chat_session_id),
                        agent_run_id=run_id,
                        agent_status="succeeded",
                        response=final_result,
                        citations=final_citations if not use_runtime_logs else None,
                        langsmith_run_id=raw_event.get("langsmith_run_id"),
                        contains_runtime_logs=use_runtime_logs,
                    )
                    db = get_db()
                    if changed and db is not None:
                        await db.commit()
                if not projection.streamed_final_chunks:
                    yield cast("dict[str, Any]", projection.final_chunk_event(final_result))
                for event in projection.final_citation_events(final_citations, dedupe=False):
                    yield event
                yield projection.done_event(
                    "succeeded",
                    session_id=chat_session_id,
                    run_id=raw_event.get("chat_run_id"),
                    result=final_result,
                    citations=list(final_citations),
                )
                return

            if event_type == "failed":
                chat_session_id = raw_event.get("chat_session_id")
                if chat_session_id and should_persist:
                    changed = await crud_cls(auth).update_agent_run_crud(
                        session_id=str(chat_session_id),
                        agent_run_id=run_id,
                        agent_status="failed",
                        contains_runtime_logs=bool(raw_event.get("use_runtime_logs")),
                    )
                    db = get_db()
                    if changed and db is not None:
                        await db.commit()
                yield cast(
                    "dict[str, Any]",
                    projection.failed_event(
                        raw_event,
                        data_keys=("error_code", "retry_after"),
                        default_message="任务执行失败",
                    ),
                )
                return

            if event_type == "cancelled":
                chat_session_id = raw_event.get("chat_session_id")
                if chat_session_id and should_persist:
                    changed = await crud_cls(auth).update_agent_run_crud(
                        session_id=str(chat_session_id),
                        agent_run_id=run_id,
                        agent_status="cancelled",
                        contains_runtime_logs=bool(raw_event.get("use_runtime_logs")),
                    )
                    db = get_db()
                    if changed and db is not None:
                        await db.commit()
                for event in projection.cancelled_events(raw_event):
                    yield event
                return


async def collect_non_stream_response(
    events: AsyncGenerator[str | dict[str, Any], None],
    *,
    extract_action_fn: Callable[[str], dict[str, Any] | None],
) -> dict[str, Any]:
    """Consume a structured chat_query stream and return the non-streaming API payload."""
    chunks: list[str] = []
    current_model_call: int | None = None
    function_calls: list[dict[str, Any]] = []
    done_event: dict[str, Any] | None = None
    approval_summary: str | None = None

    async for event in events:
        if not isinstance(event, dict):
            continue
        event_type = event.get("type")
        if event_type == "error":
            status_code = int(event.get("status_code") or 500)
            code = int(event.get("code") or 10000)
            err_data: dict[str, Any] = {}
            if isinstance(event.get("error_code"), str):
                err_data["error_code"] = event["error_code"]
            retry_after_header: str | None = None
            raw_retry_after = event.get("Retry-After")
            if raw_retry_after is None:
                raw_retry_after = event.get("retry_after")
            if raw_retry_after is not None:
                retry_after_header = str(raw_retry_after)
                err_data["Retry-After"] = retry_after_header
            if "retry_after" in event and event["retry_after"] is not None:
                err_data["retry_after"] = event["retry_after"]
            headers = {"Retry-After": retry_after_header} if retry_after_header is not None else None
            raise CustomException(
                msg=str(event.get("message") or "抱歉，处理您的请求时出现错误，请稍后重试。"),
                code=code,
                status_code=status_code,
                data=err_data or None,
                headers=headers,
            )
        if event_type == "tool_started":
            tool_data = event.get("data") or {}
            function_calls.append(
                {
                    "name": str(tool_data.get("name") or ""),
                    "arguments": tool_data.get("arguments") or {},
                }
            )
        elif event_type == "approval_required":
            approval_summary = str(event.get("message") or "需要批准写操作后继续执行")
        elif event_type == "chunk":
            model_call = event.get("model_call")
            if model_call != current_model_call:
                chunks = []
                current_model_call = model_call
            chunks.append(str(event.get("content") or ""))
        elif event_type == "done":
            done_event = event

    if done_event is None:
        raise CustomException(
            msg="AI 服务没有返回内容，请检查模型配置后重试。",
            status_code=502,
            data={"error_code": "model_empty_response"},
        )

    status = str(done_event.get("status") or "succeeded")
    if status == "awaiting_approval":
        response_text = approval_summary or "需要批准写操作后继续执行"
        return {
            "response": response_text,
            "session_id": str(done_event.get("session_id") or ""),
            "function_calls": function_calls or None,
            "action": None,
            "agent_run_id": done_event.get("agent_run_id"),
            "status": "awaiting_approval",
        }

    response_text = str(done_event.get("result") or "".join(chunks))
    if not response_text.strip():
        raise CustomException(
            msg="AI 服务没有返回内容，请检查模型配置后重试。",
            status_code=502,
            data={"error_code": "model_empty_response"},
        )
    return {
        "response": response_text,
        "session_id": str(done_event.get("session_id") or ""),
        "function_calls": function_calls or None,
        "action": extract_action_fn(response_text),
        "agent_run_id": done_event.get("agent_run_id"),
        "status": status,
    }


async def project_chat_query_events(
    *,
    events: AsyncGenerator[dict[str, Any], None],
    structured: bool,
    query_message: str,
    chat_run_id: str,
    active_session_id: str,
    initial_use_runtime_logs: bool,
    attachment_citations: list[dict[str, Any]],
    crud: Any | None,
    get_db: Callable[[], Any | None],
    on_memory_enqueued: Callable[[], None],
    has_files: bool = False,
) -> AsyncGenerator[str | dict[str, Any], None]:
    """Project raw chat_agent events into structured/text stream events and persist terminal states."""
    agent_run_id: str | None = None
    has_log_tool = initial_use_runtime_logs
    has_write_tools = False
    memory_eligible = False
    projection = AgentEventProjection(agent_run_id=None, structured=structured, started_stage="preparing")

    async with aclosing(events) as stream:
        async for raw_event in stream:
            event_type = projection.observe(raw_event)

            if event_type == "run_created":
                agent_run_id = str(raw_event.get("agent_run_id") or raw_event.get("run_id") or "")
                projection.agent_run_id = agent_run_id
                has_log_tool = bool(raw_event.get("has_log_tool", initial_use_runtime_logs))
                has_write_tools = bool(raw_event.get("has_write_tools", False))
                memory_eligible = bool(raw_event.get("memory_eligible", False))
                if structured:
                    yield {
                        "type": "agent_run",
                        "agent_run_id": agent_run_id,
                        "run_id": chat_run_id,
                        "session_id": active_session_id,
                        "status": raw_event.get("status", "pending"),
                        "mode": raw_event.get("mode", "chat_agent"),
                        "use_runtime_logs": has_log_tool,
                        "memory_eligible": memory_eligible,
                    }
                    if attachment_citations and not has_log_tool:
                        projection.last_emitted_citations = list(attachment_citations)
                        yield {"type": "citations", "citations": list(attachment_citations)}
                continue

            if event_type in {"started", "recovering"}:
                for event in projection.stage_events(raw_event, event_type):
                    yield event
                continue

            if event_type == "model_call":
                for event in projection.stage_events(raw_event, event_type):
                    yield event
                continue

            if event_type == "tool_started":
                tool_data = raw_event.get("data") or {}
                tool_name = str(tool_data.get("name") or "")
                if tool_name == "query_runtime_logs":
                    has_log_tool = True
                    memory_eligible = False
                for event in projection.tool_started(raw_event):
                    yield event
                continue

            if event_type == "tool_completed":
                for event in projection.tool_completed(raw_event):
                    yield event
                continue

            if event_type == "analysis":
                for event in projection.analysis_events(raw_event):
                    yield event
                continue

            if event_type == "chunk":
                for event in projection.chunk_events(raw_event):
                    yield event
                continue

            if event_type == "approval_required":
                memory_eligible = False
                has_write_tools = True
                approval_event = projection.approval_required_event(raw_event)
                if approval_event is not None:
                    yield approval_event
                if crud is not None:
                    saved = await crud.append_run_crud(
                        session_id=active_session_id,
                        message=query_message,
                        response="",
                        citations=None,
                        langsmith_run_id=raw_event.get("langsmith_run_id"),
                        run_id=chat_run_id,
                        agent_run_id=agent_run_id,
                        agent_status="awaiting_approval",
                        contains_runtime_logs=has_log_tool,
                        enqueue_memory=False,
                        has_files=has_files,
                    )
                    if saved is False:
                        raise CustomException(msg="保存审批状态失败")
                    db = get_db()
                    if db is not None:
                        await db.commit()
                if structured:
                    yield projection.done_event(
                        "awaiting_approval",
                        session_id=active_session_id,
                        run_id=chat_run_id,
                    )
                return

            if event_type in APPROVAL_EVENT_STATUS:
                for event in projection.approval_resolved_events(raw_event, event_type):
                    yield event
                continue

            if event_type == "succeeded":
                final_result = projection.succeeded_result(raw_event, use_streamed_chunks=True)
                final_citations = projection.succeeded_citations(
                    raw_event, attachment_citations if not has_log_tool else []
                )

                if not final_result.strip():
                    yield projection.empty_result_event("AI 服务没有返回内容，请检查模型配置后重试。")
                    return

                if not projection.streamed_final_chunks:
                    yield projection.final_chunk_event(final_result)
                for event in projection.final_citation_events(final_citations, dedupe=True):
                    yield event

                if crud is not None:
                    can_enqueue_memory = memory_eligible and not has_log_tool and not has_write_tools
                    saved = await crud.append_run_crud(
                        session_id=active_session_id,
                        message=query_message,
                        response=final_result,
                        citations=final_citations if (structured and not has_log_tool) else None,
                        langsmith_run_id=raw_event.get("langsmith_run_id"),
                        run_id=chat_run_id,
                        agent_run_id=agent_run_id,
                        agent_status="succeeded",
                        contains_runtime_logs=has_log_tool,
                        enqueue_memory=can_enqueue_memory,
                        has_files=has_files,
                    )
                    if saved is False:
                        raise CustomException(msg="保存回答失败")
                    db = get_db()
                    if db is not None:
                        await db.commit()
                    if bool(getattr(crud, "enqueued_memory_job", False)):
                        on_memory_enqueued()

                if structured:
                    yield projection.done_event(
                        "succeeded",
                        session_id=active_session_id,
                        run_id=crud.last_run_id if crud is not None else chat_run_id,
                        result=final_result,
                        citations=final_citations,
                    )
                return

            if event_type == "failed":
                yield projection.failed_event(
                    raw_event,
                    data_keys=("error_code", "retry_after", "status_code", "code"),
                    default_message="处理请求或保存回答失败，请稍后重试。",
                )
                return

            if event_type == "cancelled":
                for event in projection.cancelled_events(raw_event):
                    yield event
                return
