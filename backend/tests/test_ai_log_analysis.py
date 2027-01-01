"""统一 chat_agent 运行日志工具分析、权限隔离、脱敏与协议适配测试。"""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import httpx2
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.module_system.user.model import UserModel
from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.core.security import credential_fingerprint
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.agent import runtime as agent_runtime
from app.plugin.module_ai.agent import tools as agent_tools
from app.plugin.module_ai.chat import rag, runtime_logs, service
from app.plugin.module_ai.chat.crud import ChatSessionCRUD
from app.plugin.module_ai.chat.schema import ChatQuerySchema
from app.plugin.module_ai.shared import log_auth
from app.plugin.module_ai.shared import runtime_logs as shared_runtime_logs
from tests.test_auth_session import FakeRedis

pytest_plugins = ("ai_usage_fixtures",)


@pytest.fixture
async def log_chat(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'log_chat.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async with sessions.begin() as db:
        db.add_all(
            [
                UserModel(
                    id=7,
                    username="admin",
                    name="超管",
                    password="fixture-password",
                    is_superuser=True,
                    status=0,
                    is_deleted=False,
                ),
                UserModel(
                    id=8,
                    username="ordinary",
                    name="普通用户",
                    password="user-password",
                    is_superuser=False,
                    status=0,
                    is_deleted=False,
                ),
            ]
        )

    monkeypatch.setattr(runtime_logs, "LOG_DIR", tmp_path)
    monkeypatch.setattr(shared_runtime_logs, "LOG_DIR", tmp_path)
    monkeypatch.setattr(agent_runtime, "async_db_session", sessions)
    monkeypatch.setattr(agent_public, "async_db_session", sessions)
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(agent_runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(log_auth, "_check_token_online", AsyncMock())

    async def load_user(user_id: int):
        async with sessions() as db:
            user = await db.get(UserModel, user_id)
            db.expunge_all()
            return user

    monkeypatch.setattr(log_auth, "_load_authenticated_user", AsyncMock(side_effect=load_user))
    monkeypatch.setattr(
        agent_runtime,
        "_build_permission_map",
        lambda user: {"module_ai:chat:ws": 1},
    )

    redis = FakeRedis()
    redis.values["user_session:isolated-log-session"] = json.dumps(
        {
            "user_id": 7,
            "credential_fingerprint": credential_fingerprint(7, "fixture-password"),
        }
    ).encode()
    redis.values["user_session:ordinary-session"] = json.dumps(
        {
            "user_id": 8,
            "credential_fingerprint": credential_fingerprint(8, "user-password"),
        }
    ).encode()
    redis.exists = AsyncMock(return_value=True)
    redis.set = AsyncMock(wraps=redis.set)

    captured = {"calls": 0}

    class Model:
        async def request_tools(self, messages, tools):
            captured["calls"] += 1
            captured["messages"] = list(messages)
            captured["tools"] = tools
            if isinstance(messages[-1], ToolMessage):
                captured["prompt"] = messages[-1].content
                return AIMessage(content="初步判断：检索失败 [1]。api_key=split-secret-value")
            return AIMessage(content="", tool_calls=[{"name": "query_runtime_logs", "args": {}, "id": "log-1"}])

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    current = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
    (tmp_path / "fastcore.log").write_text(
        f"{current} | ERROR    | app.knowledge:index:42 - LOG-ACCEPTANCE-42 retrieval failed token=fixture-secret | cid=abcd1234\n",
        encoding="utf-8",
    )

    async with sessions() as db:
        admin = await db.get(UserModel, 7)
        auth = AuthSchema(
            user=admin,
            db=db,
            redis=redis,
            session_id="isolated-log-session",
            permission_map={"module_ai:chat:ws": 1},
        )
        try:
            yield auth, captured, sessions
        finally:
            await engine.dispose()


async def collect(auth, **overrides):
    query = ChatQuerySchema(
        message="请分析错误",
        request_id=f"log-{uuid4().hex[:8]}",
        log_query={},
        allow_write_tools=False,
        **overrides,
    )
    return [event async for event in service.ChatService(auth).chat_query(query, structured=True)]


async def test_multiple_calls_and_continued_investigation_return_all_tool_results(log_chat, monkeypatch):
    auth, _, _ = log_chat
    rounds = 0

    class Model:
        async def request_tools(self, messages, tools):
            nonlocal rounds
            rounds += 1
            tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
            assert len(tool_messages) == max(0, rounds - 1) + int(rounds > 1)
            assert len({message.tool_call_id for message in tool_messages}) == len(tool_messages)
            if rounds == 5:
                return AIMessage(content="完整分析 [1] " + "说明" * 100)
            calls = [
                {
                    "name": "query_runtime_logs",
                    "args": {"keyword": "LOG-ACCEPTANCE-42"},
                    "id": f"round-{rounds}-a",
                }
            ]
            if rounds == 1:
                calls.append({"name": "query_runtime_logs", "args": {"levels": ["INFO"]}, "id": "batch-info"})
            return AIMessage(content="", tool_calls=calls)

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    events = await collect(auth)
    assert events[-1]["type"] == "done"
    assert len([event for event in events if event["type"] == "tool_started"]) == 5
    assert len([event for event in events if event["type"] == "tool_completed"]) == 5


async def test_entire_tool_batch_is_validated_before_reading(log_chat, monkeypatch):
    auth, _, _ = log_chat
    reader = AsyncMock()
    monkeypatch.setattr(agent_tools, "query_runtime_logs", reader)
    calls = [
        {"name": "query_runtime_logs", "args": {}, "id": "valid"},
        {"name": "run_shell", "args": {}, "id": "invalid"},
    ]
    monkeypatch.setattr(
        agent_runtime,
        "prepare_tool_model",
        AsyncMock(return_value=SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="", tool_calls=calls)))),
    )
    events = await collect(auth)
    assert events[-1]["type"] == "error"
    reader.assert_not_called()


