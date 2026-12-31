"""知识库文档存储：本地磁盘与 S3 兼容对象存储。"""

# boto3 属于可选的 oss 依赖组，未安装时由运行时提示

from __future__ import annotations

import io
import mimetypes
import os
import tempfile
import uuid
from dataclasses import dataclass
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import anyio
from fastapi import UploadFile

from app.config.setting import settings as core_settings
from app.core.exceptions import CustomException
from app.plugin.module_ai.config import settings

# 阿里云 OSS 与腾讯云 COS 的 S3 兼容层不支持 V4 的分块编码，需要 SigV2。
_SIGV2_HOSTS = ("aliyuncs.com", "myqcloud.com")


@dataclass(frozen=True)
class StoredUpload:
    """一次已完成的上传，key 是本地相对路径或对象键。"""

    key: str
    name: str
    suffix: str
    size: int
    backend: str


@dataclass(frozen=True)
class _Target:
    bucket: str
    endpoint: str
    prefix: str
    region: str


def storage_backend() -> str:
    """配置了对象存储地址就用 S3，否则保持本地磁盘。"""
    return "s3" if settings.S3_BASE_URL.strip() else "local"


def normalize_object_key(key: str | Path | None) -> str | None:
    """校验对象键，拒绝空值、绝对路径与目录逃逸。"""
    if not key:
        return None
    raw = str(key).replace("\\", "/")
    if not raw or raw.startswith("/"):
        return None
    if any(part in ("", ".", "..") for part in raw.split("/")):
        return None
    return raw


class S3KnowledgeStorage:
    def __init__(self) -> None:
        self._client: Any = None

    @cached_property
    def _target(self) -> _Target:
        """从 S3_BASE_URL 拆出 bucket、endpoint、前缀与区域。"""
        parsed = urlparse(settings.S3_BASE_URL.strip())
        host = parsed.hostname or ""
        labels = host.split(".")
        if parsed.scheme not in {"http", "https"} or len(labels) < 3:
            raise CustomException(
                msg="对象存储地址格式不正确，应形如 https://bucket.oss-cn-hangzhou.aliyuncs.com/knowledge/"
            )
        port = f":{parsed.port}" if parsed.port else ""
        region = "us-east-1"
        if labels[1].startswith("oss-"):
            region = labels[1][4:]
        elif labels[1] == "s3" and len(labels) >= 5:
            region = labels[2]
        return _Target(
            bucket=labels[0],
            endpoint=f"{parsed.scheme}://{'.'.join(labels[1:])}{port}",
            prefix="/".join(part for part in parsed.path.split("/") if part),
            region=region,
        )

    def _signature_version(self) -> str:
        endpoint = self._target.endpoint.lower()
        return "s3" if any(host in endpoint for host in _SIGV2_HOSTS) else "s3v4"

    def client(self) -> Any:
        if self._client is None:
            try:
                import boto3  # ty: ignore[import-not-found]
                from botocore.config import Config  # ty: ignore[import-not-found]
            except ImportError as exc:
                raise CustomException(msg="未安装 boto3，无法使用对象存储，请安装 oss 依赖组") from exc
            self._client = boto3.client(
                "s3",
                endpoint_url=self._target.endpoint,
                region_name=self._target.region,
                aws_access_key_id=settings.S3_ACCESS_KEY_ID,
                aws_secret_access_key=settings.S3_ACCESS_KEY_SECRET,
                config=Config(
                    signature_version=self._signature_version(),
                    s3={"addressing_style": "virtual"},
                    connect_timeout=5,
                    read_timeout=120,
                    retries={"max_attempts": 3},
                ),
            )
        return self._client

    def _object_key(self, owner: str, suffix: str) -> str:
        name = f"{owner}-{uuid.uuid4().hex}{suffix}"
        return f"{self._target.prefix}/{name}" if self._target.prefix else name

    async def save(self, file: UploadFile, *, owner: str, suffix: str) -> StoredUpload:
        client = self.client()
        key = self._object_key(owner, suffix)
        buffer = io.BytesIO()
        total = 0
        while chunk := await file.read(1024 * 1024):
            total += len(chunk)
            if total > core_settings.MAX_FILE_SIZE:
                await file.seek(0)
                raise CustomException(
                    msg=f"文件大小超过限制，最大允许 {core_settings.MAX_FILE_SIZE // (1024 * 1024)}MB"
                )
            buffer.write(chunk)
        await file.seek(0)
        buffer.seek(0)
        extra_args: dict[str, str] = {}
        content_type = mimetypes.guess_type(f"x{suffix}")[0]
        if content_type:
            extra_args["ContentType"] = content_type
        try:
            await anyio.to_thread.run_sync(
                lambda: client.upload_fileobj(buffer, self._target.bucket, key, ExtraArgs=extra_args)
            )
        except Exception as exc:
            raise CustomException(msg="知识库文档上传到对象存储失败") from exc
        return StoredUpload(key=key, name=Path(key).name, suffix=suffix, size=total, backend="s3")

    async def download(self, key: str) -> Path:
        normalized = normalize_object_key(key)
        if normalized is None:
            raise CustomException(msg="知识库文档路径非法")
        fd, raw_path = tempfile.mkstemp(prefix="knowledge-s3-", suffix=Path(normalized).suffix)
        os.close(fd)
        path = Path(raw_path)
        try:
            await anyio.to_thread.run_sync(
                lambda: self.client().download_file(self._target.bucket, normalized, str(path))
            )
        except Exception as exc:
            path.unlink(missing_ok=True)
            if _is_missing_object(exc):
                raise CustomException(msg="知识库文档文件不存在") from exc
            raise CustomException(msg="读取对象存储文档失败") from exc
        return path

    async def delete(self, key: str) -> None:
        normalized = normalize_object_key(key)
        if normalized is None:
            raise CustomException(msg="知识库文档路径非法")
        try:
            await anyio.to_thread.run_sync(
                lambda: self.client().delete_object(Bucket=self._target.bucket, Key=normalized)
            )
        except Exception as exc:
            raise CustomException(msg="删除对象存储文档失败") from exc


def _is_missing_object(exc: Exception) -> bool:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        code = str(response.get("Error", {}).get("Code", ""))
        if code in {"404", "NoSuchKey", "NotFound"}:
            return True
    return isinstance(exc, FileNotFoundError)


@lru_cache(maxsize=1)
def get_s3_storage() -> S3KnowledgeStorage:
    return S3KnowledgeStorage()
