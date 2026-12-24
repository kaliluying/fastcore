"""离线测试 AI 对话 LangSmith Trace 树结构与无破坏性调用优化。"""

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
from app.core.security import credential_fingerprint
from app.plugin.module_ai.chat import memory_worker, model_config_service, public, rag, runtime_logs, service
from app.plugin.module_ai.chat.crud import ChatSessionCRUD
from app.plugin.module_ai.chat.model import ChatSessionModel
from app.plugin.module_ai.chat.model import MemoryExtractionJobModel as Job
from app.plugin.module_ai.chat.rag import RagChatChain, RagDocument, RagPromptBuilder
from app.plugin.module_ai.chat.schema import ChatQuerySchema, ChatSessionCreateSchema
from app.plugin.module_ai.chat.service import has_runtime_log_intent, should_trigger_log_routing
from app.plugin.module_ai.chat.tracing import ai_trace, build_llm_runnable_config, sanitize_trace_metadata
from app.plugin.module_ai.memory.extractor import MemoryExtractor, has_extractable_user_statement
from app.plugin.module_ai.memory.model import AiMemoryModel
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


async def test_ordinary_superuser_stream_chat_skips_log_routing_and_produces_clean_rag_trace_tree(
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    client, captured = _make_offline_langsmith_client(monkeypatch)
    llm_requests: list[dict[str, Any]] = []

    def llm_transport(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        llm_requests.append(payload)
        assert payload.get("stream") is True, "Ordinary question must skip non-stream log_tool_routing Call 1"
        body = (
            "data: "
            + json.dumps(
                {
                    "id": "chat-stream-1",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [{"index": 0, "delta": {"role": "assistant", "content": "这是"}, "finish_reason": None}],
                },
                ensure_ascii=False,
            )
            + "\n\n"
            + "data: "
            + json.dumps(
                {
                    "id": "chat-stream-1",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [{"index": 0, "delta": {"content": "完整回答"}, "finish_reason": "stop"}],
                },
                ensure_ascii=False,
            )
            + "\n\n"
            + "data: "
            + json.dumps(
                {
                    "id": "chat-stream-1",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [],
                    "usage": {"prompt_tokens": 120, "completion_tokens": 10, "total_tokens": 130},
                }
            )
            + "\n\n"
            + "data: [DONE]\n\n"
        )
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode("utf-8"))

    user = SimpleNamespace(id=7, is_superuser=True, password="fixture-password", name="测试管理员")
    redis = FakeRedis()
    redis.values["user_session:trace-session"] = json.dumps(
        {
            "user_id": user.id,
            "credential_fingerprint": credential_fingerprint(user.id, user.password),
        }
    ).encode()
    redis.exists = AsyncMock(return_value=True)
    auth = SimpleNamespace(
        user=user,
        session_id="trace-session",
        db=SimpleNamespace(scalar=AsyncMock(return_value=7), rollback=AsyncMock()),
        redis=redis,
    )

    load_cfg = AsyncMock()
    validate_cfg = AsyncMock(return_value=None)
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", load_cfg)
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(validate_cfg))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)

    config = model_config_service.ChatModelRuntimeConfig(
        protocol="openai",
        base_url="https://llm.offline.invalid/v1",
        model="fixture-model",
        api_key="synthetic-llm-secret",
    )

    class FakeRetriever:
        async def retrieve(self, **kwargs: Any) -> list[RagDocument]:
            return [RagDocument(content="角色管理位于 /system/role", metadata={"source": "system-menu"})]

    async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
        chat_model = rag.LangChainChatModel(config)
        monkeypatch.setattr(rag, "get_cached_chat_model", lambda: chat_model)
        monkeypatch.setattr(
            service,
            "create_rag_chain",
            lambda db=None, auth=None: RagChatChain(
                retriever=FakeRetriever(),
                prompt_builder=RagPromptBuilder(),
                chat_model=chat_model,
                db=None,
                user_id="7",
            ),
        )
        with langsmith.tracing_context(enabled=True, client=client):
            events = [
                event
                async for event in service.ChatService(auth).chat_query(
                    ChatQuerySchema(message="角色管理页面在哪里？", session_id="sess-chat-1"),
                    structured=True,
                )
            ]

    assert len(llm_requests) == 1
    assert not any(event.get("type") == "stage" and event.get("stage") == "routing" for event in events)
    assert any(event["type"] == "chunk" and event["content"] == "这是" for event in events)
    assert events[-1]["type"] == "done"
    assert load_cfg.await_count == 1
    assert validate_cfg.await_count == 1

    posts = _assert_agent_address_payloads(captured)
    roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
    assert len(roots) == 1
    root = roots[0]
    assert root["name"] == "ai_chat_turn"
    assert root["run_type"] == "chain"
    assert {"ai_chat", "stream", "no_kb"}.issubset(set(root.get("tags") or []))
    root_meta = (root.get("extra") or {}).get("metadata") or {}
    assert root_meta["session_id"] == "sess-chat-1"
    assert root_meta["mode"] == "stream"
    assert root_meta["use_kb"] is False
    assert root_meta["stream"] is True
    assert root_meta["log_routing_triggered"] is False

    trace_id = root["trace_id"]
    for _, _, body in captured:
        assert body["trace_id"] == trace_id

    assert "log_analysis" not in posts
    assert "log_tool_routing" not in posts
    for expected_name in ("rag_retrieve", "rag_prompt_build", "rag_answer_stream"):
        assert expected_name in posts, f"Missing expected span: {expected_name}; got {sorted(posts)}"

    assert posts["rag_retrieve"]["parent_run_id"] == root["id"]
    assert posts["rag_retrieve"]["run_type"] == "retriever"
    assert posts["rag_prompt_build"]["parent_run_id"] == root["id"]
    assert posts["rag_prompt_build"]["run_type"] == "prompt"
    assert posts["rag_answer_stream"]["parent_run_id"] == root["id"]
    assert posts["rag_answer_stream"]["run_type"] == "llm"
    assert {"rag", "llm", "stream"}.issubset(set(posts["rag_answer_stream"].get("tags") or []))


