"""Core agent execution loop: parallel read tools, write approval handoff, and model turns."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

import anyio
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage, messages_from_dict
from langchain_core.runnables import Runnable
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_ai.config import settings as ai_settings
from app.plugin.module_ai.shared.runtime_logs import redact_log_text
from app.plugin.module_ai.shared.tracing import ai_trace, get_current_trace_run_id, llm_trace_config
from app.plugin.module_ai.shared.usage import usage_context

from .model import AgentRunModel as Run
from .runtime_concurrency import _emit_event, _event_payload
from .runtime_constants import (
    _INTERNAL_DATASOURCE_REMINDER,
    CHAT_AGENT_SYSTEM_PROMPT,
    REJECTED,
    SYSTEM_PROMPT,
    TOOL_MESSAGES,
    EventCallback,
    RunStopped,
    _effective_allow_write_tools,
    _max_tool_calls,
    _run_timeout,
)
from .runtime_streaming import (
    _extract_recent_user_queries,
    _trace_metadata,
    assistant_message,
    checkpoint,
    resolve_available_tools_with_deps,
    response_text,
)
from .tools import SOURCE_TOOL_NAMES, sanitized_arguments, tool_definitions, validate_tool_arguments


@dataclass(frozen=True)
class ExecutionDeps:
    """Late-bound facade dependencies so monkeypatches on agent.runtime stay effective."""

    session_factory: Callable[[], Any]
    live_auth_fn: Callable[..., Any]
    record_fn: Callable[..., Awaitable[Run]]
    record_in_tx_fn: Callable[..., Awaitable[tuple[Run, AuthSchema | None]]]
    ensure_run_active_fn: Callable[[Run], Awaitable[None]]
    authorize_model_send_fn: Callable[..., Awaitable[None]]
    checkpoint_evidence_tools_fn: Callable[[AsyncSession, Run, list[Any]], Awaitable[frozenset[str]]]
    available_tools_fn: Callable[[Run, AuthSchema], dict[str, Any]]
    prepare_tool_model_fn: Callable[[AuthSchema], Awaitable[Any]]
    find_approval_fn: Callable[[str, str], Awaitable[Any]]
    rejected_same_write_fn: Callable[[str, str, dict[str, Any]], Awaitable[bool]]
    propose_approval_fn: Callable[..., Awaitable[None]]
    request_analysis_fn: Callable[..., Awaitable[tuple[Run, AIMessage]]]


def _commit_tool_result(
    messages: list[Any],
    citations: list[dict[str, Any]],
    call: Mapping[str, Any],
    result: dict[str, Any],
) -> list[dict[str, Any]]:
    evidence = result.get("evidence", [])
    tool_citations: list[dict[str, Any]] = []
    for index, citation in enumerate(result.get("citations", [])):
        identifier = str(len(citations) + 1)
        current = {**citation, "id": identifier}
        citations.append(current)
        tool_citations.append(current)
        if index < len(evidence):
            evidence[index] = {**evidence[index], "citation": identifier}
    messages.append(
        ToolMessage(
            content=json.dumps(
                {"summary": result["summary"], "evidence": evidence, "citations": tool_citations},
                ensure_ascii=False,
            ),
            tool_call_id=call["id"],
            name=call["name"],
        )
    )
    return tool_citations


def _tool_completed_data(
    call: Mapping[str, Any],
    spec: Any,
    result: dict[str, Any],
    tool_citations: list[dict[str, Any]],
    attempt: int,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": call["name"],
        "call_id": call["id"],
        "attempt": attempt,
        "returned_count": len(tool_citations),
        "citations": tool_citations,
    }
    if spec.name == "query_runtime_logs" and isinstance(result.get("log_report"), dict):
        payload["log_report"] = result["log_report"]
    return payload


async def _run_single_read_tool(
    run: Run,
    redis: Any,
    spec: Any,
    call: Mapping[str, Any],
    *,
    live_auth_fn: Callable[..., Any],
) -> dict[str, Any]:
    """为并行只读工具提供独立数据库会话与认证快照，严禁跨协程共享 AsyncSession。"""
    async with live_auth_fn(run, redis) as isolated_auth:
        async with ai_trace(
            f"tool:{spec.name}",
            run_type="tool",
            inputs={
                "tool": spec.name,
                "call_id": call["id"],
                "attempt": run.attempts,
                "arguments": call["args"],
            },
            tags=["ai_agent", run.mode, "tool", spec.name],
            metadata=_trace_metadata(run, extra={"tool": spec.name}),
        ) as tool_span:
            result = await spec.handler(isolated_auth, spec.args_model.model_validate(call["args"], strict=True))
            if tool_span is not None:
                tool_span.end(
                    outputs={
                        "returned_count": len(result.get("citations", [])),
                        "evidence_count": len(result.get("evidence", [])),
                    }
                )
            return result


def _validate_model_tool_calls(
    answer: AIMessage,
    messages: list[Any],
    tools: dict[str, Any],
    run: Run,
) -> list[dict[str, Any]]:
    names = set(tools)
    known_ids = {call["id"] for item in messages if isinstance(item, AIMessage) for call in item.tool_calls}
    if len(answer.tool_calls) > _max_tool_calls() - run.tool_calls:
        raise CustomException(msg="模型请求的工具数量超过任务上限")
    calls: list[dict[str, Any]] = []
    for call in answer.tool_calls:
        identifier = call.get("id")
        if (
            call.get("name") not in names
            or not isinstance(identifier, str)
            or not identifier
            or len(identifier) > 128
            or identifier in known_ids
            or not isinstance(call.get("args"), dict)
        ):
            raise CustomException(msg="模型返回了未知或重复的工具调用")
        known_ids.add(identifier)
        spec = tools[call["name"]]
        arguments = sanitized_arguments(spec, validate_tool_arguments(spec, call["args"]))
        calls.append({"name": call["name"], "args": arguments, "id": identifier, "type": "tool_call"})
    return calls


async def execute_run_with_deps(
    run: Run,
    redis: Any,
    deps: ExecutionDeps,
    *,
    on_event: EventCallback | None = None,
    allow_write_tools: bool | None = None,
) -> None:
    effective_write = _effective_allow_write_tools(run, allow_write_tools)
    # 崩溃可能发生在第一次模型结果保存前，此时 messages 为空但 attempts 已大于 1；
    # 审批恢复时 attempts 重置为 0 但 last_seq > 0；chat_agent 初始 messages 已预置但 attempts == 1 且 last_seq == 0。
    resuming = run.attempts > 1 or run.last_seq > 0
    is_chat_agent = run.mode == "chat_agent"
    root_span_name = "ai_agent_resume" if resuming else "ai_chat_turn"
    root_tags = [
        "ai_agent",
        run.mode,
        "resume" if resuming else "turn",
        "kb" if run.knowledge_base_ids else "no_kb",
        *(["runtime_logs"] if run.use_runtime_logs else []),
    ]

    def _record_kwargs() -> dict[str, Any]:
        kwargs: dict[str, Any] = {"allow_write_tools": effective_write}
        if on_event is not None:
            kwargs["on_event"] = on_event
        return kwargs

    initial_checkpoint_chars = len(json.dumps(run.messages, ensure_ascii=False)) if run.messages else 0
    initial_message_count = len(run.messages) if run.messages else 0
    async with ai_trace(
        root_span_name,
        run_type="chain",
        inputs={
            "run_id": run.run_id,
            "mode": run.mode,
            "resuming": resuming,
            "goal_chars": len(run.goal),
            "use_runtime_logs": bool(run.use_runtime_logs),
            "allow_write_tools": effective_write,
            "kb_count": len(run.knowledge_base_ids or []),
            "message_count": initial_message_count,
            "checkpoint_chars": initial_checkpoint_chars,
        },
        tags=root_tags,
        metadata=_trace_metadata(
            run,
            resuming=resuming,
            extra={
                "allow_write_tools": effective_write,
                "initial_message_count": initial_message_count,
                "initial_checkpoint_chars": initial_checkpoint_chars,
            },
        ),
    ) as root_span:
        trace_run_id = get_current_trace_run_id()
        start_changes: dict[str, Any] = _record_kwargs()
        if trace_run_id and not run.langsmith_run_id:
            start_changes["langsmith_run_id"] = trace_run_id
        run = await deps.record_fn(
            run,
            "recovering" if resuming else "started",
            "正在从已保存的步骤恢复；未完成的只读查询可能重新执行" if resuming else "诊断任务开始执行",
            **start_changes,
        )
        default_prompt = CHAT_AGENT_SYSTEM_PROMPT if is_chat_agent else SYSTEM_PROMPT
        messages = (
            messages_from_dict(run.messages)
            if run.messages
            else [
                SystemMessage(content=default_prompt),
                HumanMessage(content=run.goal),
            ]
        )
        async with deps.session_factory() as db:
            evidence_tools = await deps.checkpoint_evidence_tools_fn(db, run, messages)
        recent_user_queries = _extract_recent_user_queries(messages)
        async with deps.live_auth_fn(run, redis) as auth:
            tools = resolve_available_tools_with_deps(
                run,
                auth,
                available_tools_fn=deps.available_tools_fn,
                allow_write_tools=effective_write,
                recent_user_queries=recent_user_queries or None,
            )
            model = await deps.prepare_tool_model_fn(auth)
        definitions = tool_definitions(tools)
        # diagnostic 模式要求覆盖任务启用的数据源；chat_agent 模式按需调用，简单问题可单轮完成。
        required = set() if is_chat_agent else (SOURCE_TOOL_NAMES & set(tools))
        citations = list(run.citations)
        while True:
            # Persist the model's proposed tool batch before executing it. On restart only
            # calls without a saved ToolMessage are repeated; write calls resume only after approval.
            assistant = next((item for item in reversed(messages) if isinstance(item, AIMessage)), None)
            completed_ids = {item.tool_call_id for item in messages if isinstance(item, ToolMessage)}
            pending = [call for call in assistant.tool_calls if call["id"] not in completed_ids] if assistant else []

            all_readonly_batch = (
                bool(ai_settings.AI_AGENT_PARALLEL_READ_TOOLS)
                and len(pending) >= 2
                and all((spec := tools.get(call["name"])) is not None and not spec.write for call in pending)
            )
            if all_readonly_batch:
                # 顺序准入与预算扣减，确保 seq 与上限严格原子；随后在独立会话内并行执行只读工具。
                for call in pending:
                    spec = tools[call["name"]]
                    tool_start_data = {
                        "name": spec.name,
                        "call_id": call["id"],
                        "attempt": run.attempts,
                        "arguments": call["args"],
                    }
                    tool_start_msg = TOOL_MESSAGES.get(spec.name, f"正在执行 {spec.name}")
                    async with deps.session_factory() as db:
                        run, _ = await deps.record_in_tx_fn(
                            db,
                            run,
                            "tool_started",
                            tool_start_msg,
                            redis=redis,
                            evidence_tools=evidence_tools,
                            allow_write_tools=effective_write,
                            data=tool_start_data,
                        )
                    await _emit_event(
                        on_event,
                        run.run_id,
                        _event_payload(run, "tool_started", tool_start_msg, tool_start_data),
                    )
                results = await asyncio.gather(
                    *(
                        _run_single_read_tool(run, redis, tools[call["name"]], call, live_auth_fn=deps.live_auth_fn)
                        for call in pending
                    )
                )
                for call, result in zip(pending, results, strict=True):
                    spec = tools[call["name"]]
                    tool_citations = _commit_tool_result(messages, citations, call, result)
                    run = await deps.record_fn(
                        run,
                        "tool_completed",
                        result["summary"][:300],
                        data=_tool_completed_data(call, spec, result, tool_citations, run.attempts),
                        redis=redis,
                        evidence_tools=evidence_tools,
                        messages=checkpoint(messages),
                        citations=citations,
                        **_record_kwargs(),
                    )
                    evidence_tools |= {spec.name}
                pending = []

            for call in pending:
                spec = tools.get(call["name"])
                if spec is None:
                    raise CustomException(msg="工具已停用或权限已失效，请重新创建任务")
                call_id = call["id"] or ""
                if spec.write:
                    if await deps.find_approval_fn(run.run_id, call_id) is None:
                        # 用户拒绝过的相同写操作不再弹第二张卡，拒绝结果直接作为本次调用的结果。
                        if await deps.rejected_same_write_fn(run.run_id, spec.name, call["args"]):
                            messages.append(
                                ToolMessage(
                                    content=json.dumps(
                                        {"summary": REJECTED, "evidence": [], "citations": []}, ensure_ascii=False
                                    ),
                                    tool_call_id=call["id"],
                                    name=spec.name,
                                )
                            )
                            run = await deps.record_fn(
                                run,
                                "planning",
                                "用户已拒绝相同写操作，未再次提交审批",
                                redis=redis,
                                evidence_tools=evidence_tools,
                                messages=checkpoint(messages),
                                **_record_kwargs(),
                            )
                            continue
                        await deps.propose_approval_fn(
                            run,
                            redis,
                            spec,
                            call,
                            evidence_tools=evidence_tools,
                            on_event=on_event,
                        )
                        if root_span is not None:
                            root_span.end(
                                outputs={
                                    "status": "awaiting_approval",
                                    "model_calls": run.model_calls,
                                    "tool_calls": run.tool_calls,
                                    "pending_tool": spec.name,
                                }
                            )
                        return
                    raise CustomException(msg="写操作审批状态与任务记录不一致，请重新创建任务")
                async with deps.session_factory() as db:
                    tool_start_data = {
                        "name": spec.name,
                        "call_id": call["id"],
                        "attempt": run.attempts,
                        "arguments": call["args"],
                    }
                    tool_start_msg = TOOL_MESSAGES.get(spec.name, f"正在执行 {spec.name}")
                    run, auth = await deps.record_in_tx_fn(
                        db,
                        run,
                        "tool_started",
                        tool_start_msg,
                        redis=redis,
                        evidence_tools=evidence_tools,
                        allow_write_tools=effective_write,
                        data=tool_start_data,
                    )
                    await _emit_event(
                        on_event,
                        run.run_id,
                        _event_payload(run, "tool_started", tool_start_msg, tool_start_data),
                    )
                    if auth is None:
                        raise CustomException(msg="工具执行缺少认证上下文，请重新创建任务", status_code=403)
                    async with ai_trace(
                        f"tool:{spec.name}",
                        run_type="tool",
                        inputs={
                            "tool": spec.name,
                            "call_id": call["id"],
                            "attempt": run.attempts,
                            "arguments": call["args"],
                        },
                        tags=["ai_agent", run.mode, "tool", spec.name],
                        metadata=_trace_metadata(run, extra={"tool": spec.name}),
                    ) as tool_span:
                        result = await spec.handler(auth, spec.args_model.model_validate(call["args"], strict=True))
                        if tool_span is not None:
                            tool_span.end(
                                outputs={
                                    "returned_count": len(result.get("citations", [])),
                                    "evidence_count": len(result.get("evidence", [])),
                                }
                            )
                tool_citations = _commit_tool_result(messages, citations, call, result)
                run = await deps.record_fn(
                    run,
                    "tool_completed",
                    result["summary"][:300],
                    data=_tool_completed_data(call, spec, result, tool_citations, run.attempts),
                    redis=redis,
                    evidence_tools=evidence_tools,
                    messages=checkpoint(messages),
                    citations=citations,
                    **_record_kwargs(),
                )
                evidence_tools |= {spec.name}
            if not evidence_tools:
                async with deps.live_auth_fn(run, redis):
                    pass
            run = await deps.record_fn(
                run,
                "model_call",
                "正在分析证据并决定下一步",
                redis=redis,
                evidence_tools=evidence_tools,
                **_record_kwargs(),
            )
            if not evidence_tools:
                await deps.ensure_run_active_fn(run)
            call_span_name = f"agent_model_call_{run.model_calls}"
            call_span_tags = ["ai_agent", run.mode, "llm"]
            call_span_meta = _trace_metadata(
                run, extra={"model_call": run.model_calls, "tool_count": len(definitions)}
            )
            before_send = partial(
                deps.authorize_model_send_fn, run, redis, evidence_tools, allow_write_tools=effective_write
            )
            request_kwargs: dict[str, Any] = {"evidence_tools": evidence_tools, "allow_write_tools": effective_write}
            if on_event is not None:
                request_kwargs["on_event"] = on_event
            with usage_context(run.user_id, "agent", before_send=before_send):
                if isinstance(getattr(model, "llm", None), Runnable):
                    with llm_trace_config(
                        run_name=call_span_name,
                        tags=call_span_tags,
                        metadata=call_span_meta,
                    ):
                        run, answer = await deps.request_analysis_fn(
                            run, redis, model, messages, definitions, **request_kwargs
                        )
                else:
                    async with ai_trace(
                        call_span_name,
                        run_type="llm",
                        inputs={
                            "model_call": run.model_calls,
                            "message_count": len(messages),
                            "tool_count": len(definitions),
                        },
                        tags=call_span_tags,
                        metadata=call_span_meta,
                    ) as llm_span:
                        run, answer = await deps.request_analysis_fn(
                            run, redis, model, messages, definitions, **request_kwargs
                        )
                        if llm_span is not None:
                            llm_span.end(
                                outputs={
                                    "tool_calls": len(answer.tool_calls),
                                    "text_chars": len(response_text(answer.content)),
                                }
                            )
            async with deps.live_auth_fn(run, redis):
                pass
            if answer.invalid_tool_calls:
                raise CustomException(msg="模型返回了无效工具参数，请检查模型工具调用能力")
            content = redact_log_text(response_text(answer.content))[:12_000]
            if answer.tool_calls:
                calls = _validate_model_tool_calls(answer, messages, tools, run)
                messages.append(assistant_message(answer, calls, content))
                run = await deps.record_fn(
                    run,
                    "planning",
                    "已保存下一组工具调用",
                    redis=redis,
                    evidence_tools=evidence_tools,
                    messages=checkpoint(messages),
                    **_record_kwargs(),
                )
                continue
            used_names = {item.name for item in messages if isinstance(item, ToolMessage)}
            if not required.issubset(used_names):
                messages.append(assistant_message(answer, [], content))
                messages.append(HumanMessage(content=_INTERNAL_DATASOURCE_REMINDER))
                run = await deps.record_fn(
                    run,
                    "planning",
                    "正在补充尚未查询的数据源",
                    redis=redis,
                    evidence_tools=evidence_tools,
                    messages=checkpoint(messages),
                    **_record_kwargs(),
                )
                continue
            if is_chat_agent:
                if not content.strip():
                    raise CustomException(msg="AI 服务没有返回内容，请检查模型配置或稍后重试")
            else:
                cited = set(re.findall(r"\[(\d+)\]", content))
                if not content.strip() or (citations and not cited) or not cited.issubset({item["id"] for item in citations}):
                    raise CustomException(msg="模型未返回有效的有据报告，或引用编号无效，请调整目标后重试")
            run = await deps.record_fn(
                run,
                "succeeded",
                "回答已生成" if is_chat_agent else "诊断报告已生成",
                redis=redis,
                evidence_tools=evidence_tools,
                status="succeeded",
                result=content,
                token=None,
                lease_until=None,
                **_record_kwargs(),
            )
            if root_span is not None:
                root_span.end(
                    outputs={
                        "status": "succeeded",
                        "model_calls": run.model_calls,
                        "tool_calls": run.tool_calls,
                        "citation_count": len(citations),
                        "response_chars": len(content),
                    }
                )
            return


async def process_run_with_deps(
    run: Run,
    redis: Any,
    *,
    session_factory: Callable[[], Any],
    execute_run_fn: Callable[..., Awaitable[None]],
    record_fn: Callable[..., Awaitable[Run]],
    on_event: EventCallback | None = None,
    allow_write_tools: bool | None = None,
) -> None:
    try:
        async with asyncio.timeout(_run_timeout()):
            await execute_run_fn(run, redis, on_event=on_event, allow_write_tools=allow_write_tools)
    except RunStopped:
        pass
    except asyncio.CancelledError:
        # Graceful shutdown releases only our lease; a hard crash expires naturally.
        with anyio.CancelScope(shield=True), suppress(Exception):
            async with session_factory() as db, db.begin():
                await db.execute(
                    update(Run)
                    .where(Run.run_id == run.run_id, Run.token == run.token, Run.status == "running")
                    .values(lease_until=datetime.now())
                )
        raise
    except Exception as exc:
        message = (
            "诊断执行超时，请缩小查询范围后重试"
            if isinstance(exc, TimeoutError)
            else (
                redact_log_text(exc.msg)[:300]
                if isinstance(exc, CustomException)
                else "诊断执行失败，请检查模型配置或稍后重试"
            )
        )
        fail_data: dict[str, Any] = {}
        if isinstance(exc, TimeoutError):
            fail_data["error_code"] = "agent_timeout"
        elif isinstance(exc, CustomException):
            fail_data["status_code"] = exc.status_code
            fail_data["code"] = exc.code
            if isinstance(exc.data, dict):
                for key in ("error_code", "retry_after"):
                    if key in exc.data:
                        fail_data[key] = exc.data[key]
        with suppress(RunStopped):
            kwargs: dict[str, Any] = {}
            if on_event is not None:
                kwargs["on_event"] = on_event
            await record_fn(
                run,
                "failed",
                message,
                data=fail_data,
                status="failed",
                error=message,
                token=None,
                lease_until=None,
                **kwargs,
            )
