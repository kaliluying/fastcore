"""Phase 1 后端底座统一离线测试：
- permitted_tools() 权限边界（非超管绝不暴露 query_runtime_logs）
- agent/runtime.py LangSmith Trace 树（ai_chat_turn / ai_agent_resume / agent_model_call_N / tool:* / approval_*）
- agent/public.py 六大接口与 chat_agent 模式（单轮直出、上下文注入、写/日志工具不注入记忆、待审批拦截、实时流、历史水合重验权限）
"""

from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import httpx
import langsmith
import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, SystemMessage, messages_from_dict
from langchain_openai import ChatOpenAI
from langsmith import Client
from langsmith.utils import get_env_var
from pydantic import BaseModel
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.module_system.user.model import UserModel
from app.core.ai_tools import AIToolSpec
from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.core.security import credential_fingerprint
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.agent import runtime, tools
from app.plugin.module_ai.agent.model import AgentApprovalModel as Approval
from app.plugin.module_ai.agent.model import AgentEventModel as Event
from app.plugin.module_ai.agent.model import AgentRunModel as Run
from app.plugin.module_ai.chat import rag
from app.plugin.module_ai.shared import log_auth
from app.plugin.module_ai.shared.model_runtime import ChatModelRuntimeConfig
from app.plugin.module_ai.shared.runtime_logs import RuntimeLogQuerySchema

pytest_plugins = ("ai_usage_fixtures",)

PERMISSIONS = {"module_ai:chat:ws": 1}


class _WriteArgs(BaseModel):
    name: str


