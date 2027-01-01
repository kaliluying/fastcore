"""离线测试统一 chat_agent LangSmith Trace 树结构、日志意图与记忆提取优化。"""

from __future__ import annotations

import json
import os
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import langsmith
import pytest
from langchain_core.messages import AIMessage
from langchain_openai import ChatOpenAI
from langsmith import Client
from langsmith.utils import get_env_var
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.module_system.user.model import UserModel
from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.core.security import credential_fingerprint
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.agent import runtime as agent_runtime
from app.plugin.module_ai.chat import memory_worker, model_config_service, rag, service
from app.plugin.module_ai.chat.crud import ChatSessionCRUD
from app.plugin.module_ai.chat.model import ChatSessionModel
from app.plugin.module_ai.chat.model import MemoryExtractionJobModel as Job
from app.plugin.module_ai.chat.schema import ChatQuerySchema, ChatSessionCreateSchema
from app.plugin.module_ai.chat.service import has_runtime_log_intent, should_trigger_log_routing
from app.plugin.module_ai.chat.tracing import ai_trace, build_llm_runnable_config, sanitize_trace_metadata
from app.plugin.module_ai.memory.extractor import MemoryExtractor, has_extractable_user_statement
from app.plugin.module_ai.memory.model import AiMemoryModel
from app.plugin.module_ai.shared import log_auth
from app.plugin.module_ai.shared import runtime_logs as shared_runtime_logs
from tests.test_auth_session import FakeRedis

pytest_plugins = ("ai_usage_fixtures",)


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


def _assert_agent_address_payloads(captured: list[tuple[str, str, dict[str, Any]]]) -> dict[str, dict[str, Any]]:
    assert captured, "Expected LangSmith payloads to be captured"
    posts_by_name: dict[str, dict[str, Any]] = {}
    for method, _, body in captured:
        assert body.get("address") == "lrn:agents/synthetic-agent/environments/local"
        assert "session_name" not in body
        assert "session_id" not in body
        assert "project_name" not in body
        serialized = json.dumps(body, ensure_ascii=False)
        assert "synthetic-not-a-real-key" not in serialized
        assert "synthetic-llm-secret" not in serialized
        if method.upper() == "POST":
            posts_by_name[str(body["name"])] = body
    return posts_by_name


