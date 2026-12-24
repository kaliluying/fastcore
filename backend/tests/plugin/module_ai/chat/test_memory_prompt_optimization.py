"""离线测试长期记忆按相关性筛选注入与记忆提取 Prompt 精简。"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import langsmith
import pytest
from langsmith import Client
from langsmith.utils import get_env_var
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.plugin.module_ai.chat.rag import (
    MAX_MEMORY_CHARS,
    RagChatChain,
    RagDocument,
    RagPromptBuilder,
    select_relevant_memories,
)
from app.plugin.module_ai.memory.extractor import (
    _EXTRACT_SYSTEM_PROMPT,
    AUTO_MEMORY_KEYS,
    MemoryExtractor,
    _build_extract_prompt,
    _parse_extract_result,
)
from app.plugin.module_ai.memory.model import AiMemoryModel
from app.plugin.module_ai.memory.schema import MemoryCreateSchema
from app.plugin.module_ai.memory.service import MemoryService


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


@pytest.fixture
async def memory_db(tmp_path: Any):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'mem_filter.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(AiMemoryModel.__table__.create)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield sessions
    finally:
        await engine.dispose()


def test_select_relevant_memories_filters_unrelated_facts_and_keeps_kb_matches() -> None:
    candidates = [
        {
            "id": 1,
            "memory_type": "fact",
            "key": "角色管理",
            "value": "角色管理页面用于配置角色和权限，路由路径是 /system/role",
            "priority": 80,
        },
        {
            "id": 2,
            "memory_type": "fact",
            "key": "菜单管理",
            "value": "菜单管理页面用于维护菜单和按钮权限，路由路径是 /system/menu",
            "priority": 75,
        },
        {
            "id": 3,
            "memory_type": "fact",
            "key": "个人中心备注",
            "value": "测试管理员账号，平时在个人中心维护备注",
            "priority": 70,
        },
        {
            "id": 4,
            "memory_type": "fact",
            "key": "项目背景",
            "value": "团队技术文档统一维护在研发知识库，优先通过知识库检索文档",
            "priority": 50,
        },
    ]

    selected = select_relevant_memories("如何使用知识库查找文档？", candidates)
    selected_ids = [item["id"] for item in selected]

    assert selected_ids == [4]


def test_select_relevant_memories_blocks_weak_token_only_false_positives() -> None:
    candidates = [
        {
            "id": 1,
            "memory_type": "fact",
            "key": "角色管理",
            "value": "角色管理页面路径是 /system/role",
            "priority": 90,
        },
        {
            "id": 2,
            "memory_type": "fact",
            "key": "菜单管理",
            "value": "菜单管理页面用于查找和维护 /system/menu",
            "priority": 85,
        },
        {
            "id": 3,
            "memory_type": "fact",
            "key": "知识库规范",
            "value": "知识库按产品线分类管理",
            "priority": 40,
        },
    ]

    # “管理”与“查找”是高频泛化词，问题已含具体词“知识库”时不应拉入角色管理/菜单管理
    selected = select_relevant_memories("如何管理知识库并查找资料？", candidates)
    assert [item["id"] for item in selected] == [3]


def test_select_relevant_memories_recalls_universal_preferences_and_global_rules_across_topics() -> None:
    candidates = [
        {
            "id": 1,
            "memory_type": "fact",
            "key": "角色管理",
            "value": "角色管理路由是 /system/role",
            "priority": 90,
        },
        {
            "id": 2,
            "memory_type": "user_preference",
            "key": "回答风格",
            "value": "以后回答尽量简短，优先用列表展示",
            "priority": 60,
        },
        {
            "id": 3,
            "memory_type": "fact",
            "key": "回答语言与风格",
            "value": "统一用中文回答",
            "priority": 50,
        },
        {
            "id": 4,
            "memory_type": "work_rule",
            "key": "业务规则",
            "value": "所有建议必须引用来源",
            "priority": 70,
        },
        {
            "id": 5,
            "memory_type": "work_rule",
            "key": "业务规则",
            "value": "报销超过五千元需财务总监审批",
            "priority": 80,
        },
    ]

    selected = select_relevant_memories("Python 字典和元组的区别是什么？", candidates)
    selected_ids = [item["id"] for item in selected]

    # 通用回答偏好与全局回答规则应保留；无关事实与特定领域业务规则应过滤
    assert set(selected_ids) == {2, 3, 4}
    assert 1 not in selected_ids
    assert 5 not in selected_ids
    # 通用偏好内部按 priority 降序排列
    assert selected_ids == [4, 2, 3]


def test_select_relevant_memories_enforces_caps_and_char_budget() -> None:
    huge = {
        "id": 1,
        "memory_type": "fact",
        "key": "知识库超长说明",
        "value": "知识库文档" + ("x" * (MAX_MEMORY_CHARS + 100)),
        "priority": 100,
    }
    pref = {
        "id": 2,
        "memory_type": "user_preference",
        "key": "回答风格",
        "value": "以后回答尽量简短",
        "priority": 50,
    }
    selected = select_relevant_memories("如何使用知识库查找文档？", [huge, pref])
    assert [item["id"] for item in selected] == [2]


async def test_rag_chain_prompt_and_trace_reflect_filtered_memory_counts(
    memory_db: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with memory_db() as db:
        svc = MemoryService.for_user(db, "1")
        await svc.create(MemoryCreateSchema(key="角色管理", value="路由路径是 /system/role", priority=90))
        await svc.create(MemoryCreateSchema(key="菜单管理", value="路由路径是 /system/menu", priority=85))
        await svc.create(MemoryCreateSchema(key="个人中心备注", value="管理员备注信息", priority=80))
        await db.commit()

        client, captured = _make_offline_langsmith_client(monkeypatch)
        model = SimpleNamespace(complete=AsyncMock(return_value="ok"))
        chain = RagChatChain(
            retriever=SimpleNamespace(
                retrieve=AsyncMock(
                    return_value=[
                        RagDocument(
                            content="知识库管理页面路由路径是 /ai/knowledge",
                            metadata={"source": "ai-menu", "name": "知识库管理"},
                        )
                    ]
                )
            ),
            prompt_builder=RagPromptBuilder(),
            chat_model=model,
            db=db,
            user_id="1",
        )

        # 场景 1：仅存在 3 条无关事实记忆 -> memory_count=0、memory_total_count=3，且不渲染【长期记忆】块
        with langsmith.tracing_context(enabled=True, client=client):
            assert (
                await chain.ainvoke(
                    message="如何使用知识库查找文档？",
                    user_id="1",
                    scope_id="1",
                    session_id=None,
                )
                == "ok"
            )

        prompt_no_mem = model.complete.call_args.args[0]
        assert "【长期记忆" not in prompt_no_mem
        for unrelated in ("/system/role", "/system/menu", "管理员备注信息"):
            assert unrelated not in prompt_no_mem

        prompt_spans = [
            body
            for method, _, body in captured
            if method.upper() == "POST" and body.get("name") == "rag_prompt_build"
        ]
        assert len(prompt_spans) == 1
        span_inputs = prompt_spans[0].get("inputs") or {}
        span_meta = (prompt_spans[0].get("extra") or {}).get("metadata") or {}
        assert span_inputs["memory_count"] == 0
        assert span_inputs["memory_total_count"] == 3
        assert span_meta["memory_count"] == 0
        assert span_meta["memory_total_count"] == 3

        # 场景 2：新增知识库相关记忆 + 跨话题通用偏好 -> 命中这 2 条，仍排除原有 3 条无关记忆
        await svc.create(
            MemoryCreateSchema(
                memory_type="fact",
                key="知识库说明",
                value="研发文档存放在核心产品知识库",
                priority=60,
            )
        )
        await svc.create(
            MemoryCreateSchema(
                memory_type="user_preference",
                key="回答风格",
                value="以后回答尽量简短",
                priority=70,
            )
        )
        await db.commit()
        captured.clear()

        with langsmith.tracing_context(enabled=True, client=client):
            assert (
                await chain.ainvoke(
                    message="如何使用知识库查找文档？",
                    user_id="1",
                    scope_id="1",
                    session_id=None,
                )
                == "ok"
            )

        prompt_with_mem = model.complete.call_args.args[0]
        assert "【长期记忆——仅作背景参考】" in prompt_with_mem
        assert "本轮明确要求优先" in prompt_with_mem
        assert "研发文档存放在核心产品知识库" in prompt_with_mem
        assert "以后回答尽量简短" in prompt_with_mem
        for unrelated in ("/system/role", "/system/menu", "管理员备注信息"):
            assert unrelated not in prompt_with_mem

        prompt_spans = [
            body
            for method, _, body in captured
            if method.upper() == "POST" and body.get("name") == "rag_prompt_build"
        ]
        assert len(prompt_spans) == 1
        span_inputs = prompt_spans[0].get("inputs") or {}
        span_meta = (prompt_spans[0].get("extra") or {}).get("metadata") or {}
        assert span_inputs["memory_count"] == 2
        assert span_inputs["memory_total_count"] == 5
        assert span_meta["memory_count"] == 2
        assert span_meta["memory_total_count"] == 5


def test_build_extract_prompt_omits_assistant_response_and_is_compact() -> None:
    assistant_sentinel = "ASSISTANT_ONLY_SECRET_FACT_SHOULD_NEVER_ENTER_PROMPT_" + ("A" * 2800)
    prompt = _build_extract_prompt(
        "我是后端工程师，以后回答尽量简短。",
        assistant_sentinel,
        [{"id": 1, "memory_type": "fact", "key": "技术栈", "value": "Python", "priority": 60}],
    )

    # 1. 不再注入 assistant_response 内容
    assert assistant_sentinel not in prompt
    assert "ASSISTANT_ONLY_SECRET_FACT" not in prompt
    assert "助手:" not in prompt

    # 2. 函数签名保持向后兼容（位置参数与省略可选参数均可调用）
    minimal_prompt = _build_extract_prompt("以后回答尽量简短")
    assert "以后回答尽量简短" in minimal_prompt

    # 3. 显著缩短字符数（优化前静态模板约 2,180 字符 + 最多 3,000 字符助手回复）
    assert len(_EXTRACT_SYSTEM_PROMPT) < 650
    assert len(minimal_prompt) < 1000

    # 4. 关键安全规则与严格 JSON 协议完整保留
    assert "我是后端工程师，以后回答尽量简短。" in prompt
    assert "[id=1] fact | 技术栈: Python" in prompt
    for required in ("create", "update", "delete", "skip", "memory_id", "is_long_term", "source_quote", "严格 JSON"):
        assert required in prompt
    for allowed_key in AUTO_MEMORY_KEYS:
        assert allowed_key in _EXTRACT_SYSTEM_PROMPT


async def test_memory_extractor_preserves_parse_and_anti_hallucination_with_compact_prompt() -> None:
    parsed = _parse_extract_result(
        '```json\n{"actions":[{"action":"create","memory_type":"user_preference","key":"回答风格",'
        '"value":"尽量简短","priority":80,"confidence":0.9,"is_long_term":true,"source_quote":"以后回答尽量简短"}]}\n```'
    )
    assert len(parsed.actions) == 1
    assert parsed.actions[0].key == "回答风格"

    model = SimpleNamespace(
        complete=AsyncMock(
            return_value=json.dumps(
                {
                    "actions": [
                        {
                            "action": "create",
                            "memory_type": "user_preference",
                            "key": "回答风格",
                            "value": "尽量简短",
                            "priority": 80,
                            "confidence": 0.9,
                            "is_long_term": True,
                            "source_quote": "以后回答尽量简短",
                        },
                        {
                            "action": "create",
                            "memory_type": "fact",
                            "key": "用户身份",
                            "value": "律师",
                            "priority": 70,
                            "confidence": 0.95,
                            "is_long_term": True,
                            "source_quote": "你是律师",
                        },
                    ]
                },
                ensure_ascii=False,
            )
        )
    )
    actions = await MemoryExtractor(chat_model=model).extract_actions(
        user_message="以后回答尽量简短。",
        assistant_response="你是律师，已为你记录。",
        existing_memories=[],
    )

    sent_prompt = model.complete.call_args.args[0]
    assert "你是律师" not in sent_prompt
    assert len(actions) == 1
    assert actions[0].key == "回答风格"
    assert actions[0].value == "尽量简短"
