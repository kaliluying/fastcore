"""BM25全文检索索引模块。

使用Whoosh实现BM25算法的关键词检索，用于混合检索场景。
"""

from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, cast

import anyio
from whoosh import index
from whoosh.fields import ID, STORED, TEXT, Schema
from whoosh.filedb.filestore import FileStorage
from whoosh.query import Or, Term
from whoosh.util.filelock import try_for

from app.config.path_conf import BASE_DIR
from app.core.logger import logger
from app.plugin.module_ai.config import settings

_cache_lock = Lock()


class BM25KnowledgeIndex:
    """基于Whoosh的BM25全文检索索引。

    提供文档块的关键词检索能力，与向量检索互补：
    - 向量检索：语义相似度
    - BM25检索：关键词精确匹配
    """

    def __init__(
        self,
        index_dir: str | None = None,
        tokenizer: str | None = None,
        filename_boost: float | None = None,
    ) -> None:
        """初始化BM25索引。

        Args:
            index_dir: 索引存储目录，默认从配置读取
            tokenizer: 分词器类型，"char"(单字) 或 "jieba"(词组)，默认从配置读取
            filename_boost: 文件名联合检索权重，默认从配置读取
        """
        self.index_dir = Path(index_dir or settings.BM25_INDEX_DIR or str(BASE_DIR / "data" / "bm25_index"))
        self.index_dir.mkdir(parents=True, exist_ok=True)

        self.tokenizer_type = tokenizer or getattr(settings, "BM25_TOKENIZER", "jieba")
        self.filename_boost = filename_boost

        self._analyzer = self._create_analyzer()
        self.schema = Schema(
            chunk_id=ID(stored=True, unique=True),
            content=TEXT(stored=True, analyzer=self._analyzer),
            display_content=STORED(),
            knowledge_base_id=ID(stored=True),
            document_id=ID(stored=True),
            chunk_index=STORED(),
            file_name=STORED(),
            file_name_index=TEXT(stored=False, analyzer=self._analyzer),
        )

        self._index = None
        self._index_lock = Lock()

    def _effective_filename_boost(self) -> float:
        raw = self.filename_boost if self.filename_boost is not None else getattr(settings, "BM25_FILENAME_BOOST", 1.5)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return 1.5
        if not math.isfinite(value):
            return 1.5
        return max(0.0, value)

    def _create_analyzer(self):
        """创建中文分词器。

        根据配置选择：
        - char: 单字分词（召回率高，适合短查询）
        - jieba: 词组分词（准确率高，适合长文本）
        """
        if self.tokenizer_type == "jieba":
            try:
                from .jieba_analyzer import create_jieba_analyzer

                logger.info("使用jieba分词器（词组级）")
                return create_jieba_analyzer()
            except ImportError:
                logger.warning("jieba未安装，回退到单字分词")
                self.tokenizer_type = "char"

        # 默认：单字分词
        from whoosh.analysis import LowercaseFilter, RegexTokenizer

        logger.info("使用单字分词器")
        tokenizer = RegexTokenizer(re.compile(r"[一-龥]|[a-zA-Z]+|\d+"))
        return tokenizer | LowercaseFilter()

    def _get_index(self):
        """获取或创建索引实例（延迟加载）。"""
        with self._index_lock:
            if self._index is None:
                # create_in 会删除已有索引，必须跨进程锁定后重新检查。
                init_lock = FileStorage(str(self.index_dir)).lock("BM25_INITLOCK")
                if not try_for(init_lock.acquire, timeout=10):
                    raise index.LockError("Timed out waiting for BM25 index initialization")
                try:
                    if index.exists_in(str(self.index_dir)):
                        self._index = index.open_dir(str(self.index_dir))
                    else:
                        self._index = index.create_in(str(self.index_dir), self.schema)
                finally:
                    init_lock.release()
            return self._index

    async def add_chunks(
        self,
        chunks: list[dict[str, Any]],
        *,
        display_contents: list[str] | None = None,
    ) -> None:
        """批量添加文档块到BM25索引。

        Args:
            chunks: 文档块列表，每个元素包含:
                - id: chunk主键
                - content: 索引文本内容（可含上下文前缀）
                - knowledge_base_id: 知识库ID
                - document_id: 文档ID
                - chunk_index: 块索引
                - file_name: 文件名
            display_contents: 可选的展示用干净正文列表，与 chunks 一一对应；
                未传时回落到对应 chunk["content"]，避免破坏存量调用方。
        """
        if not chunks:
            return
        if display_contents is not None and len(display_contents) != len(chunks):
            raise ValueError("display_contents length must match chunks length")

        def _write():
            ix = self._get_index()
            writer = ix.writer(timeout=10)
            try:
                if "display_content" not in writer.schema:
                    writer.add_field("display_content", STORED())
                if "file_name_index" not in writer.schema:
                    writer.add_field("file_name_index", TEXT(stored=False, analyzer=self._analyzer))
                for idx, chunk in enumerate(chunks):
                    display_text = (
                        display_contents[idx]
                        if display_contents is not None
                        else chunk.get("display_content", chunk["content"])
                    )
                    file_name_value = chunk.get("file_name", "") or ""
                    doc_kwargs: dict[str, Any] = {
                        "chunk_id": str(chunk["id"]),
                        "content": chunk["content"],
                        "display_content": display_text,
                        "knowledge_base_id": str(chunk["knowledge_base_id"]),
                        "document_id": str(chunk["document_id"]),
                        "chunk_index": chunk.get("chunk_index", 0),
                        "file_name": file_name_value,
                    }
                    if "file_name_index" in writer.schema and writer.schema["file_name_index"].indexed:
                        doc_kwargs["file_name_index"] = file_name_value
                    writer.add_document(**doc_kwargs)
                writer.commit()
                logger.info("BM25索引写入成功: {} 个文档块", len(chunks))
            except Exception as e:
                writer.cancel()
                logger.error("BM25索引写入失败: {}", e)
                raise

        await anyio.to_thread.run_sync(_write)

    @staticmethod
    def _searchable_filename_field(schema: Any) -> str | None:
        """返回当前索引 schema 中已建立倒排的文件名字段（兼容旧索引）。"""
        for candidate in ("file_name_index", "file_name"):
            if candidate in schema and getattr(schema[candidate], "indexed", False):
                return candidate
        return None

    def _build_fallback_query(self, query: str, *, fields: list[str] | None = None) -> Any:
        """QueryParser 解析失败时，按与索引一致的分词逻辑构造安全 OR 查询。"""
        from whoosh.query import NullQuery

        tokens: list[str] = []
        if self.tokenizer_type == "jieba":
            try:
                from .jieba_analyzer import cut_chinese_tokens

                tokens = [tok.lower() for tok in cut_chinese_tokens(query)]
            except Exception:
                tokens = []
        if not tokens:
            tokens = [tok.lower() for tok in re.findall(r"[一-龥]|[a-zA-Z]+|\d+", query)]
        # 过滤纯标点/空白并去重，保持顺序稳定。
        cleaned = list(
            dict.fromkeys(
                tok.strip()
                for tok in tokens
                if tok and tok.strip() and re.search(r"[一-龥a-zA-Z0-9]", tok)
            )
        )
        if not cleaned:
            return NullQuery
        target_fields = [field for field in (fields or ["content"]) if field]
        if not target_fields:
            return NullQuery
        return Or([Term(field, tok) for field in target_fields for tok in cleaned])

    async def search(
        self,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int = 20,
    ) -> list[dict[str, Any]]:
        """BM25关键词检索。

        Args:
            query: 查询文本
            knowledge_base_ids: 知识库ID列表（过滤范围）
            top_k: 返回结果数量

        Returns:
            检索结果列表，每个元素包含:
                - chunk_id: 文档块ID
                - content: 文本内容
                - score: BM25评分
                - knowledge_base_id: 知识库ID
                - document_id: 文档ID
        """
        if not query.strip() or not knowledge_base_ids or top_k <= 0:
            return []

        def _search():
            ix = self._get_index()
            results = []

            with ix.searcher() as searcher:
                # 使用QueryParser/MultifieldParser，兼容存量无 file_name 倒排字段的索引。
                from whoosh.qparser import AndGroup, MultifieldParser, OrGroup, QueryParser

                filename_field = self._searchable_filename_field(ix.schema)
                filename_boost = self._effective_filename_boost()
                searchable_fields = ["content"]
                fieldboosts = {"content": 1.0}
                if filename_field is not None and filename_boost > 0.0:
                    searchable_fields.append(filename_field)
                    fieldboosts[filename_field] = filename_boost

                if len(searchable_fields) > 1:
                    # whoosh 里 OrGroup 同为 Group 的子类，桩文件把参数写死成 type[AndGroup]
                    parser = MultifieldParser(
                        searchable_fields,
                        ix.schema,
                        fieldboosts=fieldboosts,
                        group=cast("type[AndGroup]", OrGroup),
                    )
                else:
                    parser = QueryParser("content", ix.schema, group=cast("type[AndGroup]", OrGroup))

                # 尝试解析查询；失败时回退为分词 OR 查询（避免整句 Term 匹配几乎必空）
                try:
                    q = parser.parse(query)
                except Exception as exc:
                    q = self._build_fallback_query(query, fields=searchable_fields)
                    logger.warning(
                        "BM25 查询解析失败，已回退为分词 OR 查询: error_type={}",
                        type(exc).__name__,
                    )

                scope = Or([Term("knowledge_base_id", str(kb_id)) for kb_id in knowledge_base_ids])
                search_results = searcher.search(q, limit=top_k, filter=scope)

                for hit in search_results:
                    fields = hit.fields()
                    results.append(
                        {
                            "chunk_id": fields["chunk_id"],
                            "content": fields.get("display_content") or fields.get("content", ""),
                            "score": hit.score,
                            "knowledge_base_id": int(fields["knowledge_base_id"]),
                            "document_id": int(fields["document_id"]),
                            "chunk_index": fields.get("chunk_index", 0),
                            "file_name": fields.get("file_name", ""),
                        }
                    )

                    if len(results) >= top_k:
                        break

            return results

        return await anyio.to_thread.run_sync(_search)

    async def delete_by_document(self, document_id: int) -> None:
        """删除指定文档的所有chunk索引。

        Args:
            document_id: 文档ID
        """

        def _delete():
            ix = self._get_index()
            writer = ix.writer(timeout=10)
            try:
                writer.delete_by_term("document_id", str(document_id))
                writer.commit()
                logger.info("BM25索引删除成功: document_id={}", document_id)
            except Exception as e:
                writer.cancel()
                logger.error("BM25索引删除失败: {}", e)
                raise

        await anyio.to_thread.run_sync(_delete)

    async def delete_chunks(self, ids: list[str]) -> None:
        """删除指定分块，保留同一文档的其他代际；空列表不执行写入。"""
        if not ids:
            return

        def _delete() -> None:
            writer = self._get_index().writer(timeout=10)
            try:
                for chunk_id in ids:
                    writer.delete_by_term("chunk_id", chunk_id)
                writer.commit()
            except Exception:
                writer.cancel()
                raise

        await anyio.to_thread.run_sync(_delete)

    async def clear_index(self) -> None:
        """清空整个索引。"""

        def _clear():
            # 先关闭索引
            if self._index:
                self._index.close()
                self._index = None

            # 等待文件句柄释放
            import time

            time.sleep(0.1)

            # 删除索引目录
            import shutil

            if self.index_dir.exists():
                try:
                    shutil.rmtree(self.index_dir)
                except PermissionError:
                    # Windows上可能文件被锁定，稍后重试
                    time.sleep(0.5)
                    shutil.rmtree(self.index_dir)

            # 重建空索引
            self.index_dir.mkdir(parents=True, exist_ok=True)
            self._index = index.create_in(str(self.index_dir), self.schema)
            logger.info("BM25索引已清空")

        await anyio.to_thread.run_sync(_clear)

    def __del__(self):
        """析构函数：关闭索引。"""
        if self._index:
            try:
                self._index.close()
            except Exception:
                pass


@lru_cache(maxsize=4)
def _cached_bm25_index(index_dir: str | None = None, tokenizer: str | None = None) -> BM25KnowledgeIndex:
    """配置相同时复用进程内的 Whoosh 索引。"""
    return BM25KnowledgeIndex(index_dir=index_dir, tokenizer=tokenizer)


def get_cached_bm25_index(index_dir: str | None = None, tokenizer: str | None = None) -> BM25KnowledgeIndex:
    with _cache_lock:
        return _cached_bm25_index(index_dir, tokenizer)