def _make_write_tool(revision: str = "sha256:create:new") -> AIToolSpec:
    return AIToolSpec(
        name="demo_category_create",
        title="创建分类",
        description="创建业务分类",
        permission="module_demo:category:create",
        args_model=_WriteArgs,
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


def _make_read_tool(name: str = "search_knowledge") -> AIToolSpec:
    return AIToolSpec(
        name=name,
        description="只读查询",
        permission="module_ai:chat:ws",
        args_model=tools.KnowledgeSearchSchema if name == "search_knowledge" else RuntimeLogQuerySchema,
        handler=AsyncMock(
            return_value={
                "summary": "找到 1 条证据",
                "evidence": [{"citation": "1", "content": "报销需先提交 OA 审批。"}],
                "citations": [
                    {
                        "id": "1",
                        "title": "报销指南.md",
                        "snippet": "报销需先提交 OA 审批。",
                        "source": "knowledge-base" if name == "search_knowledge" else "runtime-log",
                    }
                ],
            }
        ),
    )


def _make_offline_langsmith_client(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Client, list[tuple[str, str, dict[str, Any]]]]:
    for key in list(os.environ):
        if key.startswith(("LANGSMITH_", "LANGCHAIN_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_AGENT_ID", "synthetic-agent")
    monkeypatch.setenv("LANGSMITH_AGENT_ENVIRONMENT", "local")
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic-not-a-real-key")
    get_env_var.cache_clear()

    captured: list[tuple[str, str, dict[str, Any]]] = []

    def fake_request(method: str, url: str, **kwargs: object) -> MagicMock:
        raw_body = kwargs.get("data") or kwargs.get("json")
        body = (
            json.loads(raw_body.decode("utf-8"))
            if isinstance(raw_body, (bytes, bytearray))
            else raw_body
        )
        assert isinstance(body, dict)
        captured.append((method, url, body))
        response = MagicMock()
        response.status_code = 202
        response.text = "{}"
        response.content = b"{}"
        response.json.return_value = {}
        response.raise_for_status.return_value = None
        return response

    client = Client(
        api_url="https://offline.langsmith.invalid",
        api_key="synthetic-not-a-real-key",
        auto_batch_tracing=False,
        disable_prompt_cache=True,
    )
    monkeypatch.setattr(client.session, "request", fake_request)
    return client, captured


def _assert_clean_agent_address_payloads(
    captured: list[tuple[str, str, dict[str, Any]]],
    *,
    forbidden_substrings: tuple[str, ...] = ("synthetic-not-a-real-key", "synthetic-llm-secret", "login-sess-secret"),
) -> dict[str, dict[str, Any]]:
    assert captured, "Expected LangSmith payloads to be captured"
    posts_by_name: dict[str, dict[str, Any]] = {}
    for method, _, body in captured:
        assert body.get("address") == "lrn:agents/synthetic-agent/environments/local"
        assert "project_name" not in body
        assert "session_name" not in body
        assert "session_id" not in body
        serialized = json.dumps(body, ensure_ascii=False)
        for secret in forbidden_substrings:
            assert secret not in serialized
        if method.upper() == "POST":
            posts_by_name[str(body["name"])] = body
    return posts_by_name


@pytest.fixture
async def agent_env(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'unified.db'}")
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
                    username="ordinary",
                    name="普通用户",
                    password="user-password-hash",
                    is_superuser=False,
                    status=0,
                    is_deleted=False,
                ),
            ]
        )

    monkeypatch.setattr(runtime, "async_db_session", sessions)
    monkeypatch.setattr(agent_public, "async_db_session", sessions)

    session_store = {
        "user_session:login-sess-secret-1": json.dumps(
            {"user_id": 1, "credential_fingerprint": credential_fingerprint(1, "admin-password-hash")}
        ),
        "user_session:login-sess-secret-2": json.dumps(
            {"user_id": 2, "credential_fingerprint": credential_fingerprint(2, "user-password-hash")}
        ),
    }

    async def fake_redis_get(key: str):
        return session_store.get(key)

    redis = SimpleNamespace(
        get=AsyncMock(side_effect=fake_redis_get),
        exists=AsyncMock(return_value=1),
    )

    monkeypatch.setattr(runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(log_auth, "_check_token_online", AsyncMock())

    async def load_user(user_id: int):
        async with sessions() as db:
            user = await db.get(UserModel, user_id)
            db.expunge_all()
            return user

    monkeypatch.setattr(log_auth, "_load_authenticated_user", AsyncMock(side_effect=load_user))

    def _build_perms(user):
        if getattr(user, "is_superuser", False):
            return {"module_ai:chat:ws": 1, "module_demo:category:create": 1}
        return {"module_ai:chat:ws": 1}

    monkeypatch.setattr(runtime, "_build_permission_map", _build_perms)

    try:
        yield sessions, redis
    finally:
        await engine.dispose()


def test_permitted_tools_never_exposes_runtime_log_tool_to_non_superuser(monkeypatch):
    from app.core.ai_tools import tool_spec

    monkeypatch.setattr(
        tools,
        "get_ai_tools",
        lambda: {
            "query_runtime_logs": tool_spec(tools.query_logs),
            "search_knowledge": tool_spec(tools.search_knowledge),
        },
    )
    ordinary = AuthSchema.model_construct(
        user=SimpleNamespace(id=2, is_superuser=False),
        permission_map={"module_ai:chat:ws": 1},
    )
    assert "query_runtime_logs" not in tools.permitted_tools(ordinary)
    assert set(tools.permitted_tools(ordinary)) == {"search_knowledge"}
    # 即使任务误传 use_runtime_logs=True，工具 Schema 也不会泄露 query_runtime_logs。
    scope = SimpleNamespace(use_runtime_logs=True, knowledge_base_ids=[1])
    schemas = tools.tool_definitions(tools.available_tools(scope, ordinary))
    assert [item["function"]["name"] for item in schemas] == ["search_knowledge"]

    superuser = AuthSchema.model_construct(
        user=SimpleNamespace(id=1, is_superuser=True),
        permission_map={},
    )
    assert set(tools.permitted_tools(superuser)) == {"query_runtime_logs", "search_knowledge"}


async def test_agent_runtime_langsmith_trace_tree_with_langchain_model_and_tool_call(
    agent_env, monkeypatch, usage_storage
):
    sessions, redis = agent_env
    client, captured = _make_offline_langsmith_client(monkeypatch)
    read_spec = _make_read_tool("search_knowledge")
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"search_knowledge": read_spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"search_knowledge": read_spec})
    monkeypatch.setattr(runtime, "authorize_sources", AsyncMock())

    call_num = 0

    def llm_transport(request: httpx.Request) -> httpx.Response:
        nonlocal call_num
        call_num += 1
        if call_num == 1:
            body = (
                "data: "
                + json.dumps(
                    {
                        "id": "c1",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": "fixture-model",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call-kb-1",
                                            "type": "function",
                                            "function": {"name": "search_knowledge", "arguments": '{"query": "报销"}'},
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                    },
                    ensure_ascii=False,
                )
                + "\n\ndata: [DONE]\n\n"
            )
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode("utf-8"))
        body = (
            "data: "
            + json.dumps(
                {
                    "id": "c2",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": "报销需先提交 OA 审批 [1]。"},
                            "finish_reason": "stop",
                        }
                    ],
                },
                ensure_ascii=False,
            )
            + "\n\ndata: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode("utf-8"))

    config = ChatModelRuntimeConfig(
        protocol="openai",
        base_url="https://llm.offline.invalid/v1",
        model="fixture-model",
        api_key="synthetic-llm-secret",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
        chat_model = rag.LangChainChatModel(config)
        monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=chat_model))

        async with sessions.begin() as db:
            run = Run(
                run_id=uuid4().hex,
                user_id=1,
                session_id="login-sess-secret-1",
                chat_session_id="chat-sess-trace-1",
                chat_run_id="chat-run-1",
                mode="chat_agent",
                request_id=uuid4().hex,
                goal="报销流程是什么？",
                knowledge_base_ids=[4],
                use_runtime_logs=False,
            )
            db.add(run)
            run_id = run.run_id

        claimed = await runtime.claim_specific_run(run_id)
        assert claimed is not None
        with langsmith.tracing_context(enabled=True, client=client):
            await runtime.process_run(claimed, redis)

    async with sessions() as db:
        saved = await db.get(Run, run_id)
        assert saved is not None
        assert saved.status == "succeeded"
        assert saved.langsmith_run_id is not None

    posts = _assert_clean_agent_address_payloads(captured)
    roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
    assert len(roots) == 1
    root = roots[0]
    assert root["name"] == "ai_chat_turn"
    assert root["run_type"] == "chain"
    assert saved.langsmith_run_id == root["trace_id"]

    for expected_name in ("agent_model_call_1", "tool:search_knowledge", "agent_model_call_2"):
        assert expected_name in posts, f"Missing span {expected_name}; got {sorted(posts)}"
        assert posts[expected_name]["trace_id"] == root["trace_id"]
        assert posts[expected_name]["parent_run_id"] == root["id"]

    assert posts["agent_model_call_1"]["run_type"] == "llm"
    assert posts["tool:search_knowledge"]["run_type"] == "tool"
    assert posts["agent_model_call_2"]["run_type"] == "llm"


