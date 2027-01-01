"""RAG P1 专项单测：远程兼容 Rerank、检索集成、引用透传与多模式离线评测。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock

import httpx
import pytest
from loguru import logger

from app.core.base_schema import AuthSchema
from app.plugin.module_ai.agent.tools import _extract_citation_meta
from app.plugin.module_ai.knowledge.reranker import (
    RemoteCompatibleReranker,
    RerankError,
    RerankResult,
    normalize_rerank_url,
)
from app.plugin.module_ai.knowledge.retrieval import (
    KnowledgeRetriever,
    KnowledgeSearchResult,
    RetrievalDiagnostics,
)
from app.plugin.module_ai.knowledge.schema import RetrievalTestSchema
from app.plugin.module_ai.knowledge.service import KnowledgeService
from app.plugin.module_ai.quality.service import compute_ndcg, dedupe_preserve_order, score_retrieval
from scripts import rag_eval

# ---------------------------------------------------------------------------
# 1. URL 规范化与 RemoteCompatibleReranker
# ---------------------------------------------------------------------------


def test_normalize_rerank_url_cases():
    assert normalize_rerank_url("https://api.example.com/v1") == "https://api.example.com/v1/rerank"
    assert normalize_rerank_url("https://api.example.com/v1/") == "https://api.example.com/v1/rerank"
    assert normalize_rerank_url("https://api.example.com/v1/rerank") == "https://api.example.com/v1/rerank"
    assert normalize_rerank_url("https://api.example.com/v1/rerank/") == "https://api.example.com/v1/rerank"
    assert normalize_rerank_url("https://api.example.com//v1//rerank") == "https://api.example.com/v1/rerank"

    for bad in ("", "   ", "ftp://api.example.com/v1", "api.example.com/v1", "https://user:pass@api.example.com/v1"):
        with pytest.raises(RerankError):
            normalize_rerank_url(bad)


@pytest.mark.asyncio
async def test_reranker_standard_and_score_fallback_and_validation():
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.92},
                    {"index": 1, "relevance_score": 0.11},  # 重复 index，应忽略
                    {"index": 99, "relevance_score": 0.99},  # 越界 index，应忽略
                    {"index": -1, "relevance_score": 0.99},  # 负 index，应忽略
                    {"index": 0, "score": 0.55},  # 回退 score 字段
                    {"index": 2, "relevance_score": "NaN"},  # 非法类型，应忽略
                    {"index": 2, "relevance_score": True},  # bool 不是有效分数
                ]
            },
        )

    reranker = RemoteCompatibleReranker(
        base_url="https://rerank.example.test/v1",
        model="bge-reranker-v2-m3",
        api_key="sk-secret-value-do-not-log",
        transport=httpx.MockTransport(handler),
    )
    results = await reranker.rerank(query="敏感查询原文", documents=["doc0", "doc1", "doc2"], top_n=2)
    assert captured["url"] == "https://rerank.example.test/v1/rerank"
    assert captured["auth"] == "Bearer sk-secret-value-do-not-log"
    assert captured["body"] == {
        "model": "bge-reranker-v2-m3",
        "query": "敏感查询原文",
        "documents": ["doc0", "doc1", "doc2"],
        "top_n": 2,
    }
    assert results == [RerankResult(index=1, score=0.92), RerankResult(index=0, score=0.55)]


@pytest.mark.asyncio
async def test_reranker_retries_once_on_429_and_5xx_and_never_logs_secret():
    attempts = 0
    secret = "sk-ultra-secret-token-xyz"
    secret_query = "非常隐私的内部报销问题"
    log_records: list[str] = []
    sink_id = logger.add(lambda msg: log_records.append(str(msg)), level="DEBUG")
    try:

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(429, json={"error": "rate limit"})
            return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.88}]})

        reranker = RemoteCompatibleReranker(
            base_url="https://rerank.example.test/v1/rerank",
            model="test-reranker",
            api_key=secret,
            timeout_seconds=3.0,
            max_retries=1,
            transport=httpx.MockTransport(handler),
        )
        results = await reranker.rerank(query=secret_query, documents=["正文内容"])
        assert attempts == 2
        assert results == [RerankResult(index=0, score=0.88)]

        attempts_5xx = 0

        def always_500(_request: httpx.Request) -> httpx.Response:
            nonlocal attempts_5xx
            attempts_5xx += 1
            return httpx.Response(503, text="upstream down")

        failing = RemoteCompatibleReranker(
            base_url="https://rerank.example.test/v1/rerank",
            model="test-reranker",
            api_key=secret,
            timeout_seconds=3.0,
            max_retries=1,
            transport=httpx.MockTransport(always_500),
        )
        with pytest.raises(RerankError) as exc_info:
            await failing.rerank(query=secret_query, documents=["正文内容"])
        assert attempts_5xx == 2
        assert secret not in str(exc_info.value)
        assert secret_query not in str(exc_info.value)

        joined_logs = "\n".join(log_records)
        assert secret not in joined_logs
        assert secret_query not in joined_logs
    finally:
        logger.remove(sink_id)


@pytest.mark.asyncio
async def test_reranker_timeout_and_oversized_response():
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    r_timeout = RemoteCompatibleReranker(
        base_url="https://rerank.example.test/v1",
        model="m",
        timeout_seconds=0.5,
        max_retries=0,
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(RerankError):
        await r_timeout.rerank(query="q", documents=["d1"])

    def large_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-length": str(5 * 1024 * 1024)}, content=b"{}")

    r_large = RemoteCompatibleReranker(
        base_url="https://rerank.example.test/v1",
        model="m",
        max_response_bytes=1024,
        transport=httpx.MockTransport(large_handler),
    )
    with pytest.raises(RerankError, match="exceeds"):
        await r_large.rerank(query="q", documents=["d1"])


@pytest.mark.asyncio
async def test_reranker_stream_limit_and_disables_redirects():
    class _ChunkedStream(httpx.AsyncByteStream):
        def __init__(self) -> None:
            self.chunks_yielded = 0

        async def __aiter__(self):
            for _ in range(10):
                self.chunks_yielded += 1
                yield b"x" * 512

    stream_body = _ChunkedStream()

    def stream_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=stream_body)

    r_stream = RemoteCompatibleReranker(
        base_url="https://rerank.example.test/v1",
        model="m",
        max_response_bytes=1024,
        transport=httpx.MockTransport(stream_handler),
    )
    with pytest.raises(RerankError, match="exceeds"):
        await r_stream.rerank(query="q", documents=["d1"])
    assert stream_body.chunks_yielded < 10

    seen_urls: list[str] = []

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://attacker.example.test/steal"})

    r_redirect = RemoteCompatibleReranker(
        base_url="https://rerank.example.test/v1",
        model="m",
        api_key="sk-no-leak",
        transport=httpx.MockTransport(redirect_handler),
    )
    with pytest.raises(RerankError, match="302"):
        await r_redirect.rerank(query="q", documents=["d1"])
    assert seen_urls == ["https://rerank.example.test/v1/rerank"]


@pytest.mark.asyncio
async def test_retriever_empty_candidates_with_invalid_rerank_config_degrades_safely(monkeypatch):
    class _EmptyBm25:
        async def search(self, **_kwargs):
            return []

    def _broken_factory():
        raise RerankError("RERANK_BASE_URL must use http or https scheme with host")

    monkeypatch.setattr(
        KnowledgeRetriever, "_filter_persisted_results", AsyncMock(side_effect=lambda results, _ids: results)
    )
    monkeypatch.setattr("app.plugin.module_ai.knowledge.retrieval.build_default_reranker", _broken_factory)

    retriever = KnowledgeRetriever(mode="bm25", bm25_index=cast("Any", _EmptyBm25()), rerank_enabled=True)
    results, diag = await retriever.search_with_diagnostics(query="q", knowledge_base_ids=[1])
    assert results == []
    assert diag.rerank_applied is False
    assert "rerank" in diag.degraded_backends


def test_config_rejects_non_finite_rerank_min_score():
    from pydantic import ValidationError

    from app.plugin.module_ai.config import AiPluginSettings

    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValidationError):
            AiPluginSettings(RERANK_MIN_SCORE=bad)


@pytest.mark.asyncio
async def test_reranker_filters_non_finite_json_scores():
    from app.plugin.module_ai.knowledge.reranker import _parse_rerank_results

    parsed = _parse_rerank_results(
        {
            "results": [
                {"index": 0, "relevance_score": math.nan},
                {"index": 1, "relevance_score": math.inf},
                {"index": 2, "relevance_score": -math.inf},
                {"index": 3, "relevance_score": 0.42},
            ]
        },
        doc_count=4,
    )
    assert parsed == [RerankResult(index=3, score=0.42)]


# ---------------------------------------------------------------------------
# 2. KnowledgeRetriever / KnowledgeService 集成
# ---------------------------------------------------------------------------


class _FakeEmbedding:
    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2] for _ in texts]


class _FakeReranker:
    def __init__(self, ranked: list[RerankResult] | None = None, *, error: Exception | None = None) -> None:
        self.ranked = ranked or []
        self.error = error
        self.calls: list[tuple[str, list[str]]] = []
        self.model = "fake-reranker-v1"

    async def rerank(self, *, query: str, documents: list[str], top_n: int | None = None) -> list[RerankResult]:
        self.calls.append((query, list(documents)))
        if self.error is not None:
            raise self.error
        return self.ranked[: (top_n or len(self.ranked))]


@pytest.mark.asyncio
async def test_retriever_rerank_preserves_scores_expands_pool_and_collapses(monkeypatch):
    bm25_calls: list[int] = []

    class _Bm25:
        async def search(self, *, top_k: int, **_kwargs):
            bm25_calls.append(top_k)
            return [
                {"chunk_id": "c1", "content": "doc1-a", "score": 9.0, "knowledge_base_id": 1, "document_id": 1},
                {"chunk_id": "c2", "content": "doc1-b", "score": 8.0, "knowledge_base_id": 1, "document_id": 1},
                {"chunk_id": "c3", "content": "doc2-a", "score": 7.0, "knowledge_base_id": 1, "document_id": 2},
            ]

    monkeypatch.setattr(
        KnowledgeRetriever, "_filter_persisted_results", AsyncMock(side_effect=lambda results, _ids: results)
    )
    fake_reranker = _FakeReranker(
        [
            RerankResult(index=2, score=0.95),
            RerankResult(index=0, score=0.80),
            RerankResult(index=1, score=0.75),
        ]
    )
    retriever = KnowledgeRetriever(
        mode="bm25",
        bm25_index=cast("Any", _Bm25()),
        embedding_client=cast("Any", _FakeEmbedding()),
        top_k=2,
        candidate_multiplier=2,
        max_chunks_per_doc=1,
        reranker=fake_reranker,
        rerank_enabled=True,
        rerank_candidate_multiplier=3,
    )
    results, diag = await retriever.search_with_diagnostics(query="测试重排", knowledge_base_ids=[1])

    assert bm25_calls == [12]  # pool_limit=max(2*2, 2*3)=6, candidate_top_k=6*2=12
    assert len(fake_reranker.calls) == 1
    assert diag.rerank_applied is True
    assert diag.rerank_model == "fake-reranker-v1"
    assert diag.rerank_elapsed_ms is not None and diag.rerank_elapsed_ms >= 0
    assert diag.degraded_backends == []
    assert [r.chunk_id for r in results] == ["c3", "c1"]
    assert results[0].rerank_score == 0.95
    assert results[0].score == 0.95
    assert results[0].bm25_score == 7.0  # 保留原 bm25_score


@pytest.mark.asyncio
async def test_retriever_rerank_override_and_degrade_when_unconfigured(monkeypatch):
    class _Bm25:
        async def search(self, **_kwargs):
            return [
                {"chunk_id": "c1", "content": "first", "score": 5.0, "knowledge_base_id": 1, "document_id": 1},
                {"chunk_id": "c2", "content": "second", "score": 4.0, "knowledge_base_id": 1, "document_id": 2},
            ]

    monkeypatch.setattr(
        KnowledgeRetriever, "_filter_persisted_results", AsyncMock(side_effect=lambda results, _ids: results)
    )
    monkeypatch.setattr("app.plugin.module_ai.knowledge.retrieval.build_default_reranker", lambda: None)

    retriever = KnowledgeRetriever(mode="bm25", bm25_index=cast("Any", _Bm25()), rerank_enabled=False)
    # use_rerank=False 或 None（跟随默认 False）时不降级
    res_off, diag_off = await retriever.search_with_diagnostics(query="q", knowledge_base_ids=[1], use_rerank=False)
    assert [r.chunk_id for r in res_off] == ["c1", "c2"]
    assert diag_off.rerank_applied is False
    assert diag_off.degraded_backends == []

    # use_rerank=True 且未配置时降级并标记 "rerank"
    res_on, diag_on = await retriever.search_with_diagnostics(query="q", knowledge_base_ids=[1], use_rerank=True)
    assert [r.chunk_id for r in res_on] == ["c1", "c2"]
    assert diag_on.rerank_applied is False
    assert "rerank" in diag_on.degraded_backends

    # KnowledgeService 透传 use_rerank 并返回诊断字段
    monkeypatch.setattr("app.plugin.module_ai.knowledge.service.accessible_knowledge_base_ids", AsyncMock(return_value=[1]))
    service = KnowledgeService(
        AuthSchema.model_construct(user=None, db=None),
        bm25_index=cast("Any", _Bm25()),
        reranker=_FakeReranker([RerankResult(index=1, score=0.91), RerankResult(index=0, score=0.33)]),
    )
    payload = await service.query_retrieval(
        RetrievalTestSchema(query="q", knowledge_base_ids=[1], retrieval_mode="bm25", use_rerank=True)
    )
    assert payload["rerank_applied"] is True
    assert payload["rerank_model"] == "fake-reranker-v1"
    assert [item["content"] for item in payload["results"]] == ["second", "first"]
    assert payload["results"][0]["rerank_score"] == 0.91


# ---------------------------------------------------------------------------
# 3. Agent 工具引用白名单
# ---------------------------------------------------------------------------


def test_agent_citation_meta_whitelists_finite_rerank_score():
    valid_hit = KnowledgeSearchResult(
        chunk_id="c-1",
        content="内容",
        metadata={"knowledge_base_id": 1, "document_id": 2, "chunk_index": 3, "private": "drop-me"},
        score=0.87654321,
        rrf_score=0.0163934,
        rerank_score=0.91234567,
    )
    meta = _extract_citation_meta(valid_hit)
    assert meta["rerank_score"] == 0.912346
    assert meta["rrf_score"] == 0.016393
    assert "private" not in meta

    bad_hit = KnowledgeSearchResult(
        chunk_id="c-2",
        content="内容",
        metadata={"knowledge_base_id": 1},
        rerank_score=float("nan"),
    )
    assert "rerank_score" not in _extract_citation_meta(bad_hit)


# ---------------------------------------------------------------------------
# 4. 离线评测指标与多模式对比 CLI
# ---------------------------------------------------------------------------


def test_quality_metrics_ndcg_and_dedupe():
    assert dedupe_preserve_order([3, 1, 3, 2, 1]) == [3, 1, 2]
    assert score_retrieval([1, 2], [2, 3, 1]) == {"hit_rate": 1.0, "recall": 1.0, "mrr": 1.0}
    assert compute_ndcg([1, 2], [1, 2], k=2) == pytest.approx(1.0)
    assert compute_ndcg([1, 2], [3, 1, 2], k=3) == pytest.approx(
        (1.0 / math.log2(3) + 1.0 / math.log2(4)) / (1.0 / math.log2(2) + 1.0 / math.log2(3))
    )
    # 重复返回同一相关文档不重复计增益
    assert compute_ndcg([1, 2], [1, 1], k=2) == pytest.approx(
        (1.0 / math.log2(2)) / (1.0 / math.log2(2) + 1.0 / math.log2(3))
    )


@pytest.mark.asyncio
async def test_rag_eval_runner_and_cli_exports(tmp_path: Path):
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "rag_eval_sample.json"
    cases = rag_eval.load_eval_dataset(fixture)
    assert len(cases) == 4

    specs = rag_eval.build_mode_specs(modes=["vector", "hybrid"], alphas=[0.5], with_rerank=True)
    assert [s.label for s in specs] == ["vector", "vector+rerank", "hybrid(alpha=0.5)", "hybrid(alpha=0.5)+rerank"]

    class _MockRetriever:
        def __init__(self, spec: rag_eval.EvalModeSpec) -> None:
            self.spec = spec

        async def search_with_diagnostics(self, *, query: str, knowledge_base_ids: list[int], top_k: int | None = None, use_rerank: bool | None = None):
            del knowledge_base_ids, top_k
            if "差旅" in query:
                hits = [
                    KnowledgeSearchResult(chunk_id="doc101_chunk0", content="发票 审批单", metadata={"document_id": 101})
                ]
                elapsed = 10.0
            elif "年假" in query and use_rerank:
                hits = [
                    KnowledgeSearchResult(chunk_id="doc102_chunk0", content="年假 审批", metadata={"document_id": 102})
                ]
                elapsed = 30.0
            else:
                hits = []
                elapsed = 20.0
            return hits, RetrievalDiagnostics(
                retrieval_mode=self.spec.mode,
                alpha_used=self.spec.alpha,
                elapsed_ms=elapsed,
                degraded_backends=["rerank"] if self.spec.mode == "vector" and use_rerank else [],
                rerank_applied=bool(use_rerank),
            )

    report = await rag_eval.run_mode_comparison(
        cases=cases,
        mode_specs=specs,
        knowledge_base_ids=[1],
        top_k=5,
        retriever_factory=lambda spec, _top_k: _MockRetriever(spec),
        include_query=False,
    )
    assert report["case_count"] == 4
    vec_rerank = next(item for item in report["modes"] if item["label"] == "vector+rerank")
    assert vec_rerank["metrics"]["hit_at_k"] == 0.5
    assert vec_rerank["metrics"]["degraded_count"] == 4
    assert vec_rerank["metrics"]["p50_latency_ms"] == 20.0
    assert "policy" in vec_rerank["by_category"]
    assert all("redacted" in m["query"] for m in vec_rerank["missed_cases"])

    md = rag_eval.render_markdown_report(report)
    assert "| 模式 | Hit@5 | Recall@5 | MRR@5 | NDCG@5 |" in md
    assert "### 分类：policy" in md


def test_rag_eval_cli_dry_run_exports(tmp_path: Path):
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "rag_eval_sample.json"
    out_json = tmp_path / "eval.json"
    out_md = tmp_path / "eval.md"
    rc = rag_eval.main(
        [
            "--dataset",
            str(fixture),
            "--dry-run",
            "--modes",
            "bm25,hybrid",
            "--alphas",
            "0.3,0.7",
            "--with-rerank",
            "--output-json",
            str(out_json),
            "--output-md",
            str(out_md),
        ]
    )
    assert rc == 0
    assert out_json.exists() and out_md.exists()
    exported = json.loads(out_json.read_text(encoding="utf-8"))
    assert len(exported["modes"]) == 6


def test_rag_eval_cli_dry_run_without_secret_key_or_env_file(tmp_path: Path):
    """--dry-run 在无 SECRET_KEY、无 .env.dev 环境下仍应退出码 0。"""
    import os
    import subprocess
    import sys

    backend_dir = Path(__file__).resolve().parents[3]
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "rag_eval_sample.json"
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    proc = subprocess.run(
        [
            sys.executable,
            "scripts/rag_eval.py",
            "--dataset",
            str(fixture),
            "--dry-run",
        ],
        cwd=backend_dir,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}"
    assert "RAG 多模式离线对比评测报告" in proc.stdout
