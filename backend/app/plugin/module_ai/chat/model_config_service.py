from __future__ import annotations

import base64
import hashlib
from typing import cast
from urllib.parse import urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, or_, select

from app.api.v1.module_system.user.model import UserModel  # noqa: F401
from app.config.setting import settings as core_settings
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.plugin.module_ai.config import async_validate_model_base_url, settings, validate_model_base_url
from app.plugin.module_ai.knowledge.model import KnowledgeBaseModel, KnowledgeDocumentModel
from app.plugin.module_ai.knowledge.public import (
    EmbeddingModelRuntimeConfig,
    get_active_embedding_config,
    get_embedding_config_identity,
    get_environment_embedding_config,
    register_embedding_config_loader,
    set_active_embedding_config,
)
from app.plugin.module_ai.shared.model_runtime import (
    ChatModelRuntimeConfig,
    register_chat_model_config_loader,
)

from .model import AiModelConfigModel
from .schema import (
    AiEmbeddingModelConfigUpdateSchema,
    AiModelConfigOutSchema,
    AiModelConfigUpdateSchema,
    AiModelListRequestSchema,
    ChatProtocol,
)

_active_config: ChatModelRuntimeConfig | None = None


def _fernet() -> Fernet:
    # 从现有应用密钥派生稳定的加密密钥。
    key = base64.urlsafe_b64encode(hashlib.sha256(core_settings.SECRET_KEY.encode("utf-8")).digest())
    return Fernet(key)


def _encrypt_api_key(api_key: str) -> str:
    return _fernet().encrypt(api_key.encode("utf-8")).decode("ascii")


def _decrypt_api_key(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeDecodeError):
        logger.warning("AI model API key could not be decrypted; falling back to environment configuration")
        return None


def _environment_config() -> ChatModelRuntimeConfig:
    return ChatModelRuntimeConfig(
        protocol="openai",
        # 环境文件属于部署配置；用户在数据库中编辑的配置值
        # 仍须通过下方包含 DNS 检查的校验器。
        base_url=validate_model_base_url(settings.OPENAI_BASE_URL, resolve_dns=False)
        if settings.OPENAI_BASE_URL.strip()
        else "",
        model=settings.OPENAI_MODEL.strip(),
        api_key=settings.OPENAI_API_KEY.strip(),
    )


def get_active_chat_model_config() -> ChatModelRuntimeConfig:
    return _active_config or _environment_config()


def _resolve_embedding_config(record: AiModelConfigModel | None) -> EmbeddingModelRuntimeConfig:
    env_emb = get_environment_embedding_config()
    if record is None:
        return env_emb
    raw_provider = (record.embedding_provider or env_emb.provider or "local").strip().lower()
    provider = "openai" if raw_provider in {"openai", "remote"} else "local"
    local_model = (record.local_embedding_model or "").strip() or env_emb.local_model
    base_url = (
        validate_model_base_url(record.embedding_base_url, resolve_dns=False)
        if record.embedding_base_url and record.embedding_base_url.strip()
        else ""
    )
    model = (record.embedding_model or "").strip()
    decrypted_key = _decrypt_api_key(record.encrypted_embedding_api_key)
    api_key = decrypted_key or (env_emb.api_key if (base_url and base_url == env_emb.base_url) else "")
    return EmbeddingModelRuntimeConfig(
        provider=provider,
        local_model=local_model,
        base_url=base_url,
        model=model,
        api_key=api_key,
    )


def _apply_record(record: AiModelConfigModel | None) -> ChatModelRuntimeConfig:
    global _active_config
    if record is None:
        _active_config = _environment_config()
        set_active_embedding_config(None)
        return _active_config

    env_chat = _environment_config()
    if record.openai_base_url and record.openai_base_url.strip():
        _active_config = ChatModelRuntimeConfig(
            protocol=record.protocol if record.protocol in {"openai", "openai_responses", "anthropic"} else "openai",
            # 持久化 URL 在保存时已完成校验；DNS 解析被拦截时，
            # 不能导致现有配置在重启后无法加载。
            base_url=validate_model_base_url(record.openai_base_url, resolve_dns=False),
            model=record.openai_model.strip(),
            api_key=_decrypt_api_key(record.encrypted_api_key) or env_chat.api_key,
        )
    else:
        _active_config = env_chat

    if record.embedding_provider is None:
        set_active_embedding_config(None)
    else:
        set_active_embedding_config(_resolve_embedding_config(record))
    return _active_config


