import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    SystemMessage,
    ToolMessage,
    messages_from_dict,
    messages_to_dict,
)
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.sql import Select

from app.api.v1.module_demo.category.ai_tools import query_categories, update_category
from app.api.v1.module_demo.category.model import CategoryModel
from app.api.v1.module_platform.menu.model import MenuModel
from app.api.v1.module_system.role.model import RoleModel
from app.api.v1.module_system.user.model import UserModel
from app.core.ai_tools import AIToolSpec, tool_spec
from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.core.database import dialect_supports_skip_locked
from app.core.exceptions import CustomException
from app.core.security import credential_fingerprint
from app.plugin.module_ai.agent import runtime
from app.plugin.module_ai.agent.model import AgentApprovalModel as Approval
from app.plugin.module_ai.agent.model import AgentEventModel as Event
from app.plugin.module_ai.agent.model import AgentRunModel as Run
from app.plugin.module_ai.agent.service import cancel_run, get_run, list_runs, snapshot
from app.plugin.module_ai.chat import public as chat_public
from app.plugin.module_ai.chat import usage
from app.plugin.module_ai.chat.public import RuntimeLogQuerySchema
from app.plugin.module_ai.chat.rag import LangChainChatModel
from app.plugin.module_ai.chat.usage_model import AiUsageRecordModel

LIVE_AUTH = runtime.live_auth
PERMISSIONS = {"module_ai:chat:ws": 1}


def read_tool():
    return AIToolSpec(
        name="query_runtime_logs",
        description="读取运行日志",
        permission="module_ai:chat:ws",
        args_model=RuntimeLogQuerySchema,
        handler=AsyncMock(
            return_value={
                "summary": "找到一条诊断证据",
                "evidence": [{"message": "fixture evidence"}],
                "citations": [
                    {"id": "temporary", "title": "fixture", "snippet": "fixture evidence", "source": "runtime-log"}
                ],
            }
        ),
    )


class WriteArgs(BaseModel):
    name: str


def write_tool(revision="create:新分类"):
    return AIToolSpec(
        name="demo_category_create",
        description="创建分类",
        permission="module_demo:category:create",
        args_model=WriteArgs,
        handler=AsyncMock(return_value={"summary": "已创建分类「新分类」", "evidence": [], "citations": []}),
        write=True,
        preview=AsyncMock(
            return_value={
                "summary": "将创建分类「新分类」",
                "changes": [{"field": "name", "before": None, "after": "新分类"}],
                "affected_ids": [],
                "side_effects": ["新增 1 条分类记录"],
                "revision": revision,
            }
        ),
    )


@pytest.fixture
def read_spec(monkeypatch):
    spec = read_tool()
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"query_runtime_logs": spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"query_runtime_logs": spec})
    return spec


@pytest.fixture
async def runs(monkeypatch, tmp_path, read_spec):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'agent.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Run.__table__.create)
        await connection.run_sync(Event.__table__.create)
        await connection.run_sync(Approval.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(runtime, "async_db_session", sessions)

    @asynccontextmanager
    async def live(run, redis, *, transaction=None):
        yield SimpleNamespace(
            user=SimpleNamespace(id=run.user_id), session_id=run.session_id, db=transaction, permission_map=PERMISSIONS
        )

    monkeypatch.setattr(runtime, "live_auth", live)
    yield sessions
    await engine.dispose()


async def enqueue(sessions, **values):
    allow_write_tools = values.pop("allow_write_tools", True)
    async with sessions() as db, db.begin():
        run = Run(
            run_id=uuid4().hex,
            user_id=1,
            session_id="fixture-session",
            request_id=uuid4().hex,
            goal="诊断错误",
            knowledge_base_ids=[],
            use_runtime_logs=True,
            allow_write_tools=allow_write_tools,
            **values,
        )
        db.add(run)
        await db.flush()
        return run.run_id


async def read(sessions, identifier):
    async with sessions() as db:
        return await db.get(Run, identifier)


def set_model(monkeypatch, responses):
    model = SimpleNamespace(request_tools=AsyncMock(side_effect=responses))
    monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=model))
    return model


def tool(identifier="read-1", name="query_runtime_logs", args=None):
    return AIMessage(content="", tool_calls=[{"id": identifier, "name": name, "args": args or {}}])


async def analysis_events(sessions):
    async with sessions() as db:
        return list((await db.scalars(select(Event).where(Event.type == "analysis").order_by(Event.seq))).all())


async def test_snapshot_dates_identify_server_instants_for_remote_browser_clocks(runs):
    identifier = await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    async with runs() as db:
        event = await db.scalar(select(Event).where(Event.run_id == identifier))
    result = snapshot(job, [event])
    for value, original in [
        (result["created_at"], job.created_at),
        (result["updated_at"], job.updated_at),
        (result["events"][0]["created_at"], event.created_at),
    ]:
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is not None
        assert parsed.timestamp() == original.timestamp()


async def test_stream_persists_public_lines_before_end_and_merges_split_tools(runs, monkeypatch):
    closed = []

    async def stream(*_):
        try:
            yield AIMessageChunk(content="先查询日志。\n")
            events = await analysis_events(runs)
            assert len(events) == 1 and events[0].data["complete"] is False
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {"index": 0, "id": "read-1", "name": "query_runtime_logs", "args": '{"keyword":"to'},
                ],
            )
            yield AIMessageChunk(
                content="",
                tool_call_chunks=[
                    {"index": 0, "id": None, "name": None, "args": 'ken=private-secret"}'},
                ],
            )
        finally:
            closed.append(True)

    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    _, answer = await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
    assert closed == [True]
    assert answer.tool_calls[0]["args"] == {"keyword": "token=private-secret"}
    assert (await analysis_events(runs))[-1].data == {
        "model_call": 1,
        "text": "先查询日志。",
        "complete": True,
    }


async def test_stream_redacts_accumulated_secrets_and_excludes_private_blocks(runs, monkeypatch):
    monkeypatch.setattr(runtime, "ANALYSIS_INTERVAL", 0)

    async def stream(*_):
        yield AIMessageChunk(
            content=[
                {"type": "thinking", "thinking": "internal-secret", "signature": "private-signature"},
                {"type": "text", "text": "公开摘要\npassword=split-"},
            ]
        )
        private_key = "-----BEGIN " + "PRIVATE KEY-----\nkey-body\n-----END " + "PRIVATE KEY-----"
        yield AIMessageChunk(content=[{"type": "text", "text": "secret\n" + private_key + "\n结束。"}])

    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
    serialized = json.dumps([item.data for item in await analysis_events(runs)], ensure_ascii=False)
    for secret in ("internal-secret", "private-signature", "split-", "secret", "key-body"):
        assert secret not in serialized
    assert "[REDACTED]" in serialized
    assert (await analysis_events(runs))[-1].data["complete"] is True