async def test_stream_chat_produces_single_parent_trace_tree_and_skips_duplicate_config_check(
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    client, captured = _make_offline_langsmith_client(monkeypatch)

    def llm_transport(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload.get("stream"):
            body = (
                "data: "
                + json.dumps(
                    {
                        "id": "chat-stream-1",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": "fixture-model",
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "这是"}, "finish_reason": None}],
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
                + "data: "
                + json.dumps(
                    {
                        "id": "chat-stream-1",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": "fixture-model",
                        "choices": [{"index": 0, "delta": {"content": "完整回答"}, "finish_reason": "stop"}],
                    },
                    ensure_ascii=False,
                )
                + "\n\n"
                + "data: "
                + json.dumps(
                    {
                        "id": "chat-stream-1",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": "fixture-model",
                        "choices": [],
                        "usage": {"prompt_tokens": 120, "completion_tokens": 10, "total_tokens": 130},
                    }
                )
                + "\n\n"
                + "data: [DONE]\n\n"
            )
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body.encode("utf-8"))
        return httpx.Response(
            200,
            json={
                "id": "chat-route-1",
                "object": "chat.completion",
                "created": 0,
                "model": "fixture-model",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "NO_LOG_TOOL"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 4, "total_tokens": 84},
            },
        )

    user = SimpleNamespace(id=7, is_superuser=True, password="fixture-password", name="测试管理员")
    redis = FakeRedis()
    redis.values["user_session:trace-session"] = json.dumps(
        {
            "user_id": user.id,
            "credential_fingerprint": credential_fingerprint(user.id, user.password),
        }
    ).encode()
    redis.exists = AsyncMock(return_value=True)
    auth = SimpleNamespace(
        user=user,
        session_id="trace-session",
        db=SimpleNamespace(scalar=AsyncMock(return_value=7), rollback=AsyncMock()),
        redis=redis,
    )

    load_cfg = AsyncMock()
    validate_cfg = AsyncMock(return_value=None)
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", load_cfg)
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(validate_cfg))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)

    config = model_config_service.ChatModelRuntimeConfig(
        protocol="openai",
        base_url="https://llm.offline.invalid/v1",
        model="fixture-model",
        api_key="synthetic-llm-secret",
    )

    class FakeRetriever:
        async def retrieve(self, **kwargs: Any) -> list[RagDocument]:
            return [RagDocument(content="502 通常由上游超时导致", metadata={"source": "system-guide"})]

    async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
        chat_model = rag.LangChainChatModel(config)
        monkeypatch.setattr(rag, "get_cached_chat_model", lambda: chat_model)
        monkeypatch.setattr(
            service,
            "create_rag_chain",
            lambda db=None, auth=None: RagChatChain(
                retriever=FakeRetriever(),
                prompt_builder=RagPromptBuilder(),
                chat_model=chat_model,
                db=None,
                user_id="7",
            ),
        )
        with langsmith.tracing_context(enabled=True, client=client):
            events = [
                event
                async for event in service.ChatService(auth).chat_query(
                    ChatQuerySchema(message="帮我解释一下 502 报错一般怎么排查？", session_id="sess-chat-1"),
                    structured=True,
                )
            ]

    assert any(event["type"] == "chunk" and event["content"] == "这是" for event in events)
    assert events[-1]["type"] == "done"
    # 日志路由回落到 RAG 时不再重复查询配置或重复执行 DNS 校验
    assert load_cfg.await_count == 1
    assert validate_cfg.await_count == 1

    posts = _assert_agent_address_payloads(captured)
    roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
    assert len(roots) == 1
    root = roots[0]
    assert root["name"] == "ai_chat_turn"
    assert root["run_type"] == "chain"
    assert {"ai_chat", "stream", "no_kb"}.issubset(set(root.get("tags") or []))
    root_meta = (root.get("extra") or {}).get("metadata") or {}
    assert root_meta["session_id"] == "sess-chat-1"
    assert root_meta["mode"] == "stream"
    assert root_meta["use_kb"] is False
    assert root_meta["stream"] is True
    assert root_meta["log_routing_triggered"] is True

    trace_id = root["trace_id"]
    for _, _, body in captured:
        assert body["trace_id"] == trace_id

    for expected_name in ("log_analysis", "log_tool_routing", "rag_retrieve", "rag_prompt_build", "rag_answer_stream"):
        assert expected_name in posts, f"Missing expected span: {expected_name}; got {sorted(posts)}"

    assert posts["log_analysis"]["parent_run_id"] == root["id"]
    assert posts["log_tool_routing"]["parent_run_id"] == posts["log_analysis"]["id"]
    assert posts["log_tool_routing"]["run_type"] == "llm"
    assert {"log_routing", "llm"}.issubset(set(posts["log_tool_routing"].get("tags") or []))

    assert posts["rag_retrieve"]["parent_run_id"] == root["id"]
    assert posts["rag_retrieve"]["run_type"] == "retriever"
    assert posts["rag_prompt_build"]["parent_run_id"] == root["id"]
    assert posts["rag_prompt_build"]["run_type"] == "prompt"
    assert posts["rag_answer_stream"]["parent_run_id"] == root["id"]
    assert posts["rag_answer_stream"]["run_type"] == "llm"
    assert {"rag", "llm", "stream"}.issubset(set(posts["rag_answer_stream"].get("tags") or []))