async def _find_record(auth: AuthSchema) -> AiModelConfigModel | None:
    db = getattr(auth, "db", None)
    if db is None or not hasattr(db, "execute"):
        return None
    result = await db.execute(
        select(AiModelConfigModel)
        .where(AiModelConfigModel.is_deleted.is_(False))
        .order_by(AiModelConfigModel.id.asc())
        .limit(1)
    )
    return result.scalars().first()


async def load_runtime_chat_model_config(auth: AuthSchema) -> ChatModelRuntimeConfig:
    """为当前进程或请求加载持久化的覆盖配置（若存在）。"""
    record = await _find_record(auth)
    return _apply_record(record)


async def _refresh_embedding_config_from_db() -> EmbeddingModelRuntimeConfig | None:
    async with async_db_session() as db:
        auth = AuthSchema(db=db, check_data_scope=False)
        record = await _find_record(auth)
        _apply_record(record)
        await db.rollback()
    if record is None or record.embedding_provider is None:
        return None
    return get_active_embedding_config()


async def initialize_runtime_chat_model_config() -> ChatModelRuntimeConfig:
    """在应用启动时加载持久化的覆盖配置。"""
    async with async_db_session() as db:
        async with db.begin():
            auth = AuthSchema(db=db, check_data_scope=False)
            config = await load_runtime_chat_model_config(auth)
    register_embedding_config_loader(_refresh_embedding_config_from_db)
    register_chat_model_config_loader(load_runtime_chat_model_config)
    return config


register_chat_model_config_loader(load_runtime_chat_model_config)


def _to_output(config: ChatModelRuntimeConfig) -> AiModelConfigOutSchema:
    api_key = config.api_key.strip()
    embedding = get_active_embedding_config()
    embedding_provider = "openai" if embedding.provider in {"openai", "remote"} else "local"
    embedding_api_key = embedding.api_key.strip()
    return AiModelConfigOutSchema(
        chat_protocol=cast(ChatProtocol, config.protocol),
        openai_base_url=config.base_url,
        openai_model=config.model,
        openai_embedding_model=embedding.model,
        embedding_provider=embedding_provider,
        local_embedding_model=embedding.local_model,
        openai_api_key_configured=bool(api_key and api_key != "your_api_key"),
        embedding_base_url=embedding.base_url,
        embedding_api_key_configured=bool(embedding_api_key and embedding_api_key != "your_api_key"),
        chroma_persist_dir=settings.CHROMA_PERSIST_DIR,
        chroma_collection_name=settings.CHROMA_COLLECTION_NAME,
    )


async def get_model_config(auth: AuthSchema) -> AiModelConfigOutSchema:
    return _to_output(await load_runtime_chat_model_config(auth))


