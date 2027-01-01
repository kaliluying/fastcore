"""Approval proposal, deduplication, and atomic decision execution for write tools."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any
from uuid import uuid4

from langchain_core.messages import ToolMessage, messages_from_dict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_ai.shared.tracing import ai_trace

from .model import AgentApprovalModel as Approval
from .model import AgentEventModel as Event
from .model import AgentRunModel as Run
from .runtime_concurrency import _emit_event, _event_payload
from .runtime_constants import (
    MAX_PREVIEW_CHANGES,
    MAX_PREVIEW_IDS,
    REJECTED,
    EventCallback,
    _effective_allow_write_tools,
    _max_tool_calls,
)
from .runtime_streaming import (
    _call_available_tools,
    _trace_metadata,
    bounded_preview,
    checkpoint,
    ensure_active_lease,
    require_evidence_tools,
)
from .tools import validate_tool_arguments


async def find_approval_with_deps(
    run_id: str,
    call_id: str,
    *,
    session_factory: Callable[[], Any],
) -> Approval | None:
    async with session_factory() as db:
        return await db.scalar(select(Approval).where(Approval.run_id == run_id, Approval.call_id == call_id))


async def rejected_same_write_with_deps(
    run_id: str,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    session_factory: Callable[[], Any],
) -> bool:
    """同一任务里被拒绝过的相同写操作不再生成第二张审批卡片。

    系统提示只要求模型不要重试，模型仍可能换一个 call_id 再次提交；这里按
    工具名和规范化后的参数比对，把拒绝结果直接还给模型并继续任务。
    """
    async with session_factory() as db:
        rows = (
            await db.scalars(
                select(Approval.arguments).where(
                    Approval.run_id == run_id, Approval.tool_name == tool_name, Approval.status == "rejected"
                )
            )
        ).all()
    return any(row == arguments for row in rows)


async def propose_approval_with_deps(
    run: Run,
    redis: Any,
    spec: Any,
    call: dict[str, Any],
    *,
    session_factory: Callable[[], Any],
    live_auth_fn: Callable[..., Any],
    lock_active_run_fn: Callable[[AsyncSession, Run], Awaitable[Run]],
    available_tools_fn: Callable[[Run, AuthSchema], dict[str, Any]],
    permitted_tools_fn: Callable[[AuthSchema], dict[str, Any]],
    evidence_tools: frozenset[str] = frozenset(),
    on_event: EventCallback | None = None,
) -> None:
    """生成无副作用的预览，暂停任务并把决定权交给用户。"""
    async with ai_trace(
        f"approval_propose:{spec.name}",
        run_type="tool",
        inputs={"tool": spec.name, "call_id": call["id"], "run_id": run.run_id},
        tags=["ai_agent", run.mode, "approval", "propose", spec.name],
        metadata=_trace_metadata(run, extra={"tool": spec.name}),
    ) as propose_span:
        data = spec.args_model.model_validate(call["args"], strict=True)
        async with live_auth_fn(run, redis) as auth:
            effective_write = _effective_allow_write_tools(run, None)
            if not effective_write:
                raise CustomException(msg="当前任务未允许写操作，未生成预览", status_code=403)
            require_evidence_tools(
                _call_available_tools(
                    run,
                    auth,
                    allow_write_tools=effective_write,
                    available_tools_fn=available_tools_fn,
                ),
                evidence_tools,
            )
            if spec.name not in permitted_tools_fn(auth):
                raise CustomException(msg="该操作权限已失效，未生成预览", status_code=403)
            preview = {**(await spec.preview(auth, data, for_update=False)), "title": spec.title}
            # 审批记录是唯一的审计凭据，超出预览上限的批量操作必须拆分，不能截断后放行。
            if (
                len(preview.get("changes") or []) > MAX_PREVIEW_CHANGES
                or len(preview.get("affected_ids") or []) > MAX_PREVIEW_IDS
                or len(str(preview.get("revision") or "")) > 255
            ):
                raise CustomException(msg="该操作影响范围过大，请缩小目标后重新创建任务", status_code=422)
            preview = bounded_preview(preview)
        emitted_payload: dict[str, Any] | None = None
        async with session_factory() as db, db.begin():
            current = await lock_active_run_fn(db, run)
            async with live_auth_fn(current, redis, transaction=db) as auth:
                effective_write = _effective_allow_write_tools(current, None)
                if not effective_write:
                    raise CustomException(msg="当前任务未允许写操作，未保存预览", status_code=403)
                require_evidence_tools(
                    _call_available_tools(
                        current,
                        auth,
                        allow_write_tools=effective_write,
                        available_tools_fn=available_tools_fn,
                    ),
                    evidence_tools,
                )
                if spec.name not in permitted_tools_fn(auth):
                    raise CustomException(msg="该操作权限已失效，未保存预览", status_code=403)
            approval = await db.scalar(
                select(Approval).where(Approval.run_id == run.run_id, Approval.call_id == call["id"])
            )
            ensure_active_lease(current, run)
            now = datetime.now()
            created_event_data: dict[str, Any] | None = None
            created_message = preview["summary"] or f"需要批准：{spec.name}"
            if approval is None:
                approval = Approval(
                    approval_id=uuid4().hex,
                    run_id=run.run_id,
                    call_id=call["id"],
                    tool_name=spec.name,
                    arguments=data.model_dump(mode="json"),
                    preview=preview,
                    revision=preview["revision"],
                    status="pending",
                )
                db.add(approval)
                await db.flush()
                current.last_seq += 1
                current.updated_at = now
                created_event_data = {
                    "approval_id": approval.approval_id,
                    "tool": spec.name,
                    "call_id": call["id"],
                    "preview": preview,
                }
                db.add(
                    Event(
                        run_id=current.run_id,
                        seq=current.last_seq,
                        type="approval_required",
                        message=created_message,
                        data=created_event_data,
                    )
                )
            current.status, current.token, current.lease_until = "awaiting_approval", None, None
            if created_event_data is not None:
                emitted_payload = _event_payload(current, "approval_required", created_message, created_event_data)
            if propose_span is not None:
                propose_span.end(
                    outputs={
                        "approval_id": approval.approval_id,
                        "affected_count": len(preview.get("affected_ids") or []),
                        "change_count": len(preview.get("changes") or []),
                    }
                )
        if emitted_payload is not None:
            await _emit_event(on_event, run.run_id, emitted_payload)


async def decide_approval_with_deps(
    auth: AuthSchema,
    run_id: str,
    approval_id: str,
    decision: str,
    *,
    live_auth_fn: Callable[..., Any],
    available_tools_fn: Callable[[Run, AuthSchema], dict[str, Any]],
    checkpoint_evidence_tools_fn: Callable[[AsyncSession, Run, list[Any]], Awaitable[frozenset[str]]],
) -> dict[str, Any]:
    """批准后重验权限与预览版本，在同一事务内执行写入并恢复任务。"""
    now = datetime.now()
    run = await auth.db.scalar(select(Run).where(Run.run_id == run_id, Run.user_id == auth.user.id).with_for_update())
    if run is None:
        raise CustomException(msg="诊断任务不存在或无权访问", status_code=404)
    approval = await auth.db.scalar(
        select(Approval).where(Approval.approval_id == approval_id, Approval.run_id == run_id).with_for_update()
    )
    if approval is None:
        raise CustomException(msg="审批记录不存在或无权访问", status_code=404)
    if approval.status != "pending":
        return {"approval_id": approval_id, "status": approval.status, "run_status": run.status}
    if run.status != "awaiting_approval":
        raise CustomException(msg="任务当前不在等待审批状态", status_code=409)

    async with ai_trace(
        f"approval_decide:{approval.tool_name}",
        run_type="tool",
        inputs={
            "tool": approval.tool_name,
            "approval_id": approval_id,
            "run_id": run_id,
            "decision": decision,
        },
        tags=["ai_agent", run.mode, "approval", decision, approval.tool_name],
        metadata=_trace_metadata(run, extra={"tool": approval.tool_name, "decision": decision}),
    ) as decide_span:
        if decision == "reject":
            approval.status, approval.decided_id, approval.decided_at = "rejected", auth.user.id, now
            # 人工决定恢复任务时重置恢复预算，否则每次批准都会消耗一次中断重试次数。
            run.status, run.token, run.lease_until, run.attempts = "pending", None, None, 0
            run.last_seq += 1
            run.updated_at = now
            # 拒绝结果必须回到对话里，恢复的任务才不会把这次调用当成缺失的执行。
            messages = messages_from_dict(run.messages)
            messages.append(
                ToolMessage(
                    content=json.dumps({"summary": REJECTED, "evidence": [], "citations": []}, ensure_ascii=False),
                    tool_call_id=approval.call_id,
                    name=approval.tool_name,
                )
            )
            run.messages = checkpoint(messages)
            auth.db.add(
                Event(
                    run_id=run.run_id,
                    seq=run.last_seq,
                    type="approval_rejected",
                    message=REJECTED,
                    data={"approval_id": approval_id, "tool": approval.tool_name},
                )
            )
            await auth.db.flush()
            result_payload = {"approval_id": approval_id, "status": approval.status, "run_status": run.status}
            if decide_span is not None:
                decide_span.end(outputs=result_payload)
            return result_payload

        db = auth.db
        if db is None:
            raise CustomException(msg="审批执行缺少数据库会话", status_code=409)
        messages = messages_from_dict(run.messages) if run.messages else []
        evidence_tools = await checkpoint_evidence_tools_fn(db, run, messages)
        effective_write = _effective_allow_write_tools(run, None)
        async with live_auth_fn(run, auth.redis, transaction=auth.db) as live:
            tools = _call_available_tools(
                run,
                live,
                allow_write_tools=effective_write,
                available_tools_fn=available_tools_fn,
            )
            require_evidence_tools(tools, evidence_tools)
            spec = tools.get(approval.tool_name)
            if spec is None or not spec.write:
                raise CustomException(msg="工具已停用或权限已失效，未执行任何修改", status_code=409)
            data = validate_tool_arguments(spec, approval.arguments)
            if run.tool_calls >= _max_tool_calls():
                raise CustomException(msg="已达到工具调用上限，请重新创建任务", status_code=409)
            # 锁定并重读业务行，直到写入、审批状态和任务恢复一起提交或回滚。
            exec_auth = AuthSchema(
                user=live.user, db=db, redis=auth.redis, session_id=live.session_id, permission_map=live.permission_map
            )
            if spec.preview is None:
                raise CustomException(msg="工具缺少预览实现，未执行任何修改", status_code=409)
            preview = bounded_preview(await spec.preview(exec_auth, data, for_update=True))
            if preview["revision"] != approval.revision:
                raise CustomException(msg="数据在审批期间已变化，请重新发起该操作", status_code=409)
            # 等待业务锁期间可能已撤权；保持业务锁，并使用重新加载的身份执行数据范围校验。
            async with live_auth_fn(run, auth.redis, transaction=auth.db) as latest:
                tools = _call_available_tools(
                    run,
                    latest,
                    allow_write_tools=effective_write,
                    available_tools_fn=available_tools_fn,
                )
                require_evidence_tools(tools, evidence_tools)
                current_spec = tools.get(approval.tool_name)
                if current_spec is None or not current_spec.write:
                    raise CustomException(msg="工具已停用或权限已失效，未执行任何修改", status_code=409)
                exec_auth.user, exec_auth.permission_map = latest.user, latest.permission_map
            run.last_seq += 1
            run.updated_at = now
            auth.db.add(
                Event(
                    run_id=run.run_id,
                    seq=run.last_seq,
                    type="approval_approved",
                    message="已批准写操作，开始执行",
                    data={"approval_id": approval_id, "tool": spec.name},
                )
            )
            result = await spec.handler(exec_auth, data)
            summary = result["summary"]
            if evidence_tools:
                try:
                    async with live_auth_fn(run, auth.redis, transaction=auth.db) as latest:
                        require_evidence_tools(
                            _call_available_tools(
                                run,
                                latest,
                                allow_write_tools=effective_write,
                                available_tools_fn=available_tools_fn,
                            ),
                            evidence_tools,
                        )
                except CustomException as exc:
                    if exc.status_code != 403:
                        raise
                    # 已准入的写入与审批审计一起提交，但撤权后不再保存工具的自由文本。
                    summary = "已执行批准的写操作"
            messages.append(
                ToolMessage(
                    content=json.dumps({"summary": summary, "evidence": [], "citations": []}, ensure_ascii=False),
                    tool_call_id=approval.call_id,
                    name=spec.name,
                )
            )
            run.messages = checkpoint(messages)
            run.tool_calls += 1
            run.status, run.token, run.lease_until, run.attempts = "pending", None, None, 0
            run.last_seq += 1
            run.updated_at = datetime.now()
            approval.status, approval.decided_id, approval.decided_at = "executed", auth.user.id, now
            auth.db.add(
                Event(
                    run_id=run.run_id,
                    seq=run.last_seq,
                    type="approval_executed",
                    message=summary[:300],
                    data={"approval_id": approval_id, "tool": spec.name},
                )
            )
            await auth.db.flush()
            result_payload = {"approval_id": approval_id, "status": approval.status, "run_status": run.status}
            if decide_span is not None:
                decide_span.end(outputs=result_payload)
            return result_payload
