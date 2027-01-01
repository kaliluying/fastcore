"""RAG P2 测试：BM25 file_name 联合检索与 Parent-Child 父子分块。"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from whoosh import index as whoosh_index
from whoosh.analysis import LowercaseFilter, RegexTokenizer
from whoosh.fields import ID, STORED, TEXT, Schema

from app.core.base_model import MappedBase
from app.core.base_schema import AuthSchema
from app.plugin.module_ai.config import AiPluginSettings
from app.plugin.module_ai.knowledge import document_lifecycle, retrieval
from app.plugin.module_ai.knowledge.bm25_index import BM25KnowledgeIndex
from app.plugin.module_ai.knowledge.document_lifecycle import KnowledgeDocumentLifecycle
from app.plugin.module_ai.knowledge.model import (
    KnowledgeBaseModel,
    KnowledgeChunkModel,
    KnowledgeDocumentModel,
    KnowledgeParentChunkModel,
)
from app.plugin.module_ai.knowledge.retrieval import KnowledgeRetriever
from app.plugin.module_ai.knowledge.text_splitter import derive_chunker_version, split_text_parent_child


class _FakeEmbeddingClient:
    def __init__(self, *, provider: str = "local", model_name: str = "bge-small", dim: int = 4) -> None:
        self.provider = provider
        self.model_name = model_name
        self.dim = dim
        self.calls: list[list[str]] = []

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[0.2] * self.dim for _ in texts]


class _FakeChromaStore:
    def __init__(self) -> None:
        self.upserted: list[dict] = []
        self.deleted_ids: list[str] = []
        self.deleted_docs: list[int] = []

    async def upsert_chunks(self, *, ids, embeddings, documents, metadatas, model_name=None):
        self.upserted.append({"ids": ids, "embeddings": embeddings, "documents": documents, "metadatas": metadatas})

    async def delete_chunks(self, ids: list[str]):
        self.deleted_ids.extend(ids)

    async def delete_document(self, document_id: int):
        self.deleted_docs.append(document_id)


class _FakeBM25Store:
    def __init__(self, search_results: list[dict] | None = None) -> None:
        self.added: list[dict] = []
        self.deleted_ids: list[str] = []
        self.deleted_docs: list[int] = []
        self.search_results = search_results or []

    async def add_chunks(self, chunks: list[dict]) -> None:
        self.added.extend(chunks)

    async def delete_chunks(self, ids: list[str]) -> None:
        self.deleted_ids.extend(ids)

    async def delete_by_document(self, document_id: int) -> None:
        self.deleted_docs.append(document_id)

    async def search(self, *, query: str, knowledge_base_ids: list[int], top_k: int = 20):
        return self.search_results[:top_k]


# ---------------------------------------------------------------------------
# 1. BM25 file_name 联合检索与旧索引兼容测试
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_bm25_filename_joint_search_hits_when_body_misses(tmp_path: Path) -> None:
    idx = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25"), tokenizer="jieba", filename_boost=1.5)
    await idx.add_chunks(
        [
            {
                "id": "c-target",
                "content": "[报销制度说明.md > 差旅标准]\n员工出差需提前申请并保留合规发票。",
                "display_content": "员工出差需提前申请并保留合规发票。",
                "knowledge_base_id": 1,
                "document_id": 10,
                "chunk_index": 0,
                "file_name": "2026年差旅报销审批手册.pdf",
            },
            {
                "id": "c-other",
                "content": "[办公指南.md]\n会议室预定需提前一天在系统提交。",
                "display_content": "会议室预定需提前一天在系统提交。",
                "knowledge_base_id": 1,
                "document_id": 11,
                "chunk_index": 0,
                "file_name": "日常行政管理规范.pdf",
            },
        ]
    )

    results = await idx.search(query="审批手册", knowledge_base_ids=[1], top_k=5)
    assert results
    assert results[0]["chunk_id"] == "c-target"
    # display_content 必须保持干净正文，不泄露上下文前缀。
    assert results[0]["content"] == "员工出差需提前申请并保留合规发票。"
    assert not results[0]["content"].startswith("[")


@pytest.mark.anyio
async def test_bm25_filename_boost_affects_ranking(tmp_path: Path) -> None:
    idx_high = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25_high"), tokenizer="char", filename_boost=5.0)
    idx_zero = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25_zero"), tokenizer="char", filename_boost=0.0)
    docs = [
        {
            "id": "c-name",
            "content": "通用背景说明文档，不包含目标关键词。",
            "display_content": "通用背景说明文档，不包含目标关键词。",
            "knowledge_base_id": 1,
            "document_id": 1,
            "chunk_index": 0,
            "file_name": "安全规范手册.md",
        },
        {
            "id": "c-body",
            "content": "这里提到一次安全规范相关条文。",
            "display_content": "这里提到一次安全规范相关条文。",
            "knowledge_base_id": 1,
            "document_id": 2,
            "chunk_index": 0,
            "file_name": "misc.md",
        },
    ]
    await idx_high.add_chunks(docs)
    await idx_zero.add_chunks(docs)

    high_res = await idx_high.search(query="安全规范", knowledge_base_ids=[1], top_k=5)
    assert high_res[0]["chunk_id"] == "c-name"

    zero_res = await idx_zero.search(query="安全规范", knowledge_base_ids=[1], top_k=5)
    assert [r["chunk_id"] for r in zero_res] == ["c-body"]


def test_bm25_fallback_query_covers_content_and_filename(tmp_path: Path) -> None:
    idx = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25_fb"), tokenizer="char", filename_boost=1.5)
    q = idx._build_fallback_query("报销 (手册)!", fields=["content", "file_name_index"])
    rendered = str(q)
    assert "content:" in rendered
    assert "file_name_index:" in rendered


@pytest.mark.anyio
async def test_bm25_backward_compatible_with_legacy_index_without_indexed_filename(tmp_path: Path) -> None:
    legacy_dir = tmp_path / "legacy_bm25"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    analyzer = RegexTokenizer(re.compile(r"[一-龥]|[a-zA-Z]+|\d+")) | LowercaseFilter()
    legacy_schema = Schema(
        chunk_id=ID(stored=True, unique=True),
        content=TEXT(stored=True, analyzer=analyzer),
        knowledge_base_id=ID(stored=True),
        document_id=ID(stored=True),
        chunk_index=STORED(),
        file_name=STORED(),
    )
    ix = whoosh_index.create_in(str(legacy_dir), legacy_schema)
    writer = ix.writer()
    writer.add_document(
        chunk_id="legacy-1",
        content="存量知识库文档正文内容",
        knowledge_base_id="1",
        document_id="100",
        chunk_index=0,
        file_name="存量专属文件名.txt",
    )
    writer.commit()
    ix.close()

    # 打开旧索引并检索，不应抛 UnknownFieldError / IndexingError。
    idx = BM25KnowledgeIndex(index_dir=str(legacy_dir), tokenizer="char", filename_boost=1.5)
    hits = await idx.search(query="存量知识库", knowledge_base_ids=[1], top_k=5)
    assert len(hits) == 1
    assert hits[0]["chunk_id"] == "legacy-1"

    # 向旧索引增量写入新文档时，应自动安全添加 file_name_index 字段并支持文件名检索。
    await idx.add_chunks(
        [
            {
                "id": "new-1",
                "content": "新增正文没有关键词",
                "display_content": "新增正文没有关键词",
                "knowledge_base_id": 1,
                "document_id": 101,
                "chunk_index": 0,
                "file_name": "量子部署指南.md",
            }
        ]
    )
    new_hits = await idx.search(query="量子部署", knowledge_base_ids=[1], top_k=5)
    assert new_hits and new_hits[0]["chunk_id"] == "new-1"


# ---------------------------------------------------------------------------
# 2. 配置校验与 derive_chunker_version 兼容性测试
# ---------------------------------------------------------------------------


def test_config_validation_for_parent_child_and_filename_boost() -> None:
    with pytest.raises(ValidationError):
        AiPluginSettings(BM25_FILENAME_BOOST=-0.1)
    with pytest.raises(ValidationError):
        AiPluginSettings(BM25_FILENAME_BOOST=float("nan"))
    with pytest.raises(ValidationError):
        AiPluginSettings(PARENT_CHUNK_SIZE=1000, CHILD_CHUNK_SIZE=1000)
    with pytest.raises(ValidationError):
        AiPluginSettings(PARENT_CHUNK_SIZE=1000, PARENT_CHUNK_OVERLAP=1000)
    with pytest.raises(ValidationError):
        AiPluginSettings(CHILD_CHUNK_SIZE=400, CHILD_CHUNK_OVERLAP=400)


def test_derive_chunker_version_zero_impact_when_parent_child_disabled() -> None:
    flat_default = derive_chunker_version(
        chunk_size=1000,
        overlap=150,
        structure_aware=True,
        contextual_prefix=True,
        max_prefix_chars=160,
        parent_child_enabled=False,
    )
    assert flat_default == "struct-v1-cs1000-ov150-ctx1-p160"

    flat_no_ctx = derive_chunker_version(
        chunk_size=1000,
        overlap=150,
        structure_aware=True,
        contextual_prefix=False,
        max_prefix_chars=160,
        parent_child_enabled=False,
    )
    assert flat_no_ctx == "struct-v1-cs1000-ov150-ctx0"

    pc_v1 = derive_chunker_version(
        chunk_size=1000,
        overlap=150,
        structure_aware=True,
        contextual_prefix=True,
        max_prefix_chars=160,
        parent_child_enabled=True,
        parent_chunk_size=2000,
        parent_chunk_overlap=200,
        child_chunk_size=400,
        child_chunk_overlap=80,
    )
    pc_v2 = derive_chunker_version(
        chunk_size=1000,
        overlap=150,
        structure_aware=True,
        contextual_prefix=True,
        max_prefix_chars=160,
        parent_child_enabled=True,
        parent_chunk_size=1600,
        parent_chunk_overlap=200,
        child_chunk_size=400,
        child_chunk_overlap=80,
    )
    assert pc_v1 != flat_default
    assert pc_v1 != pc_v2
    assert len(pc_v1) <= 64
    assert len(pc_v2) <= 64


# ---------------------------------------------------------------------------
# 3. split_text_parent_child 切块测试
# ---------------------------------------------------------------------------


def test_split_text_parent_child_hierarchy_and_edge_cases() -> None:
    empty_parents, empty_children = split_text_parent_child("   \n\t  ")
    assert empty_parents == []
    assert empty_children == []

    with pytest.raises(ValueError):
        split_text_parent_child("abc", parent_chunk_size=500, child_chunk_size=500)

    text = (
        "# 系统设计\n\n"
        + ("这是架构说明段落。" * 30)
        + "\n\n## 数据库表\n\n"
        + "| 列名 | 类型 |\n| --- | --- |\n"
        + "\n".join(f"| col_{i} | varchar({i}) |" for i in range(15))
        + "\n\n## 代码示例\n\n```python\n"
        + "\n".join(f"x_{i} = {i}" for i in range(20))
        + "\n```\n"
    )
    parents, children = split_text_parent_child(
        text,
        parent_chunk_size=600,
        parent_overlap=60,
        child_chunk_size=180,
        child_overlap=30,
        structure_aware=True,
    )
    assert len(parents) >= 2
    assert len(children) >= len(parents)
    parent_indices = {p.parent_index for p in parents}
    for child in children:
        assert child.parent_index in parent_indices
    assert [c.chunk_index for c in children] == list(range(len(children)))
    assert any("系统设计" in c.section_path for c in children)
    assert any("```python" in c.content for c in children)


# ---------------------------------------------------------------------------
# 4. 入库、重索引、删除与孤儿父块清理测试
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_parent_child_lifecycle_index_reindex_and_delete(tmp_path: Path) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    doc_file = tmp_path / "handbook.md"
    doc_file.write_text(
        "# 操作手册\n\n" + ("重要步骤说明需要保留足够上下文信息。" * 40),
        encoding="utf-8",
    )

    store = cast("Any", _FakeChromaStore())
    bm25 = cast("Any", _FakeBM25Store())
    emb = cast("Any", _FakeEmbeddingClient())

    async with session_factory() as db:
        kb = KnowledgeBaseModel(name="KB-PC", description="test", is_enabled=True)
        db.add(kb)
        await db.flush()
        doc = KnowledgeDocumentModel(
            knowledge_base_id=kb.id,
            file_name="handbook.md",
            file_path=str(doc_file),
            file_type="md",
            file_size=doc_file.stat().st_size,
            parse_status="pending",
            index_status="pending",
        )
        db.add(doc)
        await db.commit()
        doc_id = doc.id

    with (
        patch.object(document_lifecycle, "UPLOAD_DIR", tmp_path),
        patch.object(document_lifecycle.settings, "PARENT_CHILD_ENABLED", True),
        patch.object(document_lifecycle.settings, "PARENT_CHUNK_SIZE", 500),
        patch.object(document_lifecycle.settings, "PARENT_CHUNK_OVERLAP", 50),
        patch.object(document_lifecycle.settings, "CHILD_CHUNK_SIZE", 180),
        patch.object(document_lifecycle.settings, "CHILD_CHUNK_OVERLAP", 30),
        patch.object(document_lifecycle.settings, "RETRIEVAL_MODE", "hybrid"),
        patch.object(document_lifecycle.settings, "CHUNK_CONTEXTUAL_PREFIX", True),
    ):
        async with session_factory() as db:
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db, check_data_scope=False)
            lifecycle = KnowledgeDocumentLifecycle(auth, store=store, embedding_client=emb, bm25_index=bm25)
            await lifecycle.index_document(doc_id, force=True)

        async with session_factory() as db:
            parents = (
                await db.execute(
                    select(KnowledgeParentChunkModel).where(KnowledgeParentChunkModel.document_id == doc_id)
                )
            ).scalars().all()
            chunks = (
                await db.execute(select(KnowledgeChunkModel).where(KnowledgeChunkModel.document_id == doc_id))
            ).scalars().all()
            assert len(parents) >= 1
            assert len(chunks) >= len(parents)
            parent_ids = {p.id for p in parents}
            assert all(c.parent_chunk_id in parent_ids for c in chunks)
            # 索引写入的是子块且 BM25 展示正文无前缀泄露。
            assert len(bm25.added) == len(chunks)
            assert all(not item["display_content"].startswith("[") for item in bm25.added)

        # 第二次重建索引：旧父块被替换，不产生孤儿父块。
        async with session_factory() as db:
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db, check_data_scope=False)
            lifecycle = KnowledgeDocumentLifecycle(auth, store=store, embedding_client=emb, bm25_index=bm25)
            await lifecycle.index_document(doc_id, force=True)

        async with session_factory() as db:
            parents_after = (
                await db.execute(
                    select(KnowledgeParentChunkModel).where(KnowledgeParentChunkModel.document_id == doc_id)
                )
            ).scalars().all()
            chunks_after = (
                await db.execute(select(KnowledgeChunkModel).where(KnowledgeChunkModel.document_id == doc_id))
            ).scalars().all()
            assert len(parents_after) == len(parents)
            new_parent_ids = {p.id for p in parents_after}
            assert all(c.parent_chunk_id in new_parent_ids for c in chunks_after)

        # 删除文档：同步软删父块，不留未删除孤儿。
        async with session_factory() as db:
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db, check_data_scope=False)
            lifecycle = KnowledgeDocumentLifecycle(auth, store=store, embedding_client=emb, bm25_index=bm25)
            await lifecycle.delete_document([doc_id])

        async with session_factory() as db:
            active_parents = (
                await db.execute(
                    select(KnowledgeParentChunkModel).where(
                        KnowledgeParentChunkModel.document_id == doc_id,
                        KnowledgeParentChunkModel.is_deleted.is_(False),
                    )
                )
            ).scalars().all()
            assert active_parents == []

    await engine.dispose()


# ---------------------------------------------------------------------------
# 5. 检索回填、同父去重、父块缺失回退与扁平文档 0 额外查询测试
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_retrieval_parent_hydration_dedup_and_fallback() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as db:
        kb = KnowledgeBaseModel(name="KB-R", description="r", is_enabled=True)
        db.add(kb)
        await db.flush()
        doc = KnowledgeDocumentModel(
            knowledge_base_id=kb.id,
            file_name="spec.md",
            file_type="md",
            parse_status="success",
            index_status="success",
        )
        db.add(doc)
        await db.flush()
        parent = KnowledgeParentChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_index=2,
            section_path="核心章节",
            content="这是完整的父段落正文，包含子块A与子块B的全部上下文。",
            token_count=26,
        )
        db.add(parent)
        await db.flush()
        c1 = KnowledgeChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_chunk_id=parent.id,
            chunk_index=5,
            content="子块A命中文本",
            token_count=7,
            chroma_id="ch-a",
        )
        c2 = KnowledgeChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_chunk_id=parent.id,
            chunk_index=6,
            content="子块B命中文本",
            token_count=7,
            chroma_id="ch-b",
        )
        c_missing_parent = KnowledgeChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_chunk_id=999999,
            chunk_index=7,
            content="父块缺失回退子块",
            token_count=9,
            chroma_id="ch-orphan",
        )
        c_flat = KnowledgeChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_chunk_id=None,
            chunk_index=8,
            content="普通扁平子块",
            token_count=6,
            chroma_id="ch-flat",
        )
        db.add_all([c1, c2, c_missing_parent, c_flat])
        await db.commit()
        kb_id, doc_id = kb.id, doc.id

    bm25_mock = cast(
        "Any",
        _FakeBM25Store(
            search_results=[
            {
                "chunk_id": "ch-a",
                "content": "子块A命中文本",
                "score": 9.0,
                "knowledge_base_id": kb_id,
                "document_id": doc_id,
                "chunk_index": 5,
                "file_name": "spec.md",
            },
            {
                "chunk_id": "ch-b",
                "content": "子块B命中文本",
                "score": 7.0,
                "knowledge_base_id": kb_id,
                "document_id": doc_id,
                "chunk_index": 6,
                "file_name": "spec.md",
            },
            {
                "chunk_id": "ch-orphan",
                "content": "父块缺失回退子块",
                "score": 5.0,
                "knowledge_base_id": kb_id,
                "document_id": doc_id,
                "chunk_index": 7,
                "file_name": "spec.md",
            },
        ]
        ),
    )

    with patch.object(retrieval, "async_db_session", session_factory):
        retriever = KnowledgeRetriever(mode="bm25", bm25_index=bm25_mock, top_k=5)
        results, diag = await retriever.search_with_diagnostics(query="测试", knowledge_base_ids=[kb_id])

    assert len(results) == 2
    assert diag.deduplicated_count == 1
    first = results[0]
    assert first.chunk_id == "ch-a"
    assert first.metadata["chunk_index"] == 5
    assert first.metadata["document_id"] == doc_id
    assert first.content == "这是完整的父段落正文，包含子块A与子块B的全部上下文。"
    assert first.matched_child_snippet == "子块A命中文本"
    assert first.parent_chunk_index == 2
    # 父块缺失时优雅回退到子块正文。
    second = results[1]
    assert second.chunk_id == "ch-orphan"
    assert second.content == "父块缺失回退子块"
    assert second.matched_child_snippet is None

    # 扁平文档：parent_chunk_ids 为空，不触发任何父块表查询。
    flat_bm25 = cast(
        "Any",
        _FakeBM25Store(
            search_results=[
                {
                    "chunk_id": "ch-flat",
                    "content": "普通扁平子块",
                    "score": 8.0,
                    "knowledge_base_id": kb_id,
                    "document_id": doc_id,
                    "chunk_index": 8,
                    "file_name": "spec.md",
                }
            ]
        ),
    )
    with (
        patch.object(retrieval, "async_db_session", session_factory),
        patch.object(KnowledgeRetriever, "_hydrate_parent_chunks", side_effect=AssertionError("must not query parent")),
    ):
        flat_retriever = KnowledgeRetriever(mode="bm25", bm25_index=flat_bm25, top_k=5)
        flat_results = await flat_retriever.search(query="扁平", knowledge_base_ids=[kb_id])
    assert len(flat_results) == 1
    assert flat_results[0].content == "普通扁平子块"

    await engine.dispose()


# ---------------------------------------------------------------------------
# 6. Alembic 单 head 与迁移结构测试
# ---------------------------------------------------------------------------


def test_alembic_single_head_and_parent_child_revision() -> None:
    backend_root = Path(__file__).resolve().parents[3]
    cfg = Config(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "app" / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1
    assert heads[0] == "20270102_memory_context_hardening"


# ---------------------------------------------------------------------------
# 7. 审查收口回归测试（P2-1 / P2-2 / P2-3 / Nit-1）
# ---------------------------------------------------------------------------


def test_bm25_effective_filename_boost_guards_non_finite(tmp_path: Path) -> None:
    for bad in (float("inf"), float("-inf"), float("nan")):
        idx = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25_nf"), tokenizer="char", filename_boost=bad)
        assert idx._effective_filename_boost() == 1.5
    idx_neg = BM25KnowledgeIndex(index_dir=str(tmp_path / "bm25_neg"), tokenizer="char", filename_boost=-2.0)
    assert idx_neg._effective_filename_boost() == 0.0


@pytest.mark.anyio
async def test_parent_dedup_runs_before_max_chunks_per_doc_quota() -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    async with session_factory() as db:
        kb = KnowledgeBaseModel(name="KB-Quota", description="q", is_enabled=True)
        db.add(kb)
        await db.flush()
        doc = KnowledgeDocumentModel(
            knowledge_base_id=kb.id,
            file_name="quota.md",
            file_type="md",
            parse_status="success",
            index_status="success",
        )
        db.add(doc)
        await db.flush()
        p1 = KnowledgeParentChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_index=0,
            content="父段落一完整内容",
            token_count=8,
        )
        p2 = KnowledgeParentChunkModel(
            knowledge_base_id=kb.id,
            document_id=doc.id,
            parent_index=1,
            content="父段落二完整内容",
            token_count=8,
        )
        db.add_all([p1, p2])
        await db.flush()
        db.add_all(
            [
                KnowledgeChunkModel(
                    knowledge_base_id=kb.id,
                    document_id=doc.id,
                    parent_chunk_id=p1.id,
                    chunk_index=0,
                    content="p1-c0",
                    token_count=5,
                    chroma_id="p1-c0",
                ),
                KnowledgeChunkModel(
                    knowledge_base_id=kb.id,
                    document_id=doc.id,
                    parent_chunk_id=p1.id,
                    chunk_index=1,
                    content="p1-c1",
                    token_count=5,
                    chroma_id="p1-c1",
                ),
                KnowledgeChunkModel(
                    knowledge_base_id=kb.id,
                    document_id=doc.id,
                    parent_chunk_id=p2.id,
                    chunk_index=2,
                    content="p2-c0",
                    token_count=5,
                    chroma_id="p2-c0",
                ),
            ]
        )
        await db.commit()
        kb_id, doc_id = kb.id, doc.id

    bm25_mock = cast(
        "Any",
        _FakeBM25Store(
            search_results=[
                {"chunk_id": "p1-c0", "content": "p1-c0", "score": 10.0, "knowledge_base_id": kb_id, "document_id": doc_id, "chunk_index": 0, "file_name": "quota.md"},
                {"chunk_id": "p1-c1", "content": "p1-c1", "score": 9.0, "knowledge_base_id": kb_id, "document_id": doc_id, "chunk_index": 1, "file_name": "quota.md"},
                {"chunk_id": "p2-c0", "content": "p2-c0", "score": 8.0, "knowledge_base_id": kb_id, "document_id": doc_id, "chunk_index": 2, "file_name": "quota.md"},
            ]
        ),
    )

    with patch.object(retrieval, "async_db_session", session_factory):
        retriever = KnowledgeRetriever(mode="bm25", bm25_index=bm25_mock, top_k=5, max_chunks_per_doc=2)
        results, diag = await retriever.search_with_diagnostics(query="配额", knowledge_base_ids=[kb_id])

    # 若先按 max_chunks_per_doc=2 折叠，p1-c0 与 p1-c1 会先占满配额导致 p2-c0 丢失；
    # 正确顺序应先同父去重，再按文档配额保留 p1 与 p2 两条父段结果。
    assert [item.chunk_id for item in results] == ["p1-c0", "p2-c0"]
    assert [item.content for item in results] == ["父段落一完整内容", "父段落二完整内容"]
    assert diag.deduplicated_count == 1
    await engine.dispose()


@pytest.mark.anyio
async def test_reindex_flat_cleans_orphan_parent_chunks_without_pc1_prefix(tmp_path: Path) -> None:
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(MappedBase.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    doc_file = tmp_path / "flat.md"
    doc_file.write_text("普通扁平重建测试文本。", encoding="utf-8")

    store = cast("Any", _FakeChromaStore())
    bm25 = cast("Any", _FakeBM25Store())
    emb = cast("Any", _FakeEmbeddingClient())

    async with session_factory() as db:
        kb = KnowledgeBaseModel(name="KB-Clean", description="c", is_enabled=True)
        db.add(kb)
        await db.flush()
        # 模拟脏数据：chunker_version 为空且不含 pc1- 前缀，但仍残留旧父块。
        doc = KnowledgeDocumentModel(
            knowledge_base_id=kb.id,
            file_name="flat.md",
            file_path=str(doc_file),
            file_type="md",
            file_size=doc_file.stat().st_size,
            parse_status="success",
            index_status="success",
            chunker_version=None,
        )
        db.add(doc)
        await db.flush()
        db.add(
            KnowledgeParentChunkModel(
                knowledge_base_id=kb.id,
                document_id=doc.id,
                parent_index=0,
                content="残留孤儿父块",
                token_count=6,
            )
        )
        await db.commit()
        doc_id = doc.id

    with (
        patch.object(document_lifecycle, "UPLOAD_DIR", tmp_path),
        patch.object(document_lifecycle.settings, "PARENT_CHILD_ENABLED", False),
        patch.object(document_lifecycle.settings, "RETRIEVAL_MODE", "hybrid"),
    ):
        async with session_factory() as db:
            auth = AuthSchema(user=SimpleNamespace(id=1), db=db, check_data_scope=False)
            await KnowledgeDocumentLifecycle(auth, store=store, embedding_client=emb, bm25_index=bm25).index_document(
                doc_id, force=True
            )

        async with session_factory() as db:
            remaining = (
                await db.execute(
                    select(KnowledgeParentChunkModel).where(KnowledgeParentChunkModel.document_id == doc_id)
                )
            ).scalars().all()
            assert remaining == []

    await engine.dispose()


@pytest.mark.anyio
async def test_search_knowledge_uses_matched_child_snippet_for_citation() -> None:
    from unittest.mock import AsyncMock

    from app.plugin.module_ai.agent import tools as agent_tools
    from app.plugin.module_ai.knowledge.retrieval import KnowledgeSearchResult

    fake_hit = KnowledgeSearchResult(
        chunk_id="ch-parent-1",
        content="父段完整上下文：开头说明……中间核心条款为员工报销须在 30 天内提交……结尾附注。",
        matched_child_snippet="核心条款：员工报销须在 30 天内提交。",
        parent_chunk_index=0,
        metadata={"knowledge_base_id": 1, "document_id": 2, "chunk_index": 3, "file_name": "policy.md"},
        score=0.92,
    )

    class _FakeRetriever:
        def __init__(self, **_kwargs):
            pass

        async def search(self, **_kwargs):
            return [fake_hit]

    auth = AuthSchema.model_construct(
        user=SimpleNamespace(id=1, is_superuser=True),
        db=AsyncMock(),
        permission_map={"module_ai:chat:ws": True},
    )
    with (
        patch.object(agent_tools, "_authorize_knowledge_access", AsyncMock(return_value=[1])),
        patch.object(agent_tools, "KnowledgeRetriever", _FakeRetriever),
    ):
        output = await agent_tools.search_knowledge(
            auth,
            agent_tools.KnowledgeSearchSchema(query="报销期限", top_k=3),
            knowledge_base_ids=[1],
        )

    assert output["evidence"][0]["content"] == fake_hit.content
    assert output["citations"][0]["snippet"] == fake_hit.matched_child_snippet