async def test_log_tool_turn_creates_single_trace_tree_with_tool_and_analysis_spans(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    usage_storage: Any,
) -> None:
    client, captured = _make_offline_langsmith_client(monkeypatch)
    monkeypatch.setattr(runtime_logs, "LOG_DIR", tmp_path)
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
            return httpx.Response(
                200,
                json={
                    "id": "chat-route",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "fixture-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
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
            )
        return httpx.Response(
            200,
            json={
                "id": "chat-answer",
                "object": "chat.completion",
                "created": 0,
                "model": "fixture-model",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "检测到上游超时 [1]。"}, "finish_reason": "stop"}
                ],
            },
        )

    user = SimpleNamespace(id=7, is_superuser=True, password="fixture-password")
    redis = FakeRedis()
    redis.values["user_session:log-trace-session"] = json.dumps(
        {
            "user_id": user.id,
            "credential_fingerprint": credential_fingerprint(user.id, user.password),
        }
    ).encode()
    redis.exists = AsyncMock(return_value=True)
    auth = SimpleNamespace(
        user=user,
        session_id="log-trace-session",
        db=SimpleNamespace(scalar=AsyncMock(return_value=7), rollback=AsyncMock()),
        redis=redis,
    )
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))

    config = model_config_service.ChatModelRuntimeConfig(
        protocol="openai",
        base_url="https://llm.offline.invalid/v1",
        model="fixture-model",
        api_key="synthetic-llm-secret",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(llm_transport)) as http_client:
        monkeypatch.setattr(rag, "ChatOpenAI", lambda **kwargs: ChatOpenAI(http_async_client=http_client, **kwargs))
        chat_model = rag.LangChainChatModel(config)
        monkeypatch.setattr(rag, "get_cached_chat_model", lambda: chat_model)
        with langsmith.tracing_context(enabled=True, client=client):
            events = [
                event
                async for event in service.ChatService(auth).chat_query(
                    ChatQuerySchema(message="查询最近报错日志", log_query={}),
                    structured=True,
                )
            ]

    assert events[-1]["type"] == "done"
    posts = _assert_agent_address_payloads(captured)
    roots = [body for method, _, body in captured if method.upper() == "POST" and body.get("parent_run_id") is None]
    assert len(roots) == 1
    assert roots[0]["name"] == "ai_chat_turn"
    assert ((roots[0].get("extra") or {}).get("metadata") or {}).get("log_routing_triggered") is True
    for name in ("log_analysis", "log_tool_routing", "query_runtime_logs", "log_analysis_answer"):
        assert name in posts
    assert posts["query_runtime_logs"]["run_type"] == "tool"
    assert posts["query_runtime_logs"]["parent_run_id"] == posts["log_analysis"]["id"]
    assert posts["log_analysis_answer"]["run_type"] == "llm"
    assert posts["log_analysis_answer"]["parent_run_id"] == posts["log_analysis"]["id"]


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
        # 1. 普通提问不入队记忆提取任务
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

        # 2. 即便数据库里已有非陈述旧任务，worker 也会安全跳过模型调用并清理任务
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

        # 3. 含用户直接陈述的消息正常入队、执行并在 LangSmith 下生成独立命名 Trace 树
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
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        # 普通问答与英文子串防误命中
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
        # 运行日志与故障排查意图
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
        # 显式 log_query / log_context_id 始终放行给 _stream_log_analysis 校验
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
        # 非超管或无 session_id 不自动触发
        (
            {"is_superuser": False, "has_session_id": True, "message": "查一下刚才的 500 报错"},
            False,
        ),
        (
            {"is_superuser": True, "has_session_id": False, "message": "查一下刚才的 500 报错"},
            False,
        ),
        # 选知识库或带附件时即使命中故障关键词也跳过 Call 1
        (
            {
                "is_superuser": True,
                "has_session_id": True,
                "message": "查一下刚才的 500 报错日志",
                "has_knowledge_bases": True,
            },
            False,
        ),
        (
            {
                "is_superuser": True,
                "has_session_id": True,
                "message": "帮我看附件里的 500 报错日志",
                "has_files": True,
            },
            False,
        ),
        # 纯文本超管按关键词决定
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


