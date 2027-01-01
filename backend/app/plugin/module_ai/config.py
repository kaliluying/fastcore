"""核心 AI 模块维护的运行设置。"""

import asyncio
import ipaddress
import math
import os
import socket
from functools import lru_cache
from typing import Any, Literal, cast
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config.path_conf import BASE_DIR, ENV_DIR


class AiPluginSettings(BaseSettings):
    """作为后端核心的一部分读取 AI 与检索设置。"""

    model_config = SettingsConfigDict(env_file_encoding="utf-8", extra="ignore", case_sensitive=True)

    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = ""
    OPENAI_EMBEDDING_MODEL: str = ""
    OPENAI_BASE_URL: str = ""
    EMBEDDING_PROVIDER: str = "local"
    EMBEDDING_BASE_URL: str = ""
    EMBEDDING_API_KEY: str = ""
    LOCAL_EMBEDDING_MODEL: str = "BAAI/bge-small-zh-v1.5"
    LOCAL_EMBEDDING_CACHE_DIR: str = str(BASE_DIR / "data" / "fastembed")
    LOCAL_EMBEDDING_BATCH_SIZE: int = 8
    CHUNK_SIZE: int = Field(default=1000, ge=100)
    CHUNK_OVERLAP: int = Field(default=150, ge=0)
    CHUNK_STRUCTURE_AWARE: bool = True
    CHUNK_CONTEXTUAL_PREFIX: bool = True
    CHUNK_CONTEXTUAL_PREFIX_MAX_CHARS: int = Field(default=160, ge=16, le=512)
    PARENT_CHILD_ENABLED: bool = False
    PARENT_CHUNK_SIZE: int = Field(default=2000, ge=200)
    PARENT_CHUNK_OVERLAP: int = Field(default=200, ge=0)
    CHILD_CHUNK_SIZE: int = Field(default=400, ge=100)
    CHILD_CHUNK_OVERLAP: int = Field(default=80, ge=0)
    CHROMA_PERSIST_DIR: str = str(BASE_DIR / "data" / "chroma")
    CHROMA_COLLECTION_NAME: str = "knowledge_base"
    RETRIEVAL_MODE: Literal["vector", "bm25", "hybrid"] = "hybrid"
    HYBRID_ALPHA: float = 0.5
    BM25_INDEX_DIR: str = str(BASE_DIR / "data" / "bm25_index")
    BM25_TOKENIZER: Literal["char", "jieba"] = "jieba"
    BM25_FILENAME_BOOST: float = Field(default=1.5, ge=0.0)
    RETRIEVAL_TOP_K: int = 5
    RETRIEVAL_CANDIDATE_MULTIPLIER: int = 4
    RETRIEVAL_AUTO_ADJUST_ALPHA: bool = True
    RETRIEVAL_MIN_SCORE: float = Field(
        default=0.0,
        ge=0.0,
        description="最小相关度阈值（默认 0.0 不过滤）。量纲随 RETRIEVAL_MODE 变化：hybrid 为 RRF 融合分（典型 0.008~0.03），vector 为归一化相似度 (0, 1]，bm25 为 BM25 词法分（典型 1~20+）。",
    )
    RETRIEVAL_MAX_CHUNKS_PER_DOC: int = Field(default=0, ge=0)
    RETRIEVAL_QUERY_REWRITE_ENABLED: bool = True
    RERANK_ENABLED: bool = False
    RERANK_BASE_URL: str = ""
    RERANK_API_KEY: str = ""
    RERANK_MODEL: str = ""
    RERANK_TIMEOUT_SECONDS: float = Field(default=5.0, gt=0.0, le=60.0)
    RERANK_CANDIDATE_MULTIPLIER: int = Field(default=3, ge=1)
    RERANK_MIN_SCORE: float | None = Field(
        default=None,
        description="可选 Rerank 最小分数阈值（默认 None 不截断；不同模型分数区间差异较大）。",
    )
    MODEL_ALLOWED_HOSTS: list[str] = []
    S3_BASE_URL: str = ""
    S3_ACCESS_KEY_ID: str = ""
    S3_ACCESS_KEY_SECRET: str = ""
    AI_QPS_LIMIT_PER_MIN: int = Field(default=10, ge=0)
    AI_MAX_CONCURRENT_GLOBAL: int = Field(default=8, ge=0)
    AI_MAX_CONCURRENT_PER_USER: int = Field(default=2, ge=0)
    AI_AGENT_MAX_MODEL_CALLS: int = Field(default=6, ge=1, le=50)
    AI_AGENT_MAX_TOOL_CALLS: int = Field(default=10, ge=1, le=100)
    AI_AGENT_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    AI_AGENT_RUN_TIMEOUT_SECONDS: int = Field(default=180, ge=10, le=1800)
    AI_AGENT_LEASE_SECONDS: int = Field(default=210, ge=30, le=3600)
    AI_AGENT_WORKER_CONCURRENCY: int = Field(default=2, ge=1, le=32)
    AI_AGENT_STREAM_AUTH_INTERVAL_SECONDS: float = Field(default=0.75, ge=0.0, le=10.0)
    AI_AGENT_PARALLEL_READ_TOOLS: bool = True
    AI_MEMORY_MAX_PER_USER: int = Field(default=200, ge=1, le=5000)

    @field_validator("BM25_FILENAME_BOOST")
    @classmethod
    def validate_bm25_filename_boost(cls, value: float) -> float:
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("BM25_FILENAME_BOOST 必须是非负有限数值")
        return value

    @field_validator("RERANK_MIN_SCORE")
    @classmethod
    def validate_rerank_min_score(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("RERANK_MIN_SCORE 必须是有限数值")
        return value

    @model_validator(mode="after")
    def validate_chunk_settings(self) -> "AiPluginSettings":
        if self.CHUNK_OVERLAP >= self.CHUNK_SIZE:
            raise ValueError("CHUNK_OVERLAP 必须小于 CHUNK_SIZE")
        if self.PARENT_CHUNK_OVERLAP >= self.PARENT_CHUNK_SIZE:
            raise ValueError("PARENT_CHUNK_OVERLAP 必须小于 PARENT_CHUNK_SIZE")
        if self.CHILD_CHUNK_SIZE >= self.PARENT_CHUNK_SIZE:
            raise ValueError("CHILD_CHUNK_SIZE 必须小于 PARENT_CHUNK_SIZE")
        if self.CHILD_CHUNK_OVERLAP >= self.CHILD_CHUNK_SIZE:
            raise ValueError("CHILD_CHUNK_OVERLAP 必须小于 CHILD_CHUNK_SIZE")
        if self.AI_AGENT_LEASE_SECONDS < self.AI_AGENT_RUN_TIMEOUT_SECONDS:
            raise ValueError("AI_AGENT_LEASE_SECONDS 不能小于 AI_AGENT_RUN_TIMEOUT_SECONDS")
        return self

    @model_validator(mode="after")
    def validate_storage_settings(self) -> "AiPluginSettings":
        if not self.S3_BASE_URL.strip():
            return self
        required = {
            "S3_ACCESS_KEY_ID": self.S3_ACCESS_KEY_ID,
            "S3_ACCESS_KEY_SECRET": self.S3_ACCESS_KEY_SECRET,
        }
        missing = [name for name, value in required.items() if not value.strip()]
        if missing:
            raise ValueError(f"对象存储缺少配置: {', '.join(missing)}")
        return self


@lru_cache(maxsize=1)
def get_ai_plugin_settings() -> AiPluginSettings:
    """从与核心服务相同的环境文件构建 AI 设置。

    Returns:
        解析后的 AI 插件设置。
    """
    environment = os.getenv("ENVIRONMENT")
    env_file = ENV_DIR / f".env.{environment}" if environment else ENV_DIR / ".env"
    return AiPluginSettings(**cast("Any", {"_env_file": env_file}))


settings = get_ai_plugin_settings()


def validate_model_base_url(value: str, *, resolve_dns: bool = True) -> str:
    """按 SSRF 策略校验模型服务商 URL。

    Args:
        value: 待校验的 HTTP(S) 服务商 URL。

    Returns:
        移除末尾斜杠后的规范化 URL。

    Raises:
        ValueError: URL 包含凭证或指向被禁止的主机时抛出。
    """
    normalized = value.strip().rstrip("/")
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("API 地址必须是不包含认证信息的有效 http/https URL")
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if not hostname:
        raise ValueError("API 地址缺少主机名")

    allowed_hosts = {item.strip().lower().rstrip(".") for item in settings.MODEL_ALLOWED_HOSTS if item.strip()}
    if allowed_hosts:
        if hostname not in allowed_hosts:
            raise ValueError("API 地址主机不在允许列表中")
        return normalized

    if hostname in {"localhost", "localhost.localdomain", "ip6-localhost"} or hostname.endswith(".localhost"):
        raise ValueError("API 地址不允许使用本地主机")
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        address = None

    if address is not None:
        if _is_blocked_address(address):
            raise ValueError("API 地址不允许指向本机或内网地址")
        return normalized

    if not resolve_dns:
        return normalized

    try:
        addresses = {
            ipaddress.ip_address(result[4][0]) for result in socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        }
    except (OSError, ValueError) as exc:
        raise ValueError("API 地址主机无法解析") from exc
    if not addresses or any(_is_blocked_address(item) for item in addresses):
        raise ValueError("API 地址不允许解析到本机或内网地址")
    return normalized


async def async_validate_model_base_url(value: str, *, resolve_dns: bool = True) -> str:
    """应用相同的 SSRF 策略，避免 DNS 查询阻塞事件循环。"""
    if not resolve_dns:
        return validate_model_base_url(value, resolve_dns=False)
    return await asyncio.to_thread(validate_model_base_url, value, resolve_dns=True)


def _is_blocked_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """判断模型端点解析后的地址是否为非公网地址。"""
    return bool(
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        or not address.is_global
    )
