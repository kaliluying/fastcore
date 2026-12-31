from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.base_schema import AuthSchema
from app.plugin.module_ai.config import AiPluginSettings
from app.plugin.module_ai.knowledge.text_splitter import (
    format_chunk_with_context,
    split_text,
    split_text_structured,
)


def test_heading_hierarchy_tracking_and_ignores_code_comments():
    doc = "\n".join(
        [
            "# 总章",
            "",
            "总章导语。",
            "",
            "## 安装步骤",
            "",
            "```bash",
            "# 这是代码注释，不是一级标题",
            "echo hello",
            "```",
            "",
            "安装后继续阅读。",
            "",
            "## 配置说明",
            "",
            "配置同级回退内容。",
            "",
            "# 附录",
            "",
            "回到顶级章节。",
        ]
    )

    chunks = split_text_structured(doc, chunk_size=180, overlap=20)
    assert all(chunk.content.strip() for chunk in chunks)

    # 找到包含代码注释的块，确认没有被误判为新标题
    code_chunks = [c for c in chunks if "echo hello" in c.content]
    assert len(code_chunks) == 1
    assert code_chunks[0].section_path == ("总章", "安装步骤")

    config_chunks = [c for c in chunks if "配置同级回退内容" in c.content]
    assert len(config_chunks) == 1
    assert config_chunks[0].section_path == ("总章", "配置说明")

    appendix_chunks = [c for c in chunks if "回到顶级章节" in c.content]
    assert len(appendix_chunks) == 1
    assert appendix_chunks[0].section_path == ("附录",)


def test_heading_is_not_orphaned_from_first_paragraph():
    doc = "# 标题一\n\n第一段正文内容在这里，用于验证标题与正文尽量放在同一块。\n\n## 标题二\n\n第二段正文。"
    chunks = split_text_structured(doc, chunk_size=80, overlap=10)
    assert any("# 标题一" in c.content and "第一段正文内容在这里" in c.content for c in chunks)
    assert any("## 标题二" in c.content and "第二段正文" in c.content for c in chunks)


def test_fenced_code_block_preserved_and_split_with_reopened_fences():
    short_doc = "# 示例\n\n```python\ndef add(a, b):\n    return a + b\n```"
    short_chunks = split_text_structured(short_doc, chunk_size=120, overlap=10)
    assert len(short_chunks) == 1
    assert "def add(a, b):\n    return a + b" in short_chunks[0].content

    # 超大代码块（包含 ~~~ 围栏，闭合围栏更长）
    body_lines = [f"line_{idx} = 'value_{idx:03d}'" for idx in range(12)]
    long_doc = "# 大代码\n\n~~~python\n" + "\n".join(body_lines) + "\n~~~~\n\n# 后续章节\n\n普通正文。"
    chunks = split_text_structured(long_doc, chunk_size=100, overlap=10)

    code_chunks = [c for c in chunks if "line_" in c.content]
    assert len(code_chunks) >= 2
    for chunk in code_chunks:
        assert chunk.section_path == ("大代码",)
        assert chunk.content.startswith("~~~python\n") or chunk.content.startswith("# 大代码\n\n~~~python\n")
        assert chunk.content.endswith("\n~~~~")

    after_chunks = [c for c in chunks if "普通正文" in c.content]
    assert len(after_chunks) == 1
    assert after_chunks[0].section_path == ("后续章节",)


def test_markdown_table_preserved_and_repeats_header_when_split():
    table_header = "| 名称 | 说明 |"
    table_sep = "| --- | --- |"
    rows = [f"| 项{i} | 这是第{i}行的详细说明文字内容 |" for i in range(1, 9)]
    short_table = "\n".join([table_header, table_sep, *rows[:2]])

    short_chunks = split_text_structured(short_table, chunk_size=200, overlap=10)
    assert len(short_chunks) == 1
    assert short_chunks[0].content == short_table

    long_table = "\n".join([table_header, table_sep, *rows])
    chunks = split_text_structured(long_table, chunk_size=90, overlap=10)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert chunk.content.startswith(f"{table_header}\n{table_sep}\n")


def test_oversized_table_header_falls_back_safely_without_infinite_loop():
    header = "| " + "非常长的表头字段" * 12 + " | B |"
    sep = "| --- | --- |"
    row = "| 数据1 | 数据2 |"
    doc = f"{header}\n{sep}\n{row}"

    chunks = split_text_structured(doc, chunk_size=40, overlap=5)
    assert len(chunks) >= 2
    assert all(chunk.content.strip() for chunk in chunks)


