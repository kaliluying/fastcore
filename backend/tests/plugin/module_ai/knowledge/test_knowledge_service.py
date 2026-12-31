from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_schema import AuthSchema
from app.core.exceptions import CustomException
from app.plugin.module_ai.knowledge.document_lifecycle import KnowledgeDocumentLifecycle, build_chroma_metadata
from app.plugin.module_ai.knowledge.schema import KnowledgeBaseOutSchema, RetrievalTestSchema
from app.plugin.module_ai.knowledge.service import KnowledgeService


def test_build_chroma_metadata_contains_required_filters():
    metadata = build_chroma_metadata(
        knowledge_base_id=3,
        document_id=9,
        chunk_index=2,
        file_name="handbook.md",
    )
    assert metadata == {
        "knowledge_base_id": 3,
        "document_id": 9,
        "chunk_index": 2,
        "file_name": "handbook.md",
    }


@pytest.mark.parametrize(("mode", "expected"), [("bm25", (False, True)), ("vector", (True, False))])
def test_index_cleanup_does_not_initialize_absent_inactive_stores(monkeypatch, tmp_path, mode, expected):
    from app.plugin.module_ai.knowledge import document_lifecycle as service_module

    monkeypatch.setattr(service_module.settings, "RETRIEVAL_MODE", mode)
    monkeypatch.setattr(service_module.settings, "CHROMA_PERSIST_DIR", str(tmp_path / "absent-chroma"))
    monkeypatch.setattr(service_module.settings, "BM25_INDEX_DIR", str(tmp_path / "absent-bm25"))
    assert KnowledgeDocumentLifecycle(AuthSchema(db=AsyncSession()))._index_backends_to_clean() == expected


def test_knowledge_base_output_exposes_index_status_counts():
    data = KnowledgeBaseOutSchema(
        id=1,
        name="产品资料",
        description=None,
        is_enabled=True,
        document_count=4,
        indexed_document_count=2,
        indexing_document_count=1,
        failed_document_count=1,
    )

    assert data.model_dump(
        include={"document_count", "indexed_document_count", "indexing_document_count", "failed_document_count"}
    ) == {
        "document_count": 4,
        "indexed_document_count": 2,
        "indexing_document_count": 1,
        "failed_document_count": 1,
    }


@pytest.mark.asyncio
async def test_bm25_indexing_skips_vector_dependencies_and_uses_chroma_ids(monkeypatch, tmp_path):
    """Verify BM25-only indexing avoids embeddings and retains shared chunk IDs."""
    from app.plugin.module_ai.knowledge import document_lifecycle as service_module

    knowledge_root = tmp_path / "knowledge"
    knowledge_root.mkdir()
    document_path = knowledge_root / "handbook.md"
    document_path.write_text("test document", encoding="utf-8")
    monkeypatch.setattr(service_module, "UPLOAD_DIR", knowledge_root)

    document = SimpleNamespace(
        id=9,
        knowledge_base_id=7,
        file_name="handbook.md",
        file_path=str(document_path),
        file_type="md",
        file_size=12,
        parse_status="pending",
        index_status="pending",
        error_message=None,
        pending_file=None,
        file_cleanup_paths=None,
    )

    class DocumentCrud:
        async def get_or_404(self, **_kwargs):
            return document

        async def update_status(self, _document_id, **kwargs):
            for field in ("parse_status", "index_status", "error_message", "parsed_at", "indexed_at"):
                if field in kwargs:
                    setattr(document, field, kwargs[field])
            return document

    class ChunkCrud:
        def __init__(self):
            self.chroma_ids = []

        async def list_by_document(self, _document_id):
            return []

        async def replace_chunks(self, *, knowledge_base_id, document_id, chunks, chroma_ids):
            self.chroma_ids = chroma_ids
            return [
                SimpleNamespace(
                    chroma_id=chroma_id,
                    content=content,
                    knowledge_base_id=knowledge_base_id,
                    document_id=document_id,
                    chunk_index=index,
                )
                for index, (content, chroma_id) in enumerate(zip(chunks, chroma_ids, strict=True))
            ]

    class VectorDependency:
        async def embed_texts(self, _texts):
            raise AssertionError("BM25-only indexing must not create embeddings")

        async def delete_document(self, _document_id):
            raise AssertionError("BM25-only indexing must not access Chroma")

        async def upsert_chunks(self, **_kwargs):
            raise AssertionError("BM25-only indexing must not access Chroma")

    class Bm25Index:
        def __init__(self):
            self.operations = []

        async def delete_by_document(self, document_id):
            self.operations.append(("delete", document_id))

        async def add_chunks(self, chunks):
            self.operations.append(("add", chunks))

    document_crud = DocumentCrud()
    chunk_crud = ChunkCrud()
    bm25_index = Bm25Index()

    async def extract_document_text(_file_path):
        return "第一段\n第二段"

    from app.plugin.module_ai.knowledge.text_splitter import StructuredChunk

    monkeypatch.setattr(service_module, "KnowledgeDocumentCRUD", lambda _auth: document_crud)
    monkeypatch.setattr(service_module, "KnowledgeChunkCRUD", lambda _auth: chunk_crud)
    monkeypatch.setattr(service_module, "extract_text", extract_document_text)
    monkeypatch.setattr(
        service_module,
        "split_text_structured",
        lambda _text, **_kwargs: [StructuredChunk("第一段"), StructuredChunk("第二段")],
    )
    monkeypatch.setattr(service_module.settings, "RETRIEVAL_MODE", "bm25")

    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = SimpleNamespace(rowcount=1)
    result = await KnowledgeDocumentLifecycle(
        AuthSchema(db=db),
        store=VectorDependency(),
        embedding_client=VectorDependency(),
        bm25_index=bm25_index,
    ).index_document(document.id)

    assert result.id == document.id
    assert [chunk["id"] for chunk in bm25_index.operations[0][1]] == chunk_crud.chroma_ids
    assert db.commit.await_count == 4


