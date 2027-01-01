"""供不同功能访问和检索知识库的稳定 API。"""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Protocol

from fastapi import UploadFile
from sqlalchemy import func, or_, select

from app.core.exceptions import CustomException

from .chroma_store import EmbeddingDimensionMismatchError
from .crud import KnowledgeBaseCRUD, KnowledgeDocumentCRUD
from .embedding import (
    EmbeddingModelRuntimeConfig,
    create_embedding_client,
    get_active_embedding_config,
    get_embedding_config_identity,
    get_environment_embedding_config,
    infer_embedding_dim,
    preload_embedding_client,
    register_embedding_config_loader,
    set_active_embedding_config,
    sync_runtime_embedding_config,
)
from .extractors import DOCUMENT_FORMAT_LABEL, extract_text, is_supported_document
from .jieba_analyzer import cut_chinese_tokens
from .model import KnowledgeBaseModel, KnowledgeDocumentModel
from .query_analyzer import QueryAnalysis, QueryAnalyzer
from .query_rewriter import QueryRewriteResult, rewrite_followup_query
from .reranker import RemoteCompatibleReranker, RerankerProtocol, RerankError, RerankResult
from .retrieval import KnowledgeRetriever, KnowledgeSearchResult, RetrievalDiagnostics, RetrievalMode
from .text_splitter import derive_chunker_version


class KnowledgeSearch(Protocol):
    async def search(
        self,
        *,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int | None = None,
    ) -> list[KnowledgeSearchResult]:
        """仅检索传入且已获授权的知识库。"""
        ...


async def visible_knowledge_base_ids(auth: Any, ids: list[int]) -> set[int]:
    """返回请求 ID 中当前用户实际可见的知识库 ID 集合。"""
    normalized = list(dict.fromkeys(ids))
    if not normalized or not getattr(auth, "user", None) or not getattr(auth, "db", None):
        return set(normalized)

    visible = await KnowledgeBaseCRUD(auth).get_list(search={"id": ("in", normalized)})
    return {item.id for item in visible}


async def accessible_knowledge_base_ids(auth: Any, ids: list[int]) -> list[int]:
    """对请求中的 ID 去重，并拒绝调用方无权访问或不存在的知识库。"""
    normalized = list(dict.fromkeys(ids))
    if not normalized or not getattr(auth, "user", None) or not getattr(auth, "db", None):
        return normalized

    visible_ids = await visible_knowledge_base_ids(auth, normalized)
    if visible_ids != set(normalized):
        raise CustomException(msg="知识库不存在或无权访问", status_code=403)
    return normalized


async def get_enabled_knowledge_base_summaries(auth: Any, ids: list[int]) -> list[dict[str, Any]]:
    """按请求 ID 顺序返回未删除且已启用的知识库摘要（id / name / description）。"""
    normalized = list(dict.fromkeys(ids))
    db = getattr(auth, "db", None)
    if not normalized or db is None:
        return []
    rows = (
        await db.execute(
            select(KnowledgeBaseModel.id, KnowledgeBaseModel.name, KnowledgeBaseModel.description).where(
                KnowledgeBaseModel.id.in_(normalized),
                KnowledgeBaseModel.is_deleted.is_(False),
                KnowledgeBaseModel.is_enabled.is_(True),
            )
        )
    ).all()
    by_id = {int(row[0]): {"id": int(row[0]), "name": row[1], "description": row[2]} for row in rows if len(row) >= 3}
    return [by_id[kb_id] for kb_id in normalized if kb_id in by_id]


async def count_drifted_indexed_documents(auth: Any, *, provider: str, model_name: str) -> int:
    """统计有效知识库中已成功索引但向量模型元数据与指定配置不一致的文档数量。"""
    db = getattr(auth, "db", None)
    if db is None or not hasattr(db, "execute"):
        return 0
    stmt = (
        select(func.count(KnowledgeDocumentModel.id))
        .join(KnowledgeBaseModel, KnowledgeBaseModel.id == KnowledgeDocumentModel.knowledge_base_id)
        .where(
            KnowledgeBaseModel.is_deleted.is_(False),
            KnowledgeDocumentModel.is_deleted.is_(False),
            KnowledgeDocumentModel.index_status == "success",
            or_(
                KnowledgeDocumentModel.embedding_provider.is_(None),
                KnowledgeDocumentModel.embedding_provider != provider,
                KnowledgeDocumentModel.embedding_model.is_(None),
                KnowledgeDocumentModel.embedding_model != model_name,
            ),
        )
    )
    begin_nested = getattr(db, "begin_nested", None)
    if callable(begin_nested):
        async with begin_nested():
            result = await db.execute(stmt)
    else:
        result = await db.execute(stmt)
    scalar_fn = getattr(result, "scalar_one_or_none", None)
    if not callable(scalar_fn):
        return 0
    count = scalar_fn()
    return int(count or 0)


async def validate_document_scope(auth: Any, document_ids: set[int], knowledge_base_ids: list[int]) -> None:
    """校验评测标注的文档可见性及所选知识库归属。"""
    documents = KnowledgeDocumentCRUD(auth)
    for identifier in document_ids:
        document = await documents.get_or_404(id=identifier, msg="标注文档不存在或无权访问")
        if document.knowledge_base_id not in knowledge_base_ids:
            raise CustomException(msg="标注文档必须属于所选知识库", status_code=422)


async def extract_chat_attachment(file: UploadFile) -> dict[str, Any]:
    suffix = Path(file.filename or "").suffix.lower()
    if not is_supported_document(file.filename):
        raise CustomException(msg=f"仅支持 {DOCUMENT_FORMAT_LABEL} 附件")
    content = await file.read(10 * 1024 * 1024 + 1)
    await file.close()
    if len(content) > 10 * 1024 * 1024:
        raise CustomException(msg="附件大小不能超过 10MB")
    try:
        with TemporaryDirectory(prefix="chat-attachment-") as directory:
            path = Path(directory) / f"document{suffix}"
            path.write_bytes(content)
            text = (await extract_text(path)).strip()
    except Exception as exc:
        raise CustomException(msg="附件解析失败，请检查文件内容；扫描版 PDF 需先转换为可复制文本") from exc
    if not text:
        raise CustomException(msg="附件没有可读取的正文，扫描版 PDF 需先转换为可复制文本")
    return {
        "name": Path(file.filename or "document").name,
        "size": len(content),
        "type": suffix,
        "content": text[:16_000],
        "truncated": len(text) > 16_000,
    }


__all__ = [
    "EmbeddingDimensionMismatchError",
    "EmbeddingModelRuntimeConfig",
    "KnowledgeRetriever",
    "KnowledgeSearch",
    "KnowledgeSearchResult",
    "RetrievalDiagnostics",
    "QueryAnalysis",
    "QueryAnalyzer",
    "QueryRewriteResult",
    "RemoteCompatibleReranker",
    "RerankError",
    "RerankResult",
    "RerankerProtocol",
    "RetrievalMode",
    "accessible_knowledge_base_ids",
    "count_drifted_indexed_documents",
    "create_embedding_client",
    "cut_chinese_tokens",
    "derive_chunker_version",
    "extract_chat_attachment",
    "get_active_embedding_config",
    "get_embedding_config_identity",
    "get_enabled_knowledge_base_summaries",
    "get_environment_embedding_config",
    "infer_embedding_dim",
    "preload_embedding_client",
    "register_embedding_config_loader",
    "rewrite_followup_query",
    "set_active_embedding_config",
    "sync_runtime_embedding_config",
    "validate_document_scope",
    "visible_knowledge_base_ids",
]