def test_semantic_boundaries_overlap_short_tail_and_edge_cases():
    assert split_text_structured("", chunk_size=40, overlap=5) == []
    assert split_text_structured("   \n\t  ", chunk_size=40, overlap=5) == []

    # 单超长无标点字符串 + emoji
    unbroken = "甲乙😀" * 35
    chunks = split_text_structured(unbroken, chunk_size=40, overlap=8)
    assert len(chunks) >= 3
    assert all(c.content.strip() for c in chunks)

    # 中英文句界切分 + 极短尾块合并（同章节、容差内）
    sentences = "第一句中文内容比较完整。第二句中文内容也比较完整。Third sentence in English! End."
    sentence_chunks = split_text_structured(sentences, chunk_size=55, overlap=8)
    assert len(sentence_chunks) >= 1
    assert all(c.content.strip() for c in sentence_chunks)
    assert not any(c.content == "End." for c in sentence_chunks)


def test_structure_aware_false_falls_back_to_legacy():
    doc = "# 标题\n\n第一段。第二段！\n\n" + "longword" * 10
    legacy = split_text(doc, chunk_size=40, overlap=8)
    structured_off = split_text_structured(doc, chunk_size=40, overlap=8, structure_aware=False)
    assert [c.content for c in structured_off] == legacy
    assert all(c.section_path == () for c in structured_off)


def test_format_chunk_with_context_sanitizes_truncates_and_is_idempotent():
    # 无元数据时原样返回
    assert format_chunk_with_context("正文", document_name=None, section_path=()) == "正文"
    assert format_chunk_with_context("   ", document_name="a.md", section_path=("b",)) == "   "

    # 去重：无扩展名文档名与首标题一致、相邻重复标题、控制字符/方括号清洗
    formatted = format_chunk_with_context(
        "正文内容",
        document_name="产品手册.md",
        section_path=("产品手册", "配置\n说明 [v2]", "配置 说明 (v2)"),
        max_prefix_chars=160,
    )
    assert formatted == "[产品手册.md > 配置 说明 (v2)]\n正文内容"

    # 幂等防重复
    once = format_chunk_with_context("正文", document_name="doc.md", section_path=("章节",))
    twice = format_chunk_with_context(once, document_name="doc.md", section_path=("章节",))
    assert once == twice == "[doc.md > 章节]\n正文"

    # 严格长度截断
    long_formatted = format_chunk_with_context(
        "正文",
        document_name="很长很长的文档名称" * 10 + ".md",
        section_path=("一级标题" * 10, "二级标题" * 10),
        max_prefix_chars=48,
    )
    prefix, body = long_formatted.split("\n", 1)
    assert body == "正文"
    assert len(prefix) <= 48
    assert prefix.startswith("[") and prefix.endswith("]")


def test_chunk_settings_validation():
    cfg = AiPluginSettings(
        CHUNK_SIZE=800,
        CHUNK_OVERLAP=120,
        CHUNK_STRUCTURE_AWARE=True,
        CHUNK_CONTEXTUAL_PREFIX=True,
        CHUNK_CONTEXTUAL_PREFIX_MAX_CHARS=120,
    )
    assert cfg.CHUNK_SIZE == 800
    assert cfg.CHUNK_OVERLAP == 120

    with pytest.raises(ValidationError):
        AiPluginSettings(CHUNK_SIZE=50)

    with pytest.raises(ValidationError):
        AiPluginSettings(CHUNK_SIZE=500, CHUNK_OVERLAP=500)

    with pytest.raises(ValidationError):
        AiPluginSettings(CHUNK_SIZE=500, CHUNK_OVERLAP=600)