@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("key", ["password", "cookie", "cookies", "set-cookie", "authorization", "proxy-authorization"])
async def test_stream_never_persists_unclosed_multiline_secret_values(runs, monkeypatch, quote, key):
    monkeypatch.setattr(runtime, "ANALYSIS_INTERVAL", 0)

    async def stream(*_):
        for text in [
            f"公开说明\n{key}={quote}synthetic-line-one\n",
            "synthetic-line-two\\\n",
            "synthetic-tail\\",
            quote + "\n",
        ]:
            yield AIMessageChunk(content=text)

    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
    events = await analysis_events(runs)
    assert events
    assert "synthetic-" not in json.dumps([item.data for item in events])
    assert events[-1].data["complete"] is True


async def test_stream_snapshots_are_bounded_and_always_finish(runs, monkeypatch):
    monkeypatch.setattr(runtime, "ANALYSIS_INTERVAL", 0)

    async def stream(*_):
        for _index in range(30):
            yield AIMessageChunk(content="公开句子\n")
        yield AIMessageChunk(content="后文" * runtime.MAX_ANALYSIS_CHARS)

    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
    events = await analysis_events(runs)
    assert len(events) == runtime.MAX_ANALYSIS_UPDATES
    assert events[-1].data["complete"] is True
    assert len(events[-1].data["text"]) == runtime.MAX_ANALYSIS_CHARS
    assert all(len(item.data["text"]) <= runtime.MAX_ANALYSIS_CHARS for item in events)


@pytest.mark.parametrize("stop", ["cancel", "lease", "auth"])
async def test_stream_stops_and_closes_on_cancel_lease_loss_or_revoked_auth(runs, monkeypatch, stop):
    closed = []
    monkeypatch.setattr(runtime, "ANALYSIS_INTERVAL", 0)

    async def stream(*_):
        try:
            yield AIMessageChunk(content="已公开。\n")
            if stop == "auth":

                @asynccontextmanager
                async def revoked(*_):
                    raise CustomException(msg="权限已撤销")
                    yield

                monkeypatch.setattr(runtime, "live_auth", revoked)
            else:
                async with runs() as db, db.begin():
                    await db.execute(
                        update(Run)
                        .where(Run.run_id == job.run_id)
                        .values(
                            **({"status": "cancelled", "token": None} if stop == "cancel" else {"token": "replacement"})
                        )
                    )
            yield AIMessageChunk(content="不能公开的新内容。\n")
        finally:
            closed.append(True)

    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    with pytest.raises(CustomException if stop == "auth" else runtime.RunStopped):
        await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
    assert closed == [True]
    assert [item.data["text"] for item in await analysis_events(runs)] == ["已公开。"]


@pytest.mark.parametrize("failure", ["empty", "error", "oversize"])
async def test_bad_stream_fails_without_second_provider_request(runs, failure):
    async def stream(*_):
        if failure == "error":
            raise RuntimeError("provider interrupted")
        if failure == "oversize":
            yield AIMessageChunk(content="x" * (runtime.MAX_CONTEXT_CHARS + 1))

    fallback = AsyncMock()
    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    with pytest.raises(RuntimeError if failure == "error" else CustomException):
        await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream, request_tools=fallback), [], [])
    fallback.assert_not_called()
    assert await analysis_events(runs) == []


@pytest.mark.parametrize("arguments", ['{"minutes":', '{"minutes":30', '{"keyword":"partial', "[]"])
async def test_stream_rejects_truncated_json_instead_of_executing_repaired_defaults(
    read_spec, runs, monkeypatch, arguments
):
    async def stream(*_):
        yield AIMessageChunk(
            content="",
            tool_call_chunks=[
                {"index": 0, "id": "read-1", "name": "query_runtime_logs", "args": arguments},
            ],
        )

    monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=SimpleNamespace(stream_tools=stream)))
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed"
    read_spec.handler.assert_not_called()


@pytest.mark.parametrize("stop_reason", [None, "tool_use"])
async def test_only_completed_native_empty_tool_input_can_omit_json_deltas(runs, stop_reason):
    async def stream(*_):
        yield AIMessageChunk(
            content=[{"type": "tool_use", "id": "read-1", "name": "query_runtime_logs", "input": {}}],
            tool_call_chunks=[{"index": 0, "id": "read-1", "name": "query_runtime_logs", "args": ""}],
            response_metadata={"stop_reason": stop_reason},
        )

    await enqueue(runs)
    job = await runtime.record(await runtime.claim_run(), "model_call", "start")
    if stop_reason is None:
        with pytest.raises(CustomException, match="未完整"):
            await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
    else:
        _, answer = await runtime.request_analysis(job, None, SimpleNamespace(stream_tools=stream), [], [])
        assert answer.tool_calls[0]["args"] == {}


async def test_success_is_durable_with_ordered_events_and_bounded_identity(runs, monkeypatch, read_spec):
    model = set_model(monkeypatch, [tool(), AIMessage(content="发现异常，见 [1]。")])
    identifier = await enqueue(runs)
    job = await runtime.claim_run()
    await runtime.process_run(job, None)
    saved = await read(runs, identifier)
    assert (saved.status, saved.result, saved.model_calls, saved.tool_calls, saved.attempts) == (
        "succeeded",
        "发现异常，见 [1]。",
        2,
        1,
        1,
    )
    assert saved.token is None and saved.lease_until is None
    assert saved.citations[0]["id"] == "1"
    assert model.request_tools.await_count == 2
    async with runs() as db:
        events = (await db.scalars(select(Event).order_by(Event.seq))).all()
    assert [item.seq for item in events] == list(range(1, saved.last_seq + 1))
    assert events[-1].type == "succeeded"
    started = next(item.data for item in events if item.type == "tool_started")
    completed = next(item.data for item in events if item.type == "tool_completed")
    assert started["call_id"] == completed["call_id"] == "read-1"
    assert started["attempt"] == completed["attempt"] == 1
    assert started["arguments"] == runtime.sanitized_arguments(
        read_spec, runtime.validate_tool_arguments(read_spec, {})
    )
    with pytest.raises(runtime.RunStopped):
        await runtime.record(job, "failed", "stale worker")


