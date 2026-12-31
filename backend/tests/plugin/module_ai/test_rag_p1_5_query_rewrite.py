"""RAG P1-5: 多轮查询指代消解单元测试与工具集成测试。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.core.base_schema import AuthSchema
from app.plugin.module_ai.agent import runtime as agent_runtime
from app.plugin.module_ai.agent import tools as agent_tools
from app.plugin.module_ai.knowledge.query_rewriter import _clean_text, rewrite_followup_query
from app.plugin.module_ai.knowledge.retrieval import KnowledgeSearchResult


class TestRewriteFollowupQuery:
    def test_chinese_anaphora_rewrites_with_recent_user_topic(self) -> None:
        result = rewrite_followup_query(
            "它怎么配置？",
            [("user", "Nginx 反向代理超时报错怎么办？")],
        )
        assert result.applied is True
        assert result.reason == "zh_anaphora"
        assert "它怎么配置？" in result.rewritten_query
        assert "Nginx" in result.rewritten_query or "反向" in result.rewritten_query

    @pytest.mark.parametrize(
        "query",
        [
            "还有呢",
            "默认值是多少",
            "具体步骤是什么？",
            "补充一下",
            "how to reset it",
            "what about the default value?",
            "tell me more details",
        ],
    )
    def test_followup_signals_trigger_rewrite(self, query: str) -> None:
        history = [("user", "Redis 缓存过期策略和连接池配置")]
        result = rewrite_followup_query(query, history)
        assert result.applied is True
        assert query in result.rewritten_query
        assert "Redis" in result.rewritten_query

    def test_standalone_new_query_is_not_rewritten(self) -> None:
        history = [("user", "Nginx 反向代理配置")]
        query = "PostgreSQL 数据库主从复制延迟怎么排查？"
        result = rewrite_followup_query(query, history)
        assert result.applied is False
        assert result.reason == "standalone_query"
        assert result.rewritten_query == query

    def test_standalone_english_query_is_not_rewritten(self) -> None:
        history = [("user", "FastCore JWT authentication flow")]
        query = "Explain Docker multi-stage build caching"
        result = rewrite_followup_query(query, history)
        assert result.applied is False
        assert result.reason == "standalone_query"
        assert result.rewritten_query == query

    @pytest.mark.parametrize(
        "query",
        [
            "年假怎么申请？",
            "如何重置密码？",
            "其它",
            "PostgreSQL 如何在同一个事务中处理并发？",
            "What is the default port that Redis uses?",
            "Explain why it is slow to run SELECT COUNT(*)",
        ],
    )
    def test_false_positive_standalone_queries_are_not_rewritten(self, query: str) -> None:
        history = [("user", "Nginx 反向代理超时报错与连接池配置")]
        result = rewrite_followup_query(query, history)
        assert result.applied is False
        assert result.reason == "standalone_query"
        assert result.rewritten_query == query

    def test_clean_text_defends_against_non_string(self) -> None:
        assert _clean_text(None) == ""
        assert _clean_text(123) == ""
        assert _clean_text(["abc"]) == ""
        assert _clean_text("  hello\x00world \n ") == "hello world"

    def test_empty_history_and_blank_query(self) -> None:
        blank = rewrite_followup_query("   \n\t  ", [("user", "Redis 配置")])
        assert blank.applied is False
        assert blank.reason == "empty_query"
        assert blank.rewritten_query == ""

        no_hist = rewrite_followup_query("它怎么配置？", [])
        assert no_hist.applied is False
        assert no_hist.reason == "no_history"
        assert no_hist.rewritten_query == "它怎么配置？"

    def test_ignores_assistant_and_system_messages_to_prevent_leakage(self) -> None:
        history = [
            ("system", "INTERNAL_SYSTEM_SECRET_TOKEN_XYZ"),
            ("assistant", "内部密码为 SUPER_SECRET_PASSWORD_999，请勿泄露"),
            ("user", "FastCore 权限模型"),
        ]
        result = rewrite_followup_query("它怎么配置？", history)
        assert result.applied is True
        assert "SUPER_SECRET_PASSWORD_999" not in result.rewritten_query
        assert "INTERNAL_SYSTEM_SECRET_TOKEN_XYZ" not in result.rewritten_query
        assert "FastCore" in result.rewritten_query

    def test_respects_max_history_turns(self) -> None:
        history = [
            ("user", "Hadoop 集群部署"),
            ("user", "Kafka 消息队列"),
            ("user", "Redis 哨兵模式"),
        ]
        result = rewrite_followup_query("默认值是多少", history, max_history_turns=1)
        assert result.applied is True
        assert "Redis" in result.rewritten_query
        assert "Hadoop" not in result.rewritten_query

    def test_strips_control_chars_and_bounds_output_length(self) -> None:
        history = [("user", "Elasticsearch\x00\n\t 索引分片\x1f 副本策略配置参数")]
        result = rewrite_followup_query("它\x00怎么配置？", history, max_output_chars=40)
        assert "\x00" not in result.rewritten_query
        assert "\x1f" not in result.rewritten_query
        assert "\n" not in result.rewritten_query
        assert len(result.rewritten_query) <= 40

        long_query = "它怎么配置？" + "说明" * 30
        at_limit = rewrite_followup_query(long_query, history, max_output_chars=40)
        assert at_limit.applied is False
        assert at_limit.reason == "query_at_limit"
        assert at_limit.rewritten_query == long_query


class TestExtractRecentUserQueries:
    def test_extracts_only_prior_human_messages_and_excludes_current(self) -> None:
        messages = [
            HumanMessage(content="Nginx 超时配置"),
            AIMessage(content="可以在 nginx.conf 设置 proxy_read_timeout"),
            HumanMessage(content="尚未实际查询全部启用的数据源，请先调用剩余工具，不能用推测代替查询。"),
            HumanMessage(content="那 Keepalive 呢？"),
            HumanMessage(content="它默认值是多少？"),
        ]
        extracted = agent_runtime._extract_recent_user_queries(messages, limit=3, max_chars=20)
        assert extracted == ("Nginx 超时配置", "那 Keepalive 呢？")


class TestSearchKnowledgeToolRewriteIntegration:
    @pytest.mark.asyncio
    async def test_search_knowledge_rewrites_followup_and_keeps_standalone(self) -> None:
        captured_queries: list[str] = []

        async def fake_search(*, query: str, knowledge_base_ids: list[int], top_k: int | None = None):
            captured_queries.append(query)
            return [
                KnowledgeSearchResult(
                    content="示例内容",
                    metadata={"knowledge_base_id": 1, "document_id": 7, "chunk_index": 0, "file_name": "手册.md"},
                    chunk_id="doc_7_0",
                    score=0.9,
                )
            ]

        fake_auth = AuthSchema.model_construct(
            user=SimpleNamespace(id=1, is_superuser=True),
            db=SimpleNamespace(rollback=AsyncMock()),
            redis=None,
            permission_map={"module_ai:chat:ws": True},
        )
        fake_retriever = SimpleNamespace(search=AsyncMock(side_effect=fake_search))
        data = agent_tools.KnowledgeSearchSchema(query="它怎么配置？", top_k=2)

        with (
            patch.object(agent_tools, "accessible_knowledge_base_ids", AsyncMock(return_value=[1])),
            patch.object(agent_tools, "KnowledgeRetriever", return_value=fake_retriever),
        ):
            # 多轮指代：应改写传递给 retriever 的 query
            await agent_tools.search_knowledge(
                fake_auth,
                data,
                knowledge_base_ids=[1],
                recent_user_queries=("Redis 持久化 AOF 策略",),
            )
            assert len(captured_queries) == 1
            assert "Redis" in captured_queries[0]
            assert "它怎么配置？" in captured_queries[0]

            # 独立新问题：不应被历史污染
            standalone = agent_tools.KnowledgeSearchSchema(query="PostgreSQL 备份恢复方案", top_k=2)
            await agent_tools.search_knowledge(
                fake_auth,
                standalone,
                knowledge_base_ids=[1],
                recent_user_queries=("Redis 持久化 AOF 策略",),
            )
            assert captured_queries[1] == "PostgreSQL 备份恢复方案"

            # 兼容无历史旧调用
            await agent_tools.search_knowledge(fake_auth, data, knowledge_base_ids=[1])
            assert captured_queries[2] == "它怎么配置？"

    @pytest.mark.asyncio
    async def test_search_knowledge_respects_rewrite_toggle_and_does_not_log_query_text(self) -> None:
        captured_queries: list[str] = []
        logged_messages: list[str] = []

        async def fake_search(*, query: str, knowledge_base_ids: list[int], top_k: int | None = None):
            captured_queries.append(query)
            return []

        fake_auth = AuthSchema.model_construct(
            user=SimpleNamespace(id=1, is_superuser=True),
            db=SimpleNamespace(rollback=AsyncMock()),
            redis=None,
            permission_map={"module_ai:chat:ws": True},
        )
        fake_retriever = SimpleNamespace(search=AsyncMock(side_effect=fake_search))
        secret_history = "Redis 秘密令牌策略 AOF"
        data = agent_tools.KnowledgeSearchSchema(query="它怎么配置？", top_k=2)

        def capture_debug(message: str, *args: object) -> None:
            logged_messages.append(message.format(*args))

        with (
            patch.object(agent_tools, "accessible_knowledge_base_ids", AsyncMock(return_value=[1])),
            patch.object(agent_tools, "KnowledgeRetriever", return_value=fake_retriever),
            patch.object(agent_tools.logger, "debug", side_effect=capture_debug),
            patch.object(agent_tools.settings, "RETRIEVAL_QUERY_REWRITE_ENABLED", False),
        ):
            await agent_tools.search_knowledge(
                fake_auth,
                data,
                knowledge_base_ids=[1],
                recent_user_queries=(secret_history,),
            )
            assert captured_queries[0] == "它怎么配置？"

        with (
            patch.object(agent_tools, "accessible_knowledge_base_ids", AsyncMock(return_value=[1])),
            patch.object(agent_tools, "KnowledgeRetriever", return_value=fake_retriever),
            patch.object(agent_tools.logger, "debug", side_effect=capture_debug),
            patch.object(agent_tools.settings, "RETRIEVAL_QUERY_REWRITE_ENABLED", True),
        ):
            await agent_tools.search_knowledge(
                fake_auth,
                data,
                knowledge_base_ids=[1],
                recent_user_queries=(secret_history,),
            )
            assert "Redis" in captured_queries[1]
            assert logged_messages
            combined_logs = "\n".join(logged_messages)
            assert "applied=True" in combined_logs
            assert "它怎么配置" not in combined_logs
            assert secret_history not in combined_logs
