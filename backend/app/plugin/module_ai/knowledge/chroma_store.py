from __future__ import annotations

import asyncio
import re
from functools import lru_cache
from threading import Event, Lock
from typing import Any, cast

import anyio

from app.plugin.module_ai.config import settings

_store_lock = Lock()
_CHROMA_DIM_ERROR_RE = re.compile(r"expecting embedding with dimension of (\d+),\s*got (\d+)", re.IGNORECASE)


class EmbeddingDimensionMismatchError(ValueError):
    """写入或查询向量维度与 Chroma 集合已有维度不一致时抛出。"""

    def __init__(
        self,
        *,
        collection_name: str,
        expected_dim: int | None,
        actual_dim: int | None,
        model_name: str | None = None,
    ) -> None:
        self.collection_name = collection_name
        self.expected_dim = expected_dim
        self.actual_dim = actual_dim
        self.model_name = model_name
        model_part = f" (model={model_name})" if model_name else ""
        super().__init__(
            f"Embedding dimension mismatch for collection '{collection_name}': "
            f"vector dim={actual_dim}{model_part} does not match collection dim={expected_dim}"
        )


def _is_chroma_dimension_error(exc: Exception) -> tuple[int | None, int | None] | None:
    match = _CHROMA_DIM_ERROR_RE.search(str(exc))
    if match:
        return int(match.group(1)), int(match.group(2))
    exc_name = type(exc).__name__
    if "InvalidDimension" in exc_name or "dimension" in str(exc).lower():
        return None, None
    return None


def _is_collection_not_found_error(exc: Exception) -> bool:
    exc_name = type(exc).__name__
    msg = str(exc).lower()
    return "NotFound" in exc_name or "does not exist" in msg or "not found" in msg