@pytest.mark.parametrize("provider", ["responses", "anthropic"])
async def test_reasoning_and_validated_calls_survive_checkpoint_and_provider_conversion(
    runs, monkeypatch, provider, read_spec
):
    from langchain_anthropic.chat_models import _format_messages
    from langchain_openai.chat_models.base import _construct_responses_api_input

    arguments = {"keyword": "token=private-secret"}
    if provider == "responses":
        reasoning = {"type": "reasoning", "id": "rs_fixture", "summary": [], "encrypted_content": "opaque-cipher"}
        block = {
            "type": "function_call",
            "id": "fc_fixture",
            "call_id": "read-1",
            "name": "query_runtime_logs",
            "arguments": json.dumps(arguments),
        }
    else:
        reasoning = {"type": "thinking", "thinking": "signed fixture reasoning", "signature": "opaque-signature"}
        block = {"type": "tool_use", "id": "read-1", "name": "query_runtime_logs", "input": arguments}
    answer = AIMessage(
        content=[reasoning, block],
        tool_calls=[{"id": "read-1", "name": "query_runtime_logs", "args": arguments}],
        response_metadata={"private": "provider-private"},
        additional_kwargs={"private": "provider-private"},
    )
    set_model(monkeypatch, [answer, AIMessage(content="已核实 [1]。")])
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "succeeded"
    restored = messages_from_dict(json.loads(json.dumps(saved.messages)))
    assistant = next(message for message in restored if isinstance(message, AIMessage))
    assert assistant.content[0] == reasoning
    assert assistant.response_metadata == {} and assistant.additional_kwargs == {}
    assert "provider-private" not in json.dumps(saved.messages)
    assert "private-secret" not in json.dumps(saved.messages)
    validated = runtime.sanitized_arguments(read_spec, runtime.validate_tool_arguments(read_spec, arguments))
    assert assistant.tool_calls[0]["args"] == validated
    if provider == "responses":
        payload = _construct_responses_api_input(restored)
        assert reasoning in payload
        call = next(item for item in payload if item.get("type") == "function_call")
        assert call["id"] == "fc_fixture" and call["call_id"] == "read-1"
        assert json.loads(call["arguments"]) == validated
        assert payload[-1]["type"] == "function_call_output"
        assert reasoning in _construct_responses_api_input(restored, store=False)
    else:
        _, payload = _format_messages(restored, model=None)
        assert payload[1]["content"][0] == reasoning
        call = payload[1]["content"][1]
        assert call["id"] == "read-1" and call["input"] == validated
        assert payload[-1]["content"][0]["tool_use_id"] == "read-1"


def test_reasoning_checkpoint_has_same_context_limit_and_rejects_unmatched_tool_blocks():
    answer = AIMessage(content=[{"type": "reasoning", "encrypted_content": "x" * runtime.MAX_CONTEXT_CHARS}])
    with pytest.raises(CustomException, match="上下文上限"):
        runtime.checkpoint([runtime.assistant_message(answer, [], "")])
    answer = AIMessage(content=[{"type": "function_call", "call_id": "unvalidated", "arguments": "{}"}])
    with pytest.raises(CustomException, match="不一致"):
        runtime.assistant_message(answer, [], "")


async def test_restart_only_repeats_unfinished_read_and_preserves_budget(read_spec, runs, monkeypatch):
    messages = [
        SystemMessage(content="fixture"),
        HumanMessage(content="question"),
        AIMessage(
            content="",
            tool_calls=[
                {"id": "done", "name": "query_runtime_logs", "args": {}},
                {"id": "unfinished", "name": "query_runtime_logs", "args": {}},
            ],
        ),
        ToolMessage(content="empty result", tool_call_id="done", name="query_runtime_logs"),
    ]
    identifier = await enqueue(
        runs,
        messages=messages_to_dict(messages),
        model_calls=1,
        tool_calls=1,
        status="running",
        lease_until=datetime.now() - timedelta(seconds=1),
        token="old",
        attempts=1,
    )
    set_model(monkeypatch, [AIMessage(content="已核对 [1]。")])
    recovered = await runtime.claim_run()
    assert recovered.attempts == 2
    await runtime.process_run(recovered, None)
    saved = await read(runs, identifier)
    assert saved.status == "succeeded"
    assert (saved.model_calls, saved.tool_calls) == (2, 2)
    assert read_spec.handler.await_count == 1
    async with runs() as db:
        assert await db.scalar(select(Event.type).where(Event.seq == 1)) == "recovering"


async def test_restart_before_first_checkpoint_is_marked_recovering(runs, monkeypatch):
    # 崩溃发生在第一次模型结果保存前：messages 为空，但 attempts 已经递增。
    identifier = await enqueue(
        runs, status="running", lease_until=datetime.now() - timedelta(seconds=1), token="old", attempts=1
    )
    async with runs() as db, db.begin():
        await db.execute(update(Run).where(Run.run_id == identifier).values(use_runtime_logs=False))
    set_model(monkeypatch, [AIMessage(content="诊断完成。")])
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {})
    recovered = await runtime.claim_run()
    assert recovered is not None and recovered.attempts == 2
    await runtime.process_run(recovered, None)
    saved = await read(runs, identifier)
    assert saved.status == "succeeded", saved.error
    async with runs() as db:
        assert await db.scalar(select(Event.type).where(Event.seq == 1)) == "recovering"


async def test_expired_lease_and_cancel_fence_stale_workers(runs):
    identifier = await enqueue(runs)
    old = await runtime.claim_run()
    async with runs() as db, db.begin():
        await db.execute(
            update(Run).where(Run.run_id == identifier).values(lease_until=datetime.now() - timedelta(seconds=1))
        )
    replacement = await runtime.claim_run()
    assert replacement.token != old.token
    with pytest.raises(runtime.RunStopped):
        await runtime.record(old, "tool_completed", "must not publish")
    async with runs() as db, db.begin():
        await db.execute(update(Run).where(Run.run_id == identifier).values(status="cancelled", token=None))
    with pytest.raises(runtime.RunStopped):
        await runtime.record(replacement, "succeeded", "must not publish")


async def test_final_state_gate_rejects_cancelled_run_before_provider_call(runs):
    identifier = await enqueue(runs)
    claimed = await runtime.claim_run()
    async with runs() as db, db.begin():
        await db.execute(
            update(Run).where(Run.run_id == identifier).values(status="cancelled", token=None, lease_until=None)
        )
    with pytest.raises(runtime.RunStopped):
        await runtime.ensure_run_active(claimed)


async def test_model_returning_after_cancel_cannot_publish_or_call_tools(read_spec, runs, monkeypatch):
    identifier = await enqueue(runs)

    async def response(*args):
        async with runs() as db, db.begin():
            await db.execute(
                update(Run).where(Run.run_id == identifier).values(status="cancelled", token=None, lease_until=None)
            )
        return tool()

    set_model(monkeypatch, response)
    await runtime.process_run(await runtime.claim_run(), None)
    assert (await read(runs, identifier)).status == "cancelled"
    read_spec.handler.assert_not_called()


async def test_model_loop_stops_at_budget_even_across_restart(runs, monkeypatch):
    identifier = await enqueue(runs)
    set_model(monkeypatch, [tool(f"read-{index}") for index in range(runtime.MAX_MODEL_CALLS)])
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed" and "上限" in saved.error
    assert saved.model_calls == runtime.MAX_MODEL_CALLS
    assert saved.tool_calls == runtime.MAX_MODEL_CALLS