@pytest.mark.asyncio
async def test_delete_document_validates_all_ids_before_deleting_external_indexes(monkeypatch):
    """Reject mixed-scope deletes before touching Chroma, BM25, or database rows."""
    from app.plugin.module_ai.knowledge import document_lifecycle as service_module

    class DocumentCrud:
        def __init__(self):
            self.deleted_ids = []

        async def get_list(self, **_kwargs):
            return [SimpleNamespace(id=41, index_status="success")]

        async def delete(self, ids):
            self.deleted_ids.append(ids)

    class ChunkCrud:
        def __init__(self):
            self.deleted_ids = []

        async def get_list(self, **_kwargs):
            return [SimpleNamespace(id=501)]

        async def delete(self, ids):
            self.deleted_ids.append(ids)

    class Store:
        def __init__(self):
            self.deleted_document_ids = []

        async def delete_document(self, document_id):
            self.deleted_document_ids.append(document_id)

    class Bm25Index:
        def __init__(self):
            self.deleted_document_ids = []

        async def delete_by_document(self, document_id):
            self.deleted_document_ids.append(document_id)

    document_crud = DocumentCrud()
    chunk_crud = ChunkCrud()
    store = Store()
    bm25_index = Bm25Index()
    monkeypatch.setattr(service_module, "KnowledgeDocumentCRUD", lambda _auth: document_crud)
    monkeypatch.setattr(service_module, "KnowledgeChunkCRUD", lambda _auth: chunk_crud)
    monkeypatch.setattr(service_module.settings, "RETRIEVAL_MODE", "hybrid")

    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = SimpleNamespace(rowcount=1)
    db.get.return_value = SimpleNamespace(file_path=None, file_cleanup_paths=None, pending_file=None)
    service = KnowledgeDocumentLifecycle(AuthSchema(db=db), store=store, bm25_index=bm25_index)
    with pytest.raises(CustomException) as error:
        await service.delete_document([41, 99])

    assert error.value.status_code == 403
    assert store.deleted_document_ids == []
    assert bm25_index.deleted_document_ids == []
    assert chunk_crud.deleted_ids == []
    assert document_crud.deleted_ids == []

    await service.delete_document([41])
    assert store.deleted_document_ids == [41]
    assert bm25_index.deleted_document_ids == [41]
    assert chunk_crud.deleted_ids == [[501]]
    assert document_crud.deleted_ids == [[41]]


@pytest.mark.asyncio
async def test_bm25_retrieval_test_skips_vector_dependencies(monkeypatch):
    """Verify the retrieval test endpoint uses the configured BM25 index directly."""
    from app.plugin.module_ai.knowledge import service as service_module

    class VectorDependency:
        async def embed_texts(self, _texts):
            raise AssertionError("BM25-only querying must not create embeddings")

    class Bm25Index:
        async def search(self, **_kwargs):
            return [
                {
                    "chunk_id": "kb-1-doc-2-0",
                    "content": "考勤制度规定",
                    "score": 8.5,
                    "knowledge_base_id": 1,
                    "document_id": 2,
                    "chunk_index": 0,
                    "file_name": "attendance.md",
                }
            ]

    monkeypatch.setattr(service_module.settings, "RETRIEVAL_MODE", "bm25")
    monkeypatch.setattr(
        service_module.KnowledgeRetriever,
        "_filter_persisted_results",
        AsyncMock(side_effect=lambda results, _ids: results),
    )
    result = await KnowledgeService(
        AuthSchema(db=AsyncSession()),
        store=VectorDependency(),
        embedding_client=VectorDependency(),
        bm25_index=Bm25Index(),
    ).query_retrieval(RetrievalTestSchema(query="考勤制度", knowledge_base_ids=[1]))

    assert result["query"] == "考勤制度"
    assert result["retrieval_mode"] == "bm25"
    assert result["alpha_used"] == 0.0
    assert result["query_type"] is None
    assert result["degraded_backends"] == []
    assert result["filtered_count"] == 0
    assert result["deduplicated_count"] == 0
    assert isinstance(result["elapsed_ms"], float)
    assert result["results"] == [
        {
            "content": "考勤制度规定",
            "metadata": {
                "knowledge_base_id": 1,
                "document_id": 2,
                "chunk_index": 0,
                "file_name": "attendance.md",
            },
            "score": 8.5,
            "bm25_score": 8.5,
            "bm25_rank": 1,
        }
    ]


