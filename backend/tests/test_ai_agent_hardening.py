"""Agent 全面修复回归测试（真实逻辑路径，避免伪造被测核心校验）。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from pydantic import BaseModel
from sqlalchemy import event, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.module_system.user.model import UserModel
from app.core.ai_tools import AIToolSpec
from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException, handle_exception
from app.core.security import credential_fingerprint
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.agent import runtime, tools
from app.plugin.module_ai.agent.model import AgentApprovalModel as Approval
from app.plugin.module_ai.agent.model import AgentRunModel as Run
from app.plugin.module_ai.chat import memory_worker, model_config_service
from app.plugin.module_ai.chat import service as chat_service
from app.plugin.module_ai.chat.crud import ChatSessionCRUD
from app.plugin.module_ai.chat.model import AiModelConfigModel, ChatSessionModel
from app.plugin.module_ai.chat.schema import ChatSessionCreateSchema
from app.plugin.module_ai.config import settings as ai_settings
from app.plugin.module_ai.memory.model import AiMemoryModel
from app.plugin.module_ai.quality.model import AnswerFeedbackModel
from app.plugin.module_ai.quality.service import QualityService
from app.plugin.module_ai.shared.model_runtime import ChatModelRuntimeConfig
from app.plugin.module_ai.shared.runtime_logs import RuntimeLogQuerySchema, _matching_entry, redact_log_text
from app.plugin.module_ai.shared.tracing import sanitize_trace_inputs
from app.plugin.module_ai.shared.usage import provider_call, usage_context, usage_day
from app.plugin.module_ai.shared.usage_model import AiUsageDailyModel, AiUsageQuotaModel, AiUsageRecordModel

pytest_plugins = ("ai_usage_fixtures",)


class _EmptyArgs(BaseModel):
    pass


class _WriteArgs(BaseModel):
    name: str


def _make_write_tool() -> AIToolSpec:
    return AIToolSpec(
        name="demo_write_item",
        title="写入条目",
        description="需要审批的写工具",
        permission="module_demo:item:create",
        args_model=_WriteArgs,
        handler=AsyncMock(return_value={"summary": "已写入", "evidence": [], "citations": []}),
        write=True,
        preview=AsyncMock(
            return_value={
                "summary": "预览写入",
                "changes": [{"field": "name", "before": None, "after": "test"}],
                "affected_ids": [],
                "side_effects": [],
                "revision": "rev-1",
            }
        ),
    )


def _make_readonly_tool(name: str, handler) -> AIToolSpec:
    return AIToolSpec(
        name=name,
        description=f"只读工具 {name}",
        permission="module_ai:chat:ws",
        args_model=_EmptyArgs,
        handler=handler,
        write=False,
    )


@pytest.fixture
async def hardening_env(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'hardening.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async with sessions.begin() as db:
        db.add_all(
            [
                UserModel(
                    id=1,
                    username="admin",
                    name="超管",
                    password="admin-password-hash",
                    is_superuser=True,
                    status=0,
                    is_deleted=False,
                ),
                UserModel(
                    id=2,
                    username="user",
                    name="普通用户",
                    password="user-password-hash",
                    is_superuser=False,
                    status=0,
                    is_deleted=False,
                ),
                AiMemoryModel(
                    user_id="1",
                    memory_type="fact",
                    key="项目背景",
                    value="MEMORY_SENTINEL_123",
                    priority=80,
                    is_active=True,
                    is_deleted=False,
                ),
            ]
        )

    session_store = {
        "user_session:sess-admin": json.dumps(
            {"user_id": 1, "credential_fingerprint": credential_fingerprint(1, "admin-password-hash")}
        ),
        "user_session:sess-user": json.dumps(
            {"user_id": 2, "credential_fingerprint": credential_fingerprint(2, "user-password-hash")}
        ),
    }
    redis = SimpleNamespace(
        get=AsyncMock(side_effect=lambda key: session_store.get(key)),
        exists=AsyncMock(return_value=1),
    )
    from app.plugin.module_ai.shared import log_auth

    async def _load_user(user_id: int):
        async with sessions() as db:
            return await db.get(UserModel, user_id)

    monkeypatch.setattr(runtime, "async_db_session", sessions)
    monkeypatch.setattr(agent_public, "async_db_session", sessions)
    monkeypatch.setattr(runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(log_auth, "_check_token_online", AsyncMock())
    monkeypatch.setattr(log_auth, "_load_authenticated_user", _load_user)
    monkeypatch.setattr(
        runtime,
        "_build_permission_map",
        lambda user: {"module_ai:chat:ws": 1, "module_demo:item:create": 1}
        if user.is_superuser
        else {"module_ai:chat:ws": 1},
    )
    runtime.reset_agent_concurrency()
    try:
        yield sessions, redis, engine
    finally:
        runtime.reset_agent_concurrency()
        await engine.dispose()


# ── [P1-1] allow_write_tools persistence & enforcement across recovery/approval ──


async def test_allow_write_tools_false_persists_and_blocks_recovery_and_approval(hardening_env, monkeypatch):
    sessions, redis, _ = hardening_env
    write_spec = _make_write_tool()
    read_spec = _make_readonly_tool(
        "search_knowledge",
        AsyncMock(
            return_value={
                "summary": "命中",
                "evidence": [{"citation": "1", "content": "ev"}],
                "citations": [{"id": "1", "title": "doc.md", "snippet": "ev", "source": "knowledge-base"}],
            }
        ),
    )
    monkeypatch.setattr(
        tools,
        "get_ai_tools",
        lambda: {"demo_write_item": write_spec, "search_knowledge": read_spec},
    )
    monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="ok")))))

    async with sessions() as db:
        admin = await db.get(UserModel, 1)
        auth = AuthSchema(
            user=admin,
            db=db,
            redis=redis,
            session_id="sess-admin",
            permission_map={"module_ai:chat:ws": 1, "module_demo:item:create": 1},
        )
        run, created = await agent_public._create_chat_agent_run(
            user_id=1,
            login_session_id="sess-admin",
            request_id="req-nowrite-1",
            goal="仅查询不写入",
            chat_session_id="chat-1",
            chat_run_id="cr-1",
            knowledge_base_ids=[],
            use_runtime_logs=False,
            allow_write_tools=False,
            initial_messages=[],
        )
        assert created is True
        assert run.allow_write_tools is False

        # 幂等校验必须拒绝不同的 allow_write_tools
        with pytest.raises(CustomException) as exc:
            await agent_public._create_chat_agent_run(
                user_id=1,
                login_session_id="sess-admin",
                request_id="req-nowrite-1",
                goal="仅查询不写入",
                chat_session_id="chat-1",
                chat_run_id="cr-1",
                knowledge_base_ids=[],
                use_runtime_logs=False,
                allow_write_tools=True,
                initial_messages=[],
            )
        assert exc.value.status_code == 409

        # 模拟租约丢失后后台 worker 认领（未显式传 allow_write_tools）：仍不得暴露写工具
        claimed = await runtime.claim_specific_run(run.run_id)
        assert claimed is not None
        assert claimed.allow_write_tools is False
        resolved = runtime._resolve_available_tools(claimed, auth)
        assert "demo_write_item" not in resolved

        # 即使绕过进入 propose_approval，也必须拒绝生成写操作预览
        with pytest.raises(CustomException) as prop_exc:
            await runtime.propose_approval(
                claimed, redis, write_spec, {"id": "c-1", "name": "demo_write_item", "args": {"name": "x"}}
            )
        assert prop_exc.value.status_code == 403
        write_spec.preview.assert_not_awaited()

        # 即使 DB 里人为写入 awaiting_approval 记录，decide_approval 也必须拒绝执行
        async with sessions.begin() as wdb:
            wdb.add(
                Approval(
                    approval_id="ap-forbid",
                    run_id=run.run_id,
                    call_id="c-1",
                    tool_name="demo_write_item",
                    arguments={"name": "x"},
                    preview={"summary": "p", "changes": [], "affected_ids": [], "side_effects": [], "revision": "rev-1"},
                    revision="rev-1",
                    status="pending",
                )
            )
            await wdb.execute(update(Run).where(Run.run_id == run.run_id).values(status="awaiting_approval"))

        async with sessions() as adb:
            admin2 = await adb.get(UserModel, 1)
            approve_auth = AuthSchema(
                user=admin2,
                db=adb,
                redis=redis,
                session_id="sess-admin",
                permission_map={"module_ai:chat:ws": 1, "module_demo:item:create": 1},
            )
            with pytest.raises(CustomException) as dec_exc:
                await runtime.decide_approval(approve_auth, run.run_id, "ap-forbid", "approve")
            assert dec_exc.value.status_code == 409
            write_spec.handler.assert_not_awaited()


# ── [P1-2] redact_log_text preserves ISO dates & numeric IDs while redacting real PII/secrets ──


def test_redact_log_text_preserves_dates_and_ids_and_redacts_real_phones_and_secrets():
    assert redact_log_text("2027-01-01 18:04:47 ERROR boom") == "2027-01-01 18:04:47 ERROR boom"
    assert redact_log_text("查一下 2027-01-01 的报错日志") == "查一下 2027-01-01 的报错日志"
    assert redact_log_text("order_id=1234567890") == "order_id=1234567890"
    assert redact_log_text("user_id 987654321") == "user_id 987654321"
    assert redact_log_text("request 1234-5678-90") == "request 1234-5678-90"
    assert redact_log_text("port 5000 failed at 2026-12-31") == "port 5000 failed at 2026-12-31"

    for sensitive in (
        "13800138000",
        "138-0013-8000",
        "+86 138 0013 8000",
        "+1 (555) 123-4567",
        "010-12345678",
        "tester@example.com",
        "sk-1234567890abcdef",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signature",
    ):
        assert sensitive not in redact_log_text(f"msg {sensitive} end")

    record = b"2027-01-01 18:04:47.123 | ERROR | app.main - order_id=1234567890 failed on 2027-01-01\n"
    now = datetime(2027, 1, 1, 18, 5, 0)
    matched = _matching_entry(
        record,
        (1, 1),
        0,
        "fastcore.log",
        RuntimeLogQuerySchema(keyword="2027-01-01"),
        now - timedelta(hours=1),
        now,
    )
    assert matched is not None
    assert (
        _matching_entry(
            record,
            (1, 1),
            0,
            "fastcore.log",
            RuntimeLogQuerySchema(keyword="1234567890"),
            now - timedelta(hours=1),
            now,
        )
        is not None
    )
    unmatched = _matching_entry(
        record,
        (1, 1),
        0,
        "fastcore.log",
        RuntimeLogQuerySchema(keyword="2026-12-31"),
        now - timedelta(hours=1),
        now,
    )
    assert unmatched is None


# ── [P1-3] ChatService.page avoids N+1 queries and batches has_pending_approval ──


async def test_chat_service_page_avoids_n_plus_one_queries(hardening_env):
    sessions, _, engine = hardening_env
    async with sessions.begin() as db:
        for idx in range(8):
            sid = f"sess-{idx}"
            run_id = f"run-{idx:02d}"
            db.add(
                ChatSessionModel(
                    session_id=sid,
                    user_id="1",
                    session_data={"session_name": f"会话 {idx}"},
                    runs=[
                        {
                            "run_id": f"cr-{idx}",
                            "agent_run_id": run_id,
                            "messages": [
                                {"role": "user", "content": "hi"},
                                {
                                    "role": "assistant",
                                    "content": "hello",
                                    "citations": [{"id": "1", "title": "doc", "knowledge_base_id": 99}],
                                },
                            ],
                        }
                    ],
                )
            )
            db.add(
                Run(
                    run_id=run_id,
                    user_id=1,
                    session_id="sess-admin",
                    chat_session_id=sid,
                    mode="chat_agent",
                    request_id=f"req-{idx}",
                    goal="hi",
                    knowledge_base_ids=[],
                    use_runtime_logs=False,
                    status="awaiting_approval" if idx == 3 else "succeeded",
                )
            )
            if idx == 3:
                db.add(
                    Approval(
                        approval_id="ap-pending",
                        run_id=run_id,
                        call_id="call-1",
                        tool_name="demo_write_item",
                        arguments={"name": "a"},
                        preview={"summary": "s", "changes": [], "affected_ids": [], "side_effects": [], "revision": "r"},
                        revision="r",
                        status="pending",
                    )
                )

    statements: list[str] = []

    def capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        async with sessions() as db:
            admin = await db.get(UserModel, 1)
            statements.clear()
            page = await chat_service.ChatService(AuthSchema(user=admin, db=db)).page(1, 20, None)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)

    assert page.total == 8
    # count + list + 1 次批量 has_pending_approval，绝不随 8 条会话放大
    assert len(statements) <= 4, f"Expected <=4 SQL queries, got {len(statements)}: {statements}"
    by_id = {item["session_id"]: item for item in page.items}
    assert by_id["sess-3"]["has_pending_approval"] is True
    assert by_id["sess-0"]["has_pending_approval"] is False
    assert all(msg.get("citations") is None for item in page.items for run in item["runs"] for msg in run["messages"])


# ── [P2-1] Feedback strips runtime-log answers after superuser demotion ──


async def test_feedback_strips_runtime_log_answer_for_demoted_user(hardening_env):
    sessions, _, _ = hardening_env
    async with sessions.begin() as db:
        db.add(
            ChatSessionModel(
                session_id="log-sess",
                user_id="1",
                session_data={"session_name": "日志排查"},
                runs=[
                    {
                        "run_id": "log-cr-1",
                        "agent_run_id": "log-ar-1",
                        "contains_runtime_logs": True,
                        "messages": [
                            {"role": "user", "content": "查报错"},
                            {"role": "assistant", "content": ""},
                        ],
                    }
                ],
            )
        )
        db.add(
            AnswerFeedbackModel(
                user_id=1,
                session_id="log-sess",
                run_id="log-cr-1",
                rating="helpful",
                comment="有用",
                question="查报错",
                answer="SECRET_RUNTIME_LOG_REPORT",
                citations=[{"id": "1", "title": "fastcore.log", "snippet": "err"}],
                contains_runtime_logs=True,
            )
        )

    async with sessions() as db:
        admin = await db.get(UserModel, 1)
        admin_view = await QualityService(AuthSchema(user=admin, db=db)).list_feedback(
            session_id=None, all_users=False, page_no=1, page_size=20, status=None
        )
        assert admin_view["items"][0]["answer"] == "SECRET_RUNTIME_LOG_REPORT"

    # 降权后读取同一条本人反馈必须剥离日志报告正文与引用
    async with sessions.begin() as db:
        await db.execute(update(UserModel).where(UserModel.id == 1).values(is_superuser=False))
    async with sessions() as db:
        demoted = await db.get(UserModel, 1)
        demoted_view = await QualityService(AuthSchema(user=demoted, db=db)).list_feedback(
            session_id=None, all_users=False, page_no=1, page_size=20, status=None
        )
        item = demoted_view["items"][0]
        assert item["answer"] == ""
        assert item["citations"] == []
        assert item["access_denied"] is True


# ── [P2-2] Worker concurrency slot release refunds attempts ──


async def test_release_unstarted_claim_refunds_attempts(hardening_env):
    sessions, _, _ = hardening_env
    async with sessions.begin() as db:
        db.add(
            Run(
                run_id="slot-run-1",
                user_id=1,
                session_id="sess-admin",
                mode="chat_agent",
                request_id="req-slot-1",
                goal="test",
                knowledge_base_ids=[],
                use_runtime_logs=False,
                status="pending",
            )
        )
    claimed = await runtime.claim_specific_run("slot-run-1")
    assert claimed is not None and claimed.attempts == 1
    await runtime._release_unstarted_claim(claimed)
    async with sessions() as db:
        reloaded = await db.get(Run, "slot-run-1")
        assert reloaded.status == "pending"
        assert reloaded.attempts == 0
        assert reloaded.token is None


# ── [P2-3] CustomException handler exposes only whitelisted public data ──


async def test_custom_exception_handler_whitelists_public_data():
    import httpx
    from fastapi import FastAPI

    app = FastAPI()
    handle_exception(app)

    @app.get("/boom")
    async def boom():
        raise CustomException(
            msg="限流",
            status_code=429,
            data={"error_code": "ai_rate_limited", "retry_after": 5, "internal_secret": "do-not-leak"},
            headers={"Retry-After": "5"},
        )

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/boom")
    assert resp.status_code == 429
    assert resp.headers["Retry-After"] == "5"
    body = resp.json()
    assert body["data"] == {"error_code": "ai_rate_limited", "retry_after": 5}
    assert "internal_secret" not in resp.text


# ── [P2-5] Streaming tail-buffer redaction prevents split secret leakage & O(N) char counting ──


async def test_stream_tail_buffer_redacts_split_secret_and_flushes_all_text(hardening_env):
    sessions, redis, _ = hardening_env
    async with sessions.begin() as db:
        db.add(
            Run(
                run_id="stream-redact-1",
                user_id=1,
                session_id="sess-admin",
                mode="chat_agent",
                request_id="req-sr-1",
                goal="test",
                knowledge_base_ids=[],
                use_runtime_logs=False,
                status="pending",
            )
        )
    claimed = await runtime.claim_specific_run("stream-redact-1")
    assert claimed is not None

    emitted: list[dict] = []

    async def on_event(ev):
        emitted.append(ev)

    class SplitSecretModel:
        async def stream_tools(self, _messages, _defs):
            for part in ["这是前缀 ", "sk-1234", "567890abcdef", " 这是结尾内容，确保超过尾窗长度以验证实时推送。"]:
                yield AIMessageChunk(content=part)

    _, answer = await runtime.request_analysis(
        claimed, redis, SplitSecretModel(), [HumanMessage(content="hi")], [], on_event=on_event
    )
    chunks = "".join(ev["content"] for ev in emitted if ev["type"] == "chunk")
    assert "sk-1234" not in chunks
    assert "567890abcdef" not in chunks
    assert "[REDACTED]" in chunks
    assert "这是前缀" in chunks
    assert "这是结尾内容" in chunks
    assert answer.content is not None
    assert runtime._estimate_chunk_chars(AIMessageChunk(content="hello")) == 5


# ── [P2-6] memory_worker refreshes DB model config ──


async def test_memory_worker_refreshes_runtime_chat_model_config(hardening_env, monkeypatch):
    sessions, _, _ = hardening_env
    async with sessions.begin() as db:
        db.add(
            AiModelConfigModel(
                protocol="openai",
                openai_base_url="https://api.openai.com/v1",
                openai_model="gpt-refreshed-model",
                encrypted_api_key=model_config_service._encrypt_api_key("refreshed-key"),
            )
        )
    monkeypatch.setattr(memory_worker, "async_db_session", sessions)
    monkeypatch.setattr(model_config_service, "_active_config", None)
    await memory_worker._refresh_chat_model_config(force=True)
    active = model_config_service.get_active_chat_model_config()
    assert active.model == "gpt-refreshed-model"
    assert active.api_key == "refreshed-key"


# ── [P2-7] trace inputs sanitization, usage refund, hint exclusion, access_denied & replay idempotency ──


def test_sanitize_trace_inputs_masks_secrets_and_tokens():
    cleaned = sanitize_trace_inputs(
        {
            "api_key": "raw-secret",
            "query": "check token=abc123 and sk-1234567890abcdef",
            "nested": {"authorization": "Bearer xyz", "count": 3},
        }
    )
    assert cleaned is not None
    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["nested"]["authorization"] == "[REDACTED]"
    assert cleaned["nested"]["count"] == 3
    assert "sk-1234567890abcdef" not in cleaned["query"]


async def test_provider_call_refunds_daily_quota_when_before_send_fails(usage_storage):
    sessions = usage_storage
    day = usage_day()
    async with sessions.begin() as db:
        db.add(AiUsageQuotaModel(user_id=9, daily_limit=1))

    async def deny():
        raise CustomException(msg="撤权拦截", status_code=403)

    cfg = ChatModelRuntimeConfig(protocol="openai", base_url="https://api.openai.com/v1", model="m", api_key="k")
    with usage_context(9, "agent", before_send=deny):
        with pytest.raises(CustomException):
            async with provider_call(cfg, "tools"):
                pytest.fail("must not enter provider call")

    async with sessions() as db:
        daily = await db.scalar(
            select(AiUsageDailyModel.calls).where(AiUsageDailyModel.user_id == 9, AiUsageDailyModel.day == day)
        )
        rec = await db.scalar(select(AiUsageRecordModel.status).where(AiUsageRecordModel.user_id == 9))
    assert daily == 0
    assert rec == "failed"


def test_extract_recent_user_queries_excludes_internal_hint():
    msgs = [
        HumanMessage(content="第一轮问题"),
        AIMessage(content="第一轮回答"),
        HumanMessage(content="当前问题"),
        HumanMessage(content="日志提示条件", additional_kwargs={"internal_hint": True}),
    ]
    assert runtime._extract_recent_user_queries(msgs) == ("第一轮问题",)


async def test_hydrate_agent_runs_strips_goal_error_and_langsmith_id_when_denied(hardening_env):
    sessions, redis, _ = hardening_env
    async with sessions.begin() as db:
        db.add(
            Run(
                run_id="denied-run-1",
                user_id=2,
                session_id="sess-user",
                chat_session_id="chat-denied",
                langsmith_run_id=str(uuid4()),
                mode="chat_agent",
                request_id="req-denied-1",
                goal="敏感日志目标",
                knowledge_base_ids=[],
                use_runtime_logs=True,
                status="failed",
                result="SECRET",
                error="SECRET_ERR",
                citations=[{"id": "1", "title": "fastcore.log"}],
            )
        )
    async with sessions() as db:
        ordinary = await db.get(UserModel, 2)
        auth = AuthSchema(user=ordinary, db=db, redis=redis, session_id="sess-user", permission_map={"module_ai:chat:ws": 1})
        hydrated = await agent_public.hydrate_agent_runs_for_session(auth, "chat-denied", run_ids=["denied-run-1"])
    item = hydrated["denied-run-1"]
    assert item["access_denied"] is True
    assert item["result"] is None
    assert item["citations"] == []
    assert item["goal"] == ""
    assert item["error"] is None
    assert item["langsmith_run_id"] is None


async def test_update_agent_run_crud_skips_noop_write(hardening_env):
    sessions, _, _ = hardening_env
    async with sessions() as db:
        auth = AuthSchema(user=SimpleNamespace(id=1), db=db)
        crud = ChatSessionCRUD(auth)
        sess = await crud.create_crud(ChatSessionCreateSchema(title="noop"))
        await crud.append_run_crud(
            session_id=sess.session_id,
            message="hi",
            response="done text",
            citations=[{"id": "1", "title": "t"}],
            agent_run_id="ar-noop",
            agent_status="succeeded",
            enqueue_memory=False,
        )
        await db.commit()
        changed = await crud.update_agent_run_crud(
            session_id=sess.session_id,
            agent_run_id="ar-noop",
            agent_status="succeeded",
            response="done text",
            citations=[{"id": "1", "title": "t"}],
        )
        assert changed is False


# ── [ROI] Parallel read-only tool batch executes concurrently with ordered citations ──


async def test_execute_run_runs_readonly_tool_batch_in_parallel_and_preserves_order(hardening_env, monkeypatch):
    sessions, redis, _ = hardening_env
    barrier = asyncio.Barrier(2)

    async def tool_a(_auth, _data):
        await asyncio.wait_for(barrier.wait(), timeout=2.0)
        return {
            "summary": "A done",
            "evidence": [{"citation": "1", "content": "ev-a"}],
            "citations": [{"id": "1", "title": "A.md", "snippet": "ev-a", "source": "knowledge-base"}],
        }

    async def tool_b(_auth, _data):
        await asyncio.wait_for(barrier.wait(), timeout=2.0)
        return {
            "summary": "B done",
            "evidence": [{"citation": "1", "content": "ev-b"}],
            "citations": [{"id": "1", "title": "B.md", "snippet": "ev-b", "source": "knowledge-base"}],
        }

    monkeypatch.setattr(
        tools,
        "get_ai_tools",
        lambda: {
            "read_a": _make_readonly_tool("read_a", tool_a),
            "read_b": _make_readonly_tool("read_b", tool_b),
        },
    )
    monkeypatch.setattr(ai_settings, "AI_AGENT_PARALLEL_READ_TOOLS", True)

    calls = 0

    class ParallelModel:
        async def request_tools(self, messages, _defs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"id": "ca", "name": "read_a", "args": {}},
                        {"id": "cb", "name": "read_b", "args": {}},
                    ],
                )
            return AIMessage(content="综合 A [1] 与 B [2]。")

    monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=ParallelModel()))
    async with sessions.begin() as db:
        db.add(
            Run(
                run_id="parallel-1",
                user_id=1,
                session_id="sess-admin",
                mode="chat_agent",
                request_id="req-parallel-1",
                goal="parallel test",
                knowledge_base_ids=[],
                use_runtime_logs=False,
                allow_write_tools=False,
                status="pending",
            )
        )
    claimed = await runtime.claim_specific_run("parallel-1")
    assert claimed is not None
    await runtime.execute_run(claimed, redis)
    async with sessions() as db:
        finished = await db.get(Run, "parallel-1")
    assert finished.status == "succeeded"
    assert [c["id"] for c in finished.citations] == ["1", "2"]
    assert [c["title"] for c in finished.citations] == ["A.md", "B.md"]


# ── [Alembic] Single head & upgrade/downgrade round-trip on temp SQLite DB ──


def test_alembic_single_head_and_agent_hardening_roundtrip(tmp_path):
    import importlib.util

    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "app" / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    assert script.get_heads() == ["20270102_memory_ctx_hardening"]

    mig_path = backend_dir / "app" / "alembic" / "versions" / "20270101_agent_hardening.py"
    spec = importlib.util.spec_from_file_location("mig_20270101", mig_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    db_path = tmp_path / "mig_test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE ai_agent_run (run_id VARCHAR(32) PRIMARY KEY)")
            conn.exec_driver_sql("CREATE TABLE ai_answer_feedback (id INTEGER PRIMARY KEY)")
            ctx = MigrationContext.configure(conn)
            op = Operations(ctx)
            mod.op = op
            mod.upgrade()
            run_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ai_agent_run)")}
            fb_cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ai_answer_feedback)")}
            assert "allow_write_tools" in run_cols
            assert "contains_runtime_logs" in fb_cols

            mod.downgrade()
            run_cols_after = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ai_agent_run)")}
            fb_cols_after = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(ai_answer_feedback)")}
            assert "allow_write_tools" not in run_cols_after
            assert "contains_runtime_logs" not in fb_cols_after
    finally:
        engine.dispose()


# ── [Log Report] tool_completed projects bounded redacted log_report, never into runs or non-superuser ──


async def test_query_logs_projects_bounded_redacted_log_report_only_in_agent_event(hardening_env, monkeypatch):
    from langchain_core.messages import ToolMessage

    from app.plugin.module_ai.shared.runtime_logs import RuntimeLogQuerySchema

    sessions, redis, _ = hardening_env
    fake_raw = {
        "start_time": "2027-01-01T17:00:00",
        "end_time": "2027-01-01T18:00:00",
        "matched_count": 12,
        "truncated": True,
        "notice": "仅本实例 fastcore.log",
        "scanned_files": [f"fastcore.{i}.log" for i in range(20)],
        "entries": [
            {
                "timestamp": "2027-01-01T17:59:00.123",
                "level": "ERROR",
                "message": f"order_id=1234567890 phone=13800138000 token=sk-1234567890abcdef idx={i}",
            }
            for i in range(10)
        ],
    }
    monkeypatch.setattr(tools, "query_runtime_logs", AsyncMock(return_value=fake_raw))

    async with sessions() as db:
        admin = await db.get(UserModel, 1)
        auth = AuthSchema(user=admin, db=db, redis=redis, session_id="sess-admin", permission_map={"module_ai:chat:ws": 1})
        out = await tools.query_logs(auth, RuntimeLogQuerySchema(minutes=60, levels=["ERROR"], keyword="2027-01-01"))

    report = out["log_report"]
    assert report["matched_count"] == 12
    assert report["returned_count"] == 10
    assert report["truncated"] is True
    assert len(report["scanned_files"]) == tools.MAX_LOG_REPORT_FILES
    assert len(report["entries"]) == tools.MAX_LOG_REPORT_ENTRIES
    assert report["query"]["keyword"] == "2027-01-01"
    for entry in report["entries"]:
        assert "1234567890" in entry["message"]
        assert "13800138000" not in entry["message"]
        assert "sk-1234567890abcdef" not in entry["message"]

    # 验证 execute_run 仅把 log_report 写入 ai_agent_event，不写入 ToolMessage
    from app.core.ai_tools import tool_spec

    monkeypatch.setattr(tools, "get_ai_tools", lambda: {"query_runtime_logs": tool_spec(tools.query_logs)})
    call_idx = 0

    class LogModel:
        async def request_tools(self, _messages, _defs):
            nonlocal call_idx
            call_idx += 1
            if call_idx == 1:
                return AIMessage(
                    content="",
                    tool_calls=[{"id": "lc-1", "name": "query_runtime_logs", "args": {"minutes": 60, "levels": ["ERROR"], "keyword": "2027-01-01"}}],
                )
            return AIMessage(content="发现错误 [1]。")

    monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=LogModel()))
    async with sessions.begin() as db:
        db.add(
            Run(
                run_id="log-report-run",
                user_id=1,
                session_id="sess-admin",
                chat_session_id="chat-log-rep",
                mode="chat_agent",
                request_id="req-lr-1",
                goal="排查 2027-01-01 报错",
                knowledge_base_ids=[],
                use_runtime_logs=True,
                allow_write_tools=False,
                status="pending",
            )
        )
    claimed = await runtime.claim_specific_run("log-report-run")
    assert claimed is not None
    await runtime.execute_run(claimed, redis)

    from langchain_core.messages import messages_from_dict

    from app.plugin.module_ai.agent.model import AgentEventModel

    async with sessions() as db:
        finished = await db.get(Run, "log-report-run")
        evs = (await db.scalars(select(AgentEventModel).where(AgentEventModel.run_id == "log-report-run"))).all()
        tool_ev = next(ev for ev in evs if ev.type == "tool_completed")
        assert tool_ev.data["name"] == "query_runtime_logs"
        assert tool_ev.data["log_report"]["matched_count"] == 12
        tool_msg = next(item for item in messages_from_dict(finished.messages) if isinstance(item, ToolMessage))
        assert "log_report" not in tool_msg.content

        # 超管回看可获取 log_report；降权后 access_denied=True 必须彻底剥离 events
        admin = await db.get(UserModel, 1)
        admin_auth = AuthSchema(user=admin, db=db, redis=redis, session_id="sess-admin", permission_map={"module_ai:chat:ws": 1})
        admin_hydrated = await agent_public.hydrate_agent_runs_for_session(admin_auth, "chat-log-rep", run_ids=["log-report-run"])
        assert any(ev["type"] == "tool_completed" and "log_report" in ev["data"] for ev in admin_hydrated["log-report-run"]["events"])

    async with sessions.begin() as db:
        await db.execute(update(UserModel).where(UserModel.id == 1).values(is_superuser=False))
    async with sessions() as db:
        demoted = await db.get(UserModel, 1)
        demoted_auth = AuthSchema(user=demoted, db=db, redis=redis, session_id="sess-admin", permission_map={"module_ai:chat:ws": 1})
        demoted_hydrated = await agent_public.hydrate_agent_runs_for_session(demoted_auth, "chat-log-rep", run_ids=["log-report-run"])
        assert demoted_hydrated["log-report-run"]["access_denied"] is True
        assert demoted_hydrated["log-report-run"]["events"] == []


async def test_worker_cancel_during_claim_releases_run_and_refunds_attempt(hardening_env, monkeypatch):
    """停机取消恰好落在 claim_run() 返回窗口时，必须释放为 pending 并退回 attempts。"""
    sessions, redis, _ = hardening_env
    async with sessions.begin() as db:
        db.add(
            Run(
                run_id="claim-cancel-run",
                user_id=1,
                session_id="sess-admin",
                mode="chat_agent",
                request_id="req-cc-1",
                goal="test",
                knowledge_base_ids=[],
                use_runtime_logs=False,
                status="pending",
            )
        )
    claim_entered, release_claim = asyncio.Event(), asyncio.Event()
    real_claim = runtime.claim_run

    async def slow_claim(*, run_id: str | None = None):
        claimed = await real_claim(run_id=run_id)
        claim_entered.set()
        await release_claim.wait()
        return claimed

    monkeypatch.setattr(runtime, "claim_run", slow_claim)
    task = asyncio.create_task(runtime._worker(redis))
    await asyncio.wait_for(claim_entered.wait(), 2)
    task.cancel()
    release_claim.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    async with sessions() as db:
        reloaded = await db.get(Run, "claim-cancel-run")
        assert reloaded is not None
        assert reloaded.status == "pending"
        assert reloaded.attempts == 0
        assert reloaded.token is None
        assert reloaded.lease_until is None
