"""RAG facade re-exporting retriever, memory selection, and LangChain model helpers."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI

from app.plugin.module_ai.knowledge.public import cut_chinese_tokens
from app.plugin.module_ai.shared.model_runtime import (
    ChatModelRuntimeConfig,
    ToolChatModel,
    content_to_text,
    register_chat_model_getter,
)

from .model_config_service import get_active_chat_model_config
from .rag_memory import (
    _GLOBAL_WORK_RULE_RE,
    _MEMORY_WEAK_TOKENS,
    _SELF_INQUIRY_RULES,
    _UNIVERSAL_PREFERENCE_KEYS,
    _UNIVERSAL_STYLE_VALUE_RE,
    _extract_self_inquiry_keys,
    _extract_user_profile,
    _format_memory_line,
    _is_universal_preference_memory,
    _memory_priority,
    _score_memory_relevance,
    select_relevant_memories,
)
from .rag_model import BaseLangChainChatModel, build_chat_llm
from .rag_retriever import (
    _BUILTIN_ANCHOR_TERMS,
    _BUILTIN_NAV_SOURCES,
    _COMPOUND_IDENT_RE,
    _KEYWORD_STOPWORDS,
    _PRIMARY_ROUTE_RE,
    _PRODUCT_BRAND_TERMS,
    _ROUTE_PATH_RE,
    _VALID_TOKEN_RE,
    MAX_CONTEXT_CHARS,
    MAX_DOCUMENT_CHARS,
    MAX_HISTORY_CHARS,
    MAX_INJECTED_MEMORIES,
    MAX_MEMORY_CHARS,
    MAX_QUERY_CHARS,
    MAX_UNIVERSAL_PREFERENCE_MEMORIES,
    RagDocument,
    Retriever,
    _clip,
)
from .rag_retriever import KeywordKnowledgeRetriever as _BaseKeywordKnowledgeRetriever

__all__ = [
    "ChatAnthropic",
    "ChatOpenAI",
    "KeywordKnowledgeRetriever",
    "LangChainChatModel",
    "MAX_CONTEXT_CHARS",
    "MAX_DOCUMENT_CHARS",
    "MAX_HISTORY_CHARS",
    "MAX_INJECTED_MEMORIES",
    "MAX_MEMORY_CHARS",
    "MAX_QUERY_CHARS",
    "MAX_UNIVERSAL_PREFERENCE_MEMORIES",
    "RagDocument",
    "Retriever",
    "_BUILTIN_ANCHOR_TERMS",
    "_BUILTIN_NAV_SOURCES",
    "_COMPOUND_IDENT_RE",
    "_GLOBAL_WORK_RULE_RE",
    "_KEYWORD_STOPWORDS",
    "_MEMORY_WEAK_TOKENS",
    "_PRIMARY_ROUTE_RE",
    "_PRODUCT_BRAND_TERMS",
    "_ROUTE_PATH_RE",
    "_SELF_INQUIRY_RULES",
    "_UNIVERSAL_PREFERENCE_KEYS",
    "_UNIVERSAL_STYLE_VALUE_RE",
    "_VALID_TOKEN_RE",
    "_clip",
    "_extract_self_inquiry_keys",
    "_extract_user_profile",
    "_format_memory_line",
    "_is_universal_preference_memory",
    "_memory_priority",
    "_score_memory_relevance",
    "content_to_text",
    "cut_chinese_tokens",
    "get_cached_chat_model",
    "select_relevant_memories",
]


class KeywordKnowledgeRetriever(_BaseKeywordKnowledgeRetriever):
    """Facade subclass so patch.object(rag, 'cut_chinese_tokens', ...) is observed."""

    @classmethod
    def _tokenize(cls, text: str, *, cut_fn: Any = None) -> set[str]:
        return super()._tokenize(text, cut_fn=cut_fn if cut_fn is not None else cut_chinese_tokens)


class LangChainChatModel(BaseLangChainChatModel):
    """Protocol-dispatched chat model client respecting monkeypatches on rag.ChatOpenAI/ChatAnthropic."""

    def __init__(self, config: ChatModelRuntimeConfig | None = None) -> None:
        self.config = config or get_active_chat_model_config()
        self.llm: ChatOpenAI | ChatAnthropic = build_chat_llm(
            self.config,
            openai_cls=ChatOpenAI,
            anthropic_cls=ChatAnthropic,
        )


@lru_cache(maxsize=4)
def _cached_chat_model(config: Any, factory: Any) -> ToolChatModel:
    """按运行配置和工厂对象标识缓存模型客户端，并将配置显式传入工厂避免并发读错全局快照。"""
    return factory(config)


def get_cached_chat_model() -> ToolChatModel:
    """复用进程内聊天客户端，直到运行配置发生变化。"""
    return _cached_chat_model(get_active_chat_model_config(), LangChainChatModel)


register_chat_model_getter(lambda: get_cached_chat_model())
