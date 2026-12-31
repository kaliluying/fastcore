from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime, timedelta
from functools import partial
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
from fastapi import UploadFile
from sqlalchemy import and_, or_, select, update

from app.config.path_conf import BASE_DIR
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session, execute_dml
from app.core.exceptions import CustomException
from app.core.logger import logger
from app.core.permission import Permission
from app.plugin.module_ai.config import settings
from app.utils.common_util import resolve_within_root

from ._upload_recovery import recover_orphan_uploads as _recover_orphan_uploads
from .bm25_index import BM25KnowledgeIndex, get_cached_bm25_index
from .chroma_store import ChromaKnowledgeStore, EmbeddingDimensionMismatchError, get_cached_chroma_store
from .crud import KnowledgeBaseCRUD, KnowledgeChunkCRUD, KnowledgeDocumentCRUD, KnowledgeParentChunkCRUD
from .embedding import (
    EmbeddingClient,
    get_cached_embedding_client,
    get_embedding_config_identity,
    infer_embedding_dim,
    sync_runtime_embedding_config,
)
from .extractors import DOCUMENT_FORMAT_LABEL, DocumentExtractionError, extract_text, is_supported_document
from .model import KnowledgeBaseModel, KnowledgeDocumentModel
from .schema import KnowledgeDocumentOutSchema, compute_needs_reindex
from .storage import StoredUpload, get_s3_storage, normalize_object_key, storage_backend
from .text_splitter import (
    ParentChunkPiece,
    derive_chunker_version,
    format_chunk_with_context,
    split_text_parent_child,
    split_text_structured,
)

UPLOAD_DIR = BASE_DIR / "storage" / "knowledge"
INDEX_MAX_ATTEMPTS = 3
INDEX_LEASE_SECONDS = 300
INDEX_RETRY_SECONDS = 60


def build_chroma_metadata(
    *, knowledge_base_id: int, document_id: int, chunk_index: int, file_name: str
) -> dict[str, int | str]:
    return {
        "knowledge_base_id": knowledge_base_id,
        "document_id": document_id,
        "chunk_index": chunk_index,
        "file_name": file_name,
    }


async def index_document_in_background(document_id: int, user_id: int | None) -> None:
    """使用独立数据库会话为单个上传文档建立索引。"""
    async with async_db_session() as db:
        auth = AuthSchema(user=SimpleNamespace(id=user_id), db=db, check_data_scope=False)
        try:
            await KnowledgeDocumentLifecycle(auth).index_document(document_id, automatic=True)
        except Exception:
            await db.rollback()
            logger.error("后台索引知识库文档失败: document_id={}", document_id)


def resolve_knowledge_path(file_path: str) -> Path:
    """在知识库存储根目录内解析已保存的文档引用。"""
    relative_path = resolve_within_root(file_path, UPLOAD_DIR)
    if relative_path is None:
        raise CustomException(msg="知识库文档路径非法")
    resolved = UPLOAD_DIR.resolve() / relative_path
    if not resolved.is_file():
        raise CustomException(msg="知识库文档文件不存在")
    return resolved


def safe_knowledge_path(file_path: str | Path | StoredUpload | None) -> str | None:
    """将内部文档引用转换为响应值；对象存储返回对象键。"""
    if isinstance(file_path, StoredUpload):
        file_path = file_path.key
    if not file_path:
        return None
    if storage_backend() == "s3":
        return normalize_object_key(file_path)
    return resolve_within_root(file_path, UPLOAD_DIR)


async def materialize_knowledge_file(file_path: str) -> tuple[Path, bool]:
    """返回可读取的本地路径，第二项表示调用方需删除的临时文件。"""
    if storage_backend() == "s3":
        return await get_s3_storage().download(file_path), True
    return resolve_knowledge_path(file_path), False


async def delete_knowledge_file(file_path: str) -> None:
    """按当前后端删除文档文件；对象存储删除不存在的键是无操作。"""
    if storage_backend() == "s3":
        await get_s3_storage().delete(file_path)
        return
    relative_path = resolve_within_root(file_path, UPLOAD_DIR)
    if relative_path is None:
        raise CustomException(msg="知识库文档路径非法")
    await anyio.to_thread.run_sync(partial((UPLOAD_DIR / relative_path).unlink, missing_ok=True))


def compute_file_sha256(path: Path) -> str:
    """流式计算文件内容的 SHA-256 十六进制摘要（不修改原文件）。"""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


async def find_duplicate_document_ids(
    db: Any,
    *,
    knowledge_base_id: int,
    content_hash: str,
    exclude_document_id: int | None = None,
) -> list[int]:
    """查询同一知识库内具有相同 content_hash 的其他未删除文档 ID（只读提示）。"""
    if not content_hash:
        return []
    conditions = [
        KnowledgeDocumentModel.knowledge_base_id == knowledge_base_id,
        KnowledgeDocumentModel.content_hash == content_hash,
        KnowledgeDocumentModel.is_deleted.is_(False),
    ]
    if exclude_document_id is not None:
        conditions.append(KnowledgeDocumentModel.id != exclude_document_id)
    result = await db.execute(select(KnowledgeDocumentModel.id).where(*conditions).order_by(KnowledgeDocumentModel.id))
    scalars = getattr(result, "scalars", None)
    if not callable(scalars):
        return []
    return [int(row) for row in scalars().all()]


def document_output(document: Any) -> KnowledgeDocumentOutSchema:
    """构建文档响应，不暴露服务器文件系统。"""
    output = KnowledgeDocumentOutSchema.model_validate(document)
    output.file_path = safe_knowledge_path(output.file_path)
    output.replacement_pending = bool(getattr(document, "pending_file", None))
    current_provider, current_model = get_embedding_config_identity()
    output.needs_reindex = compute_needs_reindex(
        document,
        current_provider=current_provider,
        current_model=current_model,
        current_chunker_version=derive_chunker_version(),
    )
    return output