@pytest.mark.parametrize(
    "responses",
    [
        [tool(name="run_shell")],
        [tool(), tool()],
        [AIMessage(content="结论，无需查询") for _ in range(runtime.MAX_MODEL_CALLS)],
    ],
)
async def test_invalid_calls_or_unsupported_answer_fail_closed(read_spec, runs, monkeypatch, responses):
    identifier = await enqueue(runs)
    set_model(monkeypatch, responses)
    await runtime.process_run(await runtime.claim_run(), None)
    assert (await read(runs, identifier)).status == "failed"
    assert read_spec.handler.await_count <= 1


async def test_invalid_second_call_rejects_entire_batch_before_any_read(read_spec, runs, monkeypatch):
    identifier = await enqueue(runs)
    set_model(
        monkeypatch,
        [
            AIMessage(
                content="",
                tool_calls=[
                    {"id": "valid", "name": "query_runtime_logs", "args": {}},
                    {"id": "invalid", "name": "query_runtime_logs", "args": {"path": "/etc/passwd"}},
                ],
            )
        ],
    )
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed" and saved.tool_calls == 0
    assert saved.messages == []
    read_spec.handler.assert_not_called()


@pytest.mark.parametrize("answer", ["没有引用", "引用不存在 [999]", ""])
async def test_unverified_report_is_not_success(runs, monkeypatch, answer):
    identifier = await enqueue(runs)
    set_model(monkeypatch, [tool(), AIMessage(content=answer)])
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed" and saved.result is None


async def test_shutdown_releases_lease_without_clearing_checkpoint(runs, monkeypatch):
    identifier = await enqueue(runs)
    job = await runtime.claim_run()
    set_model(monkeypatch, AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await runtime.process_run(job, None)
    saved = await read(runs, identifier)
    assert saved.status == "running" and saved.lease_until <= datetime.now()
    assert saved.model_calls == 1


async def test_exhausted_recovery_has_terminal_state(runs):
    identifier = await enqueue(
        runs, attempts=runtime.MAX_ATTEMPTS, status="running", lease_until=datetime.now() - timedelta(seconds=1)
    )
    assert await runtime.claim_run() is None
    saved = await read(runs, identifier)
    assert saved.status == "failed" and saved.token is None


async def test_exception_details_do_not_enter_persisted_error(runs, monkeypatch):
    identifier = await enqueue(runs)
    set_model(monkeypatch, [RuntimeError("provider private token=secret")])
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed" and "secret" not in saved.error


async def test_permission_revoked_during_model_call_blocks_output(read_spec, runs, monkeypatch):
    checks = 0

    @asynccontextmanager
    async def revoked(run, redis):
        nonlocal checks
        checks += 1
        if checks >= 3:
            raise CustomException(msg="诊断权限已失效", status_code=403)
        yield SimpleNamespace()

    monkeypatch.setattr(runtime, "live_auth", revoked)
    identifier = await enqueue(runs)
    set_model(monkeypatch, [tool()])
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed" and "权限" in saved.error
    read_spec.handler.assert_not_called()


async def test_cancel_cannot_bypass_report_source_authorization(runs):
    identifier = await enqueue(
        runs, status="succeeded", result="private evidence", citations=[{"id": "1", "snippet": "private evidence"}]
    )
    async with runs() as db, db.begin():
        auth = SimpleNamespace(user=SimpleNamespace(id=1), db=db)
        result = await cancel_run(auth, identifier)
        assert result["status"] == "succeeded"
        assert result["result"] is None and result["citations"] == []
        listed = await list_runs(auth, 20)
        assert listed[0]["result"] is None and listed[0]["citations"] == []


async def test_cancel_closes_pending_approval(runs, monkeypatch):
    spec = write_tool()
    write_model(monkeypatch, spec)
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)

    async with runs() as db, db.begin():
        await cancel_run(SimpleNamespace(user=SimpleNamespace(id=1), db=db), identifier)
        cancelled = await db.scalar(select(Approval))
        assert cancelled.status == "cancelled"
        assert cancelled.decided_id == 1 and cancelled.decided_at is not None
    assert (await read(runs, identifier)).status == "cancelled"
    assert spec.handler.await_count == 0


async def test_owner_scope_includes_superuser_for_details_and_cancel(runs):
    identifier = await enqueue(runs)
    async with runs() as db:
        auth = SimpleNamespace(user=SimpleNamespace(id=2, is_superuser=True), db=db)
        for operation in (get_run, cancel_run):
            with pytest.raises(CustomException) as error:
                await operation(auth, identifier)
            assert error.value.status_code == 404
        assert await list_runs(auth, 20) == []


