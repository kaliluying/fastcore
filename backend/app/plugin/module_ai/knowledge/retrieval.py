"""知识库检索策略及其存储适配器。"""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Literal

import anyio
from sqlalchemy import select

from app.core.database import async_db_session
from app.core.logger import logger

from .bm25_index import BM25KnowledgeIndex, get_cached_bm25_index
from .chroma_store import ChromaKnowledgeStore, EmbeddingDimensionMismatchError, get_cached_chroma_store
from .embedding import (
    EmbeddingClient,
    get_cached_embedding_client,
    sync_runtime_embedding_config,
)
from .model import KnowledgeBaseModel, KnowledgeChunkModel, KnowledgeDocumentModel, KnowledgeParentChunkModel
from .query_analyzer import QueryAnalyzer
from .reranker import RerankerProtocol, build_default_reranker

RetrievalMode = Literal["vector", "bm25", "hybrid"]
MAX_EXPANDED_VECTOR_CANDIDATES = 256
MAX_RERANK_CANDIDATES = 50
MAX_PARENT_CONTENT_CHARS = 8000


def _distance_to_similarity(distance: float | None) -> float | None:
    if distance is None:
        return None
    try:
        value = float(distance)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return round(1.0 / (1.0 + max(value, 0.0)), 6)


@dataclass(slots=True)
class KnowledgeSearchResult:
    chunk_id: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    distance: float | None = None
    score: float | None = None
    rrf_score: float | None = None
    vector_score: float | None = None
    bm25_score: float | None = None
    vector_rank: int | None = None
    bm25_rank: int | None = None
    rerank_score: float | None = None
    matched_child_snippet: str | None = None
    parent_chunk_index: int | None = None


@dataclass(slots=True)
class RetrievalDiagnostics:
    retrieval_mode: RetrievalMode
    alpha_used: float
    query_type: str | None = None
    elapsed_ms: float = 0.0
    degraded_backends: list[str] = field(default_factory=list)
    diagnostic_messages: list[str] = field(default_factory=list)
    total_candidates: int = 0
    filtered_count: int = 0
    deduplicated_count: int = 0
    rerank_applied: bool = False
    rerank_elapsed_ms: float | None = None
    rerank_model: str | None = None


def _format_dimension_mismatch_message(exc: EmbeddingDimensionMismatchError) -> str:
    model_part = f"，模型={exc.model_name}" if exc.model_name else ""
    return (
        f"向量维度不匹配（集合={exc.collection_name}{model_part}，"
        f"期望={exc.expected_dim}，当前={exc.actual_dim}），请重建索引"
    )