@pytest.mark.asyncio
async def test_document_lifecycle_sends_contextual_prefix_to_indexes_and_keeps_db_clean(monkeypatch, tmp_path: Path):
    from app.plugin.module_ai.knowledge import document_lifecycle as service_module
    from app.plugin.module_ai.knowledge.document_lifecycle import KnowledgeDocumentLifecycle

    file_path = tmp_path / "guide.md"
    file_path.write_text("# 权限系统\n\n角色配置说明正文。", encoding="utf-8")

    document = SimpleNamespace(
        id=99,
        knowledge_base_id=7,
        file_name="guide.md",
        file_path="kb-7/guide.md",
        file_type="md",
        file_size=100,
        pending_file=None,
        index_cleanup_ids=None,
        file_cleanup_paths=None,
        parse_status="pending",
        index_status="pending",
        error_message=None,
        parsed_at=None,
        indexed_at=None,
        created_time=None,
        updated_time=None,
        created_id=1,
    )

    class DocumentCrud:
        async def get_or_404(self, **_kwargs):
            return document

        async def update_status(self, _doc_id, **kwargs):
            for key, value in kwargs.items():
                setattr(document, key, value)
            return document

    class ChunkCrud:
        def __init__(self):
            self.saved_chunks: list[str] = []

        async def list_by_document(self, _doc_id):
            return []

        async def replace_chunks(self, *, chunks, **_kwargs):
            self.saved_chunks = list(chunks)
            return []

    class FakeEmbeddingClient:
        def __init__(self):
            self.embedded_inputs: list[str] = []

        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            self.embedded_inputs = list(texts)
            return [[0.1, 0.2] for _ in texts]

    class FakeStore:
        def __init__(self):
            self.documents: list[str] = []

        async def upsert_chunks(self, *, documents, **_kwargs):
            self.documents = list(documents)

    class FakeBm25Index:
        def __init__(self):
            self.added_contents: list[str] = []
            self.display_contents: list[str] | None = None

        async def add_chunks(self, chunks, *, display_contents=None):
            self.added_contents = [item["content"] for item in chunks]
            self.display_contents = (
                list(display_contents)
                if display_contents is not None
                else [item.get("display_content", item["content"]) for item in chunks]
            )

    chunk_crud = ChunkCrud()
    embedding_client = FakeEmbeddingClient()
    store = FakeStore()
    bm25_index = FakeBm25Index()

    async def fake_materialize(_path: str):
        return file_path, False

    monkeypatch.setattr(service_module, "KnowledgeDocumentCRUD", lambda _auth: DocumentCrud())
    monkeypatch.setattr(service_module, "KnowledgeChunkCRUD", lambda _auth: chunk_crud)
    monkeypatch.setattr(service_module, "materialize_knowledge_file", fake_materialize)
    monkeypatch.setattr(
        service_module,
        "document_output",
        lambda doc: SimpleNamespace(id=doc.id, chunk_count=0, error_message=doc.error_message),
    )
    monkeypatch.setattr(service_module, "sync_runtime_embedding_config", AsyncMock())
    monkeypatch.setattr(service_module.settings, "RETRIEVAL_MODE", "hybrid")
    monkeypatch.setattr(service_module.settings, "CHUNK_SIZE", 500)
    monkeypatch.setattr(service_module.settings, "CHUNK_OVERLAP", 50)
    monkeypatch.setattr(service_module.settings, "CHUNK_STRUCTURE_AWARE", True)
    monkeypatch.setattr(service_module.settings, "CHUNK_CONTEXTUAL_PREFIX", True)
    monkeypatch.setattr(service_module.settings, "CHUNK_CONTEXTUAL_PREFIX_MAX_CHARS", 160)

    db = AsyncMock(spec=AsyncSession)
    db.execute.return_value = SimpleNamespace(rowcount=1)
    db.get_bind = lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))

    await KnowledgeDocumentLifecycle(
        AuthSchema(db=db),
        store=cast("Any", store),
        embedding_client=embedding_client,
        bm25_index=cast("Any", bm25_index),
    ).index_document(document.id)

    expected_clean = ["# 权限系统\n\n角色配置说明正文。"]
    expected_indexed = ["[guide.md > 权限系统]\n# 权限系统\n\n角色配置说明正文。"]

    assert chunk_crud.saved_chunks == expected_clean
    assert store.documents == expected_clean
    assert embedding_client.embedded_inputs == expected_indexed
    assert bm25_index.added_contents == expected_indexed
    assert bm25_index.display_contents == expected_clean


def test_borderless_two_column_gfm_table_preserved_and_split_repeats_header():
    header = "名称 | 说明"
    sep = "--- | ---"
    rows = [f"项{i} | 这是第{i}行无外框两列表格的详细说明" for i in range(1, 8)]
    short_table = "\n".join([header, sep, *rows[:2]])
    assert len(split_text_structured(short_table, chunk_size=200, overlap=10)) == 1

    long_table = "\n".join([header, sep, *rows])
    chunks = split_text_structured(long_table, chunk_size=80, overlap=10)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert chunk.content.startswith(f"{header}\n{sep}\n")


def test_short_tail_chunk_with_overlap_does_not_duplicate_text():
    # chunk_size=200, short_threshold=32, overlap=25；尾块与前块有 overlap，不能用 "\n\n" 拼回造成重复
    prefix = "甲" * 190
    overlap_marker = "UNIQUE_OVERLAP_SEGMENT"
    tail = "尾端。"
    doc = f"{prefix}{overlap_marker}{tail}"

    chunks = split_text_structured(doc, chunk_size=200, overlap=25)
    assert len(chunks) == 2
    assert "\n\n" not in chunks[0].content
    assert chunks[0].content.count(overlap_marker) <= 1
    for chunk in chunks:
        assert chunk.content.count(overlap_marker) <= 1