class ChromaKnowledgeStore:
    """本地 ChromaDB 集合操作的轻量适配器。"""

    def __init__(
        self,
        *,
        persist_dir: str | None = None,
        collection_name: str | None = None,
    ) -> None:
        try:
            import chromadb
        except ImportError as exc:
            raise RuntimeError("chromadb is required for knowledge-base vector search") from exc

        self.persist_dir = persist_dir or settings.CHROMA_PERSIST_DIR
        self.collection_name = collection_name or settings.CHROMA_COLLECTION_NAME
        self.client = chromadb.PersistentClient(path=self.persist_dir)
        self.collection = self._open_or_create_collection()
        self._known_dim: int | None = None

    def _open_or_create_collection(self) -> Any:
        # 存量集合保持原 metadata 打开，避免更改 hnsw:space 导致旧集合报错或不可读；
        # 仅在确认集合不存在并新建时显式指定 cosine 距离度量。
        if not hasattr(self.client, "get_collection"):
            return self.client.get_or_create_collection(name=self.collection_name)
        try:
            return self.client.get_collection(name=self.collection_name)
        except Exception as exc:
            if not _is_collection_not_found_error(exc):
                raise
            try:
                return self.client.get_or_create_collection(
                    name=self.collection_name,
                    metadata={"hnsw:space": "cosine"},
                )
            except TypeError:
                return self.client.get_or_create_collection(name=self.collection_name)

    def get_collection_dimension(self) -> int | None:
        """读取集合当前已存向量的维度；空集合返回 None。"""
        if self._known_dim is not None:
            return self._known_dim
        if not hasattr(self.collection, "peek"):
            return None
        try:
            peeked = self.collection.peek(limit=1)
        except TypeError:
            peeked = self.collection.peek()
        except Exception:
            return None
        embeddings = peeked.get("embeddings") if isinstance(peeked, dict) else None
        if embeddings is None or len(embeddings) == 0:
            return None
        first = embeddings[0]
        try:
            dim = len(first)
        except TypeError:
            return None
        if dim > 0:
            self._known_dim = dim
            return dim
        return None

    def validate_embedding_dimension(self, dim: int, *, model_name: str | None = None) -> None:
        """校验目标向量维度与集合已有维度一致，不一致时抛出清晰异常。"""
        existing_dim = self.get_collection_dimension()
        if existing_dim is not None and existing_dim != dim:
            # 报错前重新探测一次集合当前维度，避免缓存陈旧导致误报。
            self._known_dim = None
            existing_dim = self.get_collection_dimension()
        if existing_dim is not None and existing_dim != dim:
            raise EmbeddingDimensionMismatchError(
                collection_name=self.collection_name,
                expected_dim=existing_dim,
                actual_dim=dim,
                model_name=model_name,
            )

    @staticmethod
    def build_where_filter(knowledge_base_ids: list[int] | None) -> dict[str, Any] | None:
        if not knowledge_base_ids:
            return None
        if len(knowledge_base_ids) == 1:
            return {"knowledge_base_id": knowledge_base_ids[0]}
        return {"knowledge_base_id": {"$in": knowledge_base_ids}}

    async def upsert_chunks(
        self,
        *,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
        model_name: str | None = None,
    ) -> None:
        if not len(ids) == len(embeddings) == len(documents) == len(metadatas):
            raise ValueError("Chroma upsert inputs must have the same length")
        if embeddings:
            dims = {len(vec) for vec in embeddings}
            if len(dims) != 1:
                raise EmbeddingDimensionMismatchError(
                    collection_name=self.collection_name,
                    expected_dim=len(embeddings[0]),
                    actual_dim=next(iter(dims - {len(embeddings[0])})),
                    model_name=model_name,
                )
            batch_dim = next(iter(dims))
            await anyio.to_thread.run_sync(
                lambda: self.validate_embedding_dimension(batch_dim, model_name=model_name)
            )

        stop = Event()

        def upsert() -> None:
            limit = self.client.get_max_batch_size()
            for start in range(0, len(ids), limit):
                if stop.is_set():
                    return
                batch = slice(start, start + limit)
                self.collection.upsert(
                    ids=ids[batch],
                    # chroma 的参数标注是不变型 OneOrMany，运行期接受普通 list
                    embeddings=cast("Any", embeddings[batch]),
                    documents=documents[batch],
                    metadatas=cast("Any", metadatas[batch]),
                )

        # 等待可独立于 Task.cancel 存活的线程 Future，避免停机同时取消多个任务时提前清理。
        writer = asyncio.get_running_loop().run_in_executor(None, upsert)
        try:
            await asyncio.shield(writer)
        except asyncio.CancelledError:
            # 原生 Task.cancel 不会停止已有线程；等其退出后，调用方才能清理本代索引。
            stop.set()
            with anyio.CancelScope(shield=True):
                while not writer.done():
                    try:
                        await asyncio.wait({writer})
                    except asyncio.CancelledError:
                        continue
            if not writer.cancelled():
                writer.exception()
            raise
        except EmbeddingDimensionMismatchError:
            raise
        except Exception as exc:
            dim_pair = _is_chroma_dimension_error(exc)
            if dim_pair is not None:
                expected_dim, got_dim = dim_pair
                fallback_actual = len(embeddings[0]) if embeddings else None
                raise EmbeddingDimensionMismatchError(
                    collection_name=self.collection_name,
                    expected_dim=expected_dim,
                    actual_dim=got_dim if got_dim is not None else fallback_actual,
                    model_name=model_name,
                ) from exc
            raise
        if embeddings:
            self._known_dim = len(embeddings[0])

    async def query(
        self,
        *,
        query_embedding: list[float],
        knowledge_base_ids: list[int],
        top_k: int = 5,
        model_name: str | None = None,
    ) -> dict[str, Any]:
        actual_dim = len(query_embedding)
        await anyio.to_thread.run_sync(
            lambda: self.validate_embedding_dimension(actual_dim, model_name=model_name)
        )
        # QueryResult/GetResult 都是 dict 子类，调用方按 dict 使用
        try:
            return cast(
                "dict[str, Any]",
                await anyio.to_thread.run_sync(
                    lambda: self.collection.query(
                        query_embeddings=[query_embedding],
                        n_results=top_k,
                        where=self.build_where_filter(knowledge_base_ids),
                        include=["documents", "metadatas", "distances"],
                    )
                ),
            )
        except EmbeddingDimensionMismatchError:
            raise
        except Exception as exc:
            dim_pair = _is_chroma_dimension_error(exc)
            if dim_pair is not None:
                expected_dim, got_dim = dim_pair
                raise EmbeddingDimensionMismatchError(
                    collection_name=self.collection_name,
                    expected_dim=expected_dim,
                    actual_dim=got_dim if got_dim is not None else actual_dim,
                    model_name=model_name,
                ) from exc
            raise

    async def get_by_ids(self, ids: list[str]) -> dict[str, Any]:
        if not ids:
            return {"ids": [], "documents": [], "metadatas": []}
        return cast(
            "dict[str, Any]",
            await anyio.to_thread.run_sync(lambda: self.collection.get(ids=ids, include=["documents", "metadatas"])),
        )

    async def delete_document(self, document_id: int) -> None:
        await anyio.to_thread.run_sync(lambda: self.collection.delete(where={"document_id": document_id}))
        self._known_dim = None

    async def delete_chunks(self, ids: list[str]) -> None:
        """仅删除指定代际的分块；空列表不执行操作。"""
        if not ids:
            return

        def delete() -> None:
            limit = self.client.get_max_batch_size()
            for start in range(0, len(ids), limit):
                self.collection.delete(ids=ids[start : start + limit])

        await anyio.to_thread.run_sync(delete)
        self._known_dim = None


@lru_cache(maxsize=4)
def _cached_chroma_store(
    persist_dir: str | None = None,
    collection_name: str | None = None,
) -> ChromaKnowledgeStore:
    """每种本地集合配置复用一个 Chroma 客户端。"""
    return ChromaKnowledgeStore(persist_dir=persist_dir, collection_name=collection_name)


def get_cached_chroma_store(
    persist_dir: str | None = None,
    collection_name: str | None = None,
) -> ChromaKnowledgeStore:
    with _store_lock:
        return _cached_chroma_store(persist_dir, collection_name)