@pytest.mark.asyncio
async def test_public_access_check_deduplicates_and_rejects_inaccessible_ids(monkeypatch):
    from app.plugin.module_ai.knowledge import public

    requested = []

    class BaseCrud:
        async def get_list(self, *, search):
            requested.append(search)
            return [SimpleNamespace(id=1), SimpleNamespace(id=2)]

    monkeypatch.setattr(public, "KnowledgeBaseCRUD", lambda _auth: BaseCrud())
    auth = SimpleNamespace(user=SimpleNamespace(id=7), db=object())

    assert await public.accessible_knowledge_base_ids(auth, [1, 1, 2]) == [1, 2]
    assert requested == [{"id": ("in", [1, 2])}]

    class RestrictedBaseCrud:
        async def get_list(self, *, search):
            return [SimpleNamespace(id=1)]

    monkeypatch.setattr(public, "KnowledgeBaseCRUD", lambda _auth: RestrictedBaseCrud())
    with pytest.raises(CustomException) as error:
        await public.accessible_knowledge_base_ids(auth, [1, 3])
    assert error.value.status_code == 403


@pytest.mark.asyncio
async def test_hybrid_retrieval_response_uses_knowledge_search_results(monkeypatch):
    from app.plugin.module_ai.knowledge import service as service_module

    class EmbeddingClient:
        async def embed_texts(self, texts):
            assert texts == ["合同解除依据"]
            return [[0.25, 0.75]]

    class ChromaStore:
        async def query(self, *, query_embedding, knowledge_base_ids, top_k):
            assert query_embedding == [0.25, 0.75]
            assert knowledge_base_ids == [1]
            assert top_k == 20
            return {
                "ids": [["chunk-1"]],
                "documents": [["向量召回内容"]],
                "metadatas": [[{"knowledge_base_id": 1, "document_id": 8}]],
                "distances": [[0.12]],
            }

    class Bm25Index:
        async def search(self, *, query, knowledge_base_ids, top_k):
            assert query == "合同解除依据"
            assert knowledge_base_ids == [1]
            assert top_k == 20
            return [
                {
                    "chunk_id": "chunk-1",
                    "content": "关键词召回内容",
                    "score": 6.5,
                    "knowledge_base_id": 1,
                    "document_id": 8,
                    "chunk_index": 0,
                    "file_name": "contract.md",
                }
            ]

    monkeypatch.setattr(service_module.settings, "RETRIEVAL_MODE", "hybrid")
    monkeypatch.setattr(service_module.settings, "HYBRID_ALPHA", 0.5)
    monkeypatch.setattr(service_module.settings, "RETRIEVAL_CANDIDATE_MULTIPLIER", 4)
    monkeypatch.setattr(service_module.settings, "RETRIEVAL_AUTO_ADJUST_ALPHA", False)
    monkeypatch.setattr(
        service_module.KnowledgeRetriever,
        "_filter_persisted_results",
        AsyncMock(side_effect=lambda results, _ids: results),
    )
    result = await KnowledgeService(
        AuthSchema(db=AsyncSession()),
        store=ChromaStore(),
        embedding_client=EmbeddingClient(),
        bm25_index=Bm25Index(),
    ).query_retrieval(RetrievalTestSchema(query="合同解除依据", knowledge_base_ids=[1], top_k=5))

    assert result["retrieval_mode"] == "hybrid"
    assert result["alpha_used"] == 0.5
    assert result["degraded_backends"] == []
    assert isinstance(result["elapsed_ms"], float)
    assert result["results"] == [
        {
            "content": "向量召回内容",
            "metadata": {
                "knowledge_base_id": 1,
                "document_id": 8,
                "vector_distance": 0.12,
                "bm25_score": 6.5,
            },
            "distance": 0.12,
            "score": round(1.0 / 61, 6),
            "rrf_score": round(1.0 / 61, 6),
            "bm25_score": 6.5,
            "vector_score": round(1.0 / 1.12, 6),
            "vector_rank": 1,
            "bm25_rank": 1,
        }
    ]