@pytest.mark.parametrize("scenario", ["valid", "logout", "other-user", "changed-password", "revoked-permission"])
async def test_background_auth_checks_original_session_and_current_credentials(runs, monkeypatch, scenario):
    identifier = await enqueue(runs)
    run = await read(runs, identifier)
    user = UserModel(
        id=1, username="fixture", name="fixture", password="current-hash", is_superuser=scenario != "revoked-permission"
    )
    info = {
        "user_id": 2 if scenario == "other-user" else 1,
        "credential_fingerprint": credential_fingerprint(
            1, "old-hash" if scenario == "changed-password" else "current-hash"
        ),
    }
    redis = SimpleNamespace(get=AsyncMock(return_value=None if scenario == "logout" else json.dumps(info)))
    monkeypatch.setattr(runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(runtime, "_load_user_from_db", AsyncMock(return_value=user))
    monkeypatch.setattr(runtime, "_build_permission_map", lambda _: {})
    monkeypatch.setattr(runtime, "authorize_sources", AsyncMock())
    if scenario == "valid":
        async with LIVE_AUTH(run, redis) as auth:
            assert auth.user.id == 1 and auth.session_id == run.session_id
            assert not auth.db.in_transaction()
    else:
        with pytest.raises(CustomException) as error:
            async with LIVE_AUTH(run, redis):
                pytest.fail("invalid identity must not reach the model or tools")
        assert error.value.status_code in {401, 403}


async def test_read_tool_checkpoint_authorizes_on_its_locked_connection(runs, monkeypatch):
    await enqueue(runs)
    claimed = await runtime.claim_run()
    user = UserModel(
        id=1, username="fixture", name="fixture", password="current-hash", is_superuser=True, status=0, is_deleted=False
    )
    redis = SimpleNamespace(
        get=AsyncMock(
            return_value=json.dumps(
                {
                    "user_id": 1,
                    "credential_fingerprint": credential_fingerprint(1, "current-hash"),
                }
            )
        )
    )
    monkeypatch.setattr(runtime, "live_auth", LIVE_AUTH)
    monkeypatch.setattr(runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(runtime, "_build_permission_map", lambda _: {})
    legacy_loader = AsyncMock(side_effect=AssertionError("locked authorization must not open a second connection"))
    monkeypatch.setattr(chat_public, "_check_token_online", AsyncMock())
    monkeypatch.setattr(chat_public, "_load_authenticated_user", legacy_loader)
    async with runs() as db:
        load = AsyncMock(return_value=user)
        monkeypatch.setattr(runtime, "_load_user_from_db", load)
        async with LIVE_AUTH(claimed, redis) as auth:
            assert auth.user.is_superuser and not auth.db.in_transaction()
        for kind in ("tool_started", "tool_completed"):
            claimed, auth = await runtime._record(
                db, claimed, kind, "fixture", redis=redis, data={"name": "query_runtime_logs"}
            )
            load.assert_awaited_with(db, user_id=1, populate_existing=True)
            assert auth.db is db
            assert not db.in_transaction()  # The handler runs after the admission transaction commits.
        user.is_superuser = False
        monkeypatch.setattr(runtime, "_build_permission_map", lambda _: PERMISSIONS)
        with pytest.raises(CustomException, match="仅超级管理员"):
            await runtime._record(
                db, claimed, "tool_completed", "fixture", redis=redis, data={"name": "query_runtime_logs"}
            )
    legacy_loader.assert_not_awaited()


@pytest.mark.parametrize("revoke_at", ["model", "read", "start_lock", "publish_lock", "cancel_before_admission"])
async def test_read_tool_requires_its_own_live_permission(runs, monkeypatch, read_spec, revoke_at):
    spec = replace(read_spec, permission="module_demo:category:query")
    permissions = {**PERMISSIONS, spec.permission: 2}

    @asynccontextmanager
    async def live(run, redis, *, transaction=None):
        if transaction is not None:
            assert transaction.in_transaction()
        yield SimpleNamespace(user=SimpleNamespace(id=run.user_id), permission_map=permissions.copy(), db=transaction)

    monkeypatch.setattr(runtime, "live_auth", live)
    monkeypatch.setattr(
        runtime,
        "available_tools",
        lambda run, auth: {spec.name: spec} if spec.permission in auth.permission_map else {},
    )

    async def model_call(*args, **kwargs):
        if revoke_at == "model":
            permissions.pop(spec.permission)
        return tool()

    async def read_tool(*args):
        if revoke_at == "read":
            permissions.pop(spec.permission)
        return read_spec.handler.return_value

    record = runtime._record
    scalar = AsyncSession.scalar

    async def lock_then_revoke(db, *args, **kwargs):
        result = await scalar(db, *args, **kwargs)
        if isinstance(result, Run):
            permissions.pop(spec.permission, None)
        return result

    async def record_event(db, run, kind, message, **kwargs):
        if revoke_at == "cancel_before_admission" and kind == "tool_started":
            async with runs.begin() as cancel_db:
                await cancel_run(SimpleNamespace(db=cancel_db, user=SimpleNamespace(id=run.user_id)), run.run_id)
        if (revoke_at, kind) in {("start_lock", "tool_started"), ("publish_lock", "tool_completed")}:
            with monkeypatch.context() as patch:
                patch.setattr(AsyncSession, "scalar", lock_then_revoke)
                return await record(db, run, kind, message, **kwargs)
        return await record(db, run, kind, message, **kwargs)

    monkeypatch.setattr(runtime, "_record", record_event)
    spec.handler.side_effect = read_tool
    model = set_model(monkeypatch, [])
    model.request_tools.side_effect = model_call
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    assert spec.handler.await_count == int(revoke_at in {"read", "publish_lock"})
    assert model.request_tools.await_count == 1
    saved = await read(runs, identifier)
    assert not saved.citations
    if revoke_at == "cancel_before_admission":
        assert saved.status == "cancelled"
    else:
        assert saved.status == "failed" and "工具" in saved.error and "权限" in saved.error
    async with runs() as db:
        assert await db.scalar(select(Event).where(Event.type == "tool_completed")) is None
        assert bool(await db.scalar(select(Event).where(Event.type == "tool_started"))) == bool(
            spec.handler.await_count
        )


def write_model(monkeypatch, spec):
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"demo_category_create": spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"demo_category_create": spec})
    return set_model(
        monkeypatch,
        [
            tool("write-1", "demo_category_create", {"name": "新分类"}),
            AIMessage(content="已创建 [1]。"),
        ],
    )


async def decide(runs, identifier, approval_id, decision):
    async with runs() as db:
        auth = SimpleNamespace(
            user=SimpleNamespace(id=1), db=db, redis=None, session_id="fixture-session", permission_map=PERMISSIONS
        )
        result = await runtime.decide_approval(auth, identifier, approval_id, decision)
        await db.commit()
    return result


async def test_write_tool_pauses_for_approval_without_side_effects(runs, monkeypatch):
    spec = write_tool()
    write_model(monkeypatch, spec)
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)

    paused = await read(runs, identifier)
    assert paused.status == "awaiting_approval" and paused.token is None and paused.lease_until is None
    assert spec.handler.await_count == 0
    async with runs() as db:
        approval = await db.scalar(select(Approval))
        event = await db.scalar(select(Event).where(Event.type == "approval_required"))
    assert (approval.status, approval.revision) == ("pending", "create:新分类")
    assert approval.arguments == {"name": "新分类"}
    assert event.data["approval_id"] == approval.approval_id
    assert event.data["preview"]["revision"] == "create:新分类"


async def test_oversized_preview_is_refused_without_approval_row(runs, monkeypatch):
    spec = write_tool()
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"demo_category_create": spec})
    oversized = replace(
        spec,
        preview=AsyncMock(
            return_value={
                "summary": "将批量删除分类",
                "changes": [
                    {"field": "delete", "before": index, "after": None}
                    for index in range(runtime.MAX_PREVIEW_CHANGES + 1)
                ],
                "affected_ids": [],
                "side_effects": [],
                "revision": "delete",
            }
        ),
    )
    identifier = await enqueue(runs)
    claimed = await runtime.claim_run()

    with pytest.raises(CustomException) as error:
        await runtime.propose_approval(
            claimed, None, oversized, {"id": "write-1", "name": "demo_category_create", "args": {"name": "新分类"}}
        )
    assert error.value.status_code == 422 and "影响范围过大" in error.value.msg
    async with runs() as db:
        assert await db.scalar(select(Approval)) is None
        assert (await db.get(Run, identifier)).status == "running"


async def test_oversized_preview_fails_the_run_end_to_end(runs, monkeypatch):
    spec = write_tool()
    oversized = replace(
        spec,
        preview=AsyncMock(
            return_value={
                "summary": "将批量删除分类",
                "changes": [],
                "side_effects": [],
                "affected_ids": list(range(runtime.MAX_PREVIEW_IDS + 1)),
                "revision": "delete",
            }
        ),
    )
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"demo_category_create": oversized})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"demo_category_create": oversized})
    set_model(monkeypatch, [tool("write-1", "demo_category_create", {"name": "新分类"})])
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    saved = await read(runs, identifier)
    assert saved.status == "failed" and "影响范围过大" in saved.error and saved.token is None
    oversized.handler.assert_not_called()
    async with runs() as db:
        assert await db.scalar(select(Approval)) is None