async def list_provider_models(auth: AuthSchema, data: AiModelListRequestSchema) -> list[str]:
    """使用编辑后的设置列出服务商模型，不持久化凭证。"""
    current = await load_runtime_chat_model_config(auth)
    scope = getattr(data, "scope", "chat")
    if scope == "embedding":
        current_embedding = get_active_embedding_config()
        same_endpoint = bool(current_embedding.base_url) and data.openai_base_url == current_embedding.base_url
        base_url = await async_validate_model_base_url(data.openai_base_url, resolve_dns=not same_endpoint)
        parsed = urlsplit(base_url)
        if parsed.query or parsed.fragment:
            raise CustomException(msg="API 地址不能包含查询参数或片段")
        api_key = data.openai_api_key
        if not api_key and same_endpoint:
            api_key = current_embedding.api_key
        if not api_key or api_key == "your_api_key":
            raise CustomException(msg="请先填写当前接口的 API Key")
        effective_protocol = "openai"
    else:
        same_endpoint = data.openai_base_url == current.base_url
        base_url = await async_validate_model_base_url(data.openai_base_url, resolve_dns=not same_endpoint)
        parsed = urlsplit(base_url)
        if parsed.query or parsed.fragment:
            raise CustomException(msg="API 地址不能包含查询参数或片段")

        api_key = data.openai_api_key
        same_protocol = data.chat_protocol == current.protocol or {data.chat_protocol, current.protocol} <= {
            "openai",
            "openai_responses",
        }
        if not api_key and same_protocol and same_endpoint:
            api_key = current.api_key
        if not api_key or api_key == "your_api_key":
            raise CustomException(msg="请先填写当前接口的 API Key")
        effective_protocol = data.chat_protocol

    if effective_protocol == "anthropic":
        url = (
            f"{base_url.rstrip('/')}/models"
            if parsed.path.rstrip("/").endswith("/v1")
            else f"{base_url.rstrip('/')}/v1/models"
        )
        headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    else:
        url = f"{base_url.rstrip('/')}/models"
        headers = {"Authorization": f"Bearer {api_key}"}

    models: list[str] = []
    cursor: str | None = None
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=False, trust_env=False) as client:
            for _ in range(10):
                params = {"limit": 1000, "after_id": cursor} if effective_protocol == "anthropic" else None
                response = await client.get(url, headers=headers, params=params)
                if response.status_code != 200:
                    raise CustomException(msg=f"获取模型失败：服务端返回 HTTP {response.status_code}")
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                    raise CustomException(msg="获取模型失败：服务端返回的数据格式不正确")
                models.extend(
                    item["id"]
                    for item in payload["data"]
                    if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip()
                )
                if effective_protocol != "anthropic" or not payload.get("has_more"):
                    return sorted(set(models))
                next_cursor = payload.get("last_id")
                if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
                    raise CustomException(msg="获取模型失败：服务端分页数据不完整")
                cursor = next_cursor
    except (httpx.RequestError, ValueError) as exc:
        raise CustomException(msg="获取模型失败：无法连接接口或解析响应") from exc
    raise CustomException(msg="获取模型失败：模型列表超过分页上限")


async def update_model_config(
    auth: AuthSchema,
    data: AiModelConfigUpdateSchema,
) -> AiModelConfigOutSchema:
    record = await _find_record(auth)
    current = get_active_chat_model_config()
    same_endpoint = data.openai_base_url == current.base_url
    base_url = await async_validate_model_base_url(data.openai_base_url, resolve_dns=not same_endpoint)
    parsed = urlsplit(base_url)
    if parsed.query or parsed.fragment:
        raise CustomException(msg="API 地址不能包含查询参数或片段")
    same_credentials_scope = same_endpoint and (
        data.chat_protocol == current.protocol
        or {data.chat_protocol, current.protocol} <= {"openai", "openai_responses"}
    )
    if not data.openai_api_key and not same_credentials_scope:
        raise CustomException(msg="更换接口地址或协议时，请填写该接口的 API Key")
    if record is None:
        record = AiModelConfigModel(
            protocol=data.chat_protocol,
            openai_base_url=base_url,
            openai_model=data.openai_model,
            encrypted_api_key=_encrypt_api_key(data.openai_api_key or current.api_key)
            if (data.openai_api_key or current.api_key)
            else None,
            created_id=getattr(getattr(auth, "user", None), "id", None),
        )
        auth.db.add(record)
    else:
        record.protocol = data.chat_protocol
        record.openai_base_url = base_url
        record.openai_model = data.openai_model
        if data.openai_api_key:
            record.encrypted_api_key = _encrypt_api_key(data.openai_api_key)
        elif record.encrypted_api_key is None and same_credentials_scope and current.api_key:
            record.encrypted_api_key = _encrypt_api_key(current.api_key)
        record.updated_id = getattr(getattr(auth, "user", None), "id", None)

    await auth.db.flush()
    _apply_record(record)
    return _to_output(get_active_chat_model_config())


async def _count_drifted_documents(auth: AuthSchema, *, provider: str, model_name: str) -> int:
    """统计有效知识库中已成功索引但向量模型元数据与新配置不一致的文档数量。"""
    db = getattr(auth, "db", None)
    if db is None or not hasattr(db, "execute"):
        return 0
    stmt = (
        select(func.count(KnowledgeDocumentModel.id))
        .join(KnowledgeBaseModel, KnowledgeBaseModel.id == KnowledgeDocumentModel.knowledge_base_id)
        .where(
            KnowledgeBaseModel.is_deleted.is_(False),
            KnowledgeDocumentModel.is_deleted.is_(False),
            KnowledgeDocumentModel.index_status == "success",
            or_(
                KnowledgeDocumentModel.embedding_provider.is_(None),
                KnowledgeDocumentModel.embedding_provider != provider,
                KnowledgeDocumentModel.embedding_model.is_(None),
                KnowledgeDocumentModel.embedding_model != model_name,
            ),
        )
    )
    try:
        begin_nested = getattr(db, "begin_nested", None)
        if callable(begin_nested):
            async with begin_nested():
                result = await db.execute(stmt)
        else:
            result = await db.execute(stmt)
        scalar_fn = getattr(result, "scalar_one_or_none", None)
        if not callable(scalar_fn):
            return 0
        count = scalar_fn()
        return int(count or 0)
    except Exception:
        return 0


