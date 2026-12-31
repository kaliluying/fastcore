"""RAG P1-3 测试：Embedding 模型/维度/切块版本与 content_hash 治理。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.plugin.module_ai.chat import model_config_service
from app.plugin.module_ai.chat.schema import AiEmbeddingModelConfigUpdateSchema, AiModelConfigUpdateSchema
from app.plugin.module_ai.knowledge import document_lifecycle
from app.plugin.module_ai.knowledge.chroma_store import ChromaKnowledgeStore, EmbeddingDimensionMismatchError
from app.plugin.module_ai.knowledge.document_lifecycle import (
    KnowledgeDocumentLifecycle,
    compute_file_sha256,
    find_duplicate_document_ids,
)
from app.plugin.module_ai.knowledge.embedding import (
    EmbeddingModelRuntimeConfig,
    get_embedding_config_identity,
    infer_embedding_dim,
)
from app.plugin.module_ai.knowledge.model import KnowledgeBaseModel, KnowledgeChunkModel, KnowledgeDocumentModel
from app.plugin.module_ai.knowledge.retrieval import KnowledgeRetriever
from app.plugin.module_ai.knowledge.schema import compute_needs_reindex
from app.plugin.module_ai.knowledge.text_splitter import derive_chunker_version


class _FakeEmbeddingClient:
    def __init__(self, *, provider: str = "local", model_name: str = "BAAI/bge-small-zh-v1.5", dim: int = 4) -> None:
        self.provider = provider
        self.model_name = model_name
        self.dim = dim
        self.calls: list[list[str]] = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[0.1] * self.dim for _ in texts]


class _FakeChromaStore:
    def __init__(self, *, collection_name: str = "test_kb", existing_dim: int | None = None) -> None:
        self.collection_name = collection_name
        self.existing_dim = existing_dim
        self.upserted: list[dict] = []
        self.deleted_ids: list[str] = []
        self.query_model_names: list[str | None] = []

    async def upsert_chunks(self, *, ids, embeddings, documents, metadatas, model_name=None):
        if embeddings and self.existing_dim is not None and len(embeddings[0]) != self.existing_dim:
            raise EmbeddingDimensionMismatchError(
                collection_name=self.collection_name,
                expected_dim=self.existing_dim,
                actual_dim=len(embeddings[0]),
                model_name=model_name,
            )
        if embeddings:
            self.existing_dim = len(embeddings[0])
        self.upserted.append({"ids": ids, "embeddings": embeddings, "documents": documents, "metadatas": metadatas})

    async def query(self, *, query_embedding, knowledge_base_ids, top_k=5, model_name=None):
        self.query_model_names.append(model_name)
        if self.existing_dim is not None and len(query_embedding) != self.existing_dim:
            raise EmbeddingDimensionMismatchError(
                collection_name=self.collection_name,
                expected_dim=self.existing_dim,
                actual_dim=len(query_embedding),
                model_name=model_name,
            )
        return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

    async def delete_chunks(self, ids: list[str]):
        self.deleted_ids.extend(ids)

    async def delete_document(self, document_id: int):
        return None


class _FakeBM25Index:
    def __init__(self) -> None:
        self.added: list[dict] = []

    async def add_chunks(self, chunks: list[dict]) -> None:
        self.added.extend(chunks)

    async def delete_chunks(self, ids: list[str]) -> None:
        return None

    async def search(self, *, query: str, knowledge_base_ids: list[int], top_k: int = 5):
        return []


def test_compute_file_sha256_is_deterministic(tmp_path: Path) -> None:
    content = "FastCore RAG 治理测试内容\n第二行".encode()
    file_path = tmp_path / "sample.txt"
    file_path.write_bytes(content)

    first = compute_file_sha256(file_path)
    second = compute_file_sha256(file_path)
    assert first == second == hashlib.sha256(content).hexdigest()
    assert len(first) == 64


def test_derive_chunker_version_tracks_all_parameters() -> None:
    base = derive_chunker_version(
        chunk_size=1000, overlap=150, structure_aware=True, contextual_prefix=True, max_prefix_chars=160
    )
    assert base == derive_chunker_version(
        chunk_size=1000, overlap=150, structure_aware=True, contextual_prefix=True, max_prefix_chars=160
    )
    assert len(base) <= 64
    assert base != derive_chunker_version(
        chunk_size=800, overlap=150, structure_aware=True, contextual_prefix=True, max_prefix_chars=160
    )
    assert base != derive_chunker_version(
        chunk_size=1000, overlap=100, structure_aware=True, contextual_prefix=True, max_prefix_chars=160
    )
    assert base != derive_chunker_version(
        chunk_size=1000, overlap=150, structure_aware=False, contextual_prefix=True, max_prefix_chars=160
    )
    assert base != derive_chunker_version(
        chunk_size=1000, overlap=150, structure_aware=True, contextual_prefix=False, max_prefix_chars=160
    )
    assert base != derive_chunker_version(
        chunk_size=1000, overlap=150, structure_aware=True, contextual_prefix=True, max_prefix_chars=240
    )


def test_embedding_config_identity_and_dim_inference() -> None:
    local_cfg = EmbeddingModelRuntimeConfig(
        provider="local", local_model="BAAI/bge-small-zh-v1.5", base_url="", model="", api_key=""
    )
    assert get_embedding_config_identity(local_cfg) == ("local", "BAAI/bge-small-zh-v1.5")

    remote_cfg = EmbeddingModelRuntimeConfig(
        provider="remote",
        local_model="BAAI/bge-small-zh-v1.5",
        base_url="https://api.example.com/v1",
        model="text-embedding-3-small",
        api_key="sk-test",
    )
    assert get_embedding_config_identity(remote_cfg) == ("openai", "text-embedding-3-small")

    assert infer_embedding_dim([[0.1, 0.2, 0.3]]) == 3
    assert infer_embedding_dim([]) is None
    assert infer_embedding_dim(None) is None


def test_compute_needs_reindex_cases() -> None:
    provider = "local"
    model = "BAAI/bge-small-zh-v1.5"
    chunker = "struct-v1-cs1000-ov150-ctx1-p160"
    # 存量空字段 -> True
    assert compute_needs_reindex({}, current_provider=provider, current_model=model, current_chunker_version=chunker) is True
    assert (
        compute_needs_reindex(
            {
                "content_hash": None,
                "embedding_provider": "local",
                "embedding_model": "BAAI/bge-small-zh-v1.5",
                "embedding_dim": 512,
                "chunker_version": chunker,
            },
            current_provider=provider,
            current_model=model,
            current_chunker_version=chunker,
        )
        is True
    )
    # 完全一致 -> False
    matching = {
        "content_hash": "a" * 64,
        "embedding_provider": "local",
        "embedding_model": "BAAI/bge-small-zh-v1.5",
        "embedding_dim": 512,
        "chunker_version": chunker,
    }
    assert compute_needs_reindex(matching, current_provider=provider, current_model=model, current_chunker_version=chunker) is False
    # 模型/provider/维度/切块版本变更 -> True
    assert (
        compute_needs_reindex(
            {**matching, "embedding_model": "other-model"},
            current_provider=provider,
            current_model=model,
            current_chunker_version=chunker,
        )
        is True
    )
    assert (
        compute_needs_reindex(
            {**matching, "embedding_provider": "openai"},
            current_provider=provider,
            current_model=model,
            current_chunker_version=chunker,
        )
        is True
    )
    assert (
        compute_needs_reindex(
            {**matching, "chunker_version": "legacy-v1-cs1000-ov150-ctx0"},
            current_provider=provider,
            current_model=model,
            current_chunker_version=chunker,
        )
        is True
    )
    assert (
        compute_needs_reindex(
            matching,
            current_provider=provider,
            current_model=model,
            current_chunker_version=chunker,
            current_dim=1536,
        )
        is True
    )


def test_alembic_single_head_and_revision_chain() -> None:
    backend_dir = Path(__file__).resolve().parents[3]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "app" / "alembic"))
    script = ScriptDirectory.from_config(config)
    heads = script.get_heads()
    assert len(heads) == 1
    rev = script.get_revision("20261231_knowledge_version_hash")
    assert rev is not None
    assert rev.down_revision == "20261225_agent_chat_unification"
    ancestors = {entry.revision for entry in script.iterate_revisions(heads[0], "base")}
    assert "20261231_knowledge_version_hash" in ancestors


def test_chroma_store_new_collection_uses_cosine_and_existing_is_untouched(monkeypatch, tmp_path: Path) -> None:
    recorded: list[tuple] = []

    class _FakeCollection:
        def peek(self, limit: int = 1):
            return {"embeddings": [[0.1, 0.2, 0.3]]}

    class _NewCollectionClient:
        def __init__(self, *, path: str) -> None:
            self.path = path

        def get_collection(self, *, name: str):
            recorded.append(("get", name))
            raise ValueError("not found")

        def get_or_create_collection(self, *, name: str, metadata=None):
            recorded.append(("create", name, metadata))
            return _FakeCollection()

    class _ExistingCollectionClient:
        def __init__(self, *, path: str) -> None:
            self.path = path

        def get_collection(self, *, name: str):
            recorded.append(("get_existing", name))
            return _FakeCollection()

        def get_or_create_collection(self, *, name: str, metadata=None):
            raise AssertionError("should not recreate existing collection")

    monkeypatch.setattr("app.plugin.module_ai.knowledge.chroma_store.settings.CHROMA_PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr("app.plugin.module_ai.knowledge.chroma_store.settings.CHROMA_COLLECTION_NAME", "new_kb")

    import sys

    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=_NewCollectionClient))
    store_new = ChromaKnowledgeStore()
    assert recorded == [("get", "new_kb"), ("create", "new_kb", {"hnsw:space": "cosine"})]
    with pytest.raises(EmbeddingDimensionMismatchError) as exc_info:
        store_new.validate_embedding_dimension(5, model_name="other-model")
    assert "dim=5" in str(exc_info.value)
    assert "dim=3" in str(exc_info.value)
    assert "other-model" in str(exc_info.value)

    recorded.clear()
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=_ExistingCollectionClient))
    ChromaKnowledgeStore()
    assert recorded == [("get_existing", "new_kb")]


async def test_retrieval_marks_vector_degraded_on_dimension_mismatch() -> None:
    store = _FakeChromaStore(collection_name="kb_vec", existing_dim=512)
    embedder = _FakeEmbeddingClient(provider="openai", model_name="text-embedding-3-small", dim=1536)
    retriever = KnowledgeRetriever(
        mode="hybrid",
        chroma_store=cast("Any", store),
        bm25_index=cast("Any", _FakeBM25Index()),
        embedding_client=embedder,
        auto_adjust_alpha=False,
    )

    secret_query = "INTERNAL_SECRET_QUERY_TOKEN_123"
    _, diagnostics = await retriever.search_with_diagnostics(query=secret_query, knowledge_base_ids=[1])
    assert "vector" in diagnostics.degraded_backends
    assert store.query_model_names == ["text-embedding-3-small"]
    assert diagnostics.diagnostic_messages
    assert "维度不匹配" in diagnostics.diagnostic_messages[0]
    assert "512" in diagnostics.diagnostic_messages[0]
    assert "1536" in diagnostics.diagnostic_messages[0]
    assert "text-embedding-3-small" in diagnostics.diagnostic_messages[0]
    assert secret_query not in diagnostics.diagnostic_messages[0]


async def _create_temp_session_maker(tmp_path: Path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def test_index_document_persists_metadata_skips_when_unchanged_and_force_rebuilds(
    monkeypatch, tmp_path: Path
) -> None:
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    doc_file = upload_dir / "doc-1.txt"
    doc_file.write_text("FastCore 版本哈希与索引元数据治理示例文本。", encoding="utf-8")

    engine, sessions = await _create_temp_session_maker(tmp_path, "p1_3_index.db")
    monkeypatch.setattr(document_lifecycle, "async_db_session", sessions)
    monkeypatch.setattr(document_lifecycle, "UPLOAD_DIR", upload_dir)
    monkeypatch.setattr(document_lifecycle.settings, "RETRIEVAL_MODE", "hybrid")

    try:
        async with sessions() as db_session:
            kb = KnowledgeBaseModel(name="KB-P1-3")
            db_session.add(kb)
            await db_session.flush()
            doc = KnowledgeDocumentModel(
                knowledge_base_id=kb.id,
                file_name="doc-1.txt",
                file_path=str(doc_file),
                file_type="txt",
                file_size=doc_file.stat().st_size,
                parse_status="pending",
                index_status="pending",
            )
            db_session.add(doc)
            await db_session.commit()

            store = _FakeChromaStore()
            embedder = _FakeEmbeddingClient(provider="local", model_name="BAAI/bge-small-zh-v1.5", dim=8)
            bm25 = _FakeBM25Index()
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db_session, check_data_scope=False)
            lifecycle = KnowledgeDocumentLifecycle(
                auth,
                store=cast("Any", store),
                embedding_client=embedder,
                bm25_index=cast("Any", bm25),
            )

            with patch.object(
                document_lifecycle, "get_embedding_config_identity", return_value=("local", "BAAI/bge-small-zh-v1.5")
            ):
                first = await lifecycle.index_document(doc.id)
                assert first.content_hash == compute_file_sha256(doc_file)
                assert first.embedding_provider == "local"
                assert first.embedding_model == "BAAI/bge-small-zh-v1.5"
                assert first.embedding_dim == 8
                assert first.chunker_version == derive_chunker_version()
                assert first.needs_reindex is False
                assert len(embedder.calls) == 1

                # 非 force 且内容/版本完全一致 -> 幂等跳过
                second = await lifecycle.index_document(doc.id, force=False)
                assert len(embedder.calls) == 1
                assert second.content_hash == first.content_hash

                # 显式 force=True -> 强制重建
                third = await lifecycle.index_document(doc.id, force=True)
                assert len(embedder.calls) == 2
                assert third.chunk_count >= 1

            # 验证数据库持久化列
            refreshed = (
                await db_session.execute(select(KnowledgeDocumentModel).where(KnowledgeDocumentModel.id == doc.id))
            ).scalar_one()
            assert refreshed.content_hash == first.content_hash
            assert refreshed.embedding_provider == "local"
            assert refreshed.embedding_model == "BAAI/bge-small-zh-v1.5"
            assert refreshed.embedding_dim == 8
            assert refreshed.chunker_version == derive_chunker_version()
            chunks = (
                await db_session.execute(select(KnowledgeChunkModel).where(KnowledgeChunkModel.document_id == doc.id))
            ).scalars().all()
            assert len(chunks) >= 1

            # 同知识库重复 content_hash 只读检测；跨知识库同 hash 不应计入
            other_kb = KnowledgeBaseModel(name="KB-Other")
            db_session.add(other_kb)
            await db_session.flush()
            cross_kb_doc = KnowledgeDocumentModel(
                knowledge_base_id=other_kb.id,
                file_name="cross-kb.txt",
                file_path=str(doc_file),
                file_type="txt",
                file_size=doc_file.stat().st_size,
                content_hash=first.content_hash,
                parse_status="success",
                index_status="success",
            )
            dup_doc = KnowledgeDocumentModel(
                knowledge_base_id=kb.id,
                file_name="dup.txt",
                file_path=str(doc_file),
                file_type="txt",
                file_size=doc_file.stat().st_size,
                content_hash=first.content_hash,
                parse_status="success",
                index_status="success",
            )
            db_session.add_all([cross_kb_doc, dup_doc])
            await db_session.commit()
            dups = await find_duplicate_document_ids(
                db_session,
                knowledge_base_id=kb.id,
                content_hash=first.content_hash or "",
                exclude_document_id=doc.id,
            )
            assert dups == [dup_doc.id]
    finally:
        await engine.dispose()


async def test_model_switch_warns_without_blocking_when_documents_drifted(monkeypatch, tmp_path: Path) -> None:
    engine, sessions = await _create_temp_session_maker(tmp_path, "p1_3_drift.db")
    try:
        async with sessions() as db_session:
            kb = KnowledgeBaseModel(name="KB-Drift")
            deleted_kb = KnowledgeBaseModel(name="KB-Deleted", is_deleted=True)
            db_session.add_all([kb, deleted_kb])
            await db_session.flush()
            doc = KnowledgeDocumentModel(
                knowledge_base_id=kb.id,
                file_name="indexed.txt",
                file_type="txt",
                file_size=10,
                parse_status="success",
                index_status="success",
                content_hash="b" * 64,
                embedding_provider="local",
                embedding_model="old-local-model",
                embedding_dim=384,
                chunker_version="struct-v1-cs1000-ov150-ctx1-p160",
            )
            deleted_kb_doc = KnowledgeDocumentModel(
                knowledge_base_id=deleted_kb.id,
                file_name="deleted-kb-indexed.txt",
                file_type="txt",
                file_size=10,
                parse_status="success",
                index_status="success",
                content_hash="c" * 64,
                embedding_provider="local",
                embedding_model="old-local-model",
                embedding_dim=384,
                chunker_version="struct-v1-cs1000-ov150-ctx1-p160",
            )
            db_session.add_all([doc, deleted_kb_doc])
            await db_session.commit()

            monkeypatch.setattr(model_config_service, "_active_config", None)
            monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["api.example.test"])
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db_session, check_data_scope=False)

            # 更新聊天模型配置不应触发向量模型漂移告警
            chat_result = await model_config_service.update_model_config(
                auth,
                AiModelConfigUpdateSchema(
                    chat_protocol="openai",
                    openai_base_url="https://api.example.test/v1",
                    openai_model="gpt-4o-mini",
                    openai_api_key="sk-test-key",
                ),
            )
            assert chat_result.drifted_document_count == 0
            assert chat_result.embedding_drift_warning is None

            # 更新 Embedding 模型配置时应仅统计未删除知识库下的漂移文档
            result = await model_config_service.update_embedding_model_config(
                auth,
                AiEmbeddingModelConfigUpdateSchema(
                    embedding_provider="local",
                    local_embedding_model="BAAI/bge-m3",
                ),
            )
            assert result.embedding_provider == "local"
            assert result.local_embedding_model == "BAAI/bge-m3"
            assert result.drifted_document_count == 1
            assert result.embedding_drift_warning is not None
            assert "重建索引" in result.embedding_drift_warning
    finally:
        await engine.dispose()


async def test_chroma_store_invalidates_known_dim_on_delete_and_converts_upsert_dim_error(
    monkeypatch, tmp_path: Path
) -> None:
    import sys

    state: dict[str, Any] = {"dim": 3, "raise_upsert_dim": False}

    class _DynamicCollection:
        def peek(self, limit: int = 1):
            if state["dim"] is None:
                return {"embeddings": []}
            return {"embeddings": [[0.1] * state["dim"]]}

        def upsert(self, *, ids, embeddings, documents, metadatas):
            if state["raise_upsert_dim"]:
                raise ValueError("Collection expecting embedding with dimension of 3, got 5")
            state["dim"] = len(embeddings[0])

        def delete(self, **_kwargs):
            state["dim"] = None

    class _DynamicClient:
        def __init__(self, *, path: str) -> None:
            self.path = path

        def get_collection(self, *, name: str):
            return _DynamicCollection()

        def get_max_batch_size(self) -> int:
            return 100

    monkeypatch.setattr("app.plugin.module_ai.knowledge.chroma_store.settings.CHROMA_PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr("app.plugin.module_ai.knowledge.chroma_store.settings.CHROMA_COLLECTION_NAME", "dyn_kb")
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=_DynamicClient))

    store = ChromaKnowledgeStore()
    assert store.get_collection_dimension() == 3

    # delete_document 清空缓存并允许后续写入新维度
    await store.delete_document(1)
    assert store._known_dim is None
    await store.upsert_chunks(
        ids=["c1"],
        embeddings=[[0.1, 0.2, 0.3, 0.4]],
        documents=["doc"],
        metadatas=[{"knowledge_base_id": 1, "document_id": 1}],
        model_name="new-model",
    )
    assert store._known_dim == 4

    # delete_chunks 清空缓存
    await store.delete_chunks(["c1"])
    assert store._known_dim is None

    # upsert_chunks 捕获 Chroma 维度异常并转为 EmbeddingDimensionMismatchError
    state["dim"] = None
    state["raise_upsert_dim"] = True
    with pytest.raises(EmbeddingDimensionMismatchError) as exc_info:
        await store.upsert_chunks(
            ids=["c2"],
            embeddings=[[0.1, 0.2, 0.3, 0.4, 0.5]],
            documents=["doc"],
            metadatas=[{"knowledge_base_id": 1, "document_id": 1}],
            model_name="bad-dim-model",
        )
    assert exc_info.value.expected_dim == 3
    assert exc_info.value.actual_dim == 5
    assert exc_info.value.model_name == "bad-dim-model"


def test_chroma_store_does_not_mask_non_not_found_errors(monkeypatch, tmp_path: Path) -> None:
    import sys

    class _PermissionDeniedClient:
        def __init__(self, *, path: str) -> None:
            self.path = path

        def get_collection(self, *, name: str):
            raise PermissionError("chroma storage unreadable")

        def get_or_create_collection(self, *, name: str, metadata=None):
            raise AssertionError("must not fall back to get_or_create_collection on PermissionError")

    monkeypatch.setattr("app.plugin.module_ai.knowledge.chroma_store.settings.CHROMA_PERSIST_DIR", str(tmp_path))
    monkeypatch.setattr("app.plugin.module_ai.knowledge.chroma_store.settings.CHROMA_COLLECTION_NAME", "perm_kb")
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=_PermissionDeniedClient))

    with pytest.raises(PermissionError, match="chroma storage unreadable"):
        ChromaKnowledgeStore()