async def test_rejected_write_never_executes_and_resumes_run(runs, monkeypatch):
    spec = write_tool()
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"demo_category_create": spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"demo_category_create": spec})
    set_model(
        monkeypatch,
        [
            tool("write-1", "demo_category_create", {"name": "新分类"}),
            AIMessage(content="用户拒绝执行，未修改任何数据。"),
        ],
    )
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    async with runs() as db:
        approval = await db.scalar(select(Approval))

    result = await decide(runs, identifier, approval.approval_id, "reject")
    assert result == {"approval_id": approval.approval_id, "status": "rejected", "run_status": "pending"}
    assert spec.handler.await_count == 0
    async with runs() as db:
        assert await db.scalar(select(Event.type).where(Event.type == "approval_rejected")) == "approval_rejected"

    # 拒绝结果必须进入对话，恢复的任务不能把这次调用当成缺失的执行。
    await runtime.process_run(await runtime.claim_run(), None)
    async with runs() as db:
        assert (await db.scalar(select(Run))).status == "succeeded"
    assert spec.handler.await_count == 0


async def test_rejected_write_is_not_proposed_again_under_a_new_call_id(runs, monkeypatch):
    spec = write_tool()
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"demo_category_create": spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"demo_category_create": spec})
    set_model(
        monkeypatch,
        [
            tool("write-1", "demo_category_create", {"name": "新分类"}),
            AIMessage(content="用户拒绝执行，未修改任何数据。"),
        ],
    )
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    async with runs() as db:
        approval = await db.scalar(select(Approval))
    await decide(runs, identifier, approval.approval_id, "reject")

    # 模型换一个 call_id 重试同一写操作：不能再生成第二张审批卡片。
    set_model(
        monkeypatch,
        [
            tool("write-2", "demo_category_create", {"name": "新分类"}),
            AIMessage(content="该操作已被拒绝，不再重复提交。"),
        ],
    )
    await runtime.process_run(await runtime.claim_run(), None)
    assert spec.handler.await_count == 0
    async with runs() as db:
        approvals = (await db.scalars(select(Approval))).all()
        assert len(approvals) == 1 and approvals[0].status == "rejected"
        assert (await db.get(Run, identifier)).status == "succeeded"
    saved = messages_from_dict((await read(runs, identifier)).messages)
    rejected = [item for item in saved if isinstance(item, ToolMessage) and item.tool_call_id == "write-2"]
    assert len(rejected) == 1 and runtime.REJECTED in rejected[0].content


async def test_approved_write_executes_once_and_is_idempotent(runs, monkeypatch):
    spec = write_tool()
    write_model(monkeypatch, spec)
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    async with runs() as db:
        approval = await db.scalar(select(Approval))

    first = await decide(runs, identifier, approval.approval_id, "approve")
    second = await decide(runs, identifier, approval.approval_id, "approve")
    assert first["status"] == second["status"] == "executed"
    assert spec.handler.await_count == 1
    preview_auth, data = spec.preview.await_args.args
    assert spec.preview.await_args.kwargs == {"for_update": True}
    assert preview_auth is spec.handler.await_args.args[0]
    assert data is spec.handler.await_args.args[1]
    resumed = await read(runs, identifier)
    assert resumed.status == "pending" and resumed.tool_calls == 1
    saved = messages_from_dict(resumed.messages)
    assert next(item for item in saved if isinstance(item, ToolMessage)).tool_call_id == "write-1"


