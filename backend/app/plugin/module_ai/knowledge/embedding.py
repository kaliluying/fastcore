from functools import lru_cache
from threading import Lock
from typing import Protocol

import anyio
from fastembed import TextEmbedding
from openai import AsyncOpenAI

from app.plugin.module_ai.config import settings

_client_lock = Lock()


class EmbeddingClient(Protocol):
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """为每条输入文本返回一个嵌入向量。"""


class LocalFastEmbedEmbeddingClient:
    """基于 fastembed 的本地嵌入客户端。"""

    def __init__(self, model_name: str | None = None, batch_size: int | None = None) -> None:
        self.model_name = model_name or settings.LOCAL_EMBEDDING_MODEL
        if not self.model_name.strip():
            raise ValueError("LOCAL_EMBEDDING_MODEL is not configured")
        self.batch_size = settings.LOCAL_EMBEDDING_BATCH_SIZE if batch_size is None else batch_size
        if self.batch_size <= 0:
            raise ValueError("LOCAL_EMBEDDING_BATCH_SIZE must be a positive integer")
        self.model = TextEmbedding(model_name=self.model_name, cache_dir=settings.LOCAL_EMBEDDING_CACHE_DIR)

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await anyio.to_thread.run_sync(self._embed_texts_sync, texts)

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

    def __init__(self) -> None:
        self._validate_config()
        self.client = AsyncOpenAI(api_key=settings.OPENAI_API_KEY, base_url=settings.OPENAI_BASE_URL)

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
            empty_message=("Embedding service returned no vectors. Check OPENAI_EMBEDDING_MODEL and whether OPENAI_BASE_URL supports the /embeddings endpoint."),
        )
        return embeddings

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        response = await self.client.embeddings.create(model=settings.OPENAI_EMBEDDING_MODEL, input=batch)
        embeddings = [item.embedding for item in response.data or [] if getattr(item, "embedding", None)]
        _validate_embeddings(
            embeddings,
            len(batch),
            empty_message=("Embedding service returned no vectors. Check OPENAI_EMBEDDING_MODEL and whether OPENAI_BASE_URL supports the /embeddings endpoint."),
        )
        return embeddings

    @staticmethod
    def _validate_config() -> None:
        if not settings.OPENAI_API_KEY.strip() or settings.OPENAI_API_KEY.strip() == "your_api_key":
            raise ValueError("OPENAI_API_KEY is not configured")
        if not settings.OPENAI_BASE_URL.strip():
            raise ValueError("OPENAI_BASE_URL is not configured")
        if not settings.OPENAI_EMBEDDING_MODEL.strip() or settings.OPENAI_EMBEDDING_MODEL.strip() == "your_embedding_model":
            raise ValueError("OPENAI_EMBEDDING_MODEL is not configured")


def create_embedding_client(provider: str | None = None) -> EmbeddingClient:
    selected = (provider or settings.EMBEDDING_PROVIDER or "local").strip().lower()
    if selected == "local":
        return LocalFastEmbedEmbeddingClient()
    if selected in {"openai", "remote"}:
        return OpenAICompatibleEmbeddingClient()
    raise ValueError("EMBEDDING_PROVIDER must be 'local' or 'openai'")


@lru_cache(maxsize=4)
def _cached_embedding_client(config: tuple[str, ...]) -> EmbeddingClient:
    """为每种有效服务商配置创建一个嵌入客户端。"""
    return create_embedding_client(config[0])


def get_cached_embedding_client(provider: str | None = None) -> EmbeddingClient:
    """常规请求路径复用进程内的嵌入客户端。"""
    selected = (provider or settings.EMBEDDING_PROVIDER or "local").strip().lower()
    config = (
        selected,
        settings.LOCAL_EMBEDDING_MODEL,
        settings.LOCAL_EMBEDDING_CACHE_DIR,
        str(settings.LOCAL_EMBEDDING_BATCH_SIZE),
        settings.OPENAI_API_KEY,
        settings.OPENAI_BASE_URL,
        settings.OPENAI_EMBEDDING_MODEL,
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