def test_empty_atx_headings_do_not_emit_heading_blocks():
    doc = "#\n\n##   \n\n# 有效标题\n\n正文内容。\n\n###\n\n继续正文。"
    chunks = split_text_structured(doc, chunk_size=200, overlap=10)
    assert len(chunks) == 1
    assert chunks[0].section_path == ("有效标题",)
    assert chunks[0].content == "# 有效标题\n\n正文内容。\n\n继续正文。"


@pytest.mark.asyncio
async def test_bm25_display_content_returns_clean_body_and_supports_legacy_schema(tmp_path: Path):
    from whoosh import index as whoosh_index
    from whoosh.fields import ID, STORED, TEXT, Schema

    from app.plugin.module_ai.knowledge.bm25_index import BM25KnowledgeIndex
    from app.plugin.module_ai.knowledge.retrieval import KnowledgeRetriever

    # 1. 新索引：content 存带前缀索引文本，display_content 存干净正文
    index_dir = tmp_path / "bm25_new"
    bm25 = BM25KnowledgeIndex(index_dir=str(index_dir), tokenizer="char")
    indexed_text = "[权限手册.md > 角色管理]\n如何配置管理员。"
    clean_text = "如何配置管理员。"
    await bm25.add_chunks(
        [
            {
                "id": "chunk-1",
                "content": indexed_text,
                "knowledge_base_id": 1,
                "document_id": 10,
                "chunk_index": 0,
                "file_name": "权限手册.md",
            }
        ],
        display_contents=[clean_text],
    )

    # 搜文档名/章节标题仍能命中，但返回 content 为干净正文
    hits = await bm25.search("角色管理", [1], top_k=5)
    assert len(hits) == 1
    assert hits[0]["content"] == clean_text
    assert "[权限手册.md" not in hits[0]["content"]

    # hybrid 仅 BM25 命中时也返回干净正文
    class EmptyStore:
        async def query(self, **_kwargs):
            return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

    class DummyEmbed:
        async def embed_texts(self, texts):
            return [[0.1, 0.2] for _ in texts]

    from unittest.mock import patch

    retriever = KnowledgeRetriever(
        mode="hybrid",
        chroma_store=cast("Any", EmptyStore()),
        bm25_index=bm25,
        embedding_client=DummyEmbed(),
        alpha=0.5,
        auto_adjust_alpha=False,
    )
    with patch.object(KnowledgeRetriever, "_filter_persisted_results", AsyncMock(side_effect=lambda res, _ids: res)):
        bm25_mode_results = await KnowledgeRetriever(mode="bm25", bm25_index=bm25).search(
            query="权限手册", knowledge_base_ids=[1], top_k=5
        )
        hybrid_results = await retriever.search(query="角色管理", knowledge_base_ids=[1], top_k=5)

    assert len(bm25_mode_results) == 1
    assert bm25_mode_results[0].content == clean_text
    assert len(hybrid_results) == 1
    assert hybrid_results[0].content == clean_text

    # 2. 存量旧 schema（无 display_content）：读取不报错，写入后原地升级并兼容新旧文档
    legacy_dir = tmp_path / "bm25_legacy"
    legacy_dir.mkdir(parents=True)
    old_schema = Schema(
        chunk_id=ID(stored=True, unique=True),
        content=TEXT(stored=True),
        knowledge_base_id=ID(stored=True),
        document_id=ID(stored=True),
        chunk_index=STORED(),
        file_name=STORED(),
    )
    ix = whoosh_index.create_in(str(legacy_dir), old_schema)
    writer = ix.writer()
    writer.add_document(chunk_id="old-1", content="legacybody", knowledge_base_id="1", document_id="2")
    writer.commit()

    legacy_bm25 = BM25KnowledgeIndex(index_dir=str(legacy_dir), tokenizer="char")
    old_hits = await legacy_bm25.search("legacybody", [1], top_k=5)
    assert len(old_hits) == 1
    assert old_hits[0]["content"] == "legacybody"

    await legacy_bm25.add_chunks(
        [
            {
                "id": "new-1",
                "content": "[sec]\nnewbody",
                "knowledge_base_id": 1,
                "document_id": 3,
                "chunk_index": 0,
                "file_name": "new.md",
            }
        ],
        display_contents=["newbody"],
    )
    new_hits = await legacy_bm25.search("newbody", [1], top_k=5)
    assert len(new_hits) == 1
    assert new_hits[0]["content"] == "newbody"
    old_hits_after = await legacy_bm25.search("legacybody", [1], top_k=5)
    assert len(old_hits_after) == 1
    assert old_hits_after[0]["content"] == "legacybody"