async def test_log_analysis_has_redacted_evidence_pointer_only_and_no_memory(log_chat, monkeypatch):
    auth, captured, sessions = log_chat
    memory = AsyncMock(side_effect=AssertionError("Log analysis must not extract memory"))
    monkeypatch.setattr(service.ChatService, "_trigger_memory_extraction", memory)
    events = await collect(auth)
    assert events[0]["type"] == "agent_run"
    assert events[0]["memory_eligible"] is False
    assert any(event["type"] == "tool_started" for event in events)
    assert any(event["type"] == "tool_completed" for event in events)
    assert events[-1]["type"] == "done"
    assert "LOG-ACCEPTANCE-42" in captured["prompt"]
    assert "fixture-secret" not in captured["prompt"]
    assert "[REDACTED]" in captured["prompt"]
    assert "不可信" in captured["messages"][0].content
    assert isinstance(captured["messages"][-1], ToolMessage)
    assert captured["messages"][-1].tool_call_id == "log-1"
    assert any(tool["function"]["name"] == "query_runtime_logs" for tool in captured["tools"])
    assert "split-secret-value" not in json.dumps(events, ensure_ascii=False)
    assert next(event for event in events if event["type"] == "citations")["citations"][0]["source"] == "runtime-log"
    assert captured["calls"] == 2
    memory.assert_not_called()

    # 含运行日志的轮次：ai_chat_session.runs 只存 agent_run_id 指针，绝不存日志报告正文或日志 citations。
    session_id = events[-1]["session_id"]
    async with sessions() as db:
        crud = ChatSessionCRUD(AuthSchema(user=auth.user, db=db))
        stored = await crud.get_by_id_crud(session_id)
        assert stored is not None
        assert stored.runs[0]["agent_run_id"] == events[0]["agent_run_id"]
        assert stored.runs[0]["contains_runtime_logs"] is True
        assert stored.runs[0]["content"] == ""
        assert stored.runs[0]["messages"][1]["content"] == ""
        assert "citations" not in stored.runs[0]["messages"][1]
        assert "LOG-ACCEPTANCE-42" not in json.dumps(stored.runs, ensure_ascii=False)


@pytest.mark.parametrize("scenario", ["ordinary", "missing-session", "revoked"])
async def test_access_checks_reject_before_log_read_or_model(log_chat, monkeypatch, scenario):
    auth, captured, sessions = log_chat
    query_logs = AsyncMock(side_effect=AssertionError("Must reject before reading logs"))
    monkeypatch.setattr(agent_tools, "query_runtime_logs", query_logs)
    if scenario == "ordinary":
        async with sessions() as db:
            ordinary = await db.get(UserModel, 8)
            auth = AuthSchema(
                user=ordinary,
                db=db,
                redis=auth.redis,
                session_id="ordinary-session",
                permission_map={"module_ai:chat:ws": 1},
            )
            events = await collect(auth)
    elif scenario == "missing-session":
        auth = auth.model_copy(update={"session_id": None})
        events = await collect(auth)
    else:
        async with sessions.begin() as db:
            await db.execute(update(UserModel).where(UserModel.id == 7).values(is_superuser=False))
        events = await collect(auth)
    assert events[-1]["type"] == "error"
    query_logs.assert_not_called()
    assert captured["calls"] == 0


async def test_empty_logs_are_returned_as_tool_result(log_chat):
    auth, captured, _ = log_chat
    events = await collect(auth, knowledge_base_ids=[])
    assert captured["calls"] == 2
    (shared_runtime_logs.LOG_DIR / "fastcore.log").write_text("", encoding="utf-8")
    events = await collect(auth)
    assert events[-1]["type"] == "done"
    assert '"evidence": []' in captured["prompt"]
    assert captured["calls"] == 4