class KnowledgeRetriever:
    """按已授权的知识库 ID 检索，不暴露存储实现细节。"""

    def __init__(
        self,
        *,
        mode: RetrievalMode = "hybrid",
        chroma_store: ChromaKnowledgeStore | None = None,
        bm25_index: BM25KnowledgeIndex | None = None,
        embedding_client: EmbeddingClient | None = None,
        alpha: float = 0.5,
        top_k: int = 5,
        candidate_multiplier: int = 4,
        auto_adjust_alpha: bool = True,
        min_score: float = 0.0,
        max_chunks_per_doc: int = 0,
        reranker: RerankerProtocol | None = None,
        rerank_enabled: bool = False,
        rerank_candidate_multiplier: int = 3,
        rerank_min_score: float | None = None,
        rerank_model: str | None = None,
    ) -> None:
        if mode not in {"vector", "bm25", "hybrid"}:
            raise ValueError(f"unsupported retrieval mode: {mode}")
        self.mode = mode
        self.chroma_store = chroma_store
        self.bm25_index = bm25_index
        self.embedding_client = embedding_client
        self.base_alpha = alpha
        self.top_k = top_k
        self.candidate_multiplier = candidate_multiplier
        self.auto_adjust_alpha = auto_adjust_alpha and mode == "hybrid"
        self.min_score = max(0.0, float(min_score))
        self.max_chunks_per_doc = max(0, int(max_chunks_per_doc))
        self.reranker = reranker
        self.rerank_enabled = bool(rerank_enabled)
        self.rerank_candidate_multiplier = max(1, int(rerank_candidate_multiplier))
        self.rerank_min_score = rerank_min_score
        self.rerank_model = rerank_model
        self.query_analyzer = QueryAnalyzer() if self.auto_adjust_alpha else None
        self.last_diagnostics: RetrievalDiagnostics | None = None

    async def search(
        self,
        *,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int | None = None,
        use_rerank: bool | None = None,
    ) -> list[KnowledgeSearchResult]:
        results, _ = await self.search_with_diagnostics(
            query=query,
            knowledge_base_ids=knowledge_base_ids,
            top_k=top_k,
            use_rerank=use_rerank,
        )
        return results

    async def search_with_diagnostics(
        self,
        *,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int | None = None,
        use_rerank: bool | None = None,
    ) -> tuple[list[KnowledgeSearchResult], RetrievalDiagnostics]:
        started = perf_counter()
        ids = list(dict.fromkeys(knowledge_base_ids))
        default_alpha = 1.0 if self.mode == "vector" else (0.0 if self.mode == "bm25" else self.base_alpha)
        diagnostics = RetrievalDiagnostics(retrieval_mode=self.mode, alpha_used=default_alpha)
        if not ids:
            diagnostics.elapsed_ms = round((perf_counter() - started) * 1000, 2)
            self.last_diagnostics = diagnostics
            return [], diagnostics

        limit = self.top_k if top_k is None else top_k
        should_rerank = self.rerank_enabled if use_rerank is None else bool(use_rerank)
        # 启用阈值过滤或同文档折叠时轻微扩大候选池，避免 top_k 被同一文档或低分块挤空。
        pool_limit = limit * 2 if (self.min_score > 0 or self.max_chunks_per_doc > 0) else limit
        rerank_pool = min(max(limit * self.rerank_candidate_multiplier, limit), MAX_RERANK_CANDIDATES)
        if should_rerank:
            pool_limit = max(pool_limit, rerank_pool)
        candidate_top_k = pool_limit * self.candidate_multiplier

        parent_chunk_ids: dict[str, int] = {}
        if self.mode == "vector":
            degraded: list[str] = []
            messages: list[str] = []
            try:
                _, active = await self._vector_candidates(
                    query, ids, candidate_top_k, minimum=pool_limit, degraded=degraded, messages=messages
                )
            except EmbeddingDimensionMismatchError as exc:
                if "vector" not in degraded:
                    degraded.append("vector")
                messages.append(_format_dimension_mismatch_message(exc))
                logger.warning(
                    "向量检索因维度不匹配已降级: collection={} expected_dim={} actual_dim={} model={}",
                    exc.collection_name,
                    exc.expected_dim,
                    exc.actual_dim,
                    exc.model_name,
                )
                active = []
            diagnostics.degraded_backends = degraded
            diagnostics.diagnostic_messages.extend(messages)
            raw_results, parent_chunk_ids = await self._resolve_persisted_results(active, ids)
        elif self.mode == "bm25":
            results = await self._bm25_results(query, ids, candidate_top_k)
            raw_results, parent_chunk_ids = await self._resolve_persisted_results(results, ids)
        else:
            results = await self._hybrid_results(query, ids, pool_limit, diagnostics)
            raw_results, parent_chunk_ids = await self._resolve_persisted_results(results, ids)

        diagnostics.total_candidates = len(raw_results)
        if should_rerank and raw_results:
            candidates_for_rerank = raw_results[:rerank_pool]
            reranked = await self._apply_rerank(query, candidates_for_rerank, diagnostics)
            if diagnostics.rerank_applied:
                scored_results, filtered_count, deduplicated_count = self._apply_score_and_doc_limits(
                    reranked,
                    mode=self.mode,
                    min_score=self.rerank_min_score,
                    max_chunks_per_doc=(0 if parent_chunk_ids else self.max_chunks_per_doc),
                    limit=len(reranked),
                    use_rerank_score=True,
                )
            else:
                scored_results, filtered_count, deduplicated_count = self._apply_score_and_doc_limits(
                    raw_results,
                    mode=self.mode,
                    min_score=self.min_score,
                    max_chunks_per_doc=(0 if parent_chunk_ids else self.max_chunks_per_doc),
                    limit=len(raw_results),
                )
        else:
            if should_rerank and not raw_results:
                # 无候选结果时仅在未配置重排器或初始化失败时标示降级，不发起空请求。
                if self.reranker is None:
                    try:
                        configured = build_default_reranker()
                    except Exception as exc:
                        self._mark_degraded(diagnostics, "rerank")
                        logger.warning("Reranker 初始化失败，已降级保持原排序: error_type={}", type(exc).__name__)
                    else:
                        if configured is None:
                            self._mark_degraded(diagnostics, "rerank")
            scored_results, filtered_count, deduplicated_count = self._apply_score_and_doc_limits(
                raw_results,
                mode=self.mode,
                min_score=self.min_score,
                max_chunks_per_doc=(0 if parent_chunk_ids else self.max_chunks_per_doc),
                limit=len(raw_results),
            )

        if parent_chunk_ids:
            # 先按 parent_chunk_id 同父去重，再执行单文档配额折叠，最后仅对保留的 [:limit] 回填父块正文。
            parent_deduped, parent_dedup_count = self._dedup_by_parent_id(
                scored_results,
                parent_chunk_ids=parent_chunk_ids,
            )
            deduplicated_count += parent_dedup_count
            limited_results, _, doc_dedup_count = self._apply_score_and_doc_limits(
                parent_deduped,
                mode=self.mode,
                min_score=None,
                max_chunks_per_doc=self.max_chunks_per_doc,
                limit=limit,
            )
            deduplicated_count += doc_dedup_count
            final_results = await self._hydrate_parent_chunks(
                limited_results,
                parent_chunk_ids=parent_chunk_ids,
            )
        else:
            final_results = scored_results[:limit]
        diagnostics.filtered_count = filtered_count
        diagnostics.deduplicated_count = deduplicated_count
        diagnostics.elapsed_ms = round((perf_counter() - started) * 1000, 2)
        self.last_diagnostics = diagnostics
        return final_results, diagnostics

    @staticmethod
    def _mark_degraded(diagnostics: RetrievalDiagnostics, backend: str) -> None:
        if backend not in diagnostics.degraded_backends:
            diagnostics.degraded_backends.append(backend)

    async def _apply_rerank(
        self,
        query: str,
        candidates: list[KnowledgeSearchResult],
        diagnostics: RetrievalDiagnostics,
    ) -> list[KnowledgeSearchResult]:
        try:
            reranker = self.reranker if self.reranker is not None else build_default_reranker()
        except Exception as exc:
            self._mark_degraded(diagnostics, "rerank")
            logger.warning("Reranker 初始化失败，已降级保持原排序: error_type={}", type(exc).__name__)
            return candidates

        if reranker is None:
            self._mark_degraded(diagnostics, "rerank")
            logger.warning("未配置远程 Rerank 地址或模型，已降级保持原排序")
            return candidates

        rerank_started = perf_counter()
        try:
            documents = [item.content for item in candidates]
            ranked = await reranker.rerank(query=query, documents=documents, top_n=len(documents))
        except Exception as exc:
            self._mark_degraded(diagnostics, "rerank")
            diagnostics.rerank_elapsed_ms = round((perf_counter() - rerank_started) * 1000, 2)
            logger.warning("Rerank 调用失败，已降级保持原排序: error_type={}", type(exc).__name__)
            return candidates

        diagnostics.rerank_elapsed_ms = round((perf_counter() - rerank_started) * 1000, 2)
        seen: set[int] = set()
        reranked: list[KnowledgeSearchResult] = []
        for entry in ranked:
            idx = entry.index
            if not isinstance(idx, int) or isinstance(idx, bool) or idx < 0 or idx >= len(candidates) or idx in seen:
                continue
            if not math.isfinite(float(entry.score)):
                continue
            seen.add(idx)
            item = candidates[idx]
            rounded_score = round(float(entry.score), 6)
            item.rerank_score = rounded_score
            item.score = rounded_score
            reranked.append(item)

        if not reranked:
            self._mark_degraded(diagnostics, "rerank")
            logger.warning("Rerank 未返回有效结果，已降级保持原排序")
            return candidates

        diagnostics.rerank_applied = True
        diagnostics.rerank_model = self.rerank_model or getattr(reranker, "model", None)
        return reranked

    @staticmethod
    def _primary_score(item: KnowledgeSearchResult, mode: RetrievalMode) -> float | None:
        if mode == "hybrid":
            return item.rrf_score if item.rrf_score is not None else item.score
        if mode == "vector":
            return item.vector_score if item.vector_score is not None else _distance_to_similarity(item.distance)
        return item.score if item.score is not None else item.bm25_score

    @classmethod
    def _apply_score_and_doc_limits(
        cls,
        results: list[KnowledgeSearchResult],
        *,
        mode: RetrievalMode,
        min_score: float | None,
        max_chunks_per_doc: int,
        limit: int,
        use_rerank_score: bool = False,
    ) -> tuple[list[KnowledgeSearchResult], int, int]:
        filtered_count = 0
        if use_rerank_score:
            if min_score is not None:
                kept: list[KnowledgeSearchResult] = []
                for item in results:
                    if item.rerank_score is not None and item.rerank_score >= min_score:
                        kept.append(item)
                    else:
                        filtered_count += 1
                results = kept
        elif min_score is not None and min_score > 0:
            kept = []
            for item in results:
                score = cls._primary_score(item, mode)
                if score is not None and score >= min_score:
                    kept.append(item)
                else:
                    filtered_count += 1
            results = kept

        deduplicated_count = 0
        if max_chunks_per_doc > 0:
            doc_counts: dict[Any, int] = {}
            deduped: list[KnowledgeSearchResult] = []
            for item in results:
                doc_id = item.metadata.get("document_id")
                if doc_id is None:
                    deduped.append(item)
                    continue
                current = doc_counts.get(doc_id, 0)
                if current >= max_chunks_per_doc:
                    deduplicated_count += 1
                    continue
                doc_counts[doc_id] = current + 1
                deduped.append(item)
            results = deduped

        return results[:limit], filtered_count, deduplicated_count

    async def _resolve_persisted_results(
        self, results: list[KnowledgeSearchResult], knowledge_base_ids: list[int]
    ) -> tuple[list[KnowledgeSearchResult], dict[str, int]]:
        current_attr = self.__dict__.get("_filter_persisted_results") or type(self).__dict__.get(
            "_filter_persisted_results"
        )
        if current_attr is not _DEFAULT_FILTER_PERSISTED_DESCRIPTOR:
            return await self._filter_persisted_results(results, knowledge_base_ids), {}
        return await self._filter_persisted_results_with_parents(results, knowledge_base_ids)

    @staticmethod
    async def _filter_persisted_results_with_parents(
        results: list[KnowledgeSearchResult], knowledge_base_ids: list[int]
    ) -> tuple[list[KnowledgeSearchResult], dict[str, int]]:
        if not results:
            return [], {}
        async with async_db_session() as db:
            rows = (
                await db.execute(
                    select(KnowledgeChunkModel.chroma_id, KnowledgeChunkModel.parent_chunk_id)
                    .join(KnowledgeDocumentModel, KnowledgeDocumentModel.id == KnowledgeChunkModel.document_id)
                    .join(KnowledgeBaseModel, KnowledgeBaseModel.id == KnowledgeChunkModel.knowledge_base_id)
                    .where(
                        KnowledgeChunkModel.chroma_id.in_([result.chunk_id for result in results]),
                        KnowledgeChunkModel.knowledge_base_id.in_(knowledge_base_ids),
                        KnowledgeChunkModel.is_deleted.is_(False),
                        KnowledgeDocumentModel.is_deleted.is_(False),
                        KnowledgeBaseModel.is_deleted.is_(False),
                        KnowledgeBaseModel.is_enabled.is_(True),
                    )
                )
            ).all()
        allowed = {str(row[0]) for row in rows}
        parent_map = {str(row[0]): int(row[1]) for row in rows if row[1] is not None}
        return [result for result in results if result.chunk_id in allowed], parent_map

    @classmethod
    async def _filter_persisted_results(
        cls, results: list[KnowledgeSearchResult], knowledge_base_ids: list[int]
    ) -> list[KnowledgeSearchResult]:
        filtered, _ = await cls._filter_persisted_results_with_parents(results, knowledge_base_ids)
        return filtered

    @staticmethod
    def _dedup_by_parent_id(
        results: list[KnowledgeSearchResult],
        *,
        parent_chunk_ids: dict[str, int],
    ) -> tuple[list[KnowledgeSearchResult], int]:
        """按排名顺序执行同父去重，保留最高分/最靠前的子块。"""
        if not results or not parent_chunk_ids:
            return results, 0

        deduped: list[KnowledgeSearchResult] = []
        seen_parents: set[int] = set()
        deduplicated_count = 0

        for item in results:
            parent_id = parent_chunk_ids.get(item.chunk_id)
            if parent_id is None:
                deduped.append(item)
                continue
            if parent_id in seen_parents:
                deduplicated_count += 1
                continue
            seen_parents.add(parent_id)
            deduped.append(item)

        return deduped, deduplicated_count

    @staticmethod
    async def _hydrate_parent_chunks(
        results: list[KnowledgeSearchResult],
        *,
        parent_chunk_ids: dict[str, int],
    ) -> list[KnowledgeSearchResult]:
        """批量回填父段落正文，保留最优匹配子块引用元数据。"""
        if not results or not parent_chunk_ids:
            return results

        needed_parent_ids = list(
            dict.fromkeys(
                parent_chunk_ids[item.chunk_id]
                for item in results
                if item.chunk_id in parent_chunk_ids
            )
        )
        if not needed_parent_ids:
            return results

        async with async_db_session() as db:
            rows = (
                await db.execute(
                    select(
                        KnowledgeParentChunkModel.id,
                        KnowledgeParentChunkModel.parent_index,
                        KnowledgeParentChunkModel.content,
                    ).where(
                        KnowledgeParentChunkModel.id.in_(needed_parent_ids),
                        KnowledgeParentChunkModel.is_deleted.is_(False),
                    )
                )
            ).all()
        parent_records = {int(row[0]): (int(row[1]), str(row[2])) for row in rows}

        for item in results:
            parent_id = parent_chunk_ids.get(item.chunk_id)
            if parent_id is None:
                continue
            parent_entry = parent_records.get(parent_id)
            if parent_entry is None:
                # 父块意外缺失时优雅回退至子块正文，不抛出异常。
                logger.warning("Parent-Child 回填未找到父块，回退至子块正文: parent_chunk_id={}", parent_id)
                continue
            parent_index, parent_content = parent_entry
            item.matched_child_snippet = item.content
            item.parent_chunk_index = parent_index
            item.content = (
                parent_content[:MAX_PARENT_CONTENT_CHARS]
                if len(parent_content) > MAX_PARENT_CONTENT_CHARS
                else parent_content
            )

        return results

    async def _vector_candidates(
        self,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int,
        *,
        minimum: int,
        degraded: list[str] | None = None,
        messages: list[str] | None = None,
    ) -> tuple[list[KnowledgeSearchResult], list[KnowledgeSearchResult]]:
        if self.embedding_client is None:
            await sync_runtime_embedding_config()
        embedding_client = await anyio.to_thread.run_sync(self._get_embedding_client)
        embeddings = await embedding_client.embed_texts([query])
        store = await anyio.to_thread.run_sync(self._get_chroma_store)
        window = top_k
        # 至多扩大两次，避免重建代际遮挡有效结果时无界扫描。
        ceiling = min(top_k * 4, MAX_EXPANDED_VECTOR_CANDIDATES)
        query_model_name = getattr(embedding_client, "model_name", None)
        if not isinstance(query_model_name, str) or not query_model_name:
            query_model_name = None

        async def _run_query(top_k_window: int) -> dict[str, Any]:
            if query_model_name is not None:
                return await store.query(
                    query_embedding=embeddings[0],
                    knowledge_base_ids=knowledge_base_ids,
                    top_k=top_k_window,
                    model_name=query_model_name,
                )
            return await store.query(
                query_embedding=embeddings[0],
                knowledge_base_ids=knowledge_base_ids,
                top_k=top_k_window,
            )

        raw = await _run_query(window)
        while True:
            candidates = self._build_vector_results(raw)
            active = await self._filter_persisted_results(candidates, knowledge_base_ids)
            if len(active) >= minimum or len(candidates) < window or window >= ceiling:
                return candidates, active
            window = min(window * 2, ceiling)
            try:
                raw = await _run_query(window)
            except EmbeddingDimensionMismatchError as exc:
                if degraded is not None and "vector" not in degraded:
                    degraded.append("vector")
                if messages is not None:
                    messages.append(_format_dimension_mismatch_message(exc))
                logger.warning(
                    "向量补召回因维度不匹配已降级: collection={} expected_dim={} actual_dim={} model={}",
                    exc.collection_name,
                    exc.expected_dim,
                    exc.actual_dim,
                    exc.model_name,
                )
                return candidates, await self._filter_persisted_results(candidates, knowledge_base_ids)
            except Exception as exc:
                if degraded is not None and "vector" not in degraded:
                    degraded.append("vector")
                logger.warning("向量补召回失败，保留上一轮候选: error_type={}", type(exc).__name__)
                return candidates, await self._filter_persisted_results(candidates, knowledge_base_ids)

    async def _bm25_results(
        self,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int,
    ) -> list[KnowledgeSearchResult]:
        bm25_index = await anyio.to_thread.run_sync(self._get_bm25_index)
        raw = await bm25_index.search(
            query=query,
            knowledge_base_ids=knowledge_base_ids,
            top_k=top_k,
        )
        return [
            KnowledgeSearchResult(
                chunk_id=str(item["chunk_id"]),
                content=item["content"],
                metadata={
                    "knowledge_base_id": item["knowledge_base_id"],
                    "document_id": item["document_id"],
                    "chunk_index": item.get("chunk_index", 0),
                    "file_name": item.get("file_name", ""),
                },
                score=item["score"],
                bm25_score=item["score"],
                bm25_rank=rank,
            )
            for rank, item in enumerate(raw, 1)
        ]

    async def _hybrid_results(
        self,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int,
        diagnostics: RetrievalDiagnostics | None = None,
    ) -> list[KnowledgeSearchResult]:
        candidate_top_k = top_k * self.candidate_multiplier
        alpha, query_type = self._analyze_alpha(query)
        if diagnostics is not None:
            diagnostics.alpha_used = alpha
            diagnostics.query_type = query_type

        degraded: list[str] = []
        messages: list[str] = []
        vector_results: list[KnowledgeSearchResult] = []
        bm25_results: list[dict[str, Any]] = []
        vector_task = (
            self._vector_search(
                query, knowledge_base_ids, candidate_top_k, minimum=top_k, degraded=degraded, messages=messages
            )
            if alpha > 0
            else None
        )
        bm25_task = (
            self._bm25_search(query, knowledge_base_ids, candidate_top_k, degraded=degraded)
            if alpha < 1
            else None
        )

        if vector_task is not None and bm25_task is not None:
            vector_results, bm25_results = await asyncio.gather(vector_task, bm25_task)
        elif vector_task is not None:
            vector_results = await vector_task
        elif bm25_task is not None:
            bm25_results = await bm25_task

        if diagnostics is not None:
            diagnostics.degraded_backends = list(degraded)
            diagnostics.diagnostic_messages.extend(messages)

        fused_scored = self._rrf_fusion_scored(vector_results, bm25_results, alpha)
        fused_ids = [chunk_id for chunk_id, _ in fused_scored]
        rrf_scores = dict(fused_scored)
        return self._build_results(fused_ids, vector_results, bm25_results, rrf_scores=rrf_scores)

    def _analyze_alpha(self, query: str) -> tuple[float, str | None]:
        if not self.auto_adjust_alpha or not self.query_analyzer:
            return self.base_alpha, None

        analysis = self.query_analyzer.analyze(query)
        adjusted_alpha = self.query_analyzer.adjust_alpha(self.base_alpha, query)
        if adjusted_alpha != self.base_alpha:
            logger.info(
                "查询类型识别: {} (置信度={:.2f}), alpha调整: {:.2f} → {:.2f}",
                analysis.query_type,
                analysis.confidence,
                self.base_alpha,
                adjusted_alpha,
            )
        return adjusted_alpha, analysis.query_type

    def _get_dynamic_alpha(self, query: str) -> float:
        alpha, _ = self._analyze_alpha(query)
        return alpha

    async def _vector_search(
        self,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int,
        *,
        minimum: int,
        degraded: list[str] | None = None,
        messages: list[str] | None = None,
    ) -> list[KnowledgeSearchResult]:
        try:
            # 活跃状态可能在混合检索最终校验前切换，保留原向量排序和全部候选。
            candidates, _ = await self._vector_candidates(
                query, knowledge_base_ids, top_k, minimum=minimum, degraded=degraded, messages=messages
            )
            logger.debug("向量检索召回: {} 个结果", len(candidates))
            return candidates
        except EmbeddingDimensionMismatchError as exc:
            if degraded is not None and "vector" not in degraded:
                degraded.append("vector")
            if messages is not None:
                messages.append(_format_dimension_mismatch_message(exc))
            logger.warning(
                "向量检索因维度不匹配已降级: collection={} expected_dim={} actual_dim={} model={}",
                exc.collection_name,
                exc.expected_dim,
                exc.actual_dim,
                exc.model_name,
            )
            return []
        except Exception as exc:
            if degraded is not None and "vector" not in degraded:
                degraded.append("vector")
            logger.warning("向量检索失败，已降级返回空结果: error_type={}", type(exc).__name__)
            return []

    async def _bm25_search(
        self,
        query: str,
        knowledge_base_ids: list[int],
        top_k: int,
        *,
        degraded: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        try:
            bm25_index = await anyio.to_thread.run_sync(self._get_bm25_index)
            results = await bm25_index.search(
                query=query,
                knowledge_base_ids=knowledge_base_ids,
                top_k=top_k,
            )
            logger.debug("BM25检索召回: {} 个结果", len(results))
            return results
        except Exception as exc:
            if degraded is not None and "bm25" not in degraded:
                degraded.append("bm25")
            logger.warning("BM25检索失败，已降级返回空结果: error_type={}", type(exc).__name__)
            return []

    @staticmethod
    def _rrf_fusion_scored(
        vector_results: list[KnowledgeSearchResult],
        bm25_results: list[dict[str, Any]],
        alpha: float,
    ) -> list[tuple[str, float]]:
        scores: dict[str, float] = {}
        for rank, result in enumerate(vector_results):
            chunk_id = str(result.chunk_id)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + alpha / (60 + rank + 1)
        for rank, result in enumerate(bm25_results):
            chunk_id = str(result["chunk_id"])
            scores[chunk_id] = scores.get(chunk_id, 0.0) + (1.0 - alpha) / (60 + rank + 1)

        sorted_chunks = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        logger.debug(
            "RRF融合: 向量={} BM25={} 去重后={} alpha={:.2f}",
            len(vector_results),
            len(bm25_results),
            len(sorted_chunks),
            alpha,
        )
        return [(chunk_id, round(score, 6)) for chunk_id, score in sorted_chunks]

    @classmethod
    def _rrf_fusion(
        cls,
        vector_results: list[KnowledgeSearchResult],
        bm25_results: list[dict[str, Any]],
        alpha: float,
    ) -> list[str]:
        return [chunk_id for chunk_id, _ in cls._rrf_fusion_scored(vector_results, bm25_results, alpha)]

    @classmethod
    def _build_vector_results(cls, raw: dict[str, Any]) -> list[KnowledgeSearchResult]:
        ids = (raw.get("ids") or [[]])[0] or []
        documents = (raw.get("documents") or [[]])[0] or []
        metadatas = (raw.get("metadatas") or [[]])[0] or []
        distances = (raw.get("distances") or [[]])[0] or []
        results = []
        for index, content in enumerate(documents):
            distance = distances[index] if index < len(distances) else None
            similarity = _distance_to_similarity(distance)
            results.append(
                KnowledgeSearchResult(
                    chunk_id=str(ids[index]) if index < len(ids) else "",
                    content=str(content),
                    metadata=dict(metadatas[index] or {}) if index < len(metadatas) else {},
                    distance=distance,
                    score=similarity,
                    vector_score=similarity,
                    vector_rank=index + 1,
                )
            )
        return results

    @classmethod
    def _build_results(
        cls,
        fused_chunk_ids: list[str],
        vector_results: list[KnowledgeSearchResult],
        bm25_results: list[dict[str, Any]],
        *,
        rrf_scores: dict[str, float] | None = None,
    ) -> list[KnowledgeSearchResult]:
        vector_map = {result.chunk_id: (rank, result) for rank, result in enumerate(vector_results, 1)}

        bm25_map: dict[str, tuple[int, str, dict[str, Any], float | None]] = {}
        for rank, result in enumerate(bm25_results, 1):
            chunk_id = str(result["chunk_id"])
            score = result["score"]
            metadata = {
                "knowledge_base_id": result["knowledge_base_id"],
                "document_id": result["document_id"],
                "chunk_index": result.get("chunk_index", 0),
                "file_name": result.get("file_name", ""),
                "bm25_score": score,
            }
            bm25_map[chunk_id] = (rank, result["content"], metadata, score)

        documents = []
        for chunk_id in fused_chunk_ids:
            vector_entry = vector_map.get(chunk_id)
            bm25_entry = bm25_map.get(chunk_id)
            rrf_score = rrf_scores.get(chunk_id) if rrf_scores is not None else None
            if vector_entry:
                vector_rank, vector = vector_entry
                metadata = dict(vector.metadata)
                if vector.distance is not None:
                    metadata["vector_distance"] = vector.distance
                bm25_rank = None
                bm25_score = None
                if bm25_entry:
                    bm25_rank, _, _, bm25_score = bm25_entry
                    metadata["bm25_score"] = bm25_score
                vector_score = vector.vector_score if vector.vector_score is not None else _distance_to_similarity(vector.distance)
                primary_score = rrf_score if rrf_score is not None else bm25_score
                documents.append(
                    KnowledgeSearchResult(
                        chunk_id=chunk_id,
                        content=vector.content,
                        metadata=metadata,
                        distance=vector.distance,
                        score=primary_score,
                        rrf_score=rrf_score,
                        vector_score=vector_score,
                        bm25_score=bm25_score,
                        vector_rank=vector_rank,
                        bm25_rank=bm25_rank,
                    )
                )
            elif bm25_entry:
                bm25_rank, content, metadata, bm25_score = bm25_entry
                primary_score = rrf_score if rrf_score is not None else bm25_score
                documents.append(
                    KnowledgeSearchResult(
                        chunk_id=chunk_id,
                        content=content,
                        metadata=metadata,
                        score=primary_score,
                        rrf_score=rrf_score,
                        bm25_score=bm25_score,
                        bm25_rank=bm25_rank,
                    )
                )
        return documents

    def _get_chroma_store(self) -> ChromaKnowledgeStore:
        if self.chroma_store is None:
            self.chroma_store = get_cached_chroma_store()
        return self.chroma_store

    def _get_bm25_index(self) -> BM25KnowledgeIndex:
        if self.bm25_index is None:
            self.bm25_index = get_cached_bm25_index()
        return self.bm25_index

    def _get_embedding_client(self) -> EmbeddingClient:
        if self.embedding_client is None:
            self.embedding_client = get_cached_embedding_client()
        return self.embedding_client


_DEFAULT_FILTER_PERSISTED_DESCRIPTOR = KnowledgeRetriever.__dict__["_filter_persisted_results"]
