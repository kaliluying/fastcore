"""Base LangChain chat model adapter with tracing and usage instrumentation."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Any, cast

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage
from langchain_core.runnables import Runnable
from pydantic import SecretStr

from app.plugin.module_ai.shared.model_runtime import ChatModelRuntimeConfig, content_to_text
from app.plugin.module_ai.shared.tracing import build_llm_runnable_config
from app.plugin.module_ai.shared.usage import provider_call


def build_chat_llm(
    config: ChatModelRuntimeConfig,
    *,
    openai_cls: Any,
    anthropic_cls: Any,
) -> Any:
    """Instantiate the protocol-specific LangChain chat model client."""
    if config.protocol == "anthropic":
        return anthropic_cls(
            api_key=SecretStr(config.api_key),
            stop=None,
            timeout=30,
            max_retries=0,
            base_url=config.base_url,
            model_name=config.model,
            temperature=0.7,
        )
    if config.protocol == "openai_responses":
        return openai_cls(
            api_key=SecretStr(config.api_key),
            timeout=30,
            max_retries=0,
            base_url=config.base_url,
            model=config.model,
            use_responses_api=True,
            output_version="responses/v1",
        )
    return openai_cls(
        api_key=SecretStr(config.api_key),
        timeout=30,
        max_retries=0,
        base_url=config.base_url,
        model=config.model,
        temperature=0.7,
        stream_usage=True,
    )


class BaseLangChainChatModel:
    """Shared completion, streaming, and tool-calling methods over a LangChain LLM."""

    config: ChatModelRuntimeConfig
    llm: Any

    async def complete(self, prompt: str) -> str:
        async with provider_call(self.config, "chat") as outcome:
            protocol = getattr(self.config, "protocol", None)
            run_config = build_llm_runnable_config(
                default_run_name="ai_chat_complete",
                default_tags=("ai_chat", "llm"),
                metadata={"protocol": protocol} if protocol else None,
            )
            messages = [HumanMessage(content=prompt)]
            response = (
                await self.llm.ainvoke(messages, config=run_config)
                if run_config is not None and isinstance(self.llm, Runnable)
                else await self.llm.ainvoke(messages)
            )
            outcome["response"] = response
            return content_to_text(response.content)

    async def stream(self, prompt: str) -> AsyncGenerator[str, None]:
        async with provider_call(self.config, "chat_stream") as outcome:
            protocol = getattr(self.config, "protocol", None)
            run_config = build_llm_runnable_config(
                default_run_name="ai_chat_stream",
                default_tags=("ai_chat", "llm", "stream"),
                metadata={"protocol": protocol} if protocol else None,
            )
            messages = [HumanMessage(content=prompt)]
            chunks = cast(
                "AsyncGenerator[Any, None]",
                self.llm.astream(messages, config=run_config)
                if run_config is not None and isinstance(self.llm, Runnable)
                else self.llm.astream(messages),
            )
            async with aclosing(chunks) as streamed:
                async for chunk in streamed:
                    previous = outcome["response"]
                    outcome["response"] = (
                        previous + chunk if previous is not None and hasattr(previous, "__add__") else chunk
                    )
                    text = content_to_text(chunk.content)
                    if text:
                        yield text

    async def request_tools(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        async with provider_call(self.config, "tools") as outcome:
            protocol = getattr(self.config, "protocol", None)
            run_config = build_llm_runnable_config(
                default_run_name="ai_chat_tools",
                default_tags=("ai_chat", "llm", "tools"),
                metadata={"protocol": protocol, "tool_count": len(tools)} if protocol else {"tool_count": len(tools)},
            )
            bound = self.llm.bind_tools(tools) if tools else self.llm
            response = (
                await bound.ainvoke(messages, config=run_config)
                if run_config is not None and isinstance(bound, Runnable)
                else await bound.ainvoke(messages)
            )
            outcome["response"] = response
            return response

    async def stream_tools(
        self, messages: list[BaseMessage], tools: list[dict[str, Any]]
    ) -> AsyncGenerator[AIMessageChunk, None]:
        async with provider_call(self.config, "tools") as outcome:
            protocol = getattr(self.config, "protocol", None)
            run_config = build_llm_runnable_config(
                default_run_name="ai_chat_tools_stream",
                default_tags=("ai_chat", "llm", "tools", "stream"),
                metadata={"protocol": protocol, "tool_count": len(tools)} if protocol else {"tool_count": len(tools)},
            )
            bound = self.llm.bind_tools(tools) if tools else self.llm
            chunks = cast(
                "AsyncGenerator[AIMessageChunk, None]",
                bound.astream(messages, config=run_config)
                if run_config is not None and isinstance(bound, Runnable)
                else bound.astream(messages),
            )
            async with aclosing(chunks) as streamed:
                async for chunk in streamed:
                    previous = outcome["response"]
                    outcome["response"] = previous + chunk if previous is not None else chunk
                    yield chunk
