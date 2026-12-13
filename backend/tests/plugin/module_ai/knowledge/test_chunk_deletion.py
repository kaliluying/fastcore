import asyncio
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.plugin.module_ai.knowledge.bm25_index import BM25KnowledgeIndex
from app.plugin.module_ai.knowledge.chroma_store import ChromaKnowledgeStore


@pytest.mark.parametrize("backend", ["chroma", "bm25"])
async def test_delete_chunks_preserves_other_generations_and_documents(backend, tmp_path, monkeypatch):
    ids = ["old-generation", "current-generation", "other-document"]
    if backend == "chroma":
        monkeypatch.setenv("ANONYMIZED_TELEMETRY", "False")
        store = ChromaKnowledgeStore(persist_dir=str(tmp_path / "chroma"))
        await store.upsert_chunks(
            ids=ids,
            embeddings=[[0.5, 0.5]] * 3,
            documents=["共同标记"] * 3,
            metadatas=[{"knowledge_base_id": 1, "document_id": document_id} for document_id in [1, 1, 2]],
        )

        async def remaining_ids():
            return set((await store.get_by_ids(ids))["ids"])
    else:
        store = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25"), tokenizer="char")
        await store.add_chunks(
            [
                {"id": chunk_id, "content": "共同标记", "knowledge_base_id": 1, "document_id": document_id}
                for chunk_id, document_id in zip(ids, [1, 1, 2], strict=True)
            ]
        )

        async def remaining_ids():
            return {hit["chunk_id"] for hit in await store.search(query="共同标记", knowledge_base_ids=[1])}

    await store.delete_chunks([])
    assert await remaining_ids() == set(ids)
    await store.delete_chunks(["old-generation"])
    await store.delete_chunks(["old-generation", "missing-generation"])
    assert await remaining_ids() == {"current-generation", "other-document"}


async def test_chroma_splits_upsert_and_cleanup_at_client_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("ANONYMIZED_TELEMETRY", "False")
    store = ChromaKnowledgeStore(persist_dir=str(tmp_path / "chroma"))
    monkeypatch.setattr(store.client, "get_max_batch_size", lambda: 2)
    ids = ["chunk-1", "chunk-2", "chunk-3"]
    texts = ["first", "second", "third"]
    upsert = Mock(wraps=store.collection.upsert)
    delete = Mock(wraps=store.collection.delete)
    monkeypatch.setattr(store.collection, "upsert", upsert)
    monkeypatch.setattr(store.collection, "delete", delete)
    await store.upsert_chunks(ids=ids, embeddings=[[1.0, 0.0]] * 3, documents=texts, metadatas=[{"document_id": 1}] * 3)
    assert [call.kwargs["ids"] for call in upsert.call_args_list] == [ids[:2], ids[2:]]
    assert (await store.get_by_ids(ids))["documents"] == texts
    await store.delete_chunks(ids)
    assert [call.kwargs["ids"] for call in delete.call_args_list] == [ids[:2], ids[2:]]
    assert not (await store.get_by_ids(ids))["ids"]


async def test_cancelled_chroma_upsert_joins_worker_before_cleanup(tmp_path, monkeypatch):
    store = ChromaKnowledgeStore(persist_dir=str(tmp_path / "chroma"))
    monkeypatch.setattr(store.client, "get_max_batch_size", lambda: 1)
    upsert = store.collection.upsert
    loop = asyncio.get_running_loop()
    entered, release = asyncio.Event(), Event()
    ids = ["first", "second"]

    def pause_second_batch(**kwargs):
        if kwargs["ids"] == ids[1:]:
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(timeout=5)
        upsert(**kwargs)

    monkeypatch.setattr(store.collection, "upsert", pause_second_batch)
    existing_tasks = asyncio.all_tasks()
    write = asyncio.create_task(
        store.upsert_chunks(
            ids=ids,
            embeddings=[[1.0, 0.0]] * 2,
            documents=ids,
            metadatas=[{"document_id": 1}] * 2,
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        write.cancel()
        for child in asyncio.all_tasks() - existing_tasks - {write}:
            child.cancel()  # 停机还会取消单独创建的写入 Task。
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not write.done(), "cleanup must not start while the cancelled writer is still active"
    finally:
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await write
    await store.delete_chunks(ids)
    assert not (await store.get_by_ids(ids))["ids"]


async def test_bm25_delete_failure_cancels_writer_and_propagates(monkeypatch, tmp_path):
    store = BM25KnowledgeIndex(index_dir=str(tmp_path), tokenizer="char")
    writer = Mock()
    writer.commit.side_effect = RuntimeError("write failed")
    monkeypatch.setattr(store, "_get_index", lambda: SimpleNamespace(writer=lambda **kwargs: writer))

    with pytest.raises(RuntimeError, match="write failed"):
        await store.delete_chunks(["old-generation"])
    writer.cancel.assert_called_once()


async def test_empty_chunk_deletion_does_not_open_storage(monkeypatch, tmp_path):
    bm25 = BM25KnowledgeIndex(index_dir=str(tmp_path), tokenizer="char")
    open_index = Mock(side_effect=AssertionError("empty deletion must not open storage"))
    monkeypatch.setattr(bm25, "_get_index", open_index)
    chroma = ChromaKnowledgeStore.__new__(ChromaKnowledgeStore)
    await bm25.delete_chunks([])
    await chroma.delete_chunks([])
    open_index.assert_not_called()
