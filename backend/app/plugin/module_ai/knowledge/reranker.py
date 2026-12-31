"""可插拔远程兼容 Rerank 客户端（零新依赖，复用 httpx）。

说明：RERANK_BASE_URL 属于运维配置（自建重排服务常部署在内网/私网），
仅校验 URL scheme 与禁止内嵌凭证；实际网络访问边界由部署侧控制。
"""

from __future__ import annotations

import asyncio
import json
import math
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Protocol
from urllib.parse import urlparse, urlunparse

import httpx

from app.core.logger import logger
from app.plugin.module_ai.config import settings

MAX_RERANK_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class RerankError(RuntimeError):
    """可控的 Rerank 调用或响应异常；异常信息不得包含密钥、查询原文或文档正文。"""


@dataclass(slots=True, frozen=True)
class RerankResult:
    """单条重排结果，index 指向原始 documents 列表下标。"""

    index: int
    score: float


class RerankerProtocol(Protocol):
    """Reranker 抽象协议，便于真实远程实现与测试替身替换。"""

    async def rerank(
        self,
        *,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[RerankResult]:
        """对候选文档重排，返回按 score 降序排列的下标与分数。"""
        ...


def normalize_rerank_url(base_url: str) -> str:
    """校验并规范化远程 Rerank 端点 URL，避免非法 scheme、内嵌凭证及重复 /rerank。"""
    raw = (base_url or "").strip()
    if not raw:
        raise RerankError("RERANK_BASE_URL is empty")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RerankError("RERANK_BASE_URL must use http or https scheme with host")
    if parsed.username or parsed.password:
        raise RerankError("RERANK_BASE_URL must not contain embedded credentials")

    path = parsed.path.rstrip("/")
    if not path.endswith("/rerank"):
        path = f"{path}/rerank"
    # 折叠路径中多余的连续斜杠，但保留 scheme://netloc。
    while "//" in path:
        path = path.replace("//", "/")
    return urlunparse((parsed.scheme, parsed.netloc, path, "", parsed.query, ""))


def _is_valid_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _parse_rerank_results(payload: Any, doc_count: int) -> list[RerankResult]:
    if not isinstance(payload, dict):
        raise RerankError("rerank response must be a JSON object")
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise RerankError("rerank response missing results list")

    seen_indices: set[int] = set()
    parsed: list[RerankResult] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        index = item.get("index")
        if not isinstance(index, int) or isinstance(index, bool):
            continue
        if index < 0 or index >= doc_count or index in seen_indices:
            continue

        raw_score = item.get("relevance_score")
        if raw_score is None:
            raw_score = item.get("score")
        if not _is_valid_number(raw_score):
            continue

        score = float(raw_score)
        seen_indices.add(index)
        parsed.append(RerankResult(index=index, score=score))

    parsed.sort(key=lambda entry: (-entry.score, entry.index))
    return parsed


class RemoteCompatibleReranker:
    """兼容标准 /rerank HTTP 接口（Cohere / BGE / Jina / SiliconFlow / OneAPI 等）。"""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_seconds: float = 5.0,
        max_retries: int = 1,
        max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.endpoint = normalize_rerank_url(base_url)
        normalized_model = (model or "").strip()
        if not normalized_model:
            raise RerankError("RERANK_MODEL is empty")
        if not _is_valid_number(timeout_seconds) or timeout_seconds <= 0 or timeout_seconds > MAX_RERANK_TIMEOUT_SECONDS:
            raise RerankError("RERANK_TIMEOUT_SECONDS must be within (0, 60]")
        self.model = normalized_model
        self._api_key = (api_key or "").strip()
        self.timeout_seconds = float(timeout_seconds)
        self.max_retries = max(0, min(int(max_retries), 1))
        self.max_response_bytes = max(1024, int(max_response_bytes))
        self._client = client
        self._transport = transport

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _post_and_read_limited(
        self,
        client: httpx.AsyncClient,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> tuple[int, bytes]:
        """以流式方式发送请求并边读边校验响应大小，显式禁用重定向。"""
        async with client.stream(
            "POST",
            self.endpoint,
            json=payload,
            headers=headers,
            timeout=timeout_seconds,
            follow_redirects=False,
        ) as response:
            status = response.status_code
            if status == 429 or status >= 500 or status < 200 or status >= 300:
                return status, b""

            content_length = response.headers.get("content-length")
            if content_length is not None:
                try:
                    declared_size = int(content_length)
                except ValueError:
                    declared_size = 0
                if declared_size > self.max_response_bytes:
                    raise RerankError("rerank response exceeds maximum allowed size")

            total_bytes = 0
            chunks: list[bytes] = []
            async for chunk in response.aiter_bytes():
                total_bytes += len(chunk)
                if total_bytes > self.max_response_bytes:
                    raise RerankError("rerank response exceeds maximum allowed size")
                chunks.append(chunk)
            return status, b"".join(chunks)

    async def rerank(
        self,
        *,
        query: str,
        documents: list[str],
        top_n: int | None = None,
    ) -> list[RerankResult]:
        if not documents:
            return []
        effective_top_n = len(documents) if top_n is None else max(1, min(int(top_n), len(documents)))
        payload: dict[str, Any] = {
            "model": self.model,
            "query": query,
            "documents": documents,
            "top_n": effective_top_n,
        }
        headers = self._build_headers()
        deadline = perf_counter() + self.timeout_seconds

        owns_client = self._client is None
        client = (
            self._client
            if self._client is not None
            else httpx.AsyncClient(
                transport=self._transport,
                timeout=self.timeout_seconds,
                follow_redirects=False,
            )
        )
        try:
            last_error: RerankError | None = None
            for attempt in range(self.max_retries + 1):
                remaining = deadline - perf_counter()
                if remaining <= 0.05:
                    raise RerankError("rerank request timed out") from last_error
                try:
                    status, raw_body = await self._post_and_read_limited(client, payload, headers, remaining)
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    last_error = RerankError(f"rerank request failed: {type(exc).__name__}")
                    logger.warning(
                        "远程 Rerank 请求异常: error_type={} attempt={}",
                        type(exc).__name__,
                        attempt + 1,
                    )
                    if attempt < self.max_retries and (deadline - perf_counter()) > 0.1:
                        await asyncio.sleep(min(0.1, max(0.0, (deadline - perf_counter()) * 0.25)))
                        continue
                    raise last_error from exc

                if status == 429 or status >= 500:
                    last_error = RerankError(f"rerank upstream returned status {status}")
                    logger.warning(
                        "远程 Rerank 返回可重试状态码: status={} attempt={}",
                        status,
                        attempt + 1,
                    )
                    if attempt < self.max_retries and (deadline - perf_counter()) > 0.1:
                        await asyncio.sleep(min(0.1, max(0.0, (deadline - perf_counter()) * 0.25)))
                        continue
                    raise last_error

                if status < 200 or status >= 300:
                    logger.warning("远程 Rerank 返回非 2xx 状态码: status={}", status)
                    raise RerankError(f"rerank upstream returned status {status}")

                try:
                    data = json.loads(raw_body)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise RerankError("rerank response is not valid JSON") from exc

                results = _parse_rerank_results(data, len(documents))
                return results[:effective_top_n]

            raise last_error or RerankError("rerank request failed")
        finally:
            if owns_client:
                await client.aclose()


def build_default_reranker(config: Any = settings) -> RemoteCompatibleReranker | None:
    """根据全局配置构建默认远程 Reranker；未配置地址或模型时返回 None。"""
    base_url = str(getattr(config, "RERANK_BASE_URL", "") or "").strip()
    model = str(getattr(config, "RERANK_MODEL", "") or "").strip()
    if not base_url or not model:
        return None
    return RemoteCompatibleReranker(
        base_url=base_url,
        model=model,
        api_key=str(getattr(config, "RERANK_API_KEY", "") or ""),
        timeout_seconds=float(getattr(config, "RERANK_TIMEOUT_SECONDS", 5.0)),
    )


__all__ = [
    "DEFAULT_MAX_RESPONSE_BYTES",
    "MAX_RERANK_TIMEOUT_SECONDS",
    "RemoteCompatibleReranker",
    "RerankError",
    "RerankResult",
    "RerankerProtocol",
    "build_default_reranker",
    "normalize_rerank_url",
]
