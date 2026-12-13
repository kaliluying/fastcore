import io
from pathlib import Path

import pytest
from fastapi import UploadFile

from app.plugin.module_ai.knowledge import storage


class _MissingObject(Exception):
    response = {"Error": {"Code": "NoSuchKey"}}


class _FakeS3Client:
    def __init__(self) -> None:
        self.uploaded: dict[tuple[str, str], bytes] = {}
        self.deleted: list[tuple[str, str]] = []
        self.objects: dict[tuple[str, str], bytes] = {}

    def upload_fileobj(self, buffer, bucket: str, key: str, ExtraArgs=None) -> None:
        self.uploaded[(bucket, key)] = buffer.read()

    def download_file(self, bucket: str, key: str, path: str) -> None:
        data = self.objects.get((bucket, key))
        if data is None:
            raise _MissingObject
        Path(path).write_bytes(data)

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self.deleted.append((Bucket, Key))


@pytest.fixture
def s3(monkeypatch):
    monkeypatch.setattr(storage.settings, "S3_BASE_URL", "https://docs.oss-cn-hangzhou.aliyuncs.com/knowledge/")
    client = _FakeS3Client()
    instance = storage.S3KnowledgeStorage()
    instance._client = client
    return instance, client


def test_normalize_object_key_rejects_escape_and_absolute_paths():
    assert storage.normalize_object_key("knowledge/a.txt") == "knowledge/a.txt"
    assert storage.normalize_object_key("knowledge\\a.txt") == "knowledge/a.txt"
    assert storage.normalize_object_key("") is None
    assert storage.normalize_object_key("/etc/passwd") is None
    assert storage.normalize_object_key("../secret") is None
    assert storage.normalize_object_key("knowledge//a.txt") is None


def test_storage_backend_uses_s3_only_when_base_url_configured(monkeypatch):
    monkeypatch.setattr(storage.settings, "S3_BASE_URL", "")
    assert storage.storage_backend() == "local"
    monkeypatch.setattr(storage.settings, "S3_BASE_URL", "https://docs.oss-cn-hangzhou.aliyuncs.com/knowledge/")
    assert storage.storage_backend() == "s3"


def test_target_parses_bucket_endpoint_prefix_and_region(s3, monkeypatch):
    instance, _ = s3
    target = instance._target
    assert target.bucket == "docs"
    assert target.endpoint == "https://oss-cn-hangzhou.aliyuncs.com"
    assert target.prefix == "knowledge"
    assert target.region == "cn-hangzhou"
    assert instance._signature_version() == "s3"

    monkeypatch.setattr(storage.settings, "S3_BASE_URL", "https://docs.s3.us-west-2.amazonaws.com/kb/")
    other = storage.S3KnowledgeStorage()
    assert other._target.region == "us-west-2"
    assert other._signature_version() == "s3v4"


def test_invalid_base_url_is_rejected(monkeypatch):
    monkeypatch.setattr(storage.settings, "S3_BASE_URL", "docs")
    with pytest.raises(Exception, match="对象存储地址格式不正确"):
        _ = storage.S3KnowledgeStorage()._target


async def test_save_uploads_to_prefix_and_reports_metadata(s3):
    instance, client = s3
    stored = await instance.save(
        UploadFile(filename="guide.txt", file=io.BytesIO(b"hello")), owner="kb-1", suffix=".txt"
    )
    assert stored.key.startswith("knowledge/kb-1-") and stored.key.endswith(".txt")
    assert stored.backend == "s3" and stored.size == 5 and stored.suffix == ".txt"
    assert client.uploaded[("docs", stored.key)] == b"hello"


async def test_save_rejects_oversized_upload(s3, monkeypatch):
    instance, client = s3
    monkeypatch.setattr(storage.core_settings, "MAX_FILE_SIZE", 4)
    with pytest.raises(Exception, match="文件大小超过限制"):
        await instance.save(UploadFile(filename="big.txt", file=io.BytesIO(b"12345")), owner="kb-1", suffix=".txt")
    assert client.uploaded == {}


async def test_download_returns_temp_file_and_maps_missing_key(s3):
    instance, client = s3
    client.objects[("docs", "knowledge/a.txt")] = b"content"
    path = await instance.download("knowledge/a.txt")
    try:
        assert path.read_text() == "content"
    finally:
        path.unlink(missing_ok=True)
    with pytest.raises(Exception, match="知识库文档文件不存在"):
        await instance.download("knowledge/missing.txt")


async def test_delete_passes_normalized_key(s3):
    instance, client = s3
    await instance.delete("knowledge/a.txt")
    assert client.deleted == [("docs", "knowledge/a.txt")]
