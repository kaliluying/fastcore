import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from functools import lru_cache
from threading import Lock
from typing import Protocol

import anyio
from fastembed import TextEmbedding
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI, InternalServerError, RateLimitError

from app.core.logger import logger
from app.plugin.module_ai.config import settings

_client_lock = Lock()


@dataclass(frozen=True, slots=True)
class EmbeddingModelRuntimeConfig:
    provider: str
    local_model: str
    base_url: str
    model: str
    api_key: str


_active_embedding_config: EmbeddingModelRuntimeConfig | None = None
_embedding_config_loader: Callable[[], Awaitable[EmbeddingModelRuntimeConfig | None]] | None = None


def get_environment_embedding_config() -> EmbeddingModelRuntimeConfig:
    raw_provider = (settings.EMBEDDING_PROVIDER or "local").strip().lower()
    provider = "openai" if raw_provider == "remote" else raw_provider
    return EmbeddingModelRuntimeConfig(
        provider=provider,
        local_model=settings.LOCAL_EMBEDDING_MODEL.strip(),
        base_url=(settings.EMBEDDING_BASE_URL.strip() or settings.OPENAI_BASE_URL.strip()).rstrip("/"),
        model=settings.OPENAI_EMBEDDING_MODEL.strip(),
        api_key=settings.EMBEDDING_API_KEY.strip() or settings.OPENAI_API_KEY.strip(),
    )


def get_active_embedding_config() -> EmbeddingModelRuntimeConfig:
    return _active_embedding_config or get_environment_embedding_config()


def get_embedding_config_identity(config: EmbeddingModelRuntimeConfig | None = None) -> tuple[str, str]:
    """返回规范化后的 (provider, model_name) 身份标识。"""
    active = config or get_active_embedding_config()
    raw_provider = (active.provider or "local").strip().lower()
    provider = "openai" if raw_provider in {"openai", "remote"} else "local"
    model_name = (active.model if provider == "openai" else active.local_model).strip()
    return provider, model_name


def infer_embedding_dim(embeddings: list[list[float]] | None) -> int | None:
    """从返回向量列表中推断向量维度。"""
    if not embeddings:
        return None
    first = embeddings[0]
    try:
        dim = len(first)
    except TypeError:
        return None
    return dim if dim > 0 else None


def set_active_embedding_config(config: EmbeddingModelRuntimeConfig | None) -> EmbeddingModelRuntimeConfig:
    global _active_embedding_config
    with _client_lock:
        if config != _active_embedding_config:
            _active_embedding_config = config
            _cached_embedding_client.cache_clear()
    return get_active_embedding_config()


def register_embedding_config_loader(
    loader: Callable[[], Awaitable[EmbeddingModelRuntimeConfig | None]] | None,
) -> None:
    global _embedding_config_loader
    _embedding_config_loader = loader


async def sync_runtime_embedding_config() -> EmbeddingModelRuntimeConfig:
    loader = _embedding_config_loader
    if loader is not None:
        try:
            loaded = await loader()
            if loaded is not None:
                set_active_embedding_config(loaded)
        except Exception:
            logger.warning("同步运行时向量模型配置失败，继续使用当前配置")
    return get_active_embedding_config()


async def preload_embedding_client() -> None:
    """应用启动时加载向量客户端，避免首次检索等待本地模型加载。"""
    config = await sync_runtime_embedding_config()
    if config.provider != "local" or not config.local_model:
        return
    try:
        await anyio.to_thread.run_sync(get_cached_embedding_client)
        logger.info("✅ 本地向量模型预加载完成: {}", config.local_model)
    except Exception as error:
        logger.warning("本地向量模型预加载失败，首次检索会变慢: {}", error)


class EmbeddingClient(Protocol):
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """为每条输入文本返回一个嵌入向量。"""
        ...


class LocalFastEmbedEmbeddingClient:
    """基于 fastembed 的本地嵌入客户端。"""

    def __init__(self, model_name: str | None = None, batch_size: int | None = None) -> None:
        self.provider = "local"
        self.model_name = (model_name if model_name is not None else get_active_embedding_config().local_model).strip()
        if not self.model_name:
            raise ValueError("LOCAL_EMBEDDING_MODEL is not configured")
        self.batch_size = settings.LOCAL_EMBEDDING_BATCH_SIZE if batch_size is None else batch_size
        if self.batch_size <= 0:
            raise ValueError("LOCAL_EMBEDDING_BATCH_SIZE must be a positive integer")
        self.expected_dim: int | None = None
        self.model = TextEmbedding(model_name=self.model_name, cache_dir=settings.LOCAL_EMBEDDING_CACHE_DIR)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        embeddings = await anyio.to_thread.run_sync(self._embed_texts_sync, texts)
        if self.expected_dim is None:
            self.expected_dim = infer_embedding_dim(embeddings)
        return embeddings

    def _embed_texts_sync(self, texts: list[str]) -> list[list[float]]:
        vectors = list(self.model.embed(texts, batch_size=self.batch_size))
        embeddings = [vector.tolist() if hasattr(vector, "tolist") else list(vector) for vector in vectors]
        _validate_embeddings(embeddings, len(texts))
        return embeddings


