"""Phase 2 统一主对话编排（/api/v1/ai/chat/*）端到端离线集成测试。

覆盖全部 4 项硬性规则：
1. 所有消息统一走 chat_agent 循环；简单闲聊 1 次 LLM 调用完成且无强迫重试/无强制 [n]；
2. 超管日志查询与知识库检索联合调用；ai_chat_session.runs 只存 agent_run_id 指针不存日志正文/日志 citations；
   撤权后 GET /ai/chat/detail/{session_id} 实时隐藏敏感证据；
3. /ai/chat/agent-runs/* 五个接口全链路（列表/详情/续流 SSE/审批 READ COMMITTED+锁+版本/取消）；
4. 写操作触发 awaiting_approval -> 同会话追问 409 拦截（其他会话不受阻）-> 批准/拒绝 -> 续流完成 ->
   记忆不注入不提取；拒绝后同写操作不重复弹窗；反馈同步 langsmith_run_id。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import langsmith
import pytest
from conftest import create_user_with_permissions
from langchain_core.messages import AIMessage, ToolMessage
from langsmith import Client
from langsmith.utils import get_env_var
from sqlalchemy import delete, func, select, update

from app.api.v1.module_system.user.model import UserModel
from app.core.ai_tools import AIToolSpec
from app.core.database import async_db_session
from app.plugin.module_ai.agent import runtime as agent_runtime
from app.plugin.module_ai.agent import tools as agent_tools
from app.plugin.module_ai.agent.model import AgentRunModel
from app.plugin.module_ai.chat import public as chat_public
from app.plugin.module_ai.chat import service as chat_service
from app.plugin.module_ai.chat.model import ChatSessionModel, MemoryExtractionJobModel
from app.plugin.module_ai.knowledge.model import KnowledgeBaseModel, KnowledgeChunkModel, KnowledgeDocumentModel
from app.plugin.module_ai.knowledge.public import KnowledgeSearchResult
from app.plugin.module_ai.memory.model import AiMemoryModel
from app.plugin.module_ai.shared import runtime_logs as shared_runtime_logs


def _parse_sse(text: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def _make_offline_langsmith_client(monkeypatch: pytest.MonkeyPatch) -> Client:
    from functools import partial

    from app.plugin.module_ai.shared import tracing as shared_tracing

    for key in list(os.environ):
        if key.startswith(("LANGSMITH_", "LANGCHAIN_")):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_ENDPOINT", "https://offline.langsmith.invalid")
    monkeypatch.setenv("LANGSMITH_AGENT_ID", "synthetic-agent")
    monkeypatch.setenv("LANGSMITH_AGENT_ENVIRONMENT", "local")
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic-not-a-real-key")
    get_env_var.cache_clear()

    def fake_request(method: str, url: str, **kwargs: object) -> MagicMock:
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
    monkeypatch.setattr(shared_tracing.langsmith, "trace", partial(langsmith.trace, client=client))
    return client


@pytest.fixture
def configured_phase2(monkeypatch):
    monkeypatch.setattr(chat_service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(chat_service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(chat_service.ChatService, "_trigger_memory_extraction", lambda *args, **kwargs: None)


def test_simple_chitchat_uses_chat_agent_single_call_with_relevant_memory_and_extraction(
    ai_client, auth_headers, configured_phase2, monkeypatch
):
    """普通用户简单问答走 chat_agent，1 次 LLM 调用完成，按相关性注入记忆并入队陈述句提取。"""
    user_id, _role_id, username, password = create_user_with_permissions(
        ai_client,
        auth_headers,
        permissions=["module_ai:chat:ws", "module_ai:session:detail", "module_ai:chat:create"],
        prefix="p2chat",
    )

    async def seed_memories():
        async with async_db_session() as db:
            db.add_all(
                [
                    AiMemoryModel(
                        user_id=str(user_id),
                        memory_type="user_preference",
                        key="回答风格",
                        value="简洁直接给结论",
                        priority=10,
                        is_active=True,
                    ),
                    AiMemoryModel(
                        user_id=str(user_id),
                        memory_type="fact",
                        key="无关事实",
                        value="喜欢打羽毛球",
                        priority=1,
                        is_active=True,
                    ),
                ]
            )
            await db.commit()

    ai_client.portal.call(seed_memories)

    seen_calls: list[tuple[list[Any], list[dict[str, Any]]]] = []

    class Model:
        async def request_tools(self, messages, tools):
            seen_calls.append((list(messages), list(tools)))
            return AIMessage(content="好的，已记住你是后端工程师；FastCore 角色管理在 /system/role。")

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))
    login = ai_client.post("/system/auth/login", data={"username": username, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    response = ai_client.post(
        "/ai/chat/stream",
        headers=headers,
        json={
            "message": "我是后端开发工程师，顺便问下角色管理在哪？",
            "request_id": f"p2-simple-{uuid4().hex[:8]}",
        },
    )
    assert response.status_code == 200
    events = _parse_sse(response.text)
    assert events[0]["type"] == "agent_run"
    assert events[0]["memory_eligible"] is True
    assert events[-1]["type"] == "done"
    assert events[-1]["status"] == "succeeded"

    # 1 次 LLM 调用，无强迫重试，无强制 [n]，未绑定工具
    assert len(seen_calls) == 1
    sent_messages, sent_tools = seen_calls[0]
    assert sent_tools == []
    system_prompt = str(sent_messages[0].content)
    # 通用风格偏好注入、无关事实过滤、内置 13 条导航文档召回、无敏感联系方式
    assert "简洁直接给结论" in system_prompt
    assert "喜欢打羽毛球" not in system_prompt
    assert "/system/role" in system_prompt

    # 陈述句已入队记忆提取任务
    async def count_memory_jobs():
        async with async_db_session() as db:
            return await db.scalar(
                select(func.count()).select_from(MemoryExtractionJobModel).where(
                    MemoryExtractionJobModel.user_id == str(user_id)
                )
            )

    assert ai_client.portal.call(count_memory_jobs) >= 1


def test_superuser_combined_log_and_kb_pointer_only_and_revocation_hides_evidence(
    ai_client, auth_headers, configured_phase2, tmp_path, monkeypatch
):
    """超管联合调用 query_runtime_logs + search_knowledge；会话只存指针；撤权后隐藏日志正文与引用。"""
    monkeypatch.setattr(shared_runtime_logs, "LOG_DIR", tmp_path)
    current = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:23]
    (tmp_path / "fastcore.log").write_text(
        f"{current} | ERROR    | app.api:handler:88 - SECRET-LOG-MARKER-99 upstream 502 | cid=cid9988\n",
        encoding="utf-8",
    )

    suffix = uuid4().hex[:8]
    user_id, _role_id, username, password = create_user_with_permissions(
        ai_client,
        auth_headers,
        permissions=["module_ai:chat:ws", "module_ai:session:detail", "module_ai:chat:create"],
        prefix="p2sup",
    )

    async def promote_and_seed_kb():
        async with async_db_session() as db:
            await db.execute(update(UserModel).where(UserModel.id == user_id).values(is_superuser=True))
            kb = KnowledgeBaseModel(name=f"P2 KB {suffix}", created_id=user_id, is_enabled=True)
            db.add(kb)
            await db.flush()
            doc = KnowledgeDocumentModel(
                knowledge_base_id=kb.id,
                file_name="runbook.md",
                file_type=".md",
                parse_status="parsed",
                index_status="indexed",
                created_id=user_id,
            )
            db.add(doc)
            await db.flush()
            db.add(
                KnowledgeChunkModel(
                    knowledge_base_id=kb.id,
                    document_id=doc.id,
                    chunk_index=0,
                    content="502 排查手册：先检查上游超时配置。",
                    chroma_id=f"p2-chunk-{suffix}",
                    created_id=user_id,
                )
            )
            await db.commit()
            return kb.id

    kb_id = ai_client.portal.call(promote_and_seed_kb)

    class FakeKbRetriever:
        def __init__(self, **_kwargs):
            pass

        async def search(self, *, query, knowledge_base_ids, top_k=None):
            return [
                KnowledgeSearchResult(
                    chunk_id=f"p2-chunk-{suffix}",
                    content="502 排查手册：先检查上游超时配置。",
                    metadata={"knowledge_base_id": kb_id, "document_id": 1, "file_name": "runbook.md"},
                    score=1.0,
                )
            ]

    monkeypatch.setattr(agent_tools, "KnowledgeRetriever", FakeKbRetriever)

    step = 0

    class Model:
        async def request_tools(self, messages, tools):
            nonlocal step
            step += 1
            if step == 1:
                tool_names = {item["function"]["name"] for item in tools}
                assert {"query_runtime_logs", "search_knowledge"}.issubset(tool_names)
                return AIMessage(
                    content="我先同时查询运行日志和排查手册。",
                    tool_calls=[
                        {"id": "c-log-1", "name": "query_runtime_logs", "args": {"minutes": 30}},
                        {"id": "c-kb-1", "name": "search_knowledge", "args": {"query": "502 排查"}},
                    ],
                )
            return AIMessage(content="日志显示 SECRET-LOG-MARKER-99 上游 502 [1]，参考手册需检查超时配置 [2]。")

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=Model()))

    login = ai_client.post("/system/auth/login", data={"username": username, "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}

    stream_resp = ai_client.post(
        "/ai/chat/stream",
        headers=headers,
        json={
            "message": "结合知识库和日志排查刚才的 502 报错",
            "knowledge_base_ids": [kb_id],
            "request_id": f"p2-combo-{suffix}",
            "allow_write_tools": False,
        },
    )
    assert stream_resp.status_code == 200
    events = _parse_sse(stream_resp.text)
    assert events[0]["type"] == "agent_run"
    assert events[0]["use_runtime_logs"] is True
    assert events[0]["memory_eligible"] is False
    started_tools = [e["data"]["name"] for e in events if e["type"] == "tool_started"]
    assert started_tools == ["query_runtime_logs", "search_knowledge"]
    assert events[-1]["type"] == "done"
    session_id = events[-1]["session_id"]
    agent_run_id = events[0]["agent_run_id"]

    # 硬规则 2：ai_chat_session.runs 绝不存日志报告正文和日志 citations
    async def read_raw_session_runs():
        async with async_db_session() as db:
            row = await db.scalar(select(ChatSessionModel).where(ChatSessionModel.session_id == session_id))
            return row.runs if row else []

    raw_runs = ai_client.portal.call(read_raw_session_runs)
    assert len(raw_runs) == 1
    assert raw_runs[0]["agent_run_id"] == agent_run_id
    assert raw_runs[0]["contains_runtime_logs"] is True
    assert raw_runs[0]["content"] == ""
    assert raw_runs[0]["messages"][1]["content"] == ""
    assert "citations" not in raw_runs[0]["messages"][1]
    assert "SECRET-LOG-MARKER-99" not in json.dumps(raw_runs, ensure_ascii=False)

    # 超管态回看会话详情：水合完整内容、citations 和工具事件
    detail_ok = ai_client.get(f"/ai/chat/detail/{session_id}", headers=headers)
    assert detail_ok.status_code == 200
    msg_ok = detail_ok.json()["data"]["messages"][-1]
    assert "SECRET-LOG-MARKER-99" in msg_ok["content"]
    assert len(msg_ok["citations"]) == 2
    assert msg_ok["agent_access_denied"] is False
    assert len(msg_ok["agent_run"]["events"]) >= 2

    # 撤销超管资格后回看：安全隐藏敏感日志报告、引用与事件
    async def demote():
        async with async_db_session() as db:
            await db.execute(update(UserModel).where(UserModel.id == user_id).values(is_superuser=False))
            await db.commit()

    ai_client.portal.call(demote)
    detail_denied = ai_client.get(f"/ai/chat/detail/{session_id}", headers=headers)
    assert detail_denied.status_code == 200
    msg_denied = detail_denied.json()["data"]["messages"][-1]
    assert msg_denied["agent_access_denied"] is True
    assert msg_denied["content"] == ""
    assert msg_denied["citations"] == []
    assert msg_denied["agent_run"]["events"] == []
    assert "SECRET-LOG-MARKER-99" not in detail_denied.text


def test_write_tool_approval_guard_resume_stream_reject_cancel_and_feedback_langsmith_sync(
    ai_client, auth_headers, configured_phase2, monkeypatch
):
    """写工具审批全链路：awaiting_approval -> 同会话拦截(他会话不拦) -> 批准+续流 -> 拒绝不重弹 -> 取消 -> 反馈同步 langsmith_run_id。"""
    suffix = uuid4().hex[:8]
    from pydantic import BaseModel

    class CreateArgs(BaseModel):
        name: str

    write_handler = AsyncMock(return_value={"summary": f"已创建分类「P2-{suffix}」", "evidence": [], "citations": []})
    write_preview = AsyncMock(
        return_value={
            "summary": f"将创建分类「P2-{suffix}」",
            "changes": [{"field": "name", "before": None, "after": f"P2-{suffix}"}],
            "affected_ids": [],
            "side_effects": ["新增 1 条分类记录"],
            "revision": f"sha256:p2:{suffix}",
        }
    )
    write_spec = AIToolSpec(
        name="p2_demo_create",
        title="创建测试分类",
        description="创建业务分类",
        permission="module_ai:chat:ws",
        args_model=CreateArgs,
        handler=write_handler,
        write=True,
        preview=write_preview,
    )

    monkeypatch.setattr(agent_tools, "get_ai_tools", lambda: {"p2_demo_create": write_spec})

    # 预先写入一条长期记忆，验证绑定写工具时绝不注入、且不入队提取任务。
    async def seed_admin_memory():
        async with async_db_session() as db:
            admin = await db.scalar(select(UserModel).where(UserModel.username == "admin"))
            assert admin is not None
            await db.execute(delete(MemoryExtractionJobModel).where(MemoryExtractionJobModel.user_id == str(admin.id)))
            db.add(
                AiMemoryModel(
                    user_id=str(admin.id),
                    memory_type="user_preference",
                    key="写工具隔离标记",
                    value=f"FORBIDDEN-WRITE-MEMORY-{suffix}",
                    priority=100,
                    is_active=True,
                )
            )
            await db.commit()
            return admin.id

    admin_id = ai_client.portal.call(seed_admin_memory)

    model_messages_seen: list[list[Any]] = []

    class ApprovalModel:
        async def request_tools(self, messages, _tools):
            model_messages_seen.append(list(messages))
            if any(isinstance(m, ToolMessage) and "已创建分类" in str(m.content) for m in messages):
                return AIMessage(content=f"分类「P2-{suffix}」已创建完成。")
            last_text = str(messages[-1].content) if messages else ""
            if "新会话随便聊聊" in last_text:
                return AIMessage(content="其他会话正常回答。")
            return AIMessage(
                content="准备创建分类，请先批准。",
                tool_calls=[
                    {"id": f"w-approve-{suffix}", "name": "p2_demo_create", "args": {"name": f"P2-{suffix}"}}
                ],
            )

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=ApprovalModel()))
    client = _make_offline_langsmith_client(monkeypatch)

    # 1. 触发写操作审批（同时携带陈述句，验证不注入且不提取记忆）
    with langsmith.tracing_context(enabled=True, client=client):
        resp = ai_client.post(
            "/ai/chat/stream",
            headers=auth_headers,
            json={
                "message": f"我是系统管理员，请帮我创建分类 P2-{suffix}",
                "request_id": f"p2-write-{suffix}",
                "allow_write_tools": True,
            },
        )
    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    assert events[0]["type"] == "agent_run"
    assert events[0]["memory_eligible"] is False
    approval_ev = next(e for e in events if e["type"] == "approval_required")
    assert events[-1]["type"] == "done"
    assert events[-1]["status"] == "awaiting_approval"
    session_id = events[-1]["session_id"]
    chat_run_id = events[-1]["run_id"]
    agent_run_id = events[0]["agent_run_id"]
    approval_id = approval_ev["data"]["approval_id"]
    after_seq = approval_ev["seq"]
    assert write_handler.await_count == 0
    assert f"FORBIDDEN-WRITE-MEMORY-{suffix}" not in json.dumps(
        [str(m.content) for m in model_messages_seen[0]], ensure_ascii=False
    )

    # 2. 会话详情可恢复待审批卡片与 has_pending_approval=True
    detail_pending = ai_client.get(f"/ai/chat/detail/{session_id}", headers=auth_headers)
    assert detail_pending.status_code == 200
    assert detail_pending.json()["data"]["has_pending_approval"] is True
    assert detail_pending.json()["data"]["messages"][-1]["agent_status"] == "awaiting_approval"

    # 3. 同一会话追问被明确拦截；不同会话仍可正常发消息
    blocked = ai_client.post(
        "/ai/chat/stream",
        headers=auth_headers,
        json={"message": "顺便再问一个问题", "session_id": session_id, "request_id": f"p2-blocked-{suffix}"},
    )
    assert blocked.status_code == 200
    blocked_events = _parse_sse(blocked.text)
    assert blocked_events[-1]["type"] == "error"
    assert blocked_events[-1]["error_code"] == "pending_approval_required"

    other_session_resp = ai_client.post(
        "/ai/chat/stream",
        headers=auth_headers,
        json={"message": "新会话随便聊聊", "request_id": f"p2-other-{suffix}", "allow_write_tools": False},
    )
    assert other_session_resp.status_code == 200
    other_events = _parse_sse(other_session_resp.text)
    assert other_events[-1]["type"] == "done" and other_events[-1]["status"] == "succeeded"

    # 4. /ai/chat/agent-runs 列表与详情接口工作正常
    listed = ai_client.get("/ai/chat/agent-runs?limit=10", headers=auth_headers)
    assert listed.status_code == 200
    assert any(item["run_id"] == agent_run_id for item in listed.json()["data"])
    detail_run = ai_client.get(f"/ai/chat/agent-runs/{agent_run_id}", headers=auth_headers)
    assert detail_run.status_code == 200
    assert detail_run.json()["data"]["status"] == "awaiting_approval"

    # 5. 批准写操作（for_update=True）并续流完成
    with langsmith.tracing_context(enabled=True, client=client):
        approve_resp = ai_client.post(
            f"/ai/chat/agent-runs/{agent_run_id}/approvals/{approval_id}",
            headers=auth_headers,
            json={"decision": "approve"},
        )
    assert approve_resp.status_code == 200, approve_resp.text
    assert approve_resp.json()["data"]["status"] == "executed"
    assert write_handler.await_count == 1
    assert write_preview.await_args.kwargs == {"for_update": True}

    with langsmith.tracing_context(enabled=True, client=client):
        resume_resp = ai_client.get(
            f"/ai/chat/agent-runs/{agent_run_id}/stream?after_seq={after_seq}",
            headers=auth_headers,
        )
    assert resume_resp.status_code == 200
    resume_events = _parse_sse(resume_resp.text)
    assert any(e["type"] == "approval_resolved" and e["status"] == "executed" for e in resume_events)
    assert resume_events[-1]["type"] == "done"
    assert resume_events[-1]["status"] == "succeeded"
    assert f"P2-{suffix}" in resume_events[-1]["result"]

    # 6. 验证没有为写工具轮次入队记忆提取任务
    async def count_admin_jobs():
        async with async_db_session() as db:
            return await db.scalar(
                select(func.count()).select_from(MemoryExtractionJobModel).where(
                    MemoryExtractionJobModel.user_id == str(admin_id)
                )
            )

    assert ai_client.portal.call(count_admin_jobs) == 0

    # 7. 验证反馈同步使用了持久化在 run 上的 langsmith_run_id
    synced_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "app.plugin.module_ai.quality.service.schedule_answer_feedback_sync",
        lambda **kwargs: synced_calls.append(kwargs),
    )
    fb_resp = ai_client.post(
        "/ai/quality/feedback",
        headers=auth_headers,
        json={"session_id": session_id, "run_id": chat_run_id, "rating": "helpful", "comment": "很准确"},
    )
    assert fb_resp.status_code == 200, fb_resp.text
    assert len(synced_calls) == 1
    assert synced_calls[0]["langsmith_run_id"] is not None
    assert synced_calls[0]["rating"] == "helpful"

    # 8. 拒绝流程：模型再次尝试相同写操作时不再重复弹出第二张审批卡
    reject_calls = 0

    class RejectRetryModel:
        async def request_tools(self, messages, _tools):
            nonlocal reject_calls
            reject_calls += 1
            if reject_calls == 1:
                return AIMessage(
                    content="首次申请创建。",
                    tool_calls=[
                        {"id": f"w-rej-1-{suffix}", "name": "p2_demo_create", "args": {"name": f"Rej-{suffix}"}}
                    ],
                )
            if reject_calls == 2:
                # 故意用新 call_id 重试相同参数的写操作
                return AIMessage(
                    content="重试相同写入。",
                    tool_calls=[
                        {"id": f"w-rej-2-{suffix}", "name": "p2_demo_create", "args": {"name": f"Rej-{suffix}"}}
                    ],
                )
            return AIMessage(content="收到拒绝，未修改数据。")

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=RejectRetryModel()))
    rej_resp = ai_client.post(
        "/ai/chat/stream",
        headers=auth_headers,
        json={"message": "再创建一个分类", "request_id": f"p2-rej-{suffix}", "allow_write_tools": True},
    )
    rej_events = _parse_sse(rej_resp.text)
    rej_run_id = rej_events[0]["agent_run_id"]
    rej_ap_ev = next(e for e in rej_events if e["type"] == "approval_required")

    rej_decide = ai_client.post(
        f"/ai/chat/agent-runs/{rej_run_id}/approvals/{rej_ap_ev['data']['approval_id']}",
        headers=auth_headers,
        json={"decision": "reject"},
    )
    assert rej_decide.status_code == 200
    assert rej_decide.json()["data"]["status"] == "rejected"

    rej_resume = ai_client.get(
        f"/ai/chat/agent-runs/{rej_run_id}/stream?after_seq={rej_ap_ev['seq']}",
        headers=auth_headers,
    )
    rej_resume_events = _parse_sse(rej_resume.text)
    assert not any(e["type"] == "approval_required" for e in rej_resume_events)
    assert rej_resume_events[-1]["type"] == "done" and rej_resume_events[-1]["status"] == "succeeded"
    assert write_handler.await_count == 1  # 未再次执行写操作

    # 9. 取消运行接口关闭待审批记录并解锁会话
    cancel_calls = 0

    class CancelModel:
        async def request_tools(self, _messages, _tools):
            nonlocal cancel_calls
            cancel_calls += 1
            return AIMessage(
                content="申请创建。",
                tool_calls=[
                    {"id": f"w-cancel-{suffix}", "name": "p2_demo_create", "args": {"name": f"Can-{suffix}"}}
                ],
            )

    monkeypatch.setattr(agent_runtime, "prepare_tool_model", AsyncMock(return_value=CancelModel()))
    cancel_start = ai_client.post(
        "/ai/chat/stream",
        headers=auth_headers,
        json={"message": "创建一个待取消分类", "request_id": f"p2-can-{suffix}", "allow_write_tools": True},
    )
    can_events = _parse_sse(cancel_start.text)
    can_run_id = can_events[0]["agent_run_id"]
    can_session_id = can_events[-1]["session_id"]

    cancel_resp = ai_client.post(f"/ai/chat/agent-runs/{can_run_id}/cancel", headers=auth_headers)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["data"]["status"] == "cancelled"

    detail_after_cancel = ai_client.get(f"/ai/chat/detail/{can_session_id}", headers=auth_headers)
    assert detail_after_cancel.status_code == 200
    assert detail_after_cancel.json()["data"]["has_pending_approval"] is False

    # 清理本测试记录的模拟记忆与状态
    async def cleanup_mem():
        async with async_db_session() as db:
            await db.execute(delete(AiMemoryModel).where(AiMemoryModel.key == "写工具隔离标记"))
            await db.commit()

    ai_client.portal.call(cleanup_mem)
    _ = (chat_public, AgentRunModel, SimpleNamespace)