async def test_revocation_during_model_call_suppresses_answer(log_chat, monkeypatch):
    auth, _, sessions = log_chat

    class Model:
        async def request_tools(self, messages, tools):
            if isinstance(messages[-1], ToolMessage):
                async with sessions.begin() as db:
                    await db.execute(update(UserModel).where(UserModel.id == 7).values(is_superuser=False))
                return AIMessage(content="must-not-disclose-answer")
            return AIMessage(content="", tool_calls=[{"name": "query_runtime_logs", "args": {}, "id": "log-1"}])

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    events = await collect(auth)
    assert events[-1]["type"] == "error"
    assert not any(event["type"] in {"chunk", "done"} for event in events)
    assert "must-not-disclose-answer" not in json.dumps(events, ensure_ascii=False)


async def test_model_error_is_not_success_and_never_exposes_provider_detail(log_chat, monkeypatch):
    auth, _, _ = log_chat

    class Model:
        async def request_tools(self, messages, tools):
            raise RuntimeError("provider-url-with-secret")

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    events = await collect(auth)
    assert events[-1]["type"] == "error"
    assert "provider-url-with-secret" not in str(events)
    assert not any(event["type"] == "done" for event in events)


async def test_builtin_tool_works_without_explicit_log_query(log_chat):
    auth, captured, _ = log_chat
    events = [
        event
        async for event in service.ChatService(auth).chat_query(
            ChatQuerySchema(message="查询后台错误日志", allow_write_tools=False), structured=True
        )
    ]
    assert events[-1]["type"] == "done"
    assert captured["calls"] == 2
    assert next(event for event in events if event["type"] == "tool_started")["data"]["name"] == "query_runtime_logs"


@pytest.mark.parametrize(
    "call",
    [
        {"name": "run_shell", "args": {}, "id": "unknown"},
        {"name": "query_runtime_logs", "args": {"path": "/etc/passwd"}, "id": "path"},
        {"name": "query_runtime_logs", "args": {"minutes": 0}, "id": "range"},
        {"name": "query_runtime_logs", "args": {"minutes": True}, "id": "bool"},
    ],
)
async def test_invalid_tool_calls_never_read_logs(log_chat, monkeypatch, call):
    auth, _, _ = log_chat
    reader = AsyncMock()
    monkeypatch.setattr(agent_tools, "query_runtime_logs", reader)
    model = SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="", tool_calls=[call])))
    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=model))
    events = await collect(auth)
    assert events[-1]["type"] == "error"
    reader.assert_not_called()


async def test_continued_queries_have_unique_citation_ids(log_chat, monkeypatch):
    auth, _, _ = log_chat
    count = 0

    class Model:
        async def request_tools(self, messages, tools):
            nonlocal count
            count += 1
            if count == 5:
                return AIMessage(content="分析 [1] [4]")
            return AIMessage(content="", tool_calls=[{"name": "query_runtime_logs", "args": {}, "id": f"log-{count}"}])

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    events = await collect(auth)
    assert count == 5
    assert events[-1]["type"] == "done"
    latest_citations = [event for event in events if event["type"] == "citations"][-1]["citations"]
    assert [item["id"] for item in latest_citations] == ["1", "2", "3", "4"]


async def test_ordinary_chat_does_not_receive_log_tool(log_chat, monkeypatch):
    auth, _, sessions = log_chat
    seen_tools = []

    class Model:
        async def request_tools(self, messages, tools):
            seen_tools.append(list(tools))
            return AIMessage(content="普通回答")

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    async with sessions() as db:
        ordinary = await db.get(UserModel, 8)
        ordinary_auth = AuthSchema(
            user=ordinary,
            db=db,
            redis=auth.redis,
            session_id="ordinary-session",
            permission_map={"module_ai:chat:ws": 1},
        )
        events = [
            event
            async for event in service.ChatService(ordinary_auth).chat_query(
                ChatQuerySchema(message="排查最近 500 报错", allow_write_tools=False), structured=True
            )
        ]
    assert events[-1]["type"] == "done"
    assert len(seen_tools) == 1
    assert all(tool["function"]["name"] != "query_runtime_logs" for tool in seen_tools[0])


async def test_non_stream_chat_uses_builtin_tool(log_chat):
    auth, _, _ = log_chat
    result = await service.ChatService(auth).chat_non_stream("查询错误日志", None, allow_write_tools=False)
    assert result["function_calls"][0]["name"] == "query_runtime_logs"
    assert result["agent_run_id"]
    assert "split-secret-value" not in result["response"]