class OpenAICompatibleEmbeddingClient:
    """兼容 OpenAI 接口的服务商嵌入客户端。"""

    # 单批次最多提交的文本条数；超过 provider 单请求条数/token 上限会导致整批失败，
    # 分批后单批失败不影响其它批次已经成功的向量。
    BATCH_SIZE = 64
    MAX_RETRIES = 3
    RETRY_BASE_DELAY = 0.5
    MAX_RETRY_DELAY = 10.0

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        active = get_active_embedding_config()
        self.provider = "openai"
        self.api_key = (active.api_key if api_key is None else api_key).strip()
        self.base_url = (active.base_url if base_url is None else base_url).strip().rstrip("/")
        self.model = (active.model if model is None else model).strip()
        self.model_name = self.model
        self.expected_dim: int | None = None
        self._sleep = sleep
        self._validate_config()
        self.client = AsyncOpenAI(
            api_key=self.api_key,
            base_url=self.base_url,
            timeout=30.0,
            max_retries=0,
        )

    @classmethod
    def _is_retryable_error(cls, exc: Exception) -> bool:
        if isinstance(exc, (RateLimitError, InternalServerError, APIConnectionError, APITimeoutError)):
            return True
        if isinstance(exc, APIStatusError):
            status_code = getattr(exc, "status_code", None)
            return isinstance(status_code, int) and (status_code == 429 or status_code >= 500)
        return False

    @classmethod
    def _parse_retry_after(cls, exc: Exception) -> float | None:
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", None)
        if headers is None:
            return None
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is None:
            return None
        text = str(raw).strip()
        if not text:
            return None
        try:
            value = float(text)
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(text)
            except (TypeError, ValueError, IndexError, OverflowError):
                return None
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=UTC)
            value = (retry_at - datetime.now(UTC)).total_seconds()
            if not math.isfinite(value):
                return None
            return min(max(value, 0.0), cls.MAX_RETRY_DELAY)
        if not math.isfinite(value) or value < 0:
            return None
        return min(value, cls.MAX_RETRY_DELAY)

    def _retry_delay(self, attempt: int, exc: Exception) -> float:
        retry_after = self._parse_retry_after(exc)
        if retry_after is not None:
            return retry_after
        return min(self.RETRY_BASE_DELAY * (2**attempt), self.MAX_RETRY_DELAY)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        embeddings: list[list[float]] = []
        for start in range(0, len(texts), self.BATCH_SIZE):
            batch = texts[start : start + self.BATCH_SIZE]
            embeddings.extend(await self._embed_batch(batch))
        _validate_embeddings(
            embeddings,
            len(texts),
            empty_message=(
                "Embedding service returned no vectors. Check OPENAI_EMBEDDING_MODEL and whether OPENAI_BASE_URL supports the /embeddings endpoint."
            ),
        )
        if self.expected_dim is None:
            self.expected_dim = infer_embedding_dim(embeddings)
        return embeddings

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        for attempt in range(self.MAX_RETRIES + 1):
            try:
                response = await self.client.embeddings.create(model=self.model, input=batch)
                break
            except Exception as exc:
                if not self._is_retryable_error(exc) or attempt >= self.MAX_RETRIES:
                    raise
                delay = self._retry_delay(attempt, exc)
                status_code = getattr(exc, "status_code", None)
                logger.warning(
                    "Embedding 请求瞬态失败，准备重试: attempt={}/{} status_code={} delay={:.2f}s error_type={}",
                    attempt + 1,
                    self.MAX_RETRIES,
                    status_code,
                    delay,
                    type(exc).__name__,
                )
                await self._sleep(delay)
        embeddings = [item.embedding for item in response.data or [] if getattr(item, "embedding", None)]
        _validate_embeddings(
            embeddings,
            len(batch),
            empty_message=(
                "Embedding service returned no vectors. Check OPENAI_EMBEDDING_MODEL and whether OPENAI_BASE_URL supports the /embeddings endpoint."
            ),
        )
        return embeddings

    def _validate_config(self) -> None:
        if not self.api_key or self.api_key == "your_api_key":
            raise ValueError("OPENAI_API_KEY is not configured")
        if not self.base_url:
            raise ValueError("OPENAI_BASE_URL is not configured")
        if not self.model or self.model == "your_embedding_model":
            raise ValueError("OPENAI_EMBEDDING_MODEL is not configured")


def create_embedding_client(
    provider: str | None = None,
    *,
    config: EmbeddingModelRuntimeConfig | None = None,
) -> EmbeddingClient:
    active = config or get_active_embedding_config()
    selected = (provider if provider is not None else active.provider or "local").strip().lower()
    if selected == "local":
        return LocalFastEmbedEmbeddingClient(model_name=active.local_model)
    if selected in {"openai", "remote"}:
        return OpenAICompatibleEmbeddingClient(
            api_key=active.api_key,
            base_url=active.base_url,
            model=active.model,
        )
    raise ValueError("EMBEDDING_PROVIDER must be 'local' or 'openai'")


@lru_cache(maxsize=4)
def _cached_embedding_client(config: tuple[str, ...]) -> EmbeddingClient:
    """为每种有效服务商配置创建一个嵌入客户端。"""
    return create_embedding_client(config[0])


def get_cached_embedding_client(provider: str | None = None) -> EmbeddingClient:
    """常规请求路径复用进程内的嵌入客户端。"""
    active = get_active_embedding_config()
    selected = (provider if provider is not None else active.provider or "local").strip().lower()
    config = (
        selected,
        active.local_model,
        settings.LOCAL_EMBEDDING_CACHE_DIR,
        str(settings.LOCAL_EMBEDDING_BATCH_SIZE),
        active.api_key,
        active.base_url,
        active.model,
    )
    with _client_lock:
        return _cached_embedding_client(config)


def _validate_embeddings(
    embeddings: list[list[float]],
    expected_count: int,
    *,
    empty_message: str = "Embedding service returned no vectors",
) -> None:
    if not embeddings:
        raise ValueError(empty_message)
    if len(embeddings) != expected_count:
        raise ValueError(f"Embedding service returned {len(embeddings)} vectors for {expected_count} texts")