async def test_agent_runtime_tracing_disabled_has_zero_overhead_and_no_run_id(agent_env, monkeypatch):
    sessions, redis = agent_env
    for key in list(os.environ):
        if key.startswith(("LANGSMITH_", "LANGCHAIN_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    get_env_var.cache_clear()

    def _forbid_client(*args, **kwargs):
        raise AssertionError("LangSmith Client must not be initialized when tracing is disabled")

    monkeypatch.setattr(langsmith, "Client", _forbid_client)
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {})
    monkeypatch.setattr(
        runtime,
        "prepare_tool_model",
        AsyncMock(return_value=SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="你好！")))),
    )

    async with sessions.begin() as db:
        run = Run(
            run_id=uuid4().hex,
            user_id=2,
            session_id="login-sess-secret-2",
            chat_session_id="chat-sess-no-trace",
            mode="chat_agent",
            request_id=uuid4().hex,
            goal="你好",
            knowledge_base_ids=[],
            use_runtime_logs=False,
        )
        db.add(run)
        run_id = run.run_id

    await runtime.process_run(await runtime.claim_specific_run(run_id), redis)
    async with sessions() as db:
        saved = await db.get(Run, run_id)
        assert saved is not None
        assert saved.status == "succeeded"
        assert saved.langsmith_run_id is None


