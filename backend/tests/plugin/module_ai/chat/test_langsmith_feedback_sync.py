"""离线测试 AI 对话 LangSmith run_id 落库与用户反馈异步同步。"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import langsmith
import pytest
from langsmith import Client
from langsmith.utils import LangSmithConflictError, get_env_var
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session
from app.plugin.module_ai.chat import model_config_service, service, tracing
from app.plugin.module_ai.chat.crud import ChatSessionCRUD
from app.plugin.module_ai.chat.model import ChatSessionModel
from app.plugin.module_ai.chat.public import get_saved_answer
from app.plugin.module_ai.chat.schema import ChatQuerySchema
from app.plugin.module_ai.chat.tracing import (
    LANGSMITH_FEEDBACK_KEY,
    MAX_FEEDBACK_COMMENT_CHARS,
    ai_trace,
    build_langsmith_feedback_id,
    get_current_trace_run_id,
    sanitize_feedback_comment,
    wait_for_feedback_sync_tasks,
)
from app.plugin.module_ai.quality.model import AnswerFeedbackModel
from app.plugin.module_ai.quality.schema import AnswerFeedbackSchema
from app.plugin.module_ai.quality.service import QualityService

pytest_plugins = ("ai_usage_fixtures",)


def _clear_langsmith_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(("LANGSMITH_", "LANGCHAIN_")):
            monkeypatch.delenv(key, raising=False)
    get_env_var.cache_clear()


def _enable_offline_langsmith_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_langsmith_env(monkeypatch)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_AGENT_ID", "synthetic-agent")
    monkeypatch.setenv("LANGSMITH_AGENT_ENVIRONMENT", "local")
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic-not-a-real-key")
    get_env_var.cache_clear()


def _make_offline_client(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Client, list[tuple[str, str, dict[str, Any] | None]]]:
    _enable_offline_langsmith_env(monkeypatch)
    captured: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_request(method: str, url: str, **kwargs: object) -> MagicMock:
        raw_body = kwargs.get("data") or kwargs.get("json")
        body: dict[str, Any] | None = None
        if isinstance(raw_body, (bytes, bytearray)):
            body = json.loads(raw_body.decode("utf-8"))
        elif isinstance(raw_body, str):
            body = json.loads(raw_body)
        elif isinstance(raw_body, dict):
            body = raw_body
        captured.append((method, url, body))
        response = MagicMock()
        response.status_code = 200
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


@pytest.fixture
async def isolated_auth():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(MappedBase.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        yield AuthSchema(db=db, user=SimpleNamespace(id=7, is_superuser=False, roles=[]))
    await engine.dispose()


async def test_get_current_trace_run_id_respects_tracing_flag_and_returns_root_uuid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_langsmith_env(monkeypatch)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    get_env_var.cache_clear()

    def _forbid_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("LangSmith Client must not be initialized when tracing is disabled")

    monkeypatch.setattr(tracing, "Client", _forbid_client)
    monkeypatch.setattr(langsmith, "Client", _forbid_client)
    assert get_current_trace_run_id() is None
    async with ai_trace("ai_chat_turn") as run:
        assert run is None
        assert get_current_trace_run_id() is None

    client, _ = _make_offline_client(monkeypatch)
    with langsmith.tracing_context(enabled=True, client=client):
        assert get_current_trace_run_id() is None
        async with ai_trace("ai_chat_turn", run_type="chain") as root_run:
            assert root_run is not None
            root_id = str(root_run.id)
            assert get_current_trace_run_id() == root_id
            async with ai_trace("rag_retrieve", run_type="retriever") as child_run:
                assert child_run is not None
                assert str(child_run.id) != root_id
                assert get_current_trace_run_id() == root_id


async def test_stream_and_non_stream_persist_langsmith_run_id_when_tracing_enabled(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    from langchain_core.messages import AIMessage

    from app.api.v1.module_system.user.model import UserModel
    from app.core.security import credential_fingerprint
    from app.plugin.module_ai.agent import public as agent_public
    from app.plugin.module_ai.agent import runtime as agent_runtime
    from tests.test_auth_session import FakeRedis

    client, captured = _make_offline_client(monkeypatch)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ls_on.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as db:
        db.add(
            UserModel(
                id=7,
                username="lsuser",
                name="用户",
                password="pwd",
                is_superuser=False,
                status=0,
                is_deleted=False,
            )
        )

    redis = FakeRedis()
    redis.values["user_session:ls-sess"] = json.dumps(
        {"user_id": 7, "credential_fingerprint": credential_fingerprint(7, "pwd")}
    ).encode()
    redis.exists = AsyncMock(return_value=True)

    monkeypatch.setattr(agent_runtime, "async_db_session", sessions)
    monkeypatch.setattr(agent_public, "async_db_session", sessions)
    monkeypatch.setattr(agent_runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(agent_runtime, "_build_permission_map", lambda _u: {"module_ai:chat:ws": 1})
    monkeypatch.setattr(
        agent_runtime,
        "prepare_tool_model",
        AsyncMock(return_value=SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="统一回答内容")))),
    )
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))
    monkeypatch.setattr(
        model_config_service,
        "_active_config",
        model_config_service.ChatModelRuntimeConfig(
            protocol="openai",
            base_url="https://llm.offline.invalid/v1",
            model="fixture-model",
            api_key="synthetic-llm-secret",
        ),
    )

    try:
        async with sessions() as db:
            authed = AuthSchema(
                db=db,
                user=SimpleNamespace(id=7, is_superuser=False, roles=[]),
                redis=redis,
                session_id="ls-sess",
                permission_map={"module_ai:chat:ws": 1},
            )
            chat = service.ChatService(authed)
            with langsmith.tracing_context(enabled=True, client=client):
                stream_events = [
                    event
                    async for event in chat.chat_query(
                        ChatQuerySchema(message="帮我解释角色权限", allow_write_tools=False),
                        structured=True,
                    )
                ]
                done_event = next(event for event in stream_events if event.get("type") == "done")
                stream_session_id = done_event["session_id"]
                stream_run_id = done_event["run_id"]

                non_stream_result = await chat.chat_non_stream(
                    message="再解释一下菜单权限",
                    session_id=stream_session_id,
                    allow_write_tools=False,
                )

            assert non_stream_result["session_id"] == stream_session_id

            root_posts = [
                body
                for method, _, body in captured
                if method.upper() == "POST"
                and isinstance(body, dict)
                and body.get("name") == "ai_chat_turn"
                and body.get("parent_run_id") is None
            ]
            assert len(root_posts) == 2
            stream_ls_run_id = str(root_posts[0]["id"])
            non_stream_ls_run_id = str(root_posts[1]["id"])
            assert uuid.UUID(stream_ls_run_id)
            assert uuid.UUID(non_stream_ls_run_id)
            assert stream_ls_run_id != non_stream_ls_run_id

            stored = await ChatSessionCRUD(authed).get_by_id_crud(stream_session_id)
            assert stored is not None
            assert len(stored.runs) == 2
            assert stored.runs[0]["run_id"] == stream_run_id
            assert stored.runs[0]["langsmith_run_id"] == stream_ls_run_id
            assert stored.runs[1]["langsmith_run_id"] == non_stream_ls_run_id

            saved_stream = await get_saved_answer(authed, session_id=stream_session_id, run_id=stream_run_id)
            saved_non_stream = await get_saved_answer(
                authed, session_id=stream_session_id, run_id=stored.runs[1]["run_id"]
            )
            assert saved_stream["langsmith_run_id"] == stream_ls_run_id
            assert saved_non_stream["langsmith_run_id"] == non_stream_ls_run_id
    finally:
        await engine.dispose()


async def test_stream_and_non_stream_persist_none_and_never_init_client_when_tracing_disabled(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    usage_storage: Any,
) -> None:
    from langchain_core.messages import AIMessage

    from app.api.v1.module_system.user.model import UserModel
    from app.core.security import credential_fingerprint
    from app.plugin.module_ai.agent import public as agent_public
    from app.plugin.module_ai.agent import runtime as agent_runtime
    from tests.test_auth_session import FakeRedis

    _clear_langsmith_env(monkeypatch)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    get_env_var.cache_clear()

    def _forbid_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("LangSmith Client must not be initialized when tracing is disabled")

    monkeypatch.setattr(tracing, "Client", _forbid_client)
    monkeypatch.setattr(langsmith, "Client", _forbid_client)

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'ls_off.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions.begin() as db:
        db.add(
            UserModel(
                id=7,
                username="lsuser2",
                name="用户",
                password="pwd",
                is_superuser=False,
                status=0,
                is_deleted=False,
            )
        )

    redis = FakeRedis()
    redis.values["user_session:ls-sess-off"] = json.dumps(
        {"user_id": 7, "credential_fingerprint": credential_fingerprint(7, "pwd")}
    ).encode()
    redis.exists = AsyncMock(return_value=True)

    monkeypatch.setattr(agent_runtime, "async_db_session", sessions)
    monkeypatch.setattr(agent_public, "async_db_session", sessions)
    monkeypatch.setattr(agent_runtime, "_check_token_online", AsyncMock())
    monkeypatch.setattr(agent_runtime, "_build_permission_map", lambda _u: {"module_ai:chat:ws": 1})
    monkeypatch.setattr(
        agent_runtime,
        "prepare_tool_model",
        AsyncMock(return_value=SimpleNamespace(request_tools=AsyncMock(return_value=AIMessage(content="关闭追踪回答")))),
    )
    monkeypatch.setattr(service, "load_runtime_chat_model_config", AsyncMock())
    monkeypatch.setattr(service.ChatService, "_validate_ai_config", staticmethod(AsyncMock(return_value=None)))
    monkeypatch.setattr(service, "accessible_knowledge_base_ids", AsyncMock(return_value=[]))

    try:
        async with sessions() as db:
            authed = AuthSchema(
                db=db,
                user=SimpleNamespace(id=7, is_superuser=False, roles=[]),
                redis=redis,
                session_id="ls-sess-off",
                permission_map={"module_ai:chat:ws": 1},
            )
            chat = service.ChatService(authed)
            stream_events = [
                event
                async for event in chat.chat_query(
                    ChatQuerySchema(message="普通问题一", allow_write_tools=False), structured=True
                )
            ]
            session_id = next(event for event in stream_events if event.get("type") == "done")["session_id"]
            await chat.chat_non_stream(message="普通问题二", session_id=session_id, allow_write_tools=False)

            stored = await ChatSessionCRUD(authed).get_by_id_crud(session_id)
            assert stored is not None
            assert len(stored.runs) == 2
            assert stored.runs[0]["langsmith_run_id"] is None
            assert stored.runs[1]["langsmith_run_id"] is None
    finally:
        await engine.dispose()


async def _seed_session_run(
    auth: AuthSchema,
    *,
    langsmith_run_id: str | None,
) -> tuple[str, str]:
    session_id = uuid.uuid4().hex
    run_id = uuid.uuid4().hex
    run: dict[str, Any] = {
        "run_id": run_id,
        "messages": [
            {"role": "user", "content": "系统权限如何配置？"},
            {"role": "assistant", "content": "可以在角色管理中分配菜单权限。"},
        ],
    }
    if langsmith_run_id is not None:
        run["langsmith_run_id"] = langsmith_run_id
    auth.db.add(
        ChatSessionModel(
            session_id=session_id,
            user_id=str(auth.user.id),
            runs=[run],
            session_data={},
        )
    )
    await auth.db.flush()
    return session_id, run_id


def test_sanitize_feedback_comment_redacts_secrets_pii_and_truncates() -> None:
    raw = (
        "2026-12-24 回答过时；联系 alice.dev@example.com 或 13812345678 / +86 139-0013-9000；"
        "Authorization: Bearer topsecret.token.value\n"
        "Cookie: sid=secret-cookie\n"
        "api_key=sk-1234567890abcdef lsv2_pt_secret12345678 "
        + ("补充说明" * 200)
    )
    sanitized = sanitize_feedback_comment(raw)
    assert sanitized is not None
    assert len(sanitized) <= MAX_FEEDBACK_COMMENT_CHARS
    assert sanitized.endswith("…")
    assert "2026-12-24" in sanitized
    assert "alice.dev@example.com" not in sanitized
    assert "13812345678" not in sanitized
    assert "139-0013-9000" not in sanitized
    assert "topsecret.token.value" not in sanitized
    assert "secret-cookie" not in sanitized
    assert "sk-1234567890abcdef" not in sanitized
    assert "lsv2_pt_secret12345678" not in sanitized
    assert sanitize_feedback_comment("   \n\t  ") is None
    assert sanitize_feedback_comment(None) is None


async def test_submit_feedback_calls_create_feedback_for_helpful_and_incorrect_and_handles_conflict(
    isolated_auth: AuthSchema,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_offline_langsmith_env(monkeypatch)
    ls_run_id = str(uuid.uuid4())
    session_id, run_id = await _seed_session_run(isolated_auth, langsmith_run_id=ls_run_id)

    mock_client = MagicMock()
    monkeypatch.setattr(tracing, "Client", MagicMock(return_value=mock_client))

    quality = QualityService(isolated_auth)
    helpful_saved = await quality.submit_feedback(
        AnswerFeedbackSchema(session_id=session_id, run_id=run_id, rating="helpful", comment="")
    )
    await wait_for_feedback_sync_tasks()
    assert helpful_saved["rating"] == "helpful"

    expected_feedback_id = build_langsmith_feedback_id(ls_run_id, isolated_auth.user.id)
    assert uuid.UUID(expected_feedback_id).version == 5
    assert expected_feedback_id != build_langsmith_feedback_id(ls_run_id, 999)
    assert expected_feedback_id != build_langsmith_feedback_id(str(uuid.uuid4()), isolated_auth.user.id)

    assert mock_client.create_feedback.call_count == 1
    first_kwargs = mock_client.create_feedback.call_args.kwargs
    assert first_kwargs["run_id"] == ls_run_id
    assert first_kwargs["key"] == LANGSMITH_FEEDBACK_KEY
    assert first_kwargs["score"] == 1.0
    assert first_kwargs["value"] == "helpful"
    assert first_kwargs["comment"] is None
    assert first_kwargs["feedback_id"] == expected_feedback_id
    assert first_kwargs["address"] == {"kind": "AGENT", "id": "synthetic-agent", "environment": "LOCAL"}
    assert "project_name" not in first_kwargs
    assert "session_name" not in first_kwargs
    assert "project_id" not in first_kwargs
    assert "session_id" not in first_kwargs

    # 用户改评为「反馈问题」，携带超长及含敏感字段的备注；模拟 create_feedback 冲突并验证 update_feedback 幂等回退
    mock_client.create_feedback.side_effect = LangSmithConflictError("Feedback already exists")
    long_sensitive_comment = (
        "答案引用错误，联系人 user@corp.cn 电话 13800138000 Authorization: Bearer secret123 "
        + ("详情" * 350)
    )
    incorrect_saved = await quality.submit_feedback(
        AnswerFeedbackSchema(
            session_id=session_id,
            run_id=run_id,
            rating="incorrect",
            comment=long_sensitive_comment,
        )
    )
    await wait_for_feedback_sync_tasks()
    assert incorrect_saved["rating"] == "incorrect"

    assert mock_client.create_feedback.call_count == 2
    second_kwargs = mock_client.create_feedback.call_args.kwargs
    assert second_kwargs["feedback_id"] == expected_feedback_id
    assert second_kwargs["score"] == 0.0
    assert second_kwargs["value"] == "incorrect"
    assert second_kwargs["comment"] is not None
    assert len(second_kwargs["comment"]) <= MAX_FEEDBACK_COMMENT_CHARS
    assert "user@corp.cn" not in second_kwargs["comment"]
    assert "13800138000" not in second_kwargs["comment"]
    assert "secret123" not in second_kwargs["comment"]

    mock_client.update_feedback.assert_called_once_with(
        expected_feedback_id,
        score=0.0,
        value="incorrect",
        comment=second_kwargs["comment"],
    )


async def test_submit_feedback_skips_langsmith_when_missing_run_id_or_tracing_disabled(
    isolated_auth: AuthSchema,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_client(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("LangSmith Client must not be initialized when skipped")

    monkeypatch.setattr(tracing, "Client", _forbid_client)
    quality = QualityService(isolated_auth)

    # 1. tracing 开启但回答无 langsmith_run_id
    _enable_offline_langsmith_env(monkeypatch)
    no_ls_session, no_ls_run = await _seed_session_run(isolated_auth, langsmith_run_id=None)
    await quality.submit_feedback(
        AnswerFeedbackSchema(session_id=no_ls_session, run_id=no_ls_run, rating="helpful")
    )
    await wait_for_feedback_sync_tasks()

    # 2. tracing 开启但 langsmith_run_id 非合法 UUID
    bad_ls_session, bad_ls_run = await _seed_session_run(isolated_auth, langsmith_run_id="not-a-uuid")
    await quality.submit_feedback(
        AnswerFeedbackSchema(session_id=bad_ls_session, run_id=bad_ls_run, rating="incorrect", comment="bad")
    )
    await wait_for_feedback_sync_tasks()

    # 3. 回答有合法 langsmith_run_id，但 tracing 关闭
    _clear_langsmith_env(monkeypatch)
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    get_env_var.cache_clear()
    with_ls_session, with_ls_run = await _seed_session_run(isolated_auth, langsmith_run_id=str(uuid.uuid4()))
    await quality.submit_feedback(
        AnswerFeedbackSchema(session_id=with_ls_session, run_id=with_ls_run, rating="helpful")
    )
    await wait_for_feedback_sync_tasks()


async def test_submit_feedback_logs_warning_on_langsmith_failure_and_does_not_block(
    isolated_auth: AuthSchema,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_offline_langsmith_env(monkeypatch)
    ls_run_id = str(uuid.uuid4())
    session_id, run_id = await _seed_session_run(isolated_auth, langsmith_run_id=ls_run_id)

    started = threading.Event()
    release = threading.Event()

    def slow_failing_create_feedback(**kwargs: Any) -> None:
        started.set()
        release.wait(timeout=5.0)
        raise RuntimeError("simulated LangSmith outage with synthetic-api-key")

    mock_client = MagicMock()
    mock_client.create_feedback.side_effect = slow_failing_create_feedback
    monkeypatch.setattr(tracing, "Client", MagicMock(return_value=mock_client))

    warnings: list[tuple[str, tuple[Any, ...]]] = []
    monkeypatch.setattr(tracing.logger, "warning", lambda msg, *args: warnings.append((str(msg), args)))

    quality = QualityService(isolated_auth)
    saved = await asyncio.wait_for(
        quality.submit_feedback(
            AnswerFeedbackSchema(
                session_id=session_id,
                run_id=run_id,
                rating="incorrect",
                comment="接口回答有误，敏感备注 sk-should-not-log",
            )
        ),
        timeout=1.0,
    )
    assert saved["rating"] == "incorrect"
    assert not release.is_set()

    # 释放后台阻塞并等待后台任务结束
    release.set()
    await wait_for_feedback_sync_tasks()

    assert started.is_set()
    assert len(warnings) == 1
    warning_text = warnings[0][0] + " " + " ".join(str(a) for a in warnings[0][1])
    assert ls_run_id in warning_text
    assert "RuntimeError" in warning_text
    assert "sk-should-not-log" not in warning_text
    assert "synthetic-api-key" not in warning_text

    # 本地数据库反馈仍完整保存
    row = (
        await isolated_auth.db.execute(select(AnswerFeedbackModel).where(AnswerFeedbackModel.id == saved["id"]))
    ).scalar_one()
    assert row.rating == "incorrect"


def test_feedback_http_endpoint_offline_sync_and_failure_isolation(
    ai_client: Any,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    offline_client, captured = _make_offline_client(monkeypatch)
    monkeypatch.setattr(tracing, "Client", MagicMock(return_value=offline_client))

    created = ai_client.post("/ai/chat/create", headers=auth_headers, json={"title": "LangSmith反馈联调"})
    assert created.status_code == 200
    session_id = created.json()["data"]["session_id"]
    run_id = uuid.uuid4().hex
    ls_run_id = str(uuid.uuid4())

    async def seed() -> None:
        async with async_db_session() as db:
            row = (
                await db.execute(select(ChatSessionModel).where(ChatSessionModel.session_id == session_id))
            ).scalar_one()
            row.runs = [
                {
                    "run_id": run_id,
                    "langsmith_run_id": ls_run_id,
                    "messages": [
                        {"role": "user", "content": "如何配置通知？"},
                        {"role": "assistant", "content": "可在系统管理中配置通知。"},
                    ],
                }
            ]
            await db.commit()

    ai_client.portal.call(seed)

    response = ai_client.post(
        "/ai/quality/feedback",
        headers=auth_headers,
        json={
            "session_id": session_id,
            "run_id": run_id,
            "rating": "incorrect",
            "comment": "缺少步骤，请联系 admin@example.com 13812345678",
        },
    )
    assert response.status_code == 200, response.text
    feedback_row_id = response.json()["data"]["id"]
    ai_client.portal.call(wait_for_feedback_sync_tasks)

    feedback_posts = [
        body for method, url, body in captured if method.upper() == "POST" and url.endswith("/feedback") and body
    ]
    assert len(feedback_posts) == 1
    payload = feedback_posts[0]
    assert payload["run_id"] == ls_run_id
    assert payload["key"] == LANGSMITH_FEEDBACK_KEY
    assert payload["score"] == 0.0
    assert payload["value"] == "incorrect"
    assert payload["address"] == "lrn:agents/synthetic-agent/environments/local"
    assert "project_name" not in payload
    assert "session_name" not in payload
    assert "admin@example.com" not in payload["comment"]
    assert "13812345678" not in payload["comment"]

    # 模拟 LangSmith 抛异常时，HTTP 接口仍 200 且本地 DB 更新成功
    failing_client = MagicMock()
    failing_client.create_feedback.side_effect = ConnectionError("offline")
    monkeypatch.setattr(tracing, "Client", MagicMock(return_value=failing_client))

    updated = ai_client.post(
        "/ai/quality/feedback",
        headers=auth_headers,
        json={"session_id": session_id, "run_id": run_id, "rating": "helpful", "comment": ""},
    )
    assert updated.status_code == 200, updated.text
    ai_client.portal.call(wait_for_feedback_sync_tasks)

    async def verify_db() -> None:
        async with async_db_session() as db:
            row = (
                await db.execute(select(AnswerFeedbackModel).where(AnswerFeedbackModel.id == feedback_row_id))
            ).scalar_one()
            assert row.rating == "helpful"

    ai_client.portal.call(verify_db)
