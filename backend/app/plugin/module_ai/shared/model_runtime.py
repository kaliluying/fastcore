"""聊天/工具模型协议、运行配置结构与无环准备入口。

由 chat/model_config_service.py 与 chat/rag.py 在导入或启动时注册实际加载器与缓存工厂，
使 agent/ 仅依赖 shared/ 即可准备模型客户端，无需反向导入 chat/。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_ai.config import async_validate_model_base_url, settings, validate_model_base_url


@dataclass(frozen=True, slots=True)
class ChatModelRuntimeConfig:
    protocol: str
    base_url: str
    model: str
    api_key: str


class ChatModel(Protocol):
    async def complete(self, prompt: str) -> str:
        """返回一条完整回答。"""
        ...

    def stream(self, prompt: str) -> AsyncGenerator[str, None]:
        """逐块产出回答内容（返回异步生成器，不是协程）。"""
        ...


class ToolChatModel(ChatModel, Protocol):
    async def request_tools(self, messages: list[BaseMessage], tools: list[dict[str, Any]]) -> AIMessage:
        """返回文本和结构化工具调用，同时保留服务商消息。"""
        ...

    def stream_tools(
        self, messages: list[BaseMessage], tools: list[dict[str, Any]]
    ) -> AsyncGenerator[AIMessageChunk, None]:
        """逐块返回公开文本及工具协议；调用方负责归并和过滤。"""
        ...


def content_to_text(content: Any) -> str:
    """规范化模型文本块，不暴露服务商实现细节。"""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
        elif not isinstance(part, dict):
            parts.append(str(part))
    return "".join(parts)


_chat_model_config_loader: Callable[[AuthSchema], Awaitable[ChatModelRuntimeConfig]] | None = None
_chat_model_getter: Callable[[], ToolChatModel] | None = None


def get_environment_chat_model_config() -> ChatModelRuntimeConfig:
    return ChatModelRuntimeConfig(
        protocol="openai",
        base_url=validate_model_base_url(settings.OPENAI_BASE_URL, resolve_dns=False)
        if settings.OPENAI_BASE_URL.strip()
        else "",
        model=settings.OPENAI_MODEL.strip(),
        api_key=settings.OPENAI_API_KEY.strip(),
    )


def register_chat_model_config_loader(
    loader: Callable[[AuthSchema], Awaitable[ChatModelRuntimeConfig]] | None,
) -> None:
    global _chat_model_config_loader
    _chat_model_config_loader = loader


def register_chat_model_getter(getter: Callable[[], ToolChatModel] | None) -> None:
    global _chat_model_getter
    _chat_model_getter = getter


async def prepare_tool_model(
    auth: AuthSchema,
    *,
    config_loader: Callable[[AuthSchema], Awaitable[ChatModelRuntimeConfig]] | None = None,
    url_validator: Callable[[str], Awaitable[str]] | None = None,
    model_getter: Callable[[], ToolChatModel] | None = None,
) -> ToolChatModel:
    """加载并校验运行配置，复用现有模型客户端，不发起模型请求。"""
    loader = config_loader or _chat_model_config_loader
    try:
        config = await loader(auth) if loader is not None else get_environment_chat_model_config()
    finally:
        await auth.db.rollback()
    if not config.api_key.strip() or config.api_key.strip() == "your_api_key":
        raise CustomException(
            msg="AI 服务未配置有效 API Key，请先在模型配置中填写。", data={"error_code": "model_config_invalid"}
        )
    if not config.model.strip():
        raise CustomException(
            msg="AI 服务未配置对话模型，请先在模型配置中填写模型名称。", data={"error_code": "model_config_invalid"}
        )
    if not config.base_url.strip():
        raise CustomException(
            msg="AI 服务未配置接口地址，请先在模型配置中填写。", data={"error_code": "model_config_invalid"}
        )
    try:
        await (url_validator or async_validate_model_base_url)(config.base_url.strip())
    except ValueError:
        raise CustomException(
            msg="AI 服务接口地址不符合安全策略，请检查主机白名单配置。", data={"error_code": "model_config_invalid"}
        ) from None
    getter = model_getter or _chat_model_getter
    if getter is None:
        raise CustomException(
            msg="AI 对话模型客户端尚未初始化，请稍后重试。", data={"error_code": "model_config_invalid"}
        )
    return getter()
