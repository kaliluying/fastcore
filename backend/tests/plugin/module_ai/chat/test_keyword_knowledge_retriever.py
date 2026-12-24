"""离线测试 KeywordKnowledgeRetriever 内置产品帮助文档、jieba 分词与防误召回。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from app.plugin.module_ai.chat import rag
from app.plugin.module_ai.chat.hybrid_retriever import KnowledgeBaseChatRetriever
from app.plugin.module_ai.chat.rag import KeywordKnowledgeRetriever, RagDocument
from app.plugin.module_ai.knowledge.jieba_analyzer import JiebaAnalyzer, cut_chinese_tokens


def _load_menu_routes() -> set[str]:
    """从后端菜单种子数据收集所有真实前端路由路径。"""
    backend_app = Path(__file__).resolve().parents[4] / "app"
    menu_files = [
        backend_app / "scripts/data/platform_menu.json",
        backend_app / "plugin/module_ai/data/platform_menu.json",
    ]
    routes: set[str] = {"/home", "/profile"}

    def walk(nodes: list[dict[str, object]], parent_prefix: str = "") -> None:
        for node in nodes:
            raw_path = str(node.get("route_path") or "").strip()
            current_prefix = parent_prefix
            if raw_path:
                if raw_path.startswith("/"):
                    full_path = raw_path.rstrip("/") or "/"
                else:
                    full_path = f"{parent_prefix.rstrip('/')}/{raw_path.lstrip('/')}"
                routes.add(full_path)
                current_prefix = full_path
            children = node.get("children")
            if isinstance(children, list):
                walk(children, current_prefix)

    for path in menu_files:
        walk(json.loads(path.read_text(encoding="utf-8")))
    return routes


def test_default_documents_preserve_original_system_docs_and_use_real_routes() -> None:
    docs = KeywordKnowledgeRetriever._default_documents()
    by_name = {doc.metadata["name"]: doc for doc in docs}

    # 保留原有 4 条 /system/* 文档语义不变
    assert by_name["用户管理"].content == "用户管理页面用于维护系统用户，路由路径是 /system/user。"
    assert by_name["角色管理"].content == "角色管理页面用于配置角色和权限，路由路径是 /system/role。"
    assert by_name["菜单管理"].content == "菜单管理页面用于维护菜单、按钮和接口权限，路由路径是 /system/menu。"
    assert by_name["系统日志"].content == "系统日志页面用于查看登录日志和操作日志，路由路径是 /system/log。"

    # 核对所有内置文档提到的路由均来自真实菜单或静态路由
    known_routes = _load_menu_routes()
    for doc in docs:
        routes = KeywordKnowledgeRetriever._extract_route_paths(doc.content)
        assert routes, f"内置文档 {doc.metadata['name']} 缺少路由路径"
        assert routes <= known_routes, f"内置文档 {doc.metadata['name']} 包含未登记路由: {routes - known_routes}"


def test_tokenize_reuses_jieba_analyzer_and_preserves_routes_and_identifiers() -> None:
    with patch.object(rag, "cut_chinese_tokens", wraps=cut_chinese_tokens) as spy:
        tokens = KeywordKnowledgeRetriever._tokenize("请问如何配置 /ai/model-config 和 top_k 参数？")
    spy.assert_called_once()

    assert "/ai/model-config" in tokens
    assert "model-config" in tokens
    assert "top_k" in tokens
    assert "配置" in tokens
    # 停用词与标点被过滤
    for noise in ("请问", "如何", "？", "和", "的"):
        assert noise not in tokens

    # JiebaAnalyzer 与 cut_chinese_tokens 保持一致的分词结果
    analyzer_tokens = [token.text for token in JiebaAnalyzer()("知识库查找文档")]
    assert analyzer_tokens == [word.lower() for word in cut_chinese_tokens("知识库查找文档")]


@pytest.mark.parametrize(
    ("query", "expected_top", "expected_route"),
    [
        ("如何使用知识库查找文档？", "知识库管理", "/ai/knowledge"),
        ("怎么上传文档到知识库", "文档管理", "/ai/document"),
        ("在哪里配置大模型", "模型配置", "/ai/model-config"),
        ("怎么清空对话", "AI 对话", "/ai/chat"),
        ("如何查看 AI 回答所依据的文档？", "AI 对话", "/ai/chat"),
        ("如何反馈问题", "AI 对话", "/ai/chat"),
        ("怎么修改密码", "个人中心", "/profile"),
        ("个人中心在哪", "个人中心", "/profile"),
        ("检索测试怎么调整 top_k", "检索测试", "/ai/retrieval"),
        ("如何查看历史会话记录", "会话记录", "/ai/memory"),
        ("怎么强制下线在线用户", "在线用户", "/system/online"),
        ("请介绍一下FastCore系统", "FastCore 工作台首页", "/home"),
        ("模型能力验证在哪里", "模型配置", "/ai/model-config"),
        ("怎么在对话里上传临时附件", "AI 对话", "/ai/chat"),
        ("权限在哪配", "角色管理", "/system/role"),
    ],
)
async def test_builtin_help_queries_recall_expected_documents(
    query: str,
    expected_top: str,
    expected_route: str,
) -> None:
    retriever = KeywordKnowledgeRetriever()
    docs = await retriever.retrieve(query=query, user_id="1", scope_id="1", session_id=None)

    assert docs, f"期望命中内置帮助文档，但返回空列表: {query}"
    assert docs[0].metadata["name"] == expected_top
    assert expected_route in docs[0].content


async def test_kb_usage_question_via_chat_retriever_without_kb_hits_help_docs() -> None:
    class UnexpectedKnowledgeSearch:
        async def search(self, **_kwargs):
            raise AssertionError("use_kb=False 不应调用持久化知识库检索")

    retriever = KnowledgeBaseChatRetriever(mode="hybrid", knowledge_search=UnexpectedKnowledgeSearch())
    docs = await retriever.retrieve(
        query="如何使用知识库查找文档？",
        user_id="1",
        scope_id="1",
        session_id="sess-1",
        knowledge_base_ids=None,
    )

    names = [doc.metadata.get("name") for doc in docs]
    assert docs, "use_kb=False 询问知识库使用方法不应返回 doc_count=0"
    assert "知识库管理" in names
    assert "AI 对话" in names


@pytest.mark.parametrize(
    ("query", "expected_name", "expected_route"),
    [
        ("/system/user", "用户管理", "/system/user"),
        ("/system/role", "角色管理", "/system/role"),
        ("/system/menu", "菜单管理", "/system/menu"),
        ("/system/log", "系统日志", "/system/log"),
        ("用户管理在哪", "用户管理", "/system/user"),
        ("角色权限在哪里配置", "角色管理", "/system/role"),
        ("菜单权限怎么改", "菜单管理", "/system/menu"),
        ("登录日志和操作日志在哪看", "系统日志", "/system/log"),
    ],
)
async def test_legacy_system_route_and_keyword_queries_still_pass(
    query: str,
    expected_name: str,
    expected_route: str,
) -> None:
    retriever = KeywordKnowledgeRetriever()
    docs = await retriever.retrieve(query=query, user_id="1", scope_id="1", session_id=None)

    assert docs
    assert docs[0].metadata["name"] == expected_name
    assert expected_route in docs[0].content


@pytest.mark.parametrize(
    "query",
    [
        "你是谁",
        "你好",
        "你好呀，请问你能做什么？",
        "帮我写一段 Python 快排",
        "帮我写一段快排",
        "今天天气怎么样",
        "1+1等于几",
        "写一首关于春天的诗",
        "帮我翻译一下这句话",
        "什么是 HTTP 协议",
        "Python 列表和元组的区别",
        "解释一下什么是分布式锁",
        "数据库索引原理是什么",
        "你好，帮我回答一个问题",
        "谢谢你的帮助",
        "如何用 Python 写日志",
        "帮我写一段 Python 读取文档的代码",
        "hello",
        "who are you",
        "   ",
        "？！？！",
    ],
)
async def test_casual_and_unrelated_queries_do_not_falsely_recall_builtin_docs(query: str) -> None:
    retriever = KeywordKnowledgeRetriever()
    docs = await retriever.retrieve(query=query, user_id="1", scope_id="1", session_id=None)
    assert docs == [], f"无关问题不应误召回内置导航文档: {query} -> {[d.metadata.get('name') for d in docs]}"


async def test_custom_documents_and_uploaded_files_still_recall_with_jieba() -> None:
    retriever = KeywordKnowledgeRetriever(
        documents=[
            RagDocument(
                content="报销审批单超过五千元需由财务总监复核，编号 FIN-2026。",
                metadata={"source": "custom", "name": "财务报销规范"},
            )
        ]
    )
    docs = await retriever.retrieve(
        query="报销单 FIN-2026 谁来复核？",
        user_id="1",
        scope_id="1",
        session_id=None,
        files=[{"name": "memo.txt", "content": "补充说明：差旅报销需附发票。"}],
    )

    names = [doc.metadata["name"] for doc in docs]
    assert names[0] == "财务报销规范"
    assert "memo.txt" in names