def _make_routing_gate_auth(*, is_superuser: bool = True, session_id: str | None = "gate-session") -> Any:
    user = SimpleNamespace(id=7, is_superuser=is_superuser, password="fixture-password")
    redis = FakeRedis()
    if session_id:
        redis.values[f"user_session:{session_id}"] = json.dumps(
            {
                "user_id": user.id,
                "credential_fingerprint": credential_fingerprint(user.id, user.password),
            }
        ).encode()
    redis.exists = AsyncMock(return_value=True)
    return SimpleNamespace(
        user=user,
        session_id=session_id,
        db=SimpleNamespace(scalar=AsyncMock(return_value=7), rollback=AsyncMock()),
        redis=redis,
    )


@pytest.mark.parametrize(
    "query_kwargs",
    [
        {"message": "你是谁"},
        {"message": "帮我写一段快排"},
        {"message": "怎么登录系统"},
        {"message": "查看 catalog"},
        {"message": "查一下刚才的 500 报错日志", "knowledge_base_ids": [1]},
        {"message": "看看后端日志和 500 报错", "files": [{"name": "err.log", "content": "500 error"}]},
    ],
)
async def test_chat_service_skips_call1_for_ordinary_kb_and_file_queries(
    monkeypatch: pytest.MonkeyPatch,
    query_kwargs: dict[str, Any],
    usage_storage: Any,
) -> None:
    auth = _make_routing_gate_auth(is_superuser=True)
    planner = AsyncMock(side_effect=AssertionError("Call 1 log_tool_routing must be skipped"))
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=auth.user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(
        service, "accessible_knowledge_base_ids", AsyncMock(return_value=query_kwargs.get("knowledge_base_ids", []))
    )
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)
    monkeypatch.setattr(rag, "get_cached_chat_model", lambda: SimpleNamespace(request_tools=planner))

    class StubChain:
        async def astream(self, **kwargs: Any):
            yield "普通回答"

        async def ainvoke(self, **kwargs: Any) -> str:
            return "普通回答"

    monkeypatch.setattr(service, "create_rag_chain", lambda **kwargs: StubChain())

    events = [
        event
        async for event in service.ChatService(auth).chat_query(ChatQuerySchema(**query_kwargs), structured=True)
    ]
    assert events[-1]["type"] == "done"
    assert not any(event.get("type") == "stage" and event.get("stage") == "routing" for event in events)
    planner.assert_not_awaited()

    if "files" not in query_kwargs:
        result = await service.ChatService(auth).chat_non_stream(
            query_kwargs["message"],
            None,
            knowledge_base_ids=query_kwargs.get("knowledge_base_ids"),
        )
        assert result["response"] == "普通回答"
        planner.assert_not_awaited()


