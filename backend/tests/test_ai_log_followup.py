from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from sqlalchemy import update

from app.api.v1.module_system.user.model import UserModel
from app.core.exceptions import CustomException
from app.plugin.module_ai.agent import runtime as agent_runtime
from app.plugin.module_ai.agent import tools as agent_tools
from app.plugin.module_ai.chat import log_context, service
from app.plugin.module_ai.chat.runtime_logs import RuntimeLogQuerySchema
from app.plugin.module_ai.chat.schema import ChatQuerySchema
from tests.test_ai_log_analysis import log_chat as log_chat_fixture

log_chat = log_chat_fixture


async def test_context_is_shared_private_expiring_and_filters_only():
    from tests.test_auth_session import FakeRedis

    redis = FakeRedis()
    first_worker = log_context.LogQueryContexts(ttl=10)
    other_worker = log_context.LogQueryContexts(ttl=10)
    owner = (7, "session-a")
    query = RuntimeLogQuerySchema(keyword="timeout")
    token = await first_worker.put(redis, owner, query)
    query.keyword = "changed"
    assert (await other_worker.get(redis, token, owner)).keyword == "timeout"
    assert list(redis.expires.values()) == [10]
    for foreign in [(8, "session-a"), (7, "session-b")]:
        with pytest.raises(CustomException) as exc:
            await other_worker.get(redis, token, foreign)
        assert exc.value.data["error_code"] == "log_context_expired"
    (await other_worker.get(redis, token, owner)).levels.clear()
    assert (await first_worker.get(redis, token, owner)).levels
    redis.values.clear()  # Simulate Redis TTL expiry.
    with pytest.raises(CustomException):
        await other_worker.get(redis, token, owner)


async def collect(auth, *, message="缩小到15分钟", **kwargs):
    return [
        event
        async for event in service.ChatService(auth).chat_query(
            ChatQuerySchema(message=message, allow_write_tools=False, **kwargs), structured=True
        )
    ]


async def test_followup_uses_only_previous_filters_and_reads_fresh_logs(log_chat, monkeypatch):
    auth, _, _ = log_chat
    owner = (auth.user.id, auth.session_id)
    token = await service.log_query_contexts.put(
        auth.redis, owner, RuntimeLogQuerySchema(minutes=60, keyword="LOG-ACCEPTANCE-42", correlation_id="abcd1234")
    )
    initial_messages = []

    class Model:
        async def request_tools(self, messages, tools):
            if isinstance(messages[-1], ToolMessage):
                assert "[REDACTED]" in messages[-1].content
                return AIMessage(content="本轮证据 [1]")
            initial_messages.extend(messages)
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "query_runtime_logs",
                        "id": "followup",
                        "args": {"minutes": 15, "keyword": "LOG-ACCEPTANCE-42", "correlation_id": "abcd1234"},
                    }
                ],
            )

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    events = await collect(auth, log_context_id=token)
    assert events[-1]["type"] == "done"
    assert "fixture-secret" not in str(initial_messages)
    assert "retrieval failed" not in str(initial_messages)
    assert "非日志证据" in str(initial_messages[-1].content)
    completed = next(event for event in events if event["type"] == "tool_completed")
    assert completed["data"]["returned_count"] == 1


@pytest.mark.parametrize("scenario", ["foreign-user", "foreign-session", "expired", "revoked"])
async def test_invalid_followup_never_routes_or_reads(log_chat, monkeypatch, scenario):
    auth, captured, sessions = log_chat
    token = await service.log_query_contexts.put(auth.redis, (auth.user.id, auth.session_id), RuntimeLogQuerySchema())
    if scenario == "foreign-user":
        async with sessions() as db:
            other_user = await db.get(UserModel, 8)
            db.expunge_all()
        auth = auth.model_copy(update={"user": other_user})
    elif scenario == "foreign-session":
        auth = auth.model_copy(update={"session_id": "other-session"})
    elif scenario == "expired":
        auth.redis.values.clear()
    elif scenario == "revoked":
        async with sessions.begin() as db:
            await db.execute(update(UserModel).where(UserModel.id == 7).values(is_superuser=False))
    reader = AsyncMock()
    monkeypatch.setattr(agent_tools, "query_runtime_logs", reader)
    events = await collect(auth, log_context_id=token)
    assert events[-1]["type"] == "error"
    assert captured["calls"] == 0
    reader.assert_not_called()


async def test_ai_http_audit_retains_metadata_not_content(monkeypatch):
    import httpx
    from fastapi import APIRouter, FastAPI

    from app.core import router_class
    from app.plugin.module_ai.chat.controller import ChatRouter

    actual_route = next(route for route in ChatRouter.routes if route.name == "ai_chat_controller")
    assert actual_route.openapi_extra["x-audit-payload"] is False
    monkeypatch.setattr(router_class.settings, "OPERATION_LOG_RECORD", True)
    monkeypatch.setattr(router_class.settings, "OPERATION_RECORD_METHOD", ["POST"])
    writer = AsyncMock()
    monkeypatch.setattr(router_class, "_write_operation_log_async", writer)
    router = APIRouter(route_class=router_class.OperationLogRoute)

    @router.post("/test", openapi_extra={"x-audit-payload": False})
    async def respond(body: dict):
        return {"response": "fixture-private-log-content", "log_context_id": "private-context-id"}

    application = FastAPI()
    application.include_router(router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=application), base_url="http://test") as client:
        response = await client.post("/test", json={"message": "fixture-private-query"})
    assert response.status_code == 200
    assert writer.await_count == 1
    record = writer.await_args.args[0]
    assert record["request_path"] == "/test"
    assert record["request_payload"] == '{"omitted": true}'
    assert record["response_json"] == '{"omitted": true}'
    assert "private" not in str(record)
