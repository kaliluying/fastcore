"""通过应用的服务商适配器执行显式且有界的检查。"""

from __future__ import annotations

import asyncio
from functools import partial
from time import monotonic
from typing import Any
from urllib.parse import urlsplit

import anyio
from langchain_core.messages import HumanMessage

from app.core.exceptions import CustomException
from app.plugin.module_ai.config import async_validate_model_base_url, validate_model_base_url
from app.plugin.module_ai.knowledge.public import (
    EmbeddingModelRuntimeConfig,
    create_embedding_client,
    get_active_embedding_config,
)

from .model_config_service import ChatModelRuntimeConfig, load_runtime_chat_model_config
from .rag import LangChainChatModel
from .schema import AiEmbeddingModelConfigUpdateSchema, AiModelConfigUpdateSchema
from .usage import usage_context

_PROBE = {
    "name": "capability_probe",
    "description": "Return the probe value to verify tool calling. This tool has no side effects.",
    "parameters": {
        "type": "object",
        "properties": {"value": {"type": "string", "enum": ["probe-ok"]}},
        "required": ["value"],
        "additionalProperties": False,
    },
}


async def check_model_capabilities(auth: Any, data: AiModelConfigUpdateSchema) -> dict[str, Any]:
    current = await load_runtime_chat_model_config(auth)
    same_endpoint = data.openai_base_url == current.base_url
    same_scope = same_endpoint and (
        data.chat_protocol == current.protocol
        or {data.chat_protocol, current.protocol} <= {"openai", "openai_responses"}
    )
    key = data.openai_api_key or (current.api_key if same_scope else "")
    if not key or key == "your_api_key":
        raise CustomException(msg="请填写当前接口的 API Key")
    base_url = validate_model_base_url(data.openai_base_url, resolve_dns=False)
    parsed = urlsplit(base_url)
    if parsed.query or parsed.fragment:
        raise CustomException(msg="API 地址不能包含查询参数或片段")
    base_url = await async_validate_model_base_url(base_url, resolve_dns=not same_endpoint)
    config = ChatModelRuntimeConfig(
        protocol=data.chat_protocol, base_url=base_url, model=data.openai_model, api_key=key
    )
    # 先结束读取配置的事务，再独立预留调用额度。
    await auth.db.rollback()
    model = LangChainChatModel(config)
    results = []

    async def complete():
        return bool((await model.complete("Reply with exactly: probe-ok")).strip())

    async def stream():
        text = "".join([part async for part in model.stream("Reply with exactly: probe-ok")])
        return bool(text.strip())

    async def tools():
        response = await model.request_tools(
            [HumanMessage(content="Call capability_probe with value probe-ok. Do not answer with text.")], [_PROBE]
        )
        return not response.invalid_tool_calls and any(
            call.get("name") == "capability_probe" and call.get("args") == {"value": "probe-ok"}
            for call in response.tool_calls
        )

    with usage_context(auth.user.id, "capability_check"):
        for name, check in (("complete", complete), ("stream", stream), ("tools", tools)):
            started = monotonic()
            try:
                async with asyncio.timeout(20):
                    passed = await check()
                result = {
                    "capability": name,
                    "status": "passed" if passed else "failed",
                    "message": "验证通过" if passed else "模型未返回预期的有效内容或工具参数",
                }
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                message = (
                    "验证超时"
                    if isinstance(exc, TimeoutError)
                    else f"接口返回 HTTP {status}"
                    if isinstance(status, int)
                    else "接口请求失败，请检查配置与供应商支持情况"
                )
                if isinstance(exc, CustomException):
                    message = exc.msg
                result: dict[str, Any] = {"capability": name, "status": "failed", "message": message}
            result["latency_ms"] = round((monotonic() - started) * 1000)
            results.append(result)
    return {"protocol": config.protocol, "model": config.model, "results": results}


async def check_embedding_model(auth: Any, data: AiEmbeddingModelConfigUpdateSchema) -> dict[str, Any]:
    await load_runtime_chat_model_config(auth)
    current_embedding = get_active_embedding_config()
    if data.embedding_provider == "openai":
        assert data.embedding_base_url is not None and data.openai_embedding_model is not None
        same_endpoint = bool(current_embedding.base_url) and data.embedding_base_url == current_embedding.base_url
        key = data.embedding_api_key or (current_embedding.api_key if same_endpoint else "")
        if not key or key == "your_api_key":
            raise CustomException(msg="请填写向量接口的 API Key")
        base_url = validate_model_base_url(data.embedding_base_url, resolve_dns=False)
        parsed = urlsplit(base_url)
        if parsed.query or parsed.fragment:
            raise CustomException(msg="API 地址不能包含查询参数或片段")
        base_url = await async_validate_model_base_url(base_url, resolve_dns=not same_endpoint)
        runtime_config = EmbeddingModelRuntimeConfig(
            provider="openai",
            local_model=data.local_embedding_model or current_embedding.local_model,
            base_url=base_url,
            model=data.openai_embedding_model,
            api_key=key,
        )
        target_model = runtime_config.model
        timeout_seconds = 20
    else:
        assert data.local_embedding_model is not None
        runtime_config = EmbeddingModelRuntimeConfig(
            provider="local",
            local_model=data.local_embedding_model,
            base_url="",
            model="",
            api_key="",
        )
        target_model = runtime_config.local_model
        timeout_seconds = 60

    db = getattr(auth, "db", None)
    if db is not None and hasattr(db, "rollback"):
        await db.rollback()
    started = monotonic()
    dimensions: int | None = None
    status = "failed"
    message = "向量模型验证失败，请检查配置与服务状态"
    try:
        async with asyncio.timeout(timeout_seconds):
            if runtime_config.provider == "local":
                client = await anyio.to_thread.run_sync(
                    partial(create_embedding_client, "local", config=runtime_config)
                )
            else:
                client = create_embedding_client("openai", config=runtime_config)
            vectors = await client.embed_texts(["embedding probe"])
            if not vectors or not vectors[0]:
                raise CustomException(msg="向量接口未返回有效向量")
            dimensions = len(vectors[0])
            status = "passed"
            message = f"验证通过，向量维度 {dimensions}"
    except Exception as exc:
        http_status = getattr(exc, "status_code", None)
        if isinstance(exc, TimeoutError):
            message = "验证超时"
        elif isinstance(exc, CustomException):
            message = exc.msg
        elif isinstance(http_status, int):
            message = f"接口返回 HTTP {http_status}"
        elif runtime_config.provider == "local":
            message = "本地向量模型加载或推理失败，请检查模型名称与缓存目录"
        else:
            message = "接口请求失败，请检查配置与供应商支持情况"
    return {
        "provider": runtime_config.provider,
        "model": target_model,
        "status": status,
        "dimensions": dimensions,
        "latency_ms": round((monotonic() - started) * 1000),
        "message": message,
    }