@pytest.mark.parametrize(
    "message",
    [
        "查一下刚才的 500 报错",
        "看看后端日志",
        "接口超时 cid=abc12345",
        "最近有什么 Exception",
    ],
)
async def test_chat_service_triggers_call1_for_superuser_plain_text_log_queries(
    monkeypatch: pytest.MonkeyPatch,
    message: str,
    usage_storage: Any,
) -> None:
    auth = _make_routing_gate_auth(is_superuser=True)
    planner = AsyncMock(return_value=AIMessage(content="NO_LOG_TOOL"))
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=auth.user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)
    monkeypatch.setattr(rag, "get_cached_chat_model", lambda: SimpleNamespace(request_tools=planner))

    class StubChain:
        async def astream(self, **kwargs: Any):
            yield "回答"

        async def ainvoke(self, **kwargs: Any) -> str:
            return "回答"

    monkeypatch.setattr(service, "create_rag_chain", lambda **kwargs: StubChain())

    events = [
        event
        async for event in service.ChatService(auth).chat_query(ChatQuerySchema(message=message), structured=True)
    ]
    assert any(event.get("type") == "stage" and event.get("stage") == "routing" for event in events)
    assert events[-1]["type"] == "done"
    assert planner.await_count == 1

    result = await service.ChatService(auth).chat_non_stream(message, None)
    assert result["response"] == "回答"
    assert planner.await_count == 2


async def test_chat_service_explicit_log_query_and_context_still_enter_log_analysis(
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    auth = _make_routing_gate_auth(is_superuser=True)
    token = await service.log_query_contexts.put(
        auth.redis, (auth.user.id, auth.session_id), runtime_logs.RuntimeLogQuerySchema()
    )
    planner = AsyncMock(
        side_effect=[
            AIMessage(content="", tool_calls=[{"name": "query_runtime_logs", "args": {}, "id": "call-1"}]),
            AIMessage(content="日志分析结果 [1]"),
            AIMessage(content="", tool_calls=[{"name": "query_runtime_logs", "args": {}, "id": "call-2"}]),
            AIMessage(content="追问分析结果 [1]"),
        ]
    )
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=auth.user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(rag, "get_cached_chat_model", lambda: SimpleNamespace(request_tools=planner))
    monkeypatch.setattr(
        service,
        "query_runtime_logs",
        AsyncMock(return_value={"entries": [], "matched_count": 0, "notice": "empty", "truncated": False}),
    )

    # 即使消息本身是普通文案，只要显式传 log_query 或 log_context_id 仍照常进入日志分析
    explicit_query_events = [
        event
        async for event in service.ChatService(auth).chat_query(
            ChatQuerySchema(message="你好", log_query={}),
            structured=True,
        )
    ]
    assert explicit_query_events[-1]["type"] == "done"
    assert explicit_query_events[-1].get("log_context_id")

    explicit_context_events = [
        event
        async for event in service.ChatService(auth).chat_query(
            ChatQuerySchema(message="缩小到15分钟", log_context_id=token),
            structured=True,
        )
    ]
    assert explicit_context_events[-1]["type"] == "done"
    assert planner.await_count == 4


async def test_chat_service_non_superuser_never_triggers_call1_even_with_log_keywords(
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    auth = _make_routing_gate_auth(is_superuser=False)
    planner = AsyncMock(side_effect=AssertionError("Non-superuser must never trigger Call 1"))
    monkeypatch.setattr(public, "_load_authenticated_user", AsyncMock(return_value=auth.user))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)
    monkeypatch.setattr(rag, "get_cached_chat_model", lambda: SimpleNamespace(request_tools=planner))

    class StubChain:
        async def astream(self, **kwargs: Any):
            yield "普通用户回答"

        async def ainvoke(self, **kwargs: Any) -> str:
            return "普通用户回答"

    monkeypatch.setattr(service, "create_rag_chain", lambda **kwargs: StubChain())

    events = [
        event
        async for event in service.ChatService(auth).chat_query(
            ChatQuerySchema(message="查一下刚才的 500 报错日志"),
            structured=True,
        )
    ]
    assert events[-1]["type"] == "done"
    result = await service.ChatService(auth).chat_non_stream("查一下刚才的 500 报错日志", None)
    assert result["response"] == "普通用户回答"
    planner.assert_not_awaited()