async def test_chat_agent_single_turn_stream_no_forced_tools_or_citations_and_context_injection(
    agent_env, monkeypatch
):
    sessions, redis = agent_env
    captured_messages = []

    async def fake_stream(messages, definitions):
        captured_messages.append((list(messages), list(definitions)))
        yield AIMessageChunk(
            content=[
                {"type": "thinking", "thinking": "hidden-chain-of-thought"},
                {"type": "text", "text": "快速排序核心代码：`pivot = arr[0]`，"},
            ]
        )
        yield AIMessageChunk(content=[{"type": "text", "text": "无需引用编号也可自然完成。"}])

    kb_spec = _make_read_tool("search_knowledge")
    monkeypatch.setattr(agent_public, "available_tools", lambda scope, auth, allow_write_tools=True: {"search_knowledge": kb_spec})
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"search_knowledge": kb_spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"search_knowledge": kb_spec})
    monkeypatch.setattr(agent_public, "authorize_sources", AsyncMock())
    monkeypatch.setattr(runtime, "authorize_sources", AsyncMock())
    monkeypatch.setattr(
        runtime, "prepare_tool_model", AsyncMock(return_value=SimpleNamespace(stream_tools=fake_stream))
    )

    async with sessions() as db:
        user = await db.get(UserModel, 2)
        auth = AuthSchema(
            user=user,
            db=db,
            redis=redis,
            session_id="login-sess-secret-2",
            permission_map=PERMISSIONS,
        )
        events = [
            ev
            async for ev in agent_public.create_and_stream_chat_agent(
                auth,
                message="帮我写一段快排",
                chat_session_id="chat-sess-1",
                chat_run_id="chat-run-1",
                knowledge_base_ids=[4],
                use_runtime_logs=False,
                allow_write_tools=False,
                session_history=[
                    {"role": "user", "content": "上一轮问题"},
                    {"role": "assistant", "content": "上一轮回答"},
                ],
                files=[{"name": "algo.txt", "content": "示例数组 [3, 1, 2]"}],
                builtin_nav_context=[{"name": "AI 对话", "content": "路由路径是 /ai/chat"}],
                user_profile={"name": "张三", "description": "后端开发"},
                memories=[{"key": "回答风格", "value": "简洁直接"}],
            )
        ]

    # 1. 仅 1 次 LLM 调用，不强行调 search_knowledge，不因代码里的 arr[0] 误报引用错误。
    assert len(captured_messages) == 1
    assert kb_spec.handler.await_count == 0
    assert events[0]["type"] == "run_created"
    assert events[0]["memory_eligible"] is True
    chunks = [ev["content"] for ev in events if ev["type"] == "chunk"]
    assert "".join(chunks) == "快速排序核心代码：`pivot = arr[0]`，无需引用编号也可自然完成。"
    assert "hidden-chain-of-thought" not in json.dumps(events, ensure_ascii=False)
    assert events[-1]["type"] == "succeeded"
    assert events[-1]["result"] == "快速排序核心代码：`pivot = arr[0]`，无需引用编号也可自然完成。"

    # 2. 历史、附件、内置导航、个人资料与长期记忆均正确注入。
    sent_messages = captured_messages[0][0]
    assert isinstance(sent_messages[0], SystemMessage)
    system_text = str(sent_messages[0].content)
    assert "简洁直接" in system_text
    assert "张三" in system_text
    assert "/ai/chat" in system_text
    assert "algo.txt" in system_text
    assert any(getattr(m, "content", "") == "上一轮问题" for m in sent_messages)
    assert any(getattr(m, "content", "") == "上一轮回答" for m in sent_messages)