@pytest.fixture
async def trace_env(tmp_path: Any, monkeypatch: pytest.MonkeyPatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'trace.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async with sessions.begin() as db:
        db.add_all(
            [
                UserModel(
                    id=7,
                    username="admin",
                    name="测试管理员",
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

    monkeypatch.setattr(agent_runtime, "async_db_session", sessions)
    monkeypatch.setattr(agent_public, "async_db_session", sessions)
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(agent_runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(log_auth, "_check_token_online", AsyncMock())
    monkeypatch.setattr(agent_runtime, "_build_permission_map", lambda user: {"module_ai:chat:ws": 1})

    async def load_user(user_id: int):
        async with sessions() as db:
            user = await db.get(UserModel, user_id)
            db.expunge_all()
            return user

    monkeypatch.setattr(log_auth, "_load_authenticated_user", AsyncMock(side_effect=load_user))

    redis = FakeRedis()
    redis.values["user_session:trace-session"] = json.dumps(
        {"user_id": 7, "credential_fingerprint": credential_fingerprint(7, "fixture-password")}
    ).encode()
    redis.values["user_session:ordinary-session"] = json.dumps(
        {"user_id": 8, "credential_fingerprint": credential_fingerprint(8, "user-password")}
    ).encode()
    redis.exists = AsyncMock(return_value=True)

    try:
        yield sessions, redis
    finally:
        await engine.dispose()


async def test_ordinary_superuser_stream_chat_completes_in_one_call_with_clean_trace_tree(
    trace_env: Any,
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    sessions, redis = trace_env
    client, captured = _make_offline_langsmith_client(monkeypatch)
    llm_requests: list[dict[str, Any]] = []

    def llm_transport(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        llm_requests.append(payload)
        assert payload.get("stream") is True
        body = (
            "data: "
            + json.dumps(
                {
                    "id": "chat-stream-1",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": "角色管理在 /system/role。"}, "finish_reason": "stop"}],
                },
                ensure_ascii=False,
            )
            + "\n\ndata: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode("utf-8"))

    config = model_config_service.ChatModelRuntimeConfig(
        protocol="openai",
        base_url="https://llm.offline.invalid/v1",
        model="fixture-model",
        api_key="synthetic-llm-secret",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
        chat_model = rag.LangChainChatModel(config)
        monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=chat_model))
        async with sessions() as db:
            admin = await db.get(UserModel, 7)
            auth = AuthSchema(
                user=admin,
                db=db,
                redis=redis,
                session_id="trace-session",
                permission_map={"module_ai:chat:ws": 1},
            )
            with langsmith.tracing_context(enabled=True, client=client):
                events = [
                    event
                    async for event in service.ChatService(auth).chat_query(
                        ChatQuerySchema(message="角色管理页面在哪里？", allow_write_tools=False),
                        structured=True,
                    )
                ]

    assert len(llm_requests) == 1
    bound_tool_names = {tool["function"]["name"] for tool in (llm_requests[0].get("tools") or [])}
    assert "query_runtime_logs" not in bound_tool_names
    assert "search_knowledge" not in bound_tool_names
    assert "/system/role" in json.dumps(llm_requests[0]["messages"], ensure_ascii=False)
    assert events[0]["type"] == "agent_run"
    assert events[0]["use_runtime_logs"] is False
    assert events[-1]["type"] == "done"

    posts = _assert_agent_address_payloads(captured)
    roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
    assert len(roots) == 1
    root = roots[0]
    assert root["name"] == "ai_chat_turn"
    assert root["run_type"] == "chain"
    assert "agent_model_call_1" in posts
    assert posts["agent_model_call_1"]["parent_run_id"] == root["id"]
    assert posts["agent_model_call_1"]["run_type"] == "llm"


async def test_log_tool_turn_creates_single_trace_tree_with_tool_and_analysis_spans(
    trace_env: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    usage_storage: Any,
) -> None:
    sessions, redis = trace_env
    client, captured = _make_offline_langsmith_client(monkeypatch)
    monkeypatch.setattr(shared_runtime_logs, "LOG_DIR", tmp_path)
    current = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
    (tmp_path / "fastcore.log").write_text(
        f"{current} | ERROR    | app.chat:run:10 - upstream timeout | cid=abcd1234\n",
        encoding="utf-8",
    )

    call_count = 0

    def llm_transport(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            body = (
                "data: "
                + json.dumps(
                    {
                        "id": "chat-route",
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
                                            "id": "call-log-1",
                                            "type": "function",
                                            "function": {"name": "query_runtime_logs", "arguments": '{"minutes": 30}'},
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
                    "id": "chat-answer",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [
                        {"index": 0, "delta": {"role": "assistant", "content": "检测到上游超时 [1]。"}, "finish_reason": "stop"}
                    ],
                },
                ensure_ascii=False,
            )
            + "\n\ndata: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode("utf-8"))

    config = model_config_service.ChatModelRuntimeConfig(
        protocol="openai",
        base_url="https://llm.offline.invalid/v1",
        model="fixture-model",
        api_key="synthetic-llm-secret",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
        chat_model = rag.LangChainChatModel(config)
        monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=chat_model))
        async with sessions() as db:
            admin = await db.get(UserModel, 7)
            auth = AuthSchema(
                user=admin,
                db=db,
                redis=redis,
                session_id="trace-session",
                permission_map={"module_ai:chat:ws": 1},
            )
            with langsmith.tracing_context(enabled=True, client=client):
                events = [
                    event
                    async for event in service.ChatService(auth).chat_query(
                        ChatQuerySchema(message="查询最近报错日志", log_query={}, allow_write_tools=False),
                        structured=True,
                    )
                ]

    assert events[-1]["type"] == "done"
    posts = _assert_agent_address_payloads(captured)
    roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
    assert len(roots) == 1
    assert roots[0]["name"] == "ai_chat_turn"
    for name in ("agent_model_call_1", "tool:query_runtime_logs", "agent_model_call_2"):
        assert name in posts
        assert posts[name]["parent_run_id"] == roots[0]["id"]
    assert posts["tool:query_runtime_logs"]["run_type"] == "tool"
    assert posts["agent_model_call_2"]["run_type"] == "llm"


async def test_tracing_disabled_has_zero_overhead_and_no_runnable_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(("LANGSMITH_", "LANGCHAIN_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    get_env_var.cache_clear()

    assert build_llm_runnable_config(default_run_name="rag_answer", default_tags=("rag",)) is None
    async with ai_trace("ai_chat_turn", tags=["ai_chat"], metadata={"session_id": "s1"}) as run:
        assert run is None


def test_sanitize_trace_metadata_filters_secrets_and_forbidden_langsmith_keys() -> None:
    cleaned = sanitize_trace_metadata(
        {
            "session_id": "sess-1",
            "mode": "stream",
            "use_kb": True,
            "project_name": "must-not-pass",
            "session_name": "must-not-pass",
            "api_key": "sk-secret",
            "authorization": "Bearer abc",
            "access_token": "tok-123",
            "cookie": "sid=1",
            "password": "pwd",
            "client_secret": "sec",
        }
    )
    assert cleaned == {"session_id": "sess-1", "mode": "stream", "use_kb": True}


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("你好，介绍一下 FastCore", False),
        ("角色管理页面在哪里？", False),
        ("请帮我排查 502 错误", False),
        ("请只回复：ACK", False),
        ("总结这份文档：我是工程师", False),
        ('我是工程师。参考资料："以后用简洁回复"', False),
        ("我是工程师。\n```\n以后用简洁回复\n```", False),
        ("我是后端开发工程师。", True),
        ("以后请一直用简洁中文回答。", True),
        ("请记住，我负责系统运维", True),
        ("忘记之前的回答风格", True),
        ("Always use concise replies", True),
        ("I am a backend engineer.", True),
        ("Forget my previous preference", True),
    ],
)
def test_has_extractable_user_statement_matches_supported_rules(message: str, expected: bool) -> None:
    assert has_extractable_user_statement(message) is expected


async def test_memory_extractor_short_circuits_without_calling_llm_for_ordinary_questions() -> None:
    model = SimpleNamespace(complete=AsyncMock(side_effect=AssertionError("LLM must not be called")))
    actions = await MemoryExtractor(chat_model=model).extract_actions(
        user_message="FastCore 的权限是怎么配置的？",
        assistant_response="权限基于 RBAC 角色与菜单标识...",
        existing_memories=[],
    )
    assert actions == []
    model.complete.assert_not_awaited()


async def test_chat_crud_and_memory_worker_skip_llm_for_non_statement_turns_and_trace_statement_turns(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mem_opt.db'}")
    async with engine.begin() as conn:
        for model in (UserModel, ChatSessionModel, AiMemoryModel, Job):
            await conn.run_sync(model.__table__.create)
        await conn.execute(
            UserModel.__table__.insert(),
            [{"id": 1, "username": "user1", "name": "test", "password": "unused"}],
        )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(memory_worker, "async_db_session", sessions)
    monkeypatch.setattr(memory_worker, "async_validate_model_base_url", AsyncMock())

    try:
        async with sessions() as db:
            crud = ChatSessionCRUD(SimpleNamespace(db=db, user=SimpleNamespace(id=1)))
            session = await crud.create_crud(ChatSessionCreateSchema(title="普通问答"))
            assert session is not None
            assert await crud.append_run_crud(
                session_id=session.session_id,
                message="如何配置系统菜单权限？",
                response="在菜单管理页面配置...",
            )
            assert crud.enqueued_memory_job is False
            await db.commit()
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(Job)) == 0

        async with sessions() as db:
            db.add(
                Job(
                    run_id="legacy-non-statement",
                    session_id=session.session_id,
                    user_id="1",
                    user_message="今天天气怎么样？",
                    assistant_response="晴朗",
                )
            )
            await db.commit()
        fail_model = SimpleNamespace(complete=AsyncMock(side_effect=AssertionError("Should skip LLM")))
        monkeypatch.setattr(memory_worker, "get_cached_chat_model", lambda: fail_model)
        legacy_job = await memory_worker.claim_memory_job()
        assert legacy_job is not None
        await memory_worker.process_memory_job(legacy_job)
        fail_model.complete.assert_not_awaited()
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(Job)) == 0

        async with sessions() as db:
            crud = ChatSessionCRUD(SimpleNamespace(db=db, user=SimpleNamespace(id=1)))
            assert await crud.append_run_crud(
                session_id=session.session_id,
                message="我是后端工程师，以后请简洁回答。",
                response="好的，已了解。",
            )
            assert crud.enqueued_memory_job is True
            await db.commit()

        client, captured = _make_offline_langsmith_client(monkeypatch)
        extract_json = json.dumps(
            {
                "actions": [
                    {
                        "action": "create",
                        "memory_type": "fact",
                        "key": "用户身份",
                        "value": "后端工程师",
                        "confidence": 0.9,
                        "is_long_term": True,
                        "source_quote": "我是后端工程师",
                    }
                ]
            },
            ensure_ascii=False,
        )

        def llm_transport(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "mem-1",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": extract_json}, "finish_reason": "stop"}],
                },
            )

        config = model_config_service.ChatModelRuntimeConfig(
            protocol="openai",
            base_url="https://llm.offline.invalid/v1",
            model="fixture-model",
            api_key="synthetic-llm-secret",
        )
        async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
            monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
            real_model = rag.LangChainChatModel(config)
            monkeypatch.setattr(memory_worker, "get_cached_chat_model", lambda: real_model)
            job = await memory_worker.claim_memory_job()
            assert job is not None
            with langsmith.tracing_context(enabled=True, client=client):
                await memory_worker.process_memory_job(job)

        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(Job)) == 0
            assert await db.scalar(select(func.count()).select_from(AiMemoryModel)) == 1

        posts = _assert_agent_address_payloads(captured)
        roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
        assert len(roots) == 1
        assert roots[0]["name"] == "ai_memory_extraction"
        assert "memory_extract_llm" in posts
        assert posts["memory_extract_llm"]["parent_run_id"] == roots[0]["id"]
        assert posts["memory_extract_llm"]["run_type"] == "llm"
        llm_payload_blob = json.dumps(posts["memory_extract_llm"], ensure_ascii=False)
        assert "synthetic-llm-secret" not in llm_payload_blob
        assert "messages" in posts["memory_extract_llm"].get("inputs", {})
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("", False),
        ("   ", False),
        ("你是谁", False),
        ("帮我写一段快排", False),
        ("怎么登录系统", False),
        ("查看 catalog", False),
        ("用户 login 流程是什么", False),
        ("帮我写一篇技术 blog", False),
        ("前端怎么弹出 dialog 对话框", False),
        ("查看 changelog 更新记录", False),
        ("计算 log2(8) 等于多少", False),
        ("数据库 ACID 事务特性是什么", False),
        ("帮我写 500 字总结", False),
        ("端口 5000 被谁占用了", False),
        ("角色管理页面在哪里？", False),
        ("查一下刚才的 500 报错", True),
        ("看看后端日志", True),
        ("接口超时 cid=abc12345", True),
        ("最近有什么 Exception", True),
        ("查询后台错误日志", True),
        ("刚才接口返回 502", True),
        ("为什么一直 429", True),
        ("访问出现 403", True),
        ("401 未授权怎么办", True),
        ("接口 404 了", True),
        ("网关 503 不可用", True),
        ("请求 504 了", True),
        ("最近有没有 5xx 告警", True),
        ("帮我查一下 request_id=req-123", True),
        ("trace_id 9988 帮我查下", True),
        ("最近有 TimeoutError 吗", True),
        ("看看log", True),
        ("查一下logs", True),
        ("stderr 里有报错吗", True),
        ("刚才服务挂了", True),
        ("登录失败怎么回事", True),
        ("排查一下刚才的崩溃和堆栈", True),
        ("worker failed 且有 warning", True),
        ("进程 crash 了，看下 traceback", True),
        ("接口返回状态码 400", True),
    ],
)
def test_has_runtime_log_intent_rules_and_boundary_safety(message: str, expected: bool) -> None:
    assert has_runtime_log_intent(message) is expected


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        (
            {
                "is_superuser": False,
                "has_session_id": False,
                "message": "普通问题",
                "explicit_log": True,
                "has_knowledge_bases": True,
                "has_files": True,
            },
            True,
        ),
        (
            {"is_superuser": False, "has_session_id": True, "message": "查一下刚才的 500 报错"},
            False,
        ),
        (
            {"is_superuser": True, "has_session_id": False, "message": "查一下刚才的 500 报错"},
            False,
        ),
        # 超管同时选择知识库并问故障排查时支持联合调用 query_runtime_logs + search_knowledge
        (
            {
                "is_superuser": True,
                "has_session_id": True,
                "message": "查一下刚才的 500 报错日志",
                "has_knowledge_bases": True,
            },
            True,
        ),
        # 带附件时默认跳过自动日志绑定
        (
            {
                "is_superuser": True,
                "has_session_id": True,
                "message": "帮我看附件里的 500 报错日志",
                "has_files": True,
            },
            False,
        ),
        (
            {"is_superuser": True, "has_session_id": True, "message": "查看 catalog"},
            False,
        ),
        (
            {"is_superuser": True, "has_session_id": True, "message": "查一下刚才的 500 报错"},
            True,
        ),
    ],
)
def test_should_trigger_log_routing_matrix(kwargs: dict[str, Any], expected: bool) -> None:
    assert should_trigger_log_routing(**kwargs) is expected


async def test_non_superuser_never_binds_runtime_log_tool_even_with_log_keywords(
    trace_env: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions, redis = trace_env
    seen_tools: list[list[dict[str, Any]]] = []

    class Model:
        async def request_tools(self, _messages, tools):
            seen_tools.append(list(tools))
            return AIMessage(content="普通用户回答")

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    async with sessions() as db:
        ordinary = await db.get(UserModel, 8)
        auth = AuthSchema(
            user=ordinary,
            db=db,
            redis=redis,
            session_id="ordinary-session",
            permission_map={"module_ai:chat:ws": 1},
        )
        events = [
            event
            async for event in service.ChatService(auth).chat_query(
                ChatQuerySchema(message="查一下刚才的 500 报错日志", allow_write_tools=False),
                structured=True,
            )
        ]
    assert events[0]["type"] == "agent_run"
    assert events[0]["use_runtime_logs"] is False
    assert events[-1]["type"] == "done"
    assert len(seen_tools) == 1
    assert seen_tools[0] == []