class KnowledgeDocumentLifecycle:
    """集中处理文档写入、索引状态、恢复与跨存储清理。"""

    def __init__(
        self,
        auth: AuthSchema,
        *,
        store: ChromaKnowledgeStore | None = None,
        embedding_client: EmbeddingClient | None = None,
        bm25_index: BM25KnowledgeIndex | None = None,
    ) -> None:
        self.auth = auth
        self.store = store
        self.embedding_client = embedding_client
        self.bm25_index = bm25_index

    @staticmethod
    def _lease_available(now: datetime) -> Any:
        """索引租约空闲：无租约或已过期，可被恢复或重建接管。"""
        return or_(
            KnowledgeDocumentModel.index_lease_until.is_(None),
            KnowledgeDocumentModel.index_lease_until <= now,
        )

    @staticmethod
    def _cleanup_lease_available(now: datetime) -> Any:
        """清理只需没有持有者或租约过期；允许无 token 但尚在重试租约内的记录。"""
        return or_(
            KnowledgeDocumentModel.index_token.is_(None),
            KnowledgeDocumentModel.index_lease_until <= now,
        )

    @staticmethod
    def _held_claim_conditions(document_id: int, token: str, now: datetime) -> list[Any]:
        """只有仍持有未过期租约的写入者可以更新或续期自己的代际状态。"""
        return [
            KnowledgeDocumentModel.id == document_id,
            KnowledgeDocumentModel.index_token == token,
            KnowledgeDocumentModel.index_lease_until > now,
        ]

    @staticmethod
    def _claim_release_conditions(document_id: int, token: str) -> list[Any]:
        """失败收尾按 token 归属释放；租约已过期但未被接管时仍需记录结果。"""
        return [
            KnowledgeDocumentModel.id == document_id,
            KnowledgeDocumentModel.index_token == token,
        ]

    @staticmethod
    def _pending_cleanup_conditions() -> Any:
        """存在待清理的旧/废弃代际分块或文件。"""
        return or_(
            KnowledgeDocumentModel.index_cleanup_ids.is_not(None),
            KnowledgeDocumentModel.file_cleanup_paths.is_not(None),
        )

    @staticmethod
    def _retry_lease_values(now: datetime) -> dict[str, Any]:
        return {"index_token": None, "index_lease_until": now + timedelta(seconds=INDEX_RETRY_SECONDS)}

    @classmethod
    def _automatic_index_conditions(cls, now: datetime) -> list[Any]:
        """恢复扫描和原子任务认领共用持久化状态的资格判定规则。"""
        return [
            KnowledgeDocumentModel.is_deleted.is_(False),
            cls._lease_available(now),
            KnowledgeDocumentModel.index_attempts < INDEX_MAX_ATTEMPTS,
            KnowledgeDocumentModel.index_status.in_(("pending", "failed", "indexing")),
        ]

    @classmethod
    async def recover_pending_documents(cls) -> None:
        """核对持久化任务状态；通过 SQL 认领隔离相互竞争的应用工作进程。"""
        now = datetime.now()
        available = cls._lease_available(now)
        async with async_db_session() as db:
            await db.execute(
                update(KnowledgeDocumentModel)
                .where(
                    KnowledgeDocumentModel.is_deleted.is_(False),
                    KnowledgeDocumentModel.index_status == "indexing",
                    available,
                    KnowledgeDocumentModel.index_attempts >= INDEX_MAX_ATTEMPTS,
                )
                .values(
                    index_status="failed",
                    index_token=None,
                    index_lease_until=None,
                    error_message="文档处理多次中断，已停止自动重试，请检查服务后手动重建索引。",
                )
            )
            jobs = (
                await db.execute(
                    select(KnowledgeDocumentModel.id, KnowledgeDocumentModel.created_id)
                    .where(*cls._automatic_index_conditions(now))
                    .order_by(KnowledgeDocumentModel.id)
                    .limit(20)
                )
            ).all()
            cleanup_ids = (
                (
                    await db.execute(
                        select(KnowledgeDocumentModel.id)
                        .where(
                            KnowledgeDocumentModel.is_deleted.is_(False),
                            available,
                            cls._pending_cleanup_conditions(),
                            or_(
                                KnowledgeDocumentModel.index_status == "success",
                                and_(
                                    KnowledgeDocumentModel.index_status == "failed",
                                    KnowledgeDocumentModel.index_attempts >= INDEX_MAX_ATTEMPTS,
                                ),
                            ),
                        )
                        .order_by(KnowledgeDocumentModel.id)
                        .limit(20)
                    )
                )
                .scalars()
                .all()
            )
            deleted_ids = (
                (
                    await db.execute(
                        select(KnowledgeDocumentModel.id)
                        .where(
                            KnowledgeDocumentModel.is_deleted.is_(True),
                            available,
                            KnowledgeDocumentModel.index_status == "deleting",
                        )
                        .order_by(KnowledgeDocumentModel.id)
                        .limit(20)
                    )
                )
                .scalars()
                .all()
            )
            await db.commit()
        for document_id in deleted_ids:
            async with async_db_session() as db:
                try:
                    await cls(AuthSchema(db=db, check_data_scope=False)).cleanup_deleted_document(document_id)
                except Exception:
                    await db.rollback()
                    logger.error("恢复已删除文档清理失败: document_id={}", document_id)
        for document_id in cleanup_ids:
            async with async_db_session() as db:
                try:
                    await cls(AuthSchema(db=db, check_data_scope=False)).cleanup_document_indexes(document_id)
                except Exception:
                    await db.rollback()
                    logger.error("恢复知识索引清理失败: document_id={}", document_id)
        for document_id, user_id in jobs:
            await index_document_in_background(document_id, user_id)

    async def update_document_content(
        self, document_id: int, content: str, background_tasks: Any
    ) -> KnowledgeDocumentOutSchema:
        if not content.strip():
            raise CustomException(msg="文档内容不能为空")
        document = await KnowledgeDocumentCRUD(self.auth).get_or_404(id=document_id)
        filename = f"{Path(document.file_name).stem}.txt"
        return await self.replace_document(
            document_id, UploadFile(filename=filename, file=BytesIO(content.encode("utf-8"))), background_tasks
        )

    async def replace_document(
        self, document_id: int, file: UploadFile, background_tasks: Any
    ) -> KnowledgeDocumentOutSchema:
        document = await KnowledgeDocumentCRUD(self.auth).get_or_404(id=document_id)
        saved = None
        commit_started = False
        try:
            # 创建文件前先阻止恢复任务介入，流尚未传输完成时也保持隔离。
            locked = await execute_dml(
                self.auth.db,
                update(KnowledgeDocumentModel)
                .where(KnowledgeDocumentModel.id == document_id, KnowledgeDocumentModel.is_deleted.is_(False))
                .values(updated_time=KnowledgeDocumentModel.updated_time),
            )
            if locked.rowcount != 1:
                raise CustomException(msg="文档正在处理，请完成后再替换", status_code=409)
            saved = await self._save_upload_file(file, upload_owner=f"doc-{document_id}")
            pending = {
                "file_path": saved.key,
                "file_name": Path((file.filename or saved.name).replace("\\", "/")).name,
                "file_type": saved.suffix.lstrip("."),
                "file_size": saved.size,
            }
            previous_pending = document.pending_file
            cleanup_paths = list(document.file_cleanup_paths or [])
            if previous_pending:
                cleanup_paths.append(previous_pending["file_path"])
            claimed = await execute_dml(
                self.auth.db,
                update(KnowledgeDocumentModel)
                .where(
                    KnowledgeDocumentModel.id == document_id,
                    KnowledgeDocumentModel.is_deleted.is_(False),
                    KnowledgeDocumentModel.index_status.not_in(("indexing", "deleting", "pending")),
                    KnowledgeDocumentModel.index_token.is_(None),
                )
                .values(
                    pending_file=pending,
                    file_cleanup_paths=cleanup_paths or None,
                    parse_status="pending",
                    index_status="pending",
                    index_attempts=0,
                    index_lease_until=None,
                    error_message=None,
                ),
            )
            if claimed.rowcount != 1:
                raise CustomException(msg="文档正在处理，请完成后再替换", status_code=409)
            commit_started = True
            await self.auth.db.commit()
        except (Exception, asyncio.CancelledError):
            if not commit_started:
                await asyncio.shield(self._discard_uncommitted_upload(saved))
            raise
        await self.auth.db.refresh(document)
        background_tasks.add_task(
            index_document_in_background, document_id, getattr(getattr(self.auth, "user", None), "id", None)
        )
        return document_output(document)

    async def upload_document(
        self,
        *,
        knowledge_base_id: int,
        file: UploadFile,
        background_tasks: Any | None = None,
    ) -> KnowledgeDocumentOutSchema:
        await KnowledgeBaseCRUD(self.auth).get_or_404(id=knowledge_base_id, msg="knowledge base not found")
        available = await execute_dml(
            self.auth.db,
            update(KnowledgeBaseModel)
            .where(KnowledgeBaseModel.id == knowledge_base_id, KnowledgeBaseModel.is_deleted.is_(False))
            .values(updated_time=datetime.now()),
        )
        if available.rowcount != 1:
            raise CustomException(msg="knowledge base not found", status_code=404)
        saved_path = await self._save_upload_file(file, upload_owner=f"kb-{knowledge_base_id}")
        commit_started = False
        try:
            document = await KnowledgeDocumentCRUD(self.auth).create_document(
                knowledge_base_id=knowledge_base_id,
                file_name=file.filename or saved_path.name,
                file_path=saved_path.key,
                file_type=saved_path.suffix.lstrip("."),
                file_size=saved_path.size,
            )
            commit_started = True
            await self.auth.db.commit()
        except (Exception, asyncio.CancelledError):
            # 提交报错也可能表示服务端已提交，但响应丢失。
            if not commit_started:
                await asyncio.shield(self._discard_uncommitted_upload(saved_path))
            raise
        if background_tasks is None:
            await self.index_document(document.id)
            document = await KnowledgeDocumentCRUD(self.auth).get_or_404(id=document.id)
        else:
            background_tasks.add_task(
                index_document_in_background,
                document.id,
                getattr(getattr(self.auth, "user", None), "id", None),
            )
        return document_output(document)

    async def index_document(
        self,
        document_id: int,
        *,
        automatic: bool = False,
        force: bool = True,
    ) -> KnowledgeDocumentOutSchema:
        document = await KnowledgeDocumentCRUD(self.auth).get_or_404(id=document_id, msg="knowledge document not found")
        previous_index_status = document.index_status
        previous_content_hash = getattr(document, "content_hash", None)
        previous_embedding_provider = getattr(document, "embedding_provider", None)
        previous_embedding_model = getattr(document, "embedding_model", None)
        previous_embedding_dim = getattr(document, "embedding_dim", None)
        previous_chunker_version = getattr(document, "chunker_version", None)
        now = datetime.now()
        token = uuid.uuid4().hex
        available = self._lease_available(now)
        conditions = [KnowledgeDocumentModel.id == document_id]
        if automatic:
            conditions.extend(self._automatic_index_conditions(now))
        else:
            conditions.extend(
                [
                    KnowledgeDocumentModel.is_deleted.is_(False),
                    KnowledgeDocumentModel.index_status != "deleting",
                    or_(KnowledgeDocumentModel.index_token.is_(None), available),
                    or_(KnowledgeDocumentModel.index_status != "indexing", available),
                ]
            )
        claim = await execute_dml(
            self.auth.db,
            update(KnowledgeDocumentModel)
            .where(*conditions)
            .values(
                parse_status="parsing",
                index_status="indexing",
                error_message=None,
                index_token=token,
                index_lease_until=now + timedelta(seconds=INDEX_LEASE_SECONDS),
                index_attempts=KnowledgeDocumentModel.index_attempts + 1 if automatic else 1,
            ),
        )
        if claim.rowcount != 1:
            raise CustomException(msg="文档正在处理，请稍后刷新状态", status_code=409)
        await self.auth.db.refresh(document)
        knowledge_base_id = document.knowledge_base_id
        original_file_path = document.file_path
        pending_file = document.pending_file
        file_name = pending_file["file_name"] if pending_file else document.file_name
        file_path = pending_file["file_path"] if pending_file else document.file_path
        await self.auth.db.commit()
        heartbeat = asyncio.create_task(self._renew_index_lease(document_id, token, asyncio.current_task()))
        doc_crud = KnowledgeDocumentCRUD(self.auth)
        stage = "parse"
        failure_message = "无法解析文档，请确认文件未损坏或加密；扫描件请先转为可复制的文字后重新上传。"
        chroma_ids: list[str] = []
        vector_started = bm25_started = False
        completion_started = False
        pending_cleanup = getattr(document, "index_cleanup_ids", None) or []
        try:
            vector, bm25 = self._index_backends_to_clean()
            await self._delete_index_chunks(pending_cleanup, vector=vector, bm25=bm25)
            if not file_path:
                raise FileNotFoundError
            local_path, is_temp = await materialize_knowledge_file(file_path)
            try:
                content_hash = (
                    await anyio.to_thread.run_sync(compute_file_sha256, local_path) if local_path.is_file() else None
                )
                chunker_version = derive_chunker_version()
                retrieval_mode = settings.RETRIEVAL_MODE
                if retrieval_mode in ("vector", "hybrid") and self.embedding_client is None:
                    await sync_runtime_embedding_config()
                current_provider, current_model = get_embedding_config_identity()
                duplicate_ids = (
                    await find_duplicate_document_ids(
                        self.auth.db,
                        knowledge_base_id=knowledge_base_id,
                        content_hash=content_hash,
                        exclude_document_id=document_id,
                    )
                    if content_hash
                    else []
                )
                if duplicate_ids:
                    logger.info(
                        "检测到同知识库重复内容文档: knowledge_base_id={} document_id={} duplicate_count={}",
                        knowledge_base_id,
                        document_id,
                        len(duplicate_ids),
                    )
                old_chunks_for_skip = (
                    await KnowledgeChunkCRUD(self.auth).list_by_document(document_id)
                    if (
                        not force
                        and not pending_file
                        and not pending_cleanup
                        and content_hash is not None
                        and previous_index_status == "success"
                        and previous_content_hash == content_hash
                        and previous_chunker_version == chunker_version
                    )
                    else []
                )
                # bm25 模式下若此前曾建立过向量索引（embedding_dim 非空），不可跳过，需清理旧向量分块。
                can_skip_vector = (
                    (previous_embedding_dim is None)
                    if retrieval_mode == "bm25"
                    else (
                        previous_embedding_provider == current_provider
                        and previous_embedding_model == current_model
                        and bool(previous_embedding_dim)
                    )
                )
                if old_chunks_for_skip and can_skip_vector:
                    logger.info(
                        "文档内容与索引版本未变化，跳过重复重建: document_id={} chunker_version={}",
                        document_id,
                        chunker_version,
                    )
                    await self._stop_index_heartbeat(heartbeat)
                    await self._update_index_claim(
                        document_id,
                        token,
                        index_token=None,
                        index_lease_until=None,
                    )
                    skipped_obj = await doc_crud.update_status(
                        document_id,
                        parse_status="success",
                        index_status="success",
                        error_message=None,
                    )
                    output = document_output(skipped_obj)
                    output.chunk_count = len(old_chunks_for_skip)
                    if duplicate_ids:
                        output.duplicate_document_ids = duplicate_ids
                    await self.auth.db.commit()
                    return output
                text = await extract_text(local_path)
            finally:
                if is_temp:
                    await anyio.to_thread.run_sync(partial(local_path.unlink, missing_ok=True))
            parent_child_enabled = bool(getattr(settings, "PARENT_CHILD_ENABLED", False))
            parent_pieces: list[ParentChunkPiece] = []
            child_parent_indices: list[int] = []
            if parent_child_enabled:
                parent_pieces, child_pieces = split_text_parent_child(
                    text,
                    parent_chunk_size=settings.PARENT_CHUNK_SIZE,
                    parent_overlap=settings.PARENT_CHUNK_OVERLAP,
                    child_chunk_size=settings.CHILD_CHUNK_SIZE,
                    child_overlap=settings.CHILD_CHUNK_OVERLAP,
                    structure_aware=settings.CHUNK_STRUCTURE_AWARE,
                )
                chunks = [child.content for child in child_pieces]
                chunk_section_paths = [child.section_path for child in child_pieces]
                child_parent_indices = [child.parent_index for child in child_pieces]
            else:
                structured_chunks = split_text_structured(
                    text,
                    chunk_size=settings.CHUNK_SIZE,
                    overlap=settings.CHUNK_OVERLAP,
                    structure_aware=settings.CHUNK_STRUCTURE_AWARE,
                )
                chunks = [chunk.content for chunk in structured_chunks]
                chunk_section_paths = [chunk.section_path for chunk in structured_chunks]
            if not chunks:
                failure_message = "未提取到文字，请确认文档包含可复制的文本；扫描件请先识别文字后重新上传。"
                raise CustomException(msg="document text is empty")

            indexed_texts = (
                [
                    format_chunk_with_context(
                        chunk_text,
                        document_name=file_name,
                        section_path=chunk_section_paths[idx],
                        max_prefix_chars=settings.CHUNK_CONTEXTUAL_PREFIX_MAX_CHARS,
                    )
                    for idx, chunk_text in enumerate(chunks)
                ]
                if settings.CHUNK_CONTEXTUAL_PREFIX
                else chunks
            )

            now = datetime.now()
            stage = "index"
            failure_message = "无法读取索引记录，请联系管理员检查数据库连接后重建索引。"
            old_chunks = await KnowledgeChunkCRUD(self.auth).list_by_document(document_id)
            old_ids = [chunk.chroma_id for chunk in old_chunks]
            chroma_ids = [
                f"kb-{knowledge_base_id}-doc-{document_id}-{index}-{uuid.uuid4().hex}" for index in range(len(chunks))
            ]
            await self._update_index_claim(document_id, token, index_cleanup_ids=chroma_ids)
            await doc_crud.update_status(document_id, parse_status="success", index_status="indexing", parsed_at=now)
            await self.auth.db.commit()
            retrieval_mode = settings.RETRIEVAL_MODE
            embeddings: list[list[float]] | None = None
            metadatas: list[dict[str, int | str]] | None = None
            recorded_provider: str | None = None
            recorded_model: str | None = None
            recorded_dim: int | None = None
            if retrieval_mode in ("vector", "hybrid"):
                failure_message = "向量生成失败，请联系管理员检查模型服务配置、连接与额度后重建索引。"
                if self.embedding_client is None:
                    await sync_runtime_embedding_config()
                embedding_client = await anyio.to_thread.run_sync(self._get_embedding_client)
                # 仅在 Embedding 与 BM25 索引文本中拼接上下文前缀，DB 与 Chroma 展示正文保持干净。
                embeddings = await embedding_client.embed_texts(indexed_texts)
                active_provider, active_model = get_embedding_config_identity()
                client_provider = getattr(embedding_client, "provider", None)
                client_model = getattr(embedding_client, "model_name", None) or getattr(embedding_client, "model", None)
                recorded_provider = str(client_provider) if isinstance(client_provider, str) and client_provider else active_provider
                recorded_model = str(client_model) if isinstance(client_model, str) and client_model else active_model
                recorded_dim = infer_embedding_dim(embeddings)
                metadatas = [
                    build_chroma_metadata(
                        knowledge_base_id=knowledge_base_id,
                        document_id=document_id,
                        chunk_index=index,
                        file_name=file_name,
                    )
                    for index in range(len(chunks))
                ]

            failure_message = "索引写入失败，请稍后重建索引；若仍失败，请联系管理员检查索引存储权限与可用空间。"
            if embeddings is not None and metadatas is not None:
                await self._update_index_claim(document_id, token, updated_time=datetime.now())
                vector_started = True
                store = await anyio.to_thread.run_sync(self._get_store)
                await store.upsert_chunks(
                    ids=chroma_ids,
                    embeddings=embeddings,
                    documents=chunks,
                    metadatas=metadatas,
                    model_name=recorded_model,
                )
                await self.auth.db.commit()

            if retrieval_mode in ("hybrid", "bm25"):
                # BM25 content 含上下文前缀；重建索引必须从原文件重新提取，勿直接从 DB content 回灌。
                bm25_chunks = [
                    {
                        "id": chroma_ids[index],
                        "content": content,
                        "display_content": chunks[index],
                        "knowledge_base_id": knowledge_base_id,
                        "document_id": document_id,
                        "chunk_index": index,
                        "file_name": file_name,
                    }
                    for index, content in enumerate(indexed_texts)
                ]
                await self._update_index_claim(document_id, token, updated_time=datetime.now())
                bm25_started = True
                bm25_index = await anyio.to_thread.run_sync(self._get_bm25_index)
                await bm25_index.add_chunks(bm25_chunks)
                await self.auth.db.commit()

            failure_message = "索引记录保存失败，请稍后重建索引；若仍失败，请联系管理员检查数据库连接。"
            file_changes = {}
            if pending_file:
                cleanup_paths = list(document.file_cleanup_paths or [])
                if original_file_path:
                    cleanup_paths.append(original_file_path)
                file_changes = {**pending_file, "pending_file": None, "file_cleanup_paths": cleanup_paths or None}
            # MySQL 的分块外键会锁父库；在文档行之前取得同方向的锁。
            if self.auth.db.get_bind().dialect.name == "mysql":
                await self.auth.db.scalar(
                    select(KnowledgeBaseModel.id)
                    .where(
                        KnowledgeBaseModel.id == knowledge_base_id,
                    )
                    .with_for_update(read=True)
                )
            # 先停心跳再释放租约：否则心跳可能在 token 已清、状态仍为 indexing 时触发
            # 续期失败分支，反向取消主任务。
            await self._stop_index_heartbeat(heartbeat)
            await self._update_index_claim(
                document_id,
                token,
                index_cleanup_ids=old_ids or None,
                index_token=None,
                index_lease_until=None,
                content_hash=content_hash,
                embedding_provider=recorded_provider,
                embedding_model=recorded_model,
                embedding_dim=recorded_dim,
                chunker_version=chunker_version,
                **file_changes,
            )
            chunk_parent_ids: list[int | None] | None = None
            if parent_child_enabled and parent_pieces:
                parent_objs = await KnowledgeParentChunkCRUD(self.auth).replace_parent_chunks(
                    knowledge_base_id=knowledge_base_id,
                    document_id=document_id,
                    parent_chunks=parent_pieces,
                )
                parent_id_by_index = {obj.parent_index: obj.id for obj in parent_objs}
                chunk_parent_ids = [parent_id_by_index.get(p_idx) for p_idx in child_parent_indices]
            else:
                # 兜底清理旧父块，防止脏数据或手动清空版本号时残留孤儿父块。
                await KnowledgeParentChunkCRUD(self.auth).delete_by_document(document_id)
            replace_kwargs: dict[str, Any] = {
                "knowledge_base_id": knowledge_base_id,
                "document_id": document_id,
                "chunks": chunks,
                "chroma_ids": chroma_ids,
            }
            if chunk_parent_ids is not None:
                replace_kwargs["parent_chunk_ids"] = chunk_parent_ids
            await KnowledgeChunkCRUD(self.auth).replace_chunks(**replace_kwargs)

            obj = await doc_crud.update_status(
                document_id, index_status="success", error_message=None, indexed_at=datetime.now()
            )
            output = document_output(obj)
            output.chunk_count = len(chunks)
            if duplicate_ids:
                output.duplicate_document_ids = duplicate_ids
            completion_started = True
            await self.auth.db.commit()
        except (Exception, asyncio.CancelledError) as exc:
            await self.auth.db.rollback()
            if isinstance(exc, asyncio.CancelledError):
                failure_message = "文档处理已中断，请重新索引；若仍失败，请联系管理员检查服务状态。"
            elif stage == "parse" and isinstance(exc, DocumentExtractionError):
                failure_message = str(exc)
            elif stage == "parse" and isinstance(exc, FileNotFoundError):
                failure_message = "原文件不存在，请重新上传文档；若仍失败，请联系管理员检查文件存储。"
            elif stage == "parse" and isinstance(exc, PermissionError):
                failure_message = "无法读取原文件，请联系管理员检查文件存储权限后重试。"
            elif stage == "index" and isinstance(exc, EmbeddingDimensionMismatchError):
                failure_message = (
                    f"向量维度与当前索引集合不一致（集合={exc.collection_name}，"
                    f"期望={exc.expected_dim}，当前={exc.actual_dim}），请联系管理员确认向量模型配置后重建集合索引。"
                )
            elif stage == "index" and isinstance(exc, TimeoutError):
                failure_message = "索引服务超时，请稍后重建索引；若仍失败，请联系管理员检查模型服务连接。"
            cleanup_succeeded = False
            try:
                cleanup_ids = chroma_ids
                if completion_started:
                    committed_chunks = await KnowledgeChunkCRUD(self.auth).list_by_document(document_id)
                    active_ids = {chunk.chroma_id for chunk in committed_chunks}
                    cleanup_ids = [chunk_id for chunk_id in chroma_ids if chunk_id not in active_ids]
                await self._delete_index_chunks(cleanup_ids, vector=vector_started, bm25=bm25_started)
                cleanup_succeeded = len(cleanup_ids) == len(chroma_ids)
            except Exception:
                logger.error("清理本次失败索引的分块失败: document_id={}", document_id)
            try:
                failed = await execute_dml(
                    self.auth.db,
                    update(KnowledgeDocumentModel)
                    .where(*self._claim_release_conditions(document_id, token))
                    .values(
                        parse_status="failed" if stage == "parse" else "success",
                        index_status="failed",
                        error_message=failure_message,
                        **self._retry_lease_values(datetime.now()),
                        **({"index_cleanup_ids": None} if cleanup_succeeded and not pending_cleanup else {}),
                    ),
                )
                await self.auth.db.commit()
            except Exception:
                if isinstance(exc, asyncio.CancelledError):
                    raise exc from None
                raise
            if isinstance(exc, asyncio.CancelledError):
                raise
            if failed.rowcount != 1:
                raise CustomException(msg="索引任务已被接管，请刷新状态", status_code=409) from None
            logger.error("索引知识库文档失败: document_id={}, stage={}", document_id, stage)
            raise CustomException(msg=failure_message) from None
        finally:
            await self._stop_index_heartbeat(heartbeat)

        try:
            if old_ids or pending_file or document.file_cleanup_paths:
                await self.cleanup_document_indexes(document_id)
        except Exception:
            logger.error("清理旧索引分块失败: document_id={}", document_id)
            output.error_message = "文档已可检索，但旧索引清理失败，请联系管理员检查索引存储。"
            await self.auth.db.execute(
                update(KnowledgeDocumentModel)
                .where(
                    KnowledgeDocumentModel.id == document_id,
                    KnowledgeDocumentModel.index_status == "success",
                    KnowledgeDocumentModel.index_cleanup_ids.is_not(None),
                )
                .values(error_message=output.error_message)
            )
            await self.auth.db.commit()
        return output

    async def cleanup_document_indexes(self, document_id: int) -> None:
        token = uuid.uuid4().hex
        now = datetime.now()
        claimed = await execute_dml(
            self.auth.db,
            update(KnowledgeDocumentModel)
            .where(
                KnowledgeDocumentModel.id == document_id,
                KnowledgeDocumentModel.is_deleted.is_(False),
                KnowledgeDocumentModel.index_status.in_(("success", "failed")),
                self._pending_cleanup_conditions(),
                self._cleanup_lease_available(now),
            )
            .values(index_token=token, index_lease_until=now + timedelta(seconds=INDEX_LEASE_SECONDS)),
        )
        if claimed.rowcount != 1:
            await self.auth.db.rollback()
            return
        document = await self.auth.db.get(KnowledgeDocumentModel, document_id, populate_existing=True)
        if document is None:
            await self.auth.db.rollback()
            return
        cleanup_ids = document.index_cleanup_ids or []
        file_cleanup_paths = document.file_cleanup_paths or []
        successful = document.index_status == "success"
        await self.auth.db.commit()
        heartbeat = asyncio.create_task(self._renew_index_lease(document_id, token, asyncio.current_task()))
        try:
            vector, bm25 = self._index_backends_to_clean()
            await self._delete_index_chunks(cleanup_ids, vector=vector, bm25=bm25)
            for path in file_cleanup_paths:
                await delete_knowledge_file(path)
            await self._stop_index_heartbeat(heartbeat)
            await self._update_index_claim(
                document_id,
                token,
                file_cleanup_paths=None,
                index_cleanup_ids=None,
                index_token=None,
                index_lease_until=None,
                **({"error_message": None} if successful else {}),
            )
            await self.auth.db.commit()
        except (Exception, asyncio.CancelledError):
            await self.auth.db.rollback()
            await self.auth.db.execute(
                update(KnowledgeDocumentModel)
                .where(*self._claim_release_conditions(document_id, token))
                .values(**self._retry_lease_values(datetime.now()))
            )
            await self.auth.db.commit()
            raise
        finally:
            await self._stop_index_heartbeat(heartbeat)

    async def _update_index_claim(self, document_id: int, token: str, **values: Any) -> None:
        result = await execute_dml(
            self.auth.db,
            update(KnowledgeDocumentModel)
            .where(*self._held_claim_conditions(document_id, token, datetime.now()))
            .values(**values),
        )
        if result.rowcount != 1:
            raise CustomException(msg="索引任务租约已失效，请刷新状态", status_code=409)

    @classmethod
    async def _renew_index_lease(cls, document_id: int, token: str, owner: asyncio.Task | None) -> None:
        try:
            while True:
                await asyncio.sleep(30)
                async with async_db_session() as db:
                    now = datetime.now()
                    result = await execute_dml(
                        db,
                        update(KnowledgeDocumentModel)
                        .where(*cls._held_claim_conditions(document_id, token, now))
                        .values(index_lease_until=now + timedelta(seconds=INDEX_LEASE_SECONDS)),
                    )
                    await db.commit()
                    if result.rowcount != 1:
                        completed = (
                            await db.execute(
                                select(KnowledgeDocumentModel.index_token, KnowledgeDocumentModel.index_status).where(
                                    KnowledgeDocumentModel.id == document_id
                                )
                            )
                        ).first()
                        if (
                            completed is not None
                            and completed.index_token is None
                            and completed.index_status in ("success", "deleted")
                        ):
                            return
                        raise RuntimeError("index lease lost")
        except Exception:
            logger.error("知识索引租约续期失败: document_id={}", document_id)
            if owner is not None:
                owner.cancel()

    def _index_backends_to_clean(self) -> tuple[bool, bool]:
        return (
            settings.RETRIEVAL_MODE in ("vector", "hybrid")
            or self.store is not None
            or Path(settings.CHROMA_PERSIST_DIR).is_dir(),
            settings.RETRIEVAL_MODE in ("bm25", "hybrid")
            or self.bm25_index is not None
            or Path(settings.BM25_INDEX_DIR or BASE_DIR / "data" / "bm25_index").is_dir(),
        )

    async def _delete_index_chunks(self, ids: list[str], *, vector: bool, bm25: bool) -> None:
        """删除一个代际的分块，不删除文档的其他索引。"""
        if not ids:
            return
        if vector:
            store = await anyio.to_thread.run_sync(self._get_store)
            await store.delete_chunks(ids)
        if bm25:
            bm25_index = await anyio.to_thread.run_sync(self._get_bm25_index)
            await bm25_index.delete_chunks(ids)

    async def delete_knowledge_base(self, ids: list[int]) -> None:
        if not ids:
            raise CustomException(msg="knowledge base ids cannot be empty")
        base_crud = KnowledgeBaseCRUD(self.auth)
        bases = await base_crud.get_list(search={"id": ("in", ids)})
        if {base.id for base in bases} != set(ids):
            raise CustomException(msg="知识库不存在或无权访问", status_code=403)
        # 与上传共用写屏障；PostgreSQL 的非键列更新与分块外键的 KEY SHARE 兼容。
        lock = (
            update(KnowledgeBaseModel)
            .where(
                KnowledgeBaseModel.id.in_(ids),
                KnowledgeBaseModel.is_deleted.is_(False),
            )
            .values(updated_time=KnowledgeBaseModel.updated_time)
        )
        lock = await Permission(KnowledgeBaseModel, self.auth).filter_query(lock)
        locked = await execute_dml(self.auth.db, lock)
        if locked.rowcount != len(set(ids)):
            raise CustomException(msg="知识库不存在或无权访问", status_code=403)
        # 只级联已授权父库中的文档，保留发起人的删除审计归属。
        cascade_auth = self.auth.model_copy(update={"check_data_scope": False})
        documents = await KnowledgeDocumentCRUD(cascade_auth).get_list(
            search={"knowledge_base_id": ("in", ids)},
            for_update=True,
        )
        await self._mark_documents_deleted(documents, cascade_auth)
        await base_crud.delete(ids=ids)
        await self._commit_document_deletion(documents)

    async def delete_document(self, ids: list[int]) -> None:
        if not ids:
            raise CustomException(msg="document ids cannot be empty")
        documents = await KnowledgeDocumentCRUD(self.auth).get_list(search={"id": ("in", ids)})
        if {document.id for document in documents} != set(ids):
            raise CustomException(msg="知识库文档不存在或无权访问", status_code=403)
        await self._mark_documents_deleted(documents, self.auth)
        await self._commit_document_deletion(documents)

    async def _mark_documents_deleted(self, documents: Sequence[KnowledgeDocumentModel], auth: AuthSchema) -> None:
        if not documents:
            return
        normalized_ids = [document.id for document in documents]
        if any(document.index_status == "indexing" for document in documents):
            raise CustomException(msg="文档正在处理，请完成后再删除", status_code=409)

        claimed = await execute_dml(
            self.auth.db,
            update(KnowledgeDocumentModel)
            .where(
                KnowledgeDocumentModel.id.in_(normalized_ids),
                KnowledgeDocumentModel.is_deleted.is_(False),
                KnowledgeDocumentModel.index_status.not_in(("indexing", "deleting")),
                KnowledgeDocumentModel.index_token.is_(None),
            )
            .values(index_status="deleting", index_lease_until=None),
        )
        if claimed.rowcount != len(normalized_ids):
            await self.auth.db.rollback()
            raise CustomException(msg="文档正在处理，请完成后再删除", status_code=409)

        chunk_crud = KnowledgeChunkCRUD(auth)
        chunks = await chunk_crud.get_list(search={"document_id": ("in", normalized_ids)}, for_update=True)
        has_parent_chunks = any(getattr(chunk, "parent_chunk_id", None) is not None for chunk in chunks) or any(
            str(getattr(document, "chunker_version", "") or "").startswith("pc1-") for document in documents
        )
        if chunks:
            await chunk_crud.delete(ids=[chunk.id for chunk in chunks])
        if has_parent_chunks:
            parent_crud = KnowledgeParentChunkCRUD(auth)
            parents = await parent_crud.get_list(search={"document_id": ("in", normalized_ids)}, for_update=True)
            if parents:
                await parent_crud.delete(ids=[parent.id for parent in parents])
        await KnowledgeDocumentCRUD(auth).delete(ids=normalized_ids)

    async def _commit_document_deletion(self, documents: Sequence[KnowledgeDocumentModel]) -> None:
        document_ids = [document.id for document in documents]
        await self.auth.db.commit()
        for document_id in document_ids:
            try:
                await self.cleanup_deleted_document(document_id)
            except Exception:
                logger.error("文档已删除，等待后台恢复清理: document_id={}", document_id)

    async def cleanup_deleted_document(self, document_id: int) -> None:
        token = uuid.uuid4().hex
        now = datetime.now()
        claimed = await execute_dml(
            self.auth.db,
            update(KnowledgeDocumentModel)
            .where(
                KnowledgeDocumentModel.id == document_id,
                KnowledgeDocumentModel.is_deleted.is_(True),
                KnowledgeDocumentModel.index_status == "deleting",
                self._lease_available(now),
            )
            .values(index_token=token, index_lease_until=now + timedelta(seconds=INDEX_LEASE_SECONDS)),
        )
        if claimed.rowcount != 1:
            await self.auth.db.rollback()
            return
        document = await self.auth.db.get(KnowledgeDocumentModel, document_id, populate_existing=True)
        if document is None:
            await self.auth.db.rollback()
            return
        file_paths = list(document.file_cleanup_paths or [])
        if document.file_path:
            file_paths.append(document.file_path)
        if document.pending_file:
            file_paths.append(document.pending_file["file_path"])
        await self.auth.db.commit()
        heartbeat = asyncio.create_task(self._renew_index_lease(document_id, token, asyncio.current_task()))
        try:
            vector, bm25 = self._index_backends_to_clean()
            if vector:
                store = await anyio.to_thread.run_sync(self._get_store)
                await store.delete_document(document_id)
            if bm25:
                bm25_index = await anyio.to_thread.run_sync(self._get_bm25_index)
                await bm25_index.delete_by_document(document_id)
            for file_path in file_paths:
                await delete_knowledge_file(file_path)
            await self._stop_index_heartbeat(heartbeat)
            await self._update_index_claim(
                document_id,
                token,
                file_path=None,
                pending_file=None,
                file_cleanup_paths=None,
                index_status="deleted",
                index_token=None,
                index_lease_until=None,
                index_cleanup_ids=None,
            )
            await self.auth.db.commit()
        except (Exception, asyncio.CancelledError):
            await self.auth.db.rollback()
            await self.auth.db.execute(
                update(KnowledgeDocumentModel)
                .where(*self._claim_release_conditions(document_id, token))
                .values(**self._retry_lease_values(datetime.now()))
            )
            await self.auth.db.commit()
            raise
        finally:
            await self._stop_index_heartbeat(heartbeat)

    @staticmethod
    async def _stop_index_heartbeat(heartbeat: asyncio.Task) -> None:
        heartbeat.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat

    async def _discard_uncommitted_upload(self, saved: StoredUpload | None) -> None:
        try:
            if saved is not None:
                await delete_knowledge_file(saved.key)
        except Exception:
            logger.error("清理未提交的知识库上传文件失败")
        try:
            await self.auth.db.rollback()
        except Exception:
            logger.error("回滚知识库上传事务失败")

    async def _save_upload_file(self, file: UploadFile, *, upload_owner: str) -> StoredUpload:
        suffix = Path(file.filename or "").suffix.lower()
        if not is_supported_document(file.filename):
            raise CustomException(msg=f"仅支持 {DOCUMENT_FORMAT_LABEL} 文档")
        if storage_backend() == "s3":
            return await get_s3_storage().save(file, owner=upload_owner, suffix=suffix)
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        # 文件名记录持久化上传意图；所属记录行保持锁定直至提交或回滚。
        file_path = UPLOAD_DIR / f"{upload_owner}-{uuid.uuid4().hex}{suffix}"
        from app.utils.upload_util import UploadUtil

        await UploadUtil.save_upload_stream(file=file, filepath=file_path)
        try:
            key = safe_knowledge_path(file_path)
            if key is None:
                raise CustomException(msg="知识库文档路径非法")
            size = file_path.stat().st_size
        except BaseException:
            file_path.unlink(missing_ok=True)
            raise
        return StoredUpload(key=key, name=file_path.name, suffix=suffix, size=size, backend="local")

    def _get_store(self) -> ChromaKnowledgeStore:
        if self.store is None:
            self.store = get_cached_chroma_store()
        return self.store

    def _get_embedding_client(self) -> EmbeddingClient:
        if self.embedding_client is None:
            self.embedding_client = get_cached_embedding_client()
        return self.embedding_client

    def _get_bm25_index(self) -> BM25KnowledgeIndex:
        if self.bm25_index is None:
            self.bm25_index = get_cached_bm25_index()
        return self.bm25_index


async def reconcile_orphan_uploads(root: Path | None = None) -> None:
    """锁定上传所属事务后，核对文件引用并回收孤儿文件。"""
    if storage_backend() == "s3":
        return
    await _recover_orphan_uploads(root or UPLOAD_DIR)