@pytest.mark.parametrize("reason", ["write_tool", "runtime_logs"])
async def test_chat_agent_never_injects_long_term_memory_when_write_or_log_tools_bound(
    agent_env, monkeypatch, reason
):
    sessions, redis = agent_env
    write_spec = _make_write_tool()
    log_spec = _make_read_tool("query_runtime_logs")
    bound = {"demo_category_create": write_spec} if reason == "write_tool" else {"query_runtime_logs": log_spec}

    monkeypatch.setattr(agent_public, "available_tools", lambda scope, auth, allow_write_tools=True: bound)
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: bound)
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: bound)
    monkeypatch.setattr(agent_public, "authorize_sources", AsyncMock())
    monkeypatch.setattr(runtime, "authorize_sources", AsyncMock())
    monkeypatch.setattr(
        runtime,
        "prepare_tool_model",
        AsyncMock(return_value=SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="好的。")))),
    )

    async with sessions() as db:
        user = await db.get(UserModel, 1)
        auth = AuthSchema(
            user=user,
            db=db,
            redis=redis,
            session_id="login-sess-secret-1",
            permission_map={"module_ai:chat:ws": 1, "module_demo:category:create": 1},
        )
        events = [
            ev
            async for ev in agent_public.create_and_stream_chat_agent(
                auth,
                message="检查一下",
                chat_session_id=f"chat-sess-nomem-{reason}",
                use_runtime_logs=(reason == "runtime_logs"),
                allow_write_tools=(reason == "write_tool"),
                memories=[{"key": "隐私偏好", "value": "MUST-NOT-INJECT-SECRET-MEMORY"}],
            )
        ]

    assert events[0]["type"] == "run_created"
    assert events[0]["memory_eligible"] is False
    run_id = events[0]["agent_run_id"]
    async with sessions() as db:
        saved = await db.get(Run, run_id)
        assert saved is not None
        restored = messages_from_dict(saved.messages)
        assert "MUST-NOT-INJECT-SECRET-MEMORY" not in json.dumps(saved.messages, ensure_ascii=False)
        assert restored and isinstance(restored[0], SystemMessage)


async def test_approval_flow_pending_guard_resume_stream_and_langsmith_spans(agent_env, monkeypatch):
    sessions, redis = agent_env
    client, captured = _make_offline_langsmith_client(monkeypatch)
    write_spec = _make_write_tool()

    monkeypatch.setattr(
        agent_public, "available_tools", lambda scope, auth, allow_write_tools=True: {"demo_category_create": write_spec}
    )
    monkeypatch.setattr(runtime, "available_tools", lambda run, auth: {"demo_category_create": write_spec})
    monkeypatch.setattr(runtime, "permitted_tools", lambda auth: {"demo_category_create": write_spec})

    model = SimpleNamespace(
        request_tools=AsyncMock(
            side_effect=[
                AIMessage(
                    content="准备创建分类「新分类」。",
                    tool_calls=[
                        {"id": "write-call-1", "name": "demo_category_create", "args": {"name": "新分类"}}
                    ],
                ),
                AIMessage(content="分类「新分类」已成功创建。"),
            ]
        )
    )
    monkeypatch.setattr(runtime, "prepare_tool_model", AsyncMock(return_value=model))

    async with sessions() as db:
        user = await db.get(UserModel, 1)
        auth = AuthSchema(
            user=user,
            db=db,
            redis=redis,
            session_id="login-sess-secret-1",
            permission_map={"module_ai:chat:ws": 1, "module_demo:category:create": 1},
        )
        with langsmith.tracing_context(enabled=True, client=client):
            first_events = [
                ev
                async for ev in agent_public.create_and_stream_chat_agent(
                    auth,
                    message="帮我创建分类新分类",
                    chat_session_id="chat-sess-approval",
                    use_runtime_logs=False,
                    allow_write_tools=True,
                )
            ]

        assert any(ev["type"] == "approval_required" for ev in first_events)
        approval_ev = next(ev for ev in first_events if ev["type"] == "approval_required")
        run_id = first_events[0]["agent_run_id"]
        approval_id = approval_ev["data"]["approval_id"]
        assert write_spec.handler.await_count == 0

        # 同会话存在待审批写操作：has_pending_approval_in_session 返回 True，追问被拦截 409。
        assert await agent_public.has_pending_approval_in_session(auth, "chat-sess-approval") is True
        assert await agent_public.has_pending_approval_in_session(auth, "other-session") is False
        with pytest.raises(CustomException) as exc:
            async for _ in agent_public.create_and_stream_chat_agent(
                auth,
                message="顺便再问个问题",
                chat_session_id="chat-sess-approval",
            ):
                pass
        assert exc.value.status_code == 409
        assert exc.value.data["error_code"] == "pending_approval_required"

        # 批准写操作（完整保留 for_update=True 预览 + revision 校验 + 二次 live_auth + 原子提交）。
        with langsmith.tracing_context(enabled=True, client=client):
            decision = await agent_public.decide_chat_approval(auth, run_id, approval_id, "approve")
            await db.commit()
        assert decision == {"approval_id": approval_id, "status": "executed", "run_status": "pending"}
        assert write_spec.handler.await_count == 1
        assert write_spec.preview.await_args.kwargs == {"for_update": True}
        assert await agent_public.has_pending_approval_in_session(auth, "chat-sess-approval") is False

        # 审批后通过 stream_agent_events 实时续流（由恢复执行者推进直至 succeeded）。
        after_seq = approval_ev["seq"]
        resumed_claimed = await runtime.claim_specific_run(run_id)
        assert resumed_claimed is not None

        async def _resume():
            await asyncio.sleep(0.02)
            with langsmith.tracing_context(enabled=True, client=client):
                await runtime.process_run(resumed_claimed, redis)

        resume_task = asyncio.create_task(_resume())
        streamed = [
            ev
            async for ev in agent_public.stream_agent_events(
                auth, run_id, after_seq=after_seq, poll_interval=0.1
            )
        ]
        await resume_task

    assert any(ev["type"] == "approval_executed" for ev in streamed)
    assert streamed[-1]["type"] == "succeeded"
    assert streamed[-1]["result"] == "分类「新分类」已成功创建。"

    # 验证 LangSmith Trace 树包含 proposal / decide / resume Span 且无非法字段。
    posts = _assert_clean_agent_address_payloads(captured)
    for expected in (
        "ai_chat_turn",
        "approval_propose:demo_category_create",
        "approval_decide:demo_category_create",
        "ai_agent_resume",
    ):
        assert expected in posts, f"Missing span {expected}; got {sorted(posts)}"
    assert posts["approval_propose:demo_category_create"]["parent_run_id"] == posts["ai_chat_turn"]["id"]
    assert posts["ai_agent_resume"].get("parent_run_id") is None


