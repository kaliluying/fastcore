from __future__ import annotations

import json
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from conftest import create_user_with_permissions
from langchain_core.messages import AIMessage

from app.core.database import async_db_session
from app.plugin.module_ai.agent import runtime as agent_runtime
from app.plugin.module_ai.agent.model import AgentRunModel
from app.plugin.module_ai.chat import service as chat_service


def _parse_sse(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def _chat_payload(**values):
    return {
        "request_id": uuid4().hex,
        "message": "检查日志 token=fixture-secret",
        "use_runtime_logs": False,
        "allow_write_tools": False,
        **values,
    }


@pytest.fixture
def configured_chat_agent(monkeypatch):
    monkeypatch.setattr(chat_service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(chat_service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(chat_service.ChatService, "_trigger_memory_extraction", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        agent_runtime,
        "prepare_tool_model",
        AsyncMock(return_value=type("M", (), {"request_tools": AsyncMock(return_value=AIMessage(content="已完成检查。"))})()),
    )


def test_legacy_agent_routes_are_removed(test_client, auth_headers):
    assert test_client.post("/ai/agent/runs", headers=auth_headers, json={"request_id": "legacy", "goal": "test"}).status_code == 404
    assert test_client.get("/ai/agent/runs", headers=auth_headers).status_code == 404
    assert test_client.get("/ai/agent/capabilities", headers=auth_headers).status_code == 404
    assert test_client.get("/ai/agent/runs/missing", headers=auth_headers).status_code == 404
    assert test_client.post("/ai/agent/runs/missing/cancel", headers=auth_headers).status_code == 404
    assert (
        test_client.post(
            "/ai/agent/runs/missing/approvals/missing", headers=auth_headers, json={"decision": "approve"}
        ).status_code
        == 404
    )


def test_submission_is_idempotent_and_rejects_reused_payload(test_client, auth_headers, configured_chat_agent):
    session_resp = test_client.post("/ai/chat/create", headers=auth_headers, json={"title": "幂等测试"})
    assert session_resp.status_code == 200, session_resp.text
    session_id = session_resp.json()["data"]["session_id"]

    data = _chat_payload(session_id=session_id)
    first = test_client.post("/ai/chat/stream", headers=auth_headers, json=data)
    assert first.status_code == 200, first.text
    first_events = _parse_sse(first.text)
    run_id = first_events[0]["agent_run_id"]

    detail = test_client.get(f"/ai/chat/agent-runs/{run_id}", headers=auth_headers)
    assert detail.status_code == 200, detail.text
    assert "fixture-secret" not in detail.json()["data"]["goal"]

    second = test_client.post("/ai/chat/stream", headers=auth_headers, json=data)
    assert second.status_code == 200, second.text
    second_events = _parse_sse(second.text)
    assert second_events[0]["agent_run_id"] == run_id

    conflict = test_client.post(
        "/ai/chat/stream",
        headers=auth_headers,
        json={**data, "message": "different"},
    )
    assert conflict.status_code == 200, conflict.text
    conflict_events = _parse_sse(conflict.text)
    assert conflict_events[-1]["type"] == "error"
    assert conflict_events[-1]["status_code"] == 409


def test_cancel_is_durable_idempotent_and_private_fields_are_not_exposed(test_client, auth_headers):
    me = test_client.get("/system/user/current/info", headers=auth_headers).json()["data"]
    run_id = uuid4().hex

    async def seed_pending_run():
        async with async_db_session() as db:
            db.add(
                AgentRunModel(
                    run_id=run_id,
                    user_id=me["id"],
                    session_id="fixture-session",
                    mode="chat_agent",
                    request_id=uuid4().hex,
                    goal="等待取消的统一对话任务",
                    knowledge_base_ids=[],
                    use_runtime_logs=False,
                    status="pending",
                )
            )
            await db.commit()

    test_client.portal.call(seed_pending_run)

    path = f"/ai/chat/agent-runs/{run_id}"
    for _ in range(2):
        cancelled = test_client.post(path + "/cancel", headers=auth_headers)
        assert cancelled.status_code == 200
        assert cancelled.json()["data"]["status"] == "cancelled"

    detail = test_client.get(path, headers=auth_headers).json()["data"]
    assert detail["last_seq"] == 1 and len(detail["events"]) == 1
    assert detail["events"][0]["type"] == "cancelled"
    assert not {"session_id", "token", "messages", "user_id", "request_id"} & detail.keys()

    delta = test_client.get(path + "?after_seq=1", headers=auth_headers).json()["data"]
    assert delta["events"] == [] and delta["last_seq"] == 1

    listed = test_client.get("/ai/chat/agent-runs", headers=auth_headers).json()["data"]
    match = next(item for item in listed if item["run_id"] == run_id)
    assert match["result"] is None and match["citations"] == []


@pytest.mark.parametrize(
    "url",
    [
        "/ai/chat/agent-runs?limit=0",
        "/ai/chat/agent-runs?limit=51",
        "/ai/chat/agent-runs/missing?after_seq=-1",
        "/ai/chat/agent-runs/missing/stream?after_seq=-1",
    ],
)
def test_agent_run_query_input_boundary(test_client, auth_headers, url):
    response = test_client.get(url, headers=auth_headers)
    assert response.status_code == 422, response.text


def test_unavailable_sources_and_authentication(test_client, auth_headers, configured_chat_agent):
    assert test_client.get("/ai/chat/agent-runs").status_code == 401
    assert test_client.get("/ai/chat/agent-runs/missing").status_code == 401
    assert test_client.get("/ai/chat/agent-runs/missing/stream").status_code == 401
    assert test_client.post("/ai/chat/agent-runs/missing/cancel").status_code == 401
    assert (
        test_client.post("/ai/chat/agent-runs/missing/approvals/missing", json={"decision": "approve"}).status_code
        == 401
    )

    denied_kb = test_client.post(
        "/ai/chat/stream",
        headers=auth_headers,
        json=_chat_payload(knowledge_base_ids=[2147483647]),
    )
    assert denied_kb.status_code == 200
    events = _parse_sse(denied_kb.text)
    assert events[-1]["type"] == "error"
    assert events[-1]["status_code"] == 403

    assert test_client.get("/ai/chat/agent-runs/missing", headers=auth_headers).status_code == 404
    assert test_client.post("/ai/chat/agent-runs/missing/cancel", headers=auth_headers).status_code == 404


def test_approval_endpoint_validates_owner_and_decision(test_client, auth_headers):
    me = test_client.get("/system/user/current/info", headers=auth_headers).json()["data"]
    run_id = uuid4().hex

    async def seed_run():
        async with async_db_session() as db:
            db.add(
                AgentRunModel(
                    run_id=run_id,
                    user_id=me["id"],
                    session_id="fixture-session",
                    mode="chat_agent",
                    request_id=uuid4().hex,
                    goal="审批边界验证",
                    knowledge_base_ids=[],
                    use_runtime_logs=False,
                    status="pending",
                )
            )
            await db.commit()

    test_client.portal.call(seed_run)

    missing = test_client.post(
        f"/ai/chat/agent-runs/{run_id}/approvals/missing", headers=auth_headers, json={"decision": "approve"}
    )
    assert missing.status_code == 404
    invalid = test_client.post(
        f"/ai/chat/agent-runs/{run_id}/approvals/missing", headers=auth_headers, json={"decision": "maybe"}
    )
    assert invalid.status_code == 422
    assert (
        test_client.post(
            "/ai/chat/agent-runs/missing/approvals/missing", headers=auth_headers, json={"decision": "approve"}
        ).status_code
        == 404
    )

    # 非任务创建者无法读取、审批或取消他人任务
    _uid, _rid, other_user, other_pwd = create_user_with_permissions(
        test_client, auth_headers, permissions=["module_ai:chat:ws"], prefix="agentiso"
    )
    other_login = test_client.post("/system/auth/login", data={"username": other_user, "password": other_pwd})
    other_headers = {"Authorization": f"Bearer {other_login.json()['data']['access_token']}"}
    assert test_client.get(f"/ai/chat/agent-runs/{run_id}", headers=other_headers).status_code == 404
    assert (
        test_client.post(
            f"/ai/chat/agent-runs/{run_id}/approvals/missing", headers=other_headers, json={"decision": "approve"}
        ).status_code
        == 404
    )
    assert test_client.post(f"/ai/chat/agent-runs/{run_id}/cancel", headers=other_headers).status_code == 404

    test_client.post(f"/ai/chat/agent-runs/{run_id}/cancel", headers=auth_headers)