@pytest.mark.parametrize(
    "revoke_at",
    [
        "checkpoint",
        "recovery",
        "stream",
        "model",
        "report",
        "read_plan",
        "read_result",
        "write_plan_recovery",
        "preview_return",
        "approval",
        "approval_handler",
        "stream_reserve",
        "invoke_reserve",
    ],
)
async def test_completed_category_query_is_not_reused_after_revocation(tmp_path, monkeypatch, revoke_at):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'read-evidence.db'}", pool_size=1, max_overflow=0, pool_timeout=0.2
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(MappedBase.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        spec = tool_spec(query_categories)
        write = tool_spec(update_category) if revoke_at == "approval_handler" else write_tool()
        followup_read = replace(read_tool(), name="followup_read")
        async with sessions.begin() as db:
            menus = [
                MenuModel(name=code, type=3, permission=code)
                for code in (*PERMISSIONS, write.permission, spec.permission)
            ]
            category = CategoryModel(name="仅分类查询可见", created_id=1)
            db.add_all(
                [
                    UserModel(
                        id=1,
                        username="fixture",
                        name="fixture",
                        password="hash",
                        is_superuser=False,
                        roles=[RoleModel(name="fixture", code="fixture", menus=menus)],
                    ),
                    category,
                ]
            )
            await db.flush()
            permission_id, category_id = menus[-1].id, category.id
        identifier = await enqueue(sessions)
        async with sessions.begin() as db:
            (await db.get(Run, identifier)).use_runtime_logs = False
        redis = SimpleNamespace(
            exists=AsyncMock(return_value=1),
            get=AsyncMock(
                return_value=json.dumps(
                    {
                        "user_id": 1,
                        "credential_fingerprint": credential_fingerprint(1, "hash"),
                    }
                )
            ),
        )
        sensitive_summary = "不应发布的已撤权证据"
        if revoke_at == "approval_handler":
            handler = write.handler

            async def update_then_revoke(auth, data):
                await handler(auth, data)
                # SQLite 不能在业务写已 flush 后并发执行另一笔写入；在此处注入授权变化。
                await auth.db.execute(update(MenuModel).where(MenuModel.id == permission_id).values(status=1))
                return {"summary": sensitive_summary}

            write = replace(write, handler=AsyncMock(side_effect=update_then_revoke))
        monkeypatch.setattr(runtime, "async_db_session", sessions)
        monkeypatch.setattr(
            "app.plugin.module_ai.agent.tools.get_ai_tools",
            lambda: {item.name: item for item in (spec, write, followup_read)},
        )
        record = runtime.record

        async def revoke():
            async with sessions.begin() as db:
                await db.execute(update(MenuModel).where(MenuModel.id == permission_id).values(status=1))

        async def after_checkpoint(run, kind, message, **kwargs):
            current = await record(run, kind, message, **kwargs)
            if kind == "tool_completed" and revoke_at in {"checkpoint", "recovery"}:
                await revoke()
                if revoke_at == "recovery":
                    raise asyncio.CancelledError()
            if kind == "analysis" and revoke_at == "report":
                await revoke()
            if (
                kind == "planning"
                and kwargs.get("evidence_tools")
                and revoke_at in {"read_plan", "write_plan_recovery"}
            ):
                await revoke()
                if revoke_at == "write_plan_recovery":
                    raise asyncio.CancelledError()
            return current

        async def read_then_revoke(*_):
            await revoke()
            return followup_read.handler.return_value

        async def preview_then_revoke(*_, **__):
            await revoke()
            return write.preview.return_value

        async def request_tools(messages, _definitions):
            if not any(isinstance(item, ToolMessage) for item in messages):
                return tool("category-1", spec.name)
            assert "共 1 条" in messages[-1].content
            if revoke_at == "model":
                await revoke()
            if revoke_at in {"read_plan", "read_result"}:
                return tool("followup-1", followup_read.name)
            if revoke_at == "approval_handler":
                return tool("write-1", write.name, {"id": category_id, "name": "批准后的名称"})
            if revoke_at in {"write_plan_recovery", "preview_return", "approval"}:
                return tool("write-1", write.name, {"name": "从查询证据推断的名称"})
            return AIMessage(content="衍生报告：分类查询共一条。")

        async def stream_tools(messages, _definitions):
            if not any(isinstance(item, ToolMessage) for item in messages):
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "id": "category-1",
                            "name": spec.name,
                            "args": "{}",
                            "index": 0,
                        }
                    ],
                )
                return
            await revoke()
            yield AIMessageChunk(content="衍生摘要：分类查询共一条。\n")

        monkeypatch.setattr(runtime, "record", after_checkpoint)
        model = SimpleNamespace(request_tools=AsyncMock(side_effect=request_tools))
        if revoke_at == "read_result":
            followup_read.handler.side_effect = read_then_revoke
        if revoke_at == "preview_return":
            write.preview.side_effect = preview_then_revoke
        if revoke_at == "stream":
            model.stream_tools = stream_tools
        if revoke_at.endswith("_reserve"):
            monkeypatch.setattr(usage, "async_db_session", sessions)
            reserve = usage.reserve_call

            async def reserve_then_revoke(*args):
                reservation = await reserve(*args)
                record_id = reservation[0] if isinstance(reservation, tuple) else reservation
                if record_id == 2:
                    await revoke()
                return reservation

            monkeypatch.setattr(usage, "reserve_call", reserve_then_revoke)
            sdk_calls = []

            async def astream(messages):
                sdk_calls.append(list(messages))
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "id": "category-1",
                            "name": spec.name,
                            "args": "{}",
                            "index": 0,
                        }
                    ],
                )

            async def ainvoke(messages):
                sdk_calls.append(list(messages))
                return await request_tools(messages, [])

            adapter = object.__new__(LangChainChatModel)
            adapter.config = SimpleNamespace(protocol="openai", model="fixture")
            adapter.llm = SimpleNamespace(bind_tools=lambda _: SimpleNamespace(astream=astream, ainvoke=ainvoke))
            model = adapter if revoke_at == "stream_reserve" else SimpleNamespace(request_tools=adapter.request_tools)
        monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=model))
        claimed = await runtime.claim_run()
        if revoke_at in {"recovery", "write_plan_recovery"}:
            with pytest.raises(asyncio.CancelledError):
                await runtime.process_run(claimed, redis)
            claimed = await runtime.claim_run()
        await runtime.process_run(claimed, redis)

        if revoke_at == "approval_handler":
            assert (await read(sessions, identifier)).status == "awaiting_approval"
            for _ in range(2):
                async with sessions.begin() as db:
                    approval_id = await db.scalar(select(Approval.approval_id))
                    auth = AuthSchema(user=SimpleNamespace(id=1), db=db, redis=redis)
                    assert (await runtime.decide_approval(auth, identifier, approval_id, "approve"))[
                        "status"
                    ] == "executed"
            write.handler.assert_awaited_once()
            async with sessions() as db:
                assert (await db.get(CategoryModel, category_id)).name == "批准后的名称"
                assert (await db.get(Approval, approval_id)).status == "executed"
                events = (await db.scalars(select(Event).where(Event.run_id == identifier))).all()
                assert sum(event.type == "approval_approved" for event in events) == 1
                receipts = [event.message for event in events if event.type == "approval_executed"]
                assert receipts == ["已执行批准的写操作"]
                assert all(
                    sensitive_summary not in event.message + json.dumps(event.data, ensure_ascii=False)
                    for event in events
                )
                saved = await db.get(Run, identifier)
                assert sensitive_summary not in json.dumps(saved.messages, ensure_ascii=False)
                receipt = next(
                    item
                    for item in messages_from_dict(saved.messages)
                    if isinstance(item, ToolMessage) and item.tool_call_id == "write-1"
                )
                assert json.loads(receipt.content)["summary"] == receipts[0]
            await runtime.process_run(await runtime.claim_run(), redis)
            saved = await read(sessions, identifier)
            assert saved.status == "failed" and saved.result is None and "证据的工具权限已失效" in saved.error
            assert model.request_tools.await_count == 2
            return

        if revoke_at == "approval":
            assert (await read(sessions, identifier)).status == "awaiting_approval"
            await revoke()
            async with sessions() as db:
                approval_id = await db.scalar(select(Approval.approval_id))
                auth = AuthSchema(user=SimpleNamespace(id=1), db=db, redis=redis)
                with pytest.raises(CustomException, match="证据的工具权限已失效"):
                    await runtime.decide_approval(auth, identifier, approval_id, "approve")
                await db.rollback()
                assert (await db.get(Approval, approval_id)).status == "pending"
                assert (await runtime.decide_approval(auth, identifier, approval_id, "reject"))["status"] == "rejected"
                await db.commit()
            write.handler.assert_not_awaited()
            write.preview.assert_awaited_once()  # No locked preview after revocation.
            return

        saved = await read(sessions, identifier)
        assert saved.status == "failed" and "权限已失效" in saved.error
        assert saved.result is None
        if revoke_at in {"checkpoint", "recovery", "model", "report"}:
            assert model.request_tools.await_count == (2 if revoke_at in {"model", "report"} else 1)
        if revoke_at.endswith("_reserve"):
            assert len(sdk_calls) == 1  # Only the first call, without the saved tool evidence.
            assert not any(isinstance(message, ToolMessage) for message in sdk_calls[0])
            async with sessions() as db:
                assert (await db.scalars(select(AiUsageRecordModel.status).order_by(AiUsageRecordModel.id))).all() == [
                    "succeeded",
                    "failed",
                ]
        assert followup_read.handler.await_count == int(revoke_at == "read_result")
        assert write.preview.await_count == int(revoke_at == "preview_return")
        async with sessions() as db:
            events = (await db.scalars(select(Event).where(Event.run_id == identifier))).all()
            assert sum(event.type == "tool_started" for event in events) == (2 if revoke_at == "read_result" else 1)
            assert sum(event.type == "tool_completed" for event in events) == 1
            assert sum(event.type == "analysis" for event in events) == int(revoke_at == "report")
            assert not any(event.type in {"approval_required", "succeeded"} for event in events)
            assert await db.scalar(select(Approval.approval_id)) is None
    finally:
        await engine.dispose()


