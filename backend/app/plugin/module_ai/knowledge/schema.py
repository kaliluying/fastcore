from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.base_params import BaseQueryParam
from app.core.base_schema import BaseSchema, UserBySchema


class KnowledgeBaseCreateSchema(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    is_enabled: bool = True


class KnowledgeBaseUpdateSchema(KnowledgeBaseCreateSchema):
    pass


class KnowledgeBaseQueryParam(BaseQueryParam):
    name: str | None = None
    is_enabled: bool | None = None


class KnowledgeBaseOutSchema(KnowledgeBaseCreateSchema, BaseSchema, UserBySchema):
    document_count: int = 0
    indexed_document_count: int = 0
    indexing_document_count: int = 0
    failed_document_count: int = 0


class KnowledgeStatsSchema(BaseModel):
    """首页概览使用的知识库与文档状态统计。"""

    knowledge_bases: int = 0
    documents: int = 0
    indexed_documents: int = 0
    processing_documents: int = 0
    failed_documents: int = 0


class KnowledgeDocumentQueryParam(BaseQueryParam):
    knowledge_base_id: int | None = None
    file_name: str | None = None
    parse_status: str | None = None
    index_status: str | None = None


class KnowledgeDocumentOutSchema(BaseSchema, UserBySchema):
    knowledge_base_id: int
    file_name: str
    file_path: str | None = None
    file_type: str
    file_size: int = 0
    parse_status: str
    index_status: str
    error_message: str | None = None
    chunk_count: int = 0
    replacement_pending: bool = False
    content_hash: str | None = None
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dim: int | None = None
    chunker_version: str | None = None
    needs_reindex: bool = False
    duplicate_document_ids: list[int] | None = None


def compute_needs_reindex(
    document: Any,
    *,
    current_provider: str,
    current_model: str,
    current_chunker_version: str,
    current_dim: int | None = None,
) -> bool:
    """判断文档索引元数据是否与当前全局配置一致；存量空字段视为需要重建索引。"""

    def _get(field: str) -> Any:
        if isinstance(document, dict):
            return document.get(field)
        return getattr(document, field, None)

    content_hash = _get("content_hash")
    embedding_provider = _get("embedding_provider")
    embedding_model = _get("embedding_model")
    embedding_dim = _get("embedding_dim")
    chunker_version = _get("chunker_version")

    if not content_hash or not embedding_model or not embedding_dim or not chunker_version:
        return True
    if embedding_provider and embedding_provider != current_provider:
        return True
    if embedding_model != current_model:
        return True
    if current_dim is not None and embedding_dim != current_dim:
        return True
    return chunker_version != current_chunker_version


class KnowledgeChunkOutSchema(BaseSchema):
    chroma_id: str | None = None
    chunk_index: int
    content: str
    token_count: int


class DocumentContentUpdateSchema(BaseModel):
    content: str = Field(min_length=1, max_length=2_000_000)


class RetrievalTestSchema(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    knowledge_base_ids: list[int] = Field(default_factory=list)
    top_k: int = Field(default=5, ge=1, le=20)
    retrieval_mode: Literal["vector", "bm25", "hybrid"] | None = None
    alpha: float | None = Field(default=None, ge=0.0, le=1.0)
    score_threshold: float | None = Field(default=None, ge=0.0)
    use_rerank: bool | None = None
