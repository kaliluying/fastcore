from unittest.mock import AsyncMock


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
        return {"response": "fixture-private-log-content"}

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