async def test_hydrate_agent_runs_revalidates_superuser_permission_and_strips_sensitive_data(
    agent_env, monkeypatch
):
    sessions, redis = agent_env
    async with sessions.begin() as db:
        log_run_id = uuid4().hex
        normal_run_id = uuid4().hex
        db.add_all(
            [
                Run(
                    run_id=log_run_id,
                    user_id=1,
                    session_id="login-sess-secret-1",
                    chat_session_id="chat-sess-history",
                    chat_run_id="chat-r-1",
                    langsmith_run_id="11111111-1111-1111-1111-111111111111",
                    mode="chat_agent",
                    request_id=uuid4().hex,
                    goal="排查 500 报错",
                    knowledge_base_ids=[],
                    use_runtime_logs=True,
                    status="succeeded",
                    result="发现上游超时 [1]",
                    citations=[{"id": "1", "title": "fastcore.log", "snippet": "ERROR timeout", "source": "runtime-log"}],
                    last_seq=1,
                ),
                Event(
                    run_id=log_run_id,
                    seq=1,
                    type="tool_completed",
                    message="匹配 1 条日志",
                    data={"name": "query_runtime_logs"},
                ),
                Run(
                    run_id=normal_run_id,
                    user_id=1,
                    session_id="login-sess-secret-1",
                    chat_session_id="chat-sess-history",
                    chat_run_id="chat-r-2",
                    mode="chat_agent",
                    request_id=uuid4().hex,
                    goal="普通问题",
                    knowledge_base_ids=[],
                    use_runtime_logs=False,
                    status="succeeded",
                    result="普通回答内容",
                    citations=[],
                    last_seq=1,
                ),
            ]
        )

    # 1. 超管态回看：完整返回含运行日志的诊断结果与事件，且不暴露私密字段。
    async with sessions() as db:
        admin = await db.get(UserModel, 1)
        auth = AuthSchema(
            user=admin,
            db=db,
            redis=redis,
            session_id="login-sess-secret-1",
            permission_map=PERMISSIONS,
        )
        hydrated = await agent_public.hydrate_agent_runs_for_session(auth, "chat-sess-history")
        assert hydrated[log_run_id]["access_denied"] is False
        assert hydrated[log_run_id]["result"] == "发现上游超时 [1]"
        assert len(hydrated[log_run_id]["citations"]) == 1
        assert len(hydrated[log_run_id]["events"]) == 1
        assert hydrated[log_run_id]["langsmith_run_id"] == "11111111-1111-1111-1111-111111111111"
        assert not {"session_id", "token", "messages", "user_id", "request_id"} & hydrated[log_run_id].keys()
        assert hydrated[normal_run_id]["access_denied"] is False
        assert hydrated[normal_run_id]["result"] == "普通回答内容"

    # 2. 撤销超管资格后回看：含运行日志的轮次必须实时拦截并清空 result/citations/events；普通轮次不受影响。
    async with sessions.begin() as db:
        await db.execute(update(UserModel).where(UserModel.id == 1).values(is_superuser=False))

    async with sessions() as db:
        demoted = await db.get(UserModel, 1)
        auth = AuthSchema(
            user=demoted,
            db=db,
            redis=redis,
            session_id="login-sess-secret-1",
            permission_map=PERMISSIONS,
        )
        hydrated = await agent_public.hydrate_agent_runs_for_session(auth, "chat-sess-history")
        assert hydrated[log_run_id]["access_denied"] is True
        assert hydrated[log_run_id]["result"] is None
        assert hydrated[log_run_id]["citations"] == []
        assert hydrated[log_run_id]["events"] == []
        assert hydrated[log_run_id]["approvals"] == []
        assert hydrated[normal_run_id]["access_denied"] is False
        assert hydrated[normal_run_id]["result"] == "普通回答内容"