async def _attach_embedding_drift_warning(auth: AuthSchema, output: AiModelConfigOutSchema) -> AiModelConfigOutSchema:
    """仅在更新 Embedding 模型配置后检查存量文档漂移并附加非阻断告警。"""
    new_provider, new_model = get_embedding_config_identity()
    drifted_count = await _count_drifted_documents(auth, provider=new_provider, model_name=new_model)
    if drifted_count > 0:
        warning = (
            f"检测到 {drifted_count} 篇已索引文档使用的向量模型与当前配置"
            f"（{new_provider}:{new_model}）不一致，请及时重建索引"
        )
        logger.warning(
            "向量模型配置已切换为 provider={} model={}，检测到 {} 篇已索引文档需重建索引",
            new_provider,
            new_model,
            drifted_count,
        )
        output.drifted_document_count = drifted_count
        output.embedding_drift_warning = warning
    return output


async def update_embedding_model_config(
    auth: AuthSchema,
    data: AiEmbeddingModelConfigUpdateSchema,
) -> AiModelConfigOutSchema:
    record = await _find_record(auth)
    current_embedding = (
        _resolve_embedding_config(record)
        if (record is not None and record.embedding_provider is not None)
        else get_environment_embedding_config()
    )
    user_id = getattr(getattr(auth, "user", None), "id", None)

    if data.embedding_provider == "openai":
        assert data.embedding_base_url is not None and data.openai_embedding_model is not None
        same_endpoint = bool(current_embedding.base_url) and data.embedding_base_url == current_embedding.base_url
        base_url = await async_validate_model_base_url(data.embedding_base_url, resolve_dns=not same_endpoint)
        parsed = urlsplit(base_url)
        if parsed.query or parsed.fragment:
            raise CustomException(msg="API 地址不能包含查询参数或片段")
        resolved_api_key = data.embedding_api_key or (current_embedding.api_key if same_endpoint else "")
        if not resolved_api_key or resolved_api_key == "your_api_key":
            raise CustomException(msg="更换向量接口地址或首次配置远程向量模型时，请填写该接口的 API Key")
        encrypted_key = _encrypt_api_key(resolved_api_key)

        if record is None:
            env_chat = _environment_config()
            record = AiModelConfigModel(
                protocol=env_chat.protocol,
                openai_base_url=env_chat.base_url,
                openai_model=env_chat.model,
                encrypted_api_key=None,
                embedding_provider="openai",
                embedding_base_url=base_url,
                embedding_model=data.openai_embedding_model,
                local_embedding_model=data.local_embedding_model,
                encrypted_embedding_api_key=encrypted_key,
                created_id=user_id,
            )
            auth.db.add(record)
        else:
            record.embedding_provider = "openai"
            record.embedding_base_url = base_url
            record.embedding_model = data.openai_embedding_model
            if data.local_embedding_model:
                record.local_embedding_model = data.local_embedding_model
            record.encrypted_embedding_api_key = encrypted_key
            record.updated_id = user_id
    else:
        assert data.local_embedding_model is not None
        if record is None:
            env_chat = _environment_config()
            record = AiModelConfigModel(
                protocol=env_chat.protocol,
                openai_base_url=env_chat.base_url,
                openai_model=env_chat.model,
                encrypted_api_key=None,
                embedding_provider="local",
                local_embedding_model=data.local_embedding_model,
                created_id=user_id,
            )
            auth.db.add(record)
        else:
            record.embedding_provider = "local"
            record.local_embedding_model = data.local_embedding_model
            record.updated_id = user_id

    await auth.db.flush()
    _apply_record(record)
    output = _to_output(get_active_chat_model_config())
    return await _attach_embedding_drift_warning(auth, output)