@pytest.mark.parametrize("revoke", [False, True], ids=["approved", "revoked-after-lock"])
async def test_category_approval_locks_preview_and_reloads_permission(tmp_path, monkeypatch, revoke):
    url = f"sqlite+aiosqlite:///{tmp_path / 'approval.db'}"
    engine = create_async_engine(url, pool_size=1, max_overflow=0, pool_timeout=0.2)
    competing = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(MappedBase.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        spec = tool_spec(update_category)
        async with sessions.begin() as db:
            menus = [MenuModel(name=code, type=3, permission=code) for code in (*PERMISSIONS, spec.permission)]
            user = UserModel(
                id=1,
                username="fixture",
                name="fixture",
                password="hash",
                is_superuser=False,
                roles=[RoleModel(name="fixture", code="fixture", menus=menus)],
            )
            category = CategoryModel(name="旧名称", created_id=1)
            db.add_all([user, category])
            await db.flush()
            category_id, permission_id = category.id, menus[-1].id

        redis = SimpleNamespace(
            exists=AsyncMock(return_value=1),
            get=AsyncMock(
                return_value=json.dumps(
                    {
                        "user_id": 1,
                        "credential_fingerprint": credential_fingerprint(1, "hash"),
                    }
                )
            ),
        )
        monkeypatch.setattr(runtime, "async_db_session", sessions)
        agent_tools = {spec.name: spec}
        monkeypatch.setattr("app.plugin.module_ai.agent.tools.get_ai_tools", lambda: agent_tools)
        identifier = await enqueue(sessions)
        async with sessions.begin() as db:
            run = await db.get(Run, identifier)
            run.use_runtime_logs = False
        claimed = await runtime.claim_run()
        await runtime.propose_approval(
            claimed,
            redis,
            spec,
            {
                "id": "update-1",
                "name": spec.name,
                "args": {"id": category_id, "name": "批准后的名称"},
            },
        )

        execute = AsyncSession.execute
        preview_locks = []

        async def execute_with_revocation(db, statement, *args, **kwargs):
            result = await execute(db, statement, *args, **kwargs)
            if isinstance(statement, Select) and statement.column_descriptions[0].get("entity") is CategoryModel:
                preview_locks.append(str(statement.compile(dialect=postgresql.dialect())))
                if revoke and len(preview_locks) == 1:
                    # SQLite does not actually lock the business row; inject the grant change where the lock wait ends.
                    async with competing.begin() as connection:
                        await connection.execute(
                            update(MenuModel).where(MenuModel.id == permission_id).values(status=1)
                        )
            return result

        monkeypatch.setattr(AsyncSession, "execute", execute_with_revocation)
        async with sessions() as db:
            approval_id = await db.scalar(select(Approval.approval_id))
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db, redis=redis)
            if revoke:
                with pytest.raises(CustomException, match="权限已失效"):
                    await runtime.decide_approval(auth, identifier, approval_id, "approve")
                await db.rollback()
            else:
                assert (await runtime.decide_approval(auth, identifier, approval_id, "approve"))["status"] == "executed"
                await db.commit()
        assert preview_locks and preview_locks[0].endswith("FOR UPDATE")
        async with sessions() as db:
            assert (await db.get(CategoryModel, category_id)).name == ("旧名称" if revoke else "批准后的名称")
            assert (await db.get(Approval, approval_id)).status == ("pending" if revoke else "executed")
    finally:
        await competing.dispose()
        await engine.dispose()


async def test_approval_resume_does_not_consume_the_recovery_budget(runs, monkeypatch):
    spec = write_tool()
    write_model(monkeypatch, spec)
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    async with runs() as db, db.begin():
        await db.execute(update(Run).values(attempts=runtime.MAX_ATTEMPTS))
        approval = await db.scalar(select(Approval))

    await decide(runs, identifier, approval.approval_id, "approve")
    async with runs() as db:
        assert (await db.scalar(select(Run))).attempts == 0
    # 恢复的任务必须能被重新领取，而不是因“多次中断”直接失败。
    assert await runtime.claim_run() is not None


async def test_approval_rejects_changed_preview_and_revoked_permission(runs, monkeypatch):
    spec = write_tool()
    write_model(monkeypatch, spec)
    identifier = await enqueue(runs)
    await runtime.process_run(await runtime.claim_run(), None)
    async with runs() as db:
        approval = await db.scalar(select(Approval))

    changed = replace(
        spec,
        preview=AsyncMock(
            return_value={
                "summary": "已变化",
                "changes": [],
                "affected_ids": [],
                "side_effects": [],
                "revision": "create:已变化",
            }
        ),
    )
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"demo_category_create": changed})
    with pytest.raises(CustomException) as error:
        await decide(runs, identifier, approval.approval_id, "approve")
    assert error.value.status_code == 409
    assert spec.handler.await_count == 0

    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {})
    with pytest.raises(CustomException) as error:
        await decide(runs, identifier, approval.approval_id, "approve")
    assert error.value.status_code == 409
    assert spec.handler.await_count == 0


def test_dialect_supports_skip_locked_versions():
    assert (
        dialect_supports_skip_locked(SimpleNamespace(name="mysql", server_version_info=(5, 7, 44), is_mariadb=False))
        is False
    )
    assert (
        dialect_supports_skip_locked(SimpleNamespace(name="mysql", server_version_info=(8, 0, 1), is_mariadb=False))
        is True
    )
    assert (
        dialect_supports_skip_locked(SimpleNamespace(name="mysql", server_version_info=(10, 5, 10), is_mariadb=True))
        is False
    )
    assert (
        dialect_supports_skip_locked(SimpleNamespace(name="mysql", server_version_info=(10, 6, 0), is_mariadb=True))
        is True
    )
    assert dialect_supports_skip_locked(SimpleNamespace(name="postgresql", server_version_info=(16, 2))) is True
    assert dialect_supports_skip_locked(SimpleNamespace(name="sqlite", server_version_info=(3, 45, 0))) is False


async def test_claim_run_without_skip_locked_claims_once_and_fails_atomically(runs, monkeypatch):
    monkeypatch.setattr(runtime, "supports_skip_locked", AsyncMock(return_value=False))
    run_id = await enqueue(runs)
    claimed = await runtime.claim_run()
    assert claimed is not None
    assert claimed.run_id == run_id
    assert await runtime.claim_run() is None

    async with runs() as db, db.begin():
        await db.execute(
            update(Run)
            .where(Run.run_id == run_id)
            .values(attempts=runtime.MAX_ATTEMPTS, lease_until=datetime.now() - timedelta(seconds=5))
        )

    assert await runtime.claim_run() is None
    assert await runtime.claim_run() is None
    async with runs() as db:
        row = await db.scalar(select(Run).where(Run.run_id == run_id))
        events = (await db.scalars(select(Event).where(Event.run_id == run_id, Event.type == "failed"))).all()
        assert row.status == "failed"
        assert len(events) == 1