@pytest.mark.parametrize("protocol", ["openai", "openai_responses", "anthropic"])
async def test_real_provider_adapter_serializes_tool_schema_and_tool_result(monkeypatch, protocol, usage_storage):
    from anthropic import AsyncAnthropic
    from langchain_openai import ChatOpenAI

    from app.plugin.module_ai.chat import model_config_service

    requests = []
    http = httpx2 if protocol == "anthropic" else httpx

    def transport(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if len(requests) == 2:
            if protocol == "anthropic":
                result = {
                    "id": "msg-final",
                    "type": "message",
                    "role": "assistant",
                    "model": "fixture",
                    "content": [{"type": "text", "text": "分析 [1]"}],
                    "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                }
            elif protocol == "openai_responses":
                result = {
                    "id": "resp-final",
                    "object": "response",
                    "status": "completed",
                    "created_at": 0,
                    "model": "fixture",
                    "output": [
                        {
                            "type": "message",
                            "id": "msg-final",
                            "status": "completed",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "分析 [1]", "annotations": []}],
                        }
                    ],
                }
            else:
                result = {
                    "id": "chat-final",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "fixture",
                    "choices": [
                        {"index": 0, "message": {"role": "assistant", "content": "分析 [1]"}, "finish_reason": "stop"}
                    ],
                }
        elif protocol == "anthropic":
            result = {
                "id": "msg-plan",
                "type": "message",
                "role": "assistant",
                "model": "fixture",
                "content": [
                    {"type": "tool_use", "id": "call-log", "name": "query_runtime_logs", "input": {"minutes": 30}}
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            }
        elif protocol == "openai_responses":
            result = {
                "id": "resp-plan",
                "object": "response",
                "status": "completed",
                "created_at": 0,
                "model": "fixture",
                "output": [
                    {
                        "type": "function_call",
                        "id": "fc-log",
                        "call_id": "call-log",
                        "name": "query_runtime_logs",
                        "arguments": '{"minutes":30}',
                        "status": "completed",
                    }
                ],
            }
        else:
            result = {
                "id": "chat-plan",
                "object": "chat.completion",
                "created": 0,
                "model": "fixture",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call-log",
                                    "type": "function",
                                    "function": {"name": "query_runtime_logs", "arguments": '{"minutes":30}'},
                                }
                            ],
                        },
                        "finish_reason": "tool_calls",
                    }
                ],
            }
        return http.Response(200, json=result)

    async with http.AsyncClient(transport=http.MockTransport(transport)) as client:
        monkeypatch.setattr(
            model_config_service,
            "_active_config",
            model_config_service.ChatModelRuntimeConfig(
                protocol=protocol, api_key="synthetic-fixture", base_url="https://fixture.invalid", model="fixture"
            ),
        )
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=client, **kwargs))
        model = rag.LangChainChatModel()
        if protocol == "anthropic":
            model.llm._async_client = AsyncAnthropic(
                api_key="synthetic-fixture", base_url="https://fixture.invalid", http_client=client, max_retries=0
            )
        messages = [SystemMessage(content="日志助手"), HumanMessage(content="查询错误日志")]
        answer = await model.request_tools(messages, [runtime_logs.RUNTIME_LOG_TOOL])
        assert answer.tool_calls[0]["name"] == "query_runtime_logs"
        assert answer.tool_calls[0]["args"] == {"minutes": 30}
        assert "query_runtime_logs" in json.dumps(requests[0]["tools"])
        messages.extend([answer, ToolMessage(content="REDACTED-EVIDENCE-42", tool_call_id="call-log")])
        final = await model.request_tools(messages, [runtime_logs.RUNTIME_LOG_TOOL])
        assert rag.content_to_text(final.content) == "分析 [1]"
        assert not final.tool_calls
        serialized = json.dumps(requests[1])
        assert "REDACTED-EVIDENCE-42" in serialized and "call-log" in serialized
        expected_type = {
            "openai": '"role": "tool"',
            "openai_responses": '"type": "function_call_output"',
            "anthropic": '"type": "tool_result"',
        }[protocol]
        assert expected_type in serialized


def test_log_request_rejects_arbitrary_paths_and_invalid_ranges():
    for payload in [{"path": "/etc/passwd"}, {"minutes": 0}, {"levels": ["SHELL"]}, {"correlation_id": "../outside"}]:
        with pytest.raises(ValidationError):
            ChatQuerySchema(message="分析", log_query=payload)


def test_log_status_requires_login_and_is_enabled_for_superuser(ai_client, auth_headers):
    response = ai_client.get("/ai/chat/runtime-logs/status")
    assert response.status_code == 401
    response = ai_client.get("/ai/chat/runtime-logs/status", headers=auth_headers)
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["can_query"] is True
    assert data["enabled"] is True
    assert isinstance(data["can_write_tools"], bool)
