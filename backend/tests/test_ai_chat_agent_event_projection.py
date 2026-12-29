"""行为特征：首流与续流共享事件投影字段/顺序，同时保留两路原有差异。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.core.base_schema import AuthSchema
from app.plugin.module_ai.agent import public as agent_public
from app.plugin.module_ai.chat import service
from app.plugin.module_ai.chat.schema import ChatQuerySchema


def _auth():
    return AuthSchema.model_construct(user=SimpleNamespace(id=1, is_superuser=False), session_id="projection-session")


def _patch_initial_dependencies(monkeypatch, raw_events):
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())

    class _EmptyRetriever:
        async def retrieve(self, **kwargs):
            return []

    monkeypatch.setattr(service, "KeywordKnowledgeRetriever", _EmptyRetriever)
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)

    async def fake_stream(auth, **kwargs):
        for event in raw_events:
            yield event

    monkeypatch.setattr(agent_public, "create_and_stream_chat_agent", fake_stream)


async def _collect_initial(monkeypatch, raw_events, *, structured=True, files=None):
    _patch_initial_dependencies(monkeypatch, raw_events)
    query = ChatQuerySchema(message="hello", request_id="req-1", files=files)
    return [event async for event in service.ChatService(_auth()).chat_query(query, structured=structured)]


async def _collect_resume(monkeypatch, raw_events, *, after_seq=0):
    monkeypatch.setattr(service.ChatService, "_should_persist_session", lambda self: False)

    async def fake_stream(auth, run_id, *, after_seq=0):
        for event in raw_events:
            yield event

    monkeypatch.setattr(agent_public, "stream_agent_events", fake_stream)
    return [event async for event in service.ChatService(_auth()).stream_agent_run("run-1", after_seq=after_seq)]


async def test_initial_and_resume_project_same_tool_citation_and_stage_fields(monkeypatch):
    tool_citation = {"id": "1", "title": "doc.md", "snippet": "evidence"}
    shared_raw = [
        {"type": "started", "seq": 1, "created_at": "t1"},
        {"type": "model_call", "seq": 2, "created_at": "t2"},
        {
            "type": "tool_started",
            "seq": 3,
            "created_at": "t3",
            "message": "开始检索",
            "data": {"name": "search_knowledge", "arguments": {"query": "x"}},
        },
        {
            "type": "tool_completed",
            "seq": 4,
            "created_at": "t4",
            "message": "检索完成",
            "data": {"name": "search_knowledge", "citations": [tool_citation]},
        },
        {"type": "analysis", "seq": 5, "created_at": "t5", "message": "分析", "data": {"text": "note"}},
        {"type": "model_call", "seq": 6, "created_at": "t6"},
        {"type": "chunk", "content": "answer ", "model_call": 2},
        {"type": "chunk", "content": "done", "model_call": 2},
        {
            "type": "succeeded",
            "seq": 7,
            "created_at": "t7",
            "result": "answer done",
            "citations": [tool_citation],
            "chat_session_id": "sess-1",
            "chat_run_id": "run-1",
            "use_runtime_logs": False,
        },
    ]
    run_created = {
        "type": "run_created",
        "agent_run_id": "run-1",
        "run_id": "run-1",
        "status": "pending",
        "mode": "chat_agent",
        "has_log_tool": False,
        "has_write_tools": False,
        "memory_eligible": True,
    }

    initial = await _collect_initial(monkeypatch, [run_created, *shared_raw], structured=True)
    resume = await _collect_resume(monkeypatch, shared_raw)

    # 共享事件字段与顺序完全相同：阶段、工具、引用、分析、分块。
    assert initial[2:12] == resume[1:11]
    assert initial[0]["type"] == "agent_run" and initial[0]["agent_run_id"] == "run-1"
    assert initial[0]["use_runtime_logs"] is False and initial[0]["memory_eligible"] is True
    # 保留差异：首流 started 显示 preparing，续流统一 analyzing。
    assert initial[1] == {"type": "stage", "stage": "preparing"}
    assert resume[0] == {"type": "stage", "stage": "analyzing"}
    # 保留差异：续流终态总是再发一次 citations，首流已发送相同引用时不重复。
    assert initial[11] == {"type": "chunk", "content": "done", "agent_run_id": "run-1", "model_call": 2}
    assert initial[12]["type"] == "done"
    assert resume[11] == {"type": "citations", "citations": [tool_citation]}
    assert resume[12]["type"] == "done"
    assert initial[12]["result"] == resume[12]["result"] == "answer done"
    assert initial[12]["citations"] == resume[12]["citations"] == [tool_citation]
    assert initial[12]["last_seq"] == resume[12]["last_seq"] == 7
    assert initial[12]["status"] == resume[12]["status"] == "succeeded"


async def test_approval_and_terminal_events_preserve_shared_fields_and_path_differences(monkeypatch):
    approval_data = {"approval_id": "ap-1", "tool": "p2_demo_create"}
    run_created = {
        "type": "run_created",
        "agent_run_id": "run-1",
        "run_id": "run-1",
        "status": "pending",
        "mode": "chat_agent",
        "has_log_tool": False,
        "has_write_tools": True,
        "memory_eligible": False,
    }

    initial_approval = await _collect_initial(
        monkeypatch,
        [
            run_created,
            {"type": "started", "seq": 1, "created_at": "t1"},
            {
                "type": "tool_started",
                "seq": 2,
                "created_at": "t2",
                "message": "执行写工具",
                "data": {"name": "p2_demo_create", "arguments": {}},
            },
            {
                "type": "approval_required",
                "seq": 3,
                "created_at": "t3",
                "message": "需要批准写操作",
                "data": approval_data,
            },
        ],
        structured=True,
    )
    resume_approval = await _collect_resume(
        monkeypatch,
        [
            {"type": "started", "seq": 1, "created_at": "t1"},
            {
                "type": "approval_required",
                "seq": 3,
                "created_at": "t3",
                "message": "需要批准写操作",
                "data": approval_data,
                "chat_session_id": "sess-9",
                "chat_run_id": "chat-9",
            },
        ],
    )
    initial_required = initial_approval[-2]
    resume_required = resume_approval[-2]
    assert initial_required == resume_required == {
        "type": "approval_required",
        "agent_run_id": "run-1",
        "seq": 3,
        "created_at": "t3",
        "message": "需要批准写操作",
        "data": approval_data,
    }
    assert initial_approval[-1]["type"] == "done" and initial_approval[-1]["status"] == "awaiting_approval"
    assert initial_approval[-1]["last_seq"] == 3
    assert resume_approval[-1]["type"] == "done" and resume_approval[-1]["status"] == "awaiting_approval"
    assert resume_approval[-1]["session_id"] == "sess-9" and resume_approval[-1]["run_id"] == "chat-9"

    resume_approved = await _collect_resume(
        monkeypatch,
        [
            {"type": "approval_approved", "seq": 2, "created_at": "t2", "message": "已批准", "data": approval_data},
            {"type": "approval_executed", "seq": 3, "created_at": "t3", "message": "已执行", "data": approval_data},
            {
                "type": "succeeded",
                "seq": 4,
                "created_at": "t4",
                "result": "完成",
                "citations": [],
                "chat_session_id": "sess-9",
                "chat_run_id": "chat-9",
                "use_runtime_logs": False,
            },
        ],
    )
    assert resume_approved[0]["type"] == "approval_resolved" and resume_approved[0]["status"] == "approved"
    assert resume_approved[0]["event_type"] == "approval_approved"
    assert resume_approved[0]["agent_run_id"] == "run-1" and resume_approved[0]["seq"] == 2
    assert resume_approved[1]["status"] == "executed" and resume_approved[1]["event_type"] == "approval_executed"
    assert resume_approved[-1]["type"] == "done" and resume_approved[-1]["status"] == "succeeded"

    failed_raw = {
        "type": "failed",
        "seq": 2,
        "error": "处理请求失败",
        "data": {"error_code": "agent_timeout", "retry_after": 5, "status_code": 504, "code": 10404},
    }
    initial_failed = (await _collect_initial(monkeypatch, [run_created, failed_raw], structured=True))[-1]
    resume_failed = (await _collect_resume(monkeypatch, [failed_raw]))[-1]
    assert initial_failed == {
        "type": "error",
        "message": "处理请求失败",
        "agent_run_id": "run-1",
        "status": "failed",
        "error_code": "agent_timeout",
        "retry_after": 5,
        "status_code": 504,
        "code": 10404,
    }
    assert resume_failed == {
        "type": "error",
        "agent_run_id": "run-1",
        "status": "failed",
        "message": "处理请求失败",
        "error_code": "agent_timeout",
        "retry_after": 5,
    }

    cancelled_raw = {"type": "cancelled", "seq": 2, "message": "已取消"}
    assert (await _collect_initial(monkeypatch, [run_created, cancelled_raw], structured=True))[-1] == {
        "type": "cancelled",
        "agent_run_id": "run-1",
        "status": "cancelled",
        "message": "已取消",
    }
    assert (await _collect_resume(monkeypatch, [cancelled_raw]))[-1] == {
        "type": "cancelled",
        "agent_run_id": "run-1",
        "status": "cancelled",
        "message": "已取消",
    }


async def test_initial_plain_shapes_and_attachment_log_policy_are_preserved(monkeypatch):
    run_created = {
        "type": "run_created",
        "agent_run_id": "run-1",
        "run_id": "run-1",
        "status": "pending",
        "mode": "chat_agent",
        "has_log_tool": False,
        "has_write_tools": False,
        "memory_eligible": True,
    }
    plain_events = await _collect_initial(
        monkeypatch,
        [
            run_created,
            {"type": "started", "seq": 1},
            {"type": "tool_started", "seq": 2, "data": {"name": "search_knowledge"}},
            {"type": "chunk", "content": "a", "model_call": 1},
            {"type": "chunk", "content": "b", "model_call": 1},
            {"type": "succeeded", "seq": 3, "result": "a", "citations": []},
        ],
        structured=False,
    )
    assert plain_events == ["a", "b"]
    plain_failed = await _collect_initial(
        monkeypatch, [run_created, {"type": "failed", "seq": 1, "message": "失败"}], structured=False
    )
    assert plain_failed == ["失败"]

    attachment = {"name": "policy.md", "content": "attachment policy approved"}
    attachment_citation = {"id": "1", "title": "policy.md", "snippet": "attachment policy approved"}
    files = [attachment]
    attachment_events = await _collect_initial(
        monkeypatch,
        [
            run_created,
            {"type": "started", "seq": 1},
            {"type": "succeeded", "seq": 2, "result": "ok", "citations": []},
        ],
        structured=True,
        files=files,
    )
    assert attachment_events[0]["type"] == "agent_run"
    assert attachment_events[0]["use_runtime_logs"] is False
    assert attachment_events[0]["memory_eligible"] is True
    assert attachment_events[1] == {"type": "citations", "citations": [attachment_citation]}
    assert attachment_events[2] == {"type": "stage", "stage": "preparing"}
    assert attachment_events[3] == {"type": "chunk", "content": "ok", "agent_run_id": "run-1"}
    assert attachment_events[-1]["type"] == "done"
    assert attachment_events[-1]["citations"] == [attachment_citation]

    log_events = await _collect_initial(
        monkeypatch,
        [
            {**run_created, "has_log_tool": True, "memory_eligible": False},
            {"type": "started", "seq": 1},
            {"type": "tool_started", "seq": 2, "data": {"name": "query_runtime_logs"}},
            {"type": "succeeded", "seq": 3, "result": "ok", "citations": []},
        ],
        structured=True,
        files=files,
    )
    assert log_events[0]["use_runtime_logs"] is True
    assert log_events[0]["memory_eligible"] is False
    assert all(event["type"] != "citations" for event in log_events)
    assert log_events[2] == {"type": "stage", "stage": "querying_logs"}
    assert log_events[-1]["type"] == "done"
    assert log_events[-1]["citations"] == []
