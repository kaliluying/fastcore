"""Message serialization, redaction, lease/evidence guards, and streaming analysis."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import aclosing
from dataclasses import replace
from datetime import datetime
from functools import partial
from time import monotonic
from typing import Any, cast

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
    message_chunk_to_message,
    messages_to_dict,
)

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_ai.shared.runtime_logs import redact_log_text

from .model import AgentRunModel as Run
from .runtime_concurrency import _emit_event, has_run_subscribers
from .runtime_constants import (
    _CHUNK_REDACT_TAIL_CHARS,
    _INTERNAL_DATASOURCE_REMINDER,
    MAX_AGENT_CONTEXT_CHARS,
    MAX_ANALYSIS_CHARS,
    MAX_ANALYSIS_UPDATES,
    MAX_CONTEXT_CHARS,
    MAX_PREVIEW_CHANGES,
    MAX_PREVIEW_IDS,
    MAX_REASONING_BLOCK_CHARS,
    EventCallback,
    RunStopped,
    _effective_allow_write_tools,
    _stream_auth_interval,
)
from .tools import search_knowledge


def response_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(item.get("text", "") for item in content if isinstance(item, dict) and item.get("type") == "text")


def _extract_recent_user_queries(
    messages: Sequence[Any],
    *,
    limit: int = 3,
    max_chars: int = 300,
) -> tuple[str, ...]:
    """从任务消息中提取当前问题之前的最近若干条用户提问（限长截断、排除内部提示）。"""
    if limit <= 0 or not messages:
        return ()
    user_texts: list[str] = []
    for item in messages:
        if not isinstance(item, HumanMessage):
            continue
        if (getattr(item, "additional_kwargs", None) or {}).get("internal_hint"):
            continue
        text = response_text(item.content).strip()
        if not text or text == _INTERNAL_DATASOURCE_REMINDER:
            continue
        user_texts.append(text[:max_chars])
    # 排除最后一条（当前轮提问），仅保留更早的历史用户提问供指代消解使用。
    if len(user_texts) <= 1:
        return ()
    return tuple(user_texts[:-1][-limit:])


def _call_available_tools(
    run: Run,
    auth: AuthSchema,
    *,
    allow_write_tools: bool,
    available_tools_fn: Callable[[Run, AuthSchema], dict[str, Any]],
) -> dict[str, Any]:
    """兼容仅接收 (run, auth) 的测试替身，并始终在返回值上强制执行 allow_write_tools 策略。"""
    resolved = available_tools_fn(run, auth)
    if allow_write_tools:
        return resolved
    return {name: spec for name, spec in resolved.items() if not spec.write}


def resolve_available_tools_with_deps(
    run: Run,
    auth: AuthSchema,
    *,
    available_tools_fn: Callable[[Run, AuthSchema], dict[str, Any]],
    allow_write_tools: bool | None = None,
    recent_user_queries: Sequence[str] | None = None,
) -> dict[str, Any]:
    effective_write = _effective_allow_write_tools(run, allow_write_tools)
    tools = _call_available_tools(
        run,
        auth,
        allow_write_tools=effective_write,
        available_tools_fn=available_tools_fn,
    )
    if recent_user_queries and "search_knowledge" in tools:
        spec = tools["search_knowledge"]
        handler = spec.handler
        if isinstance(handler, partial) and handler.func is search_knowledge:
            kb_ids = list(handler.keywords.get("knowledge_base_ids", run.knowledge_base_ids))
            tools = {
                **tools,
                "search_knowledge": replace(
                    spec,
                    handler=partial(
                        search_knowledge,
                        knowledge_base_ids=kb_ids,
                        recent_user_queries=tuple(recent_user_queries),
                    ),
                ),
            }
    return tools


def _trace_metadata(run: Run, *, resuming: bool | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """构造脱敏后的 LangSmith 元数据；严禁写入登录 session_id 或敏感凭据。"""
    metadata: dict[str, Any] = {
        "run_id": run.run_id,
        "mode": run.mode,
        "use_kb": bool(run.knowledge_base_ids),
        "kb_count": len(run.knowledge_base_ids or []),
        "use_runtime_logs": bool(run.use_runtime_logs),
    }
    if resuming is not None:
        metadata["resuming"] = resuming
    if run.chat_session_id:
        metadata["chat_session_id"] = run.chat_session_id
    if run.chat_run_id:
        metadata["chat_run_id"] = run.chat_run_id
    if extra:
        metadata.update(extra)
    return metadata


def require_evidence_tools(tools: dict[str, Any], evidence_tools: frozenset[str]) -> None:
    if any(name not in tools or tools[name].write for name in evidence_tools):
        raise CustomException(msg="诊断证据的工具权限已失效，请重新创建任务", status_code=403)


def ensure_active_lease(current: Run | None, run: Run) -> Run:
    if (
        current is None
        or current.status != "running"
        or current.token != run.token
        or current.lease_until is None
        or current.lease_until <= datetime.now()
    ):
        raise RunStopped()
    return current


def _trim_oldest_history_group(messages: list[BaseMessage]) -> list[BaseMessage] | None:
    """按完整配对安全移除最早的一组非系统历史消息，严禁拆散 AIMessage(tool_calls) 与 ToolMessage。"""
    if len(messages) <= 2:
        return None
    start = 1 if isinstance(messages[0], SystemMessage) else 0
    # 至少保留最后一条 HumanMessage 及其之后的工具上下文
    last_human = max((idx for idx, msg in enumerate(messages) if isinstance(msg, HumanMessage)), default=-1)
    if start >= last_human:
        return None
    first = messages[start]
    end = start + 1
    if isinstance(first, AIMessage) and first.tool_calls:
        call_ids = {str(call.get("id")) for call in first.tool_calls if call.get("id")}
        while end < last_human and isinstance(messages[end], ToolMessage):
            tool_msg = messages[end]
            assert isinstance(tool_msg, ToolMessage)
            if tool_msg.tool_call_id in call_ids or not call_ids:
                end += 1
            else:
                break
    elif isinstance(first, HumanMessage) and end < last_human:
        next_msg = messages[end]
        if isinstance(next_msg, AIMessage) and not next_msg.tool_calls:
            end += 1
    if end > last_human:
        return None
    return [*messages[:start], *messages[end:]]


def _compact_completed_tool_batch(messages: list[BaseMessage]) -> list[BaseMessage] | None:
    """当仍超限时，从最早已完成且非末尾的 tool_call 组整体成对移除（绝不拆开配对）。"""
    start = 1 if isinstance(messages[0], SystemMessage) else 0
    last_assistant = max((idx for idx, msg in enumerate(messages) if isinstance(msg, AIMessage)), default=-1)
    for idx in range(start, max(start, last_assistant)):
        msg = messages[idx]
        if not (isinstance(msg, AIMessage) and msg.tool_calls):
            continue
        call_ids = {str(call.get("id")) for call in msg.tool_calls if call.get("id")}
        end = idx + 1
        seen_ids: set[str] = set()
        while end < len(messages) and isinstance(messages[end], ToolMessage):
            tm = messages[end]
            assert isinstance(tm, ToolMessage)
            if tm.tool_call_id in call_ids:
                seen_ids.add(tm.tool_call_id)
                end += 1
            else:
                break
        if call_ids and seen_ids == call_ids and end <= len(messages) - 1:
            return [*messages[:idx], *messages[end:]]
    return None


def checkpoint(messages: Sequence[Any], *, allow_compact: bool = True) -> list[dict[str, Any]]:
    working = list(messages)
    serialized = messages_to_dict(working)
    if len(json.dumps(serialized, ensure_ascii=False)) <= MAX_AGENT_CONTEXT_CHARS:
        return serialized
    if allow_compact:
        while len(json.dumps(serialized, ensure_ascii=False)) > MAX_AGENT_CONTEXT_CHARS:
            trimmed = _trim_oldest_history_group(working) or _compact_completed_tool_batch(working)
            if trimmed is None:
                break
            working = trimmed
            serialized = messages_to_dict(working)
        if len(json.dumps(serialized, ensure_ascii=False)) <= MAX_AGENT_CONTEXT_CHARS:
            return serialized
    raise CustomException(msg="诊断证据已达到上下文上限，请缩小查询范围后重试")


def bounded_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """限制预览体积，避免超长批量操作撑大事件与审批记录。"""
    return {
        "title": str(preview.get("title") or "")[:64],
        "summary": str(preview.get("summary") or "")[:300],
        "changes": list(preview.get("changes") or [])[:MAX_PREVIEW_CHANGES],
        "affected_ids": list(preview.get("affected_ids") or [])[:MAX_PREVIEW_IDS],
        "side_effects": [str(item)[:200] for item in (preview.get("side_effects") or [])[:MAX_PREVIEW_CHANGES]],
        "revision": str(preview.get("revision") or "")[:255],
    }


def assistant_message(answer: AIMessage, calls: list[dict[str, Any]], text: str) -> AIMessage:
    """Keep signed reasoning for replay, but rebuild tool blocks from validated calls."""
    if isinstance(answer.content, str):
        return AIMessage(content=text, tool_calls=calls)
    content, seen = [], set()
    by_id = {call["id"]: call for call in calls}
    opaque_fields = {
        "reasoning": ("type", "id", "summary", "content", "encrypted_content", "status"),
        "thinking": ("type", "thinking", "signature"),
        "redacted_thinking": ("type", "data"),
    }
    reasoning_chars = 0
    for block in answer.content:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            content.append(
                {
                    **{key: block[key] for key in ("type", "id", "phase") if key in block},
                    "text": redact_log_text(block.get("text", ""))[:12_000],
                }
            )
        elif kind in opaque_fields:
            # 签名推理块必须原样回放以保持完整性；仅做保护性体积上限检查，避免撑爆 checkpoint。
            opaque_block = {key: block[key] for key in opaque_fields[kind] if key in block}
            block_size = len(json.dumps(opaque_block, ensure_ascii=False, default=str))
            reasoning_chars += block_size
            if reasoning_chars > MAX_REASONING_BLOCK_CHARS:
                raise CustomException(msg="模型推理内容已达到上下文上限，请缩小查询范围后重试")
            content.append(opaque_block)
        elif kind in ("function_call", "tool_use"):
            identifier = block.get("call_id" if kind == "function_call" else "id")
            if identifier not in by_id or identifier in seen:
                raise CustomException(msg="模型返回了不一致的工具调用结构")
            seen.add(identifier)
            call = by_id[identifier]
            if kind == "function_call":
                content.append(
                    {
                        **{key: block[key] for key in ("type", "id", "status") if key in block},
                        "call_id": identifier,
                        "name": call["name"],
                        "arguments": json.dumps(call["args"], ensure_ascii=False),
                    }
                )
            else:
                content.append({"type": kind, "id": identifier, "name": call["name"], "input": call["args"]})
    return AIMessage(content=content, tool_calls=calls)


def _opaque_value_chars(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return sum(_opaque_value_chars(item) for item in value)
    if isinstance(value, dict):
        return sum(_opaque_value_chars(v) for v in value.values())
    return 0 if value is None else len(str(value))


def _estimate_chunk_chars(chunk: Any) -> int:
    """增量估算单块内容字符数（含推理/思考/签名块），避免流式循环内 O(N²) 反复序列化整段响应。"""
    content = getattr(chunk, "content", None)
    size = 0
    if isinstance(content, str):
        size += len(content)
    elif isinstance(content, list):
        for part in content:
            if isinstance(part, str):
                size += len(part)
            elif isinstance(part, dict):
                kind = part.get("type")
                if isinstance(part.get("text"), str):
                    size += len(part["text"])
                elif kind in ("thinking", "reasoning", "redacted_thinking"):
                    for field in ("thinking", "signature", "summary", "content", "encrypted_content", "data"):
                        if field in part:
                            size += _opaque_value_chars(part[field])
                else:
                    args = part.get("partial_json") or part.get("arguments") or part.get("input")
                    if args is not None:
                        size += len(str(args))
    tool_chunks = getattr(chunk, "tool_call_chunks", None)
    if isinstance(tool_chunks, list):
        for item in tool_chunks:
            if isinstance(item, dict):
                size += len(str(item.get("name") or "")) + len(str(item.get("args") or ""))
    return size


def _safe_stream_prefix(raw_text: str, *, tail_chars: int) -> str:
    """在安全尾窗前按空白或标点边界切分，防止跨 chunk 拆分的秘密串被提前放行。"""
    cutoff = len(raw_text) - tail_chars
    if cutoff <= 0:
        return ""
    boundary = -1
    for sep in ("\n", " ", "\t", "，", "。", "；", ",", ";"):
        pos = raw_text.rfind(sep, 0, cutoff + 1)
        if pos > boundary:
            boundary = pos
    if boundary < 0:
        return ""
    return raw_text[: boundary + 1]


async def request_analysis_with_deps(
    run: Run,
    redis: Any,
    model: Any,
    messages: Sequence[Any],
    definitions: Sequence[Any],
    *,
    live_auth_fn: Callable[..., Any],
    record_fn: Callable[..., Awaitable[Run]],
    ensure_run_active_fn: Callable[[Run], Awaitable[None]],
    analysis_interval: float,
    evidence_tools: frozenset[str] = frozenset(),
    on_event: EventCallback | None = None,
    allow_write_tools: bool | None = None,
) -> tuple[Run, AIMessage]:
    """Persist bounded public snapshots; never publish raw reasoning or partial lines."""
    published, updates, last_update = "", 0, 0.0
    effective_write = _effective_allow_write_tools(run, allow_write_tools)
    is_chat_agent = run.mode == "chat_agent"
    # 含日志或已读取敏感证据时按行边界脱敏后推送，避免跨 chunk 拆分秘密泄露。
    line_buffered_chunks = bool(run.use_runtime_logs or evidence_tools)
    streamed_emitted = ""
    last_chunk_auth_at = 0.0
    auth_interval = _stream_auth_interval()

    async def emit_chat_chunk(content: Any, *, complete: bool = False) -> None:
        nonlocal streamed_emitted, last_chunk_auth_at
        if not is_chat_agent or (on_event is None and not has_run_subscribers(run.run_id)):
            return
        raw_text = response_text(content)
        if not raw_text:
            return
        if line_buffered_chunks:
            bounded_raw = raw_text if complete else raw_text[: raw_text.rfind("\n") + 1]
        else:
            bounded_raw = raw_text if complete else _safe_stream_prefix(raw_text, tail_chars=_CHUNK_REDACT_TAIL_CHARS)
        if not bounded_raw:
            return
        redacted = redact_log_text(bounded_raw)
        if len(redacted) <= len(streamed_emitted):
            return
        if streamed_emitted and not redacted.startswith(streamed_emitted):
            if not complete:
                return
            delta = redacted
        else:
            delta = redacted[len(streamed_emitted) :]
        if line_buffered_chunks:
            now = monotonic()
            if complete or last_chunk_auth_at == 0.0 or auth_interval == 0.0 or now - last_chunk_auth_at >= auth_interval:
                # 含运行日志或敏感工具证据时，按时间窗节流复核实时会话与权限（首块与完结必查）。
                async with live_auth_fn(run, redis):
                    pass
                last_chunk_auth_at = now
        streamed_emitted = redacted
        if delta:
            await _emit_event(
                on_event,
                run.run_id,
                {
                    "type": "chunk",
                    "run_id": run.run_id,
                    "model_call": run.model_calls,
                    "content": delta,
                },
            )

    async def publish(content: Any, *, complete: bool = False) -> None:
        nonlocal run, published, updates, last_update
        text = response_text(content)
        # Redact the accumulated text, not individual tokens, to cover split secrets.
        if not complete:
            text = text[: text.rfind("\n") + 1]
        text = redact_log_text(text).strip()[:MAX_ANALYSIS_CHARS]
        if not text or (
            not complete
            and (
                text == published
                or updates >= MAX_ANALYSIS_UPDATES - 1
                or monotonic() - last_update < analysis_interval
            )
        ):
            return
        if not evidence_tools:
            async with live_auth_fn(run, redis):
                pass
        extra_kwargs: dict[str, Any] = {"allow_write_tools": effective_write}
        if on_event is not None:
            extra_kwargs["on_event"] = on_event
        run = await record_fn(
            run,
            "analysis",
            "公开分析摘要",
            redis=redis,
            evidence_tools=evidence_tools,
            data={"model_call": run.model_calls, "text": text, "complete": complete},
            **extra_kwargs,
        )
        published, updates, last_update = text, updates + 1, monotonic()

    stream = getattr(model, "stream_tools", None)
    if callable(stream):
        answer = None
        stream_chars = 0
        chunks_stream = cast("AsyncGenerator[AIMessageChunk, None]", stream(messages, definitions))
        async with aclosing(chunks_stream) as chunks:
            async for chunk in chunks:
                await ensure_run_active_fn(run)
                stream_chars += _estimate_chunk_chars(chunk)
                if stream_chars > MAX_CONTEXT_CHARS:
                    raise CustomException(msg="诊断证据已达到上下文上限，请缩小查询范围后重试")
                answer = answer + chunk if answer is not None else chunk
                await emit_chat_chunk(answer.content)
                await publish(answer.content)
        if answer is None:
            raise CustomException(msg="模型没有返回诊断内容，请检查模型配置或稍后重试")
        # LangChain repairs partial JSON; tools require the original complete object.
        for call in answer.tool_call_chunks:
            arguments = call.get("args")
            if arguments == "" and answer.response_metadata.get("stop_reason") == "tool_use":
                arguments = "{}"  # Anthropic can finish a native empty input without JSON deltas.
            try:
                if not isinstance(json.loads(arguments or ""), dict):
                    raise ValueError()
            except (TypeError, ValueError) as exc:
                raise CustomException(msg="模型工具参数未完整返回，请稍后重试") from exc
        answer = cast("AIMessage", message_chunk_to_message(answer))
        await emit_chat_chunk(answer.content, complete=True)
    else:
        # Non-streaming local adapters still produce one honest summary, not fake tokens.
        answer = await model.request_tools(messages, definitions)
        await emit_chat_chunk(answer.content, complete=True)
    await publish(answer.content, complete=True)
    return run, answer