async def test_cancel_chat_agent_run_closes_pending_approval(agent_env):
    sessions, redis = agent_env
    run_id = uuid4().hex
    approval_id = uuid4().hex
    async with sessions.begin() as db:
        db.add_all(
            [
                Run(
                    run_id=run_id,
                    user_id=1,
                    session_id="login-sess-secret-1",
                    chat_session_id="chat-sess-cancel",
                    mode="chat_agent",
                    request_id=uuid4().hex,
                    goal="删除分类",
                    knowledge_base_ids=[],
                    use_runtime_logs=False,
                    status="awaiting_approval",
                ),
                Approval(
                    approval_id=approval_id,
                    run_id=run_id,
                    call_id="c-1",
                    tool_name="demo_category_delete",
                    arguments={"ids": [1]},
                    preview={"summary": "删除 1 条"},
                    revision="rev-1",
                    status="pending",
                ),
            ]
        )

    async with sessions() as db:
        user = await db.get(UserModel, 1)
        auth = AuthSchema(user=user, db=db, redis=redis, session_id="login-sess-secret-1", permission_map=PERMISSIONS)
        assert await agent_public.has_pending_approval_in_session(auth, "chat-sess-cancel") is True
        cancelled = await agent_public.cancel_chat_agent_run(auth, run_id)
        await db.commit()
        assert cancelled["status"] == "cancelled"
        assert cancelled["result"] is None and cancelled["citations"] == []
        assert await agent_public.has_pending_approval_in_session(auth, "chat-sess-cancel") is False

    async with sessions() as db:
        ap = await db.get(Approval, approval_id)
        assert ap is not None and ap.status == "cancelled" and ap.decided_id == 1


async def test_decide_chat_approval_sets_read_committed_on_mysql_and_postgres(monkeypatch):
    dialects_seen: list[tuple[str, dict[str, Any]]] = []
    delegate = AsyncMock(return_value={"approval_id": "ap-1", "status": "executed", "run_status": "pending"})
    monkeypatch.setattr(agent_public, "decide_approval", delegate)

    for dialect_name in ("mysql", "postgresql"):
        db = SimpleNamespace(
            get_bind=lambda d=dialect_name: SimpleNamespace(dialect=SimpleNamespace(name=d)),
            rollback=AsyncMock(),
            connection=AsyncMock(
                side_effect=lambda execution_options=None, d=dialect_name: dialects_seen.append(
                    (d, execution_options or {})
                )
            ),
        )
        auth = SimpleNamespace(user=SimpleNamespace(id=1), db=db, redis=None)
        res = await agent_public.decide_chat_approval(auth, "run-1", "ap-1", "approve")
        assert res["status"] == "executed"
        db.rollback.assert_awaited_once()
        db.connection.assert_awaited_once_with(execution_options={"isolation_level": "READ COMMITTED"})

    assert dialects_seen == [
        ("mysql", {"isolation_level": "READ COMMITTED"}),
        ("postgresql", {"isolation_level": "READ COMMITTED"}),
    ]
