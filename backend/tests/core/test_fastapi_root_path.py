"""FastAPI root_path 弃用治理回归测试。"""

import io
import os
import warnings
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import UploadFile
from fastapi.exceptions import FastAPIDeprecationWarning
from fastapi.testclient import TestClient
from starlette.requests import Request

import main
from app.api.v1.module_common.file.controller import upload_controller
from app.config.setting import settings


def test_fastapi_config_excludes_root_path() -> None:
    assert "root_path" not in settings.FASTAPI_CONFIG
    assert settings.ROOT_PATH == "/api/v1"


def test_create_app_emits_no_fastapi_deprecation_warning() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", FastAPIDeprecationWarning)
        app = main.create_app()

    assert app.root_path == ""


def test_main_run_passes_root_path_to_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    def fake_uvicorn_run(**kwargs: object) -> None:
        captured.update(kwargs)

    monkeypatch.setenv("ENVIRONMENT", os.environ.get("ENVIRONMENT", "dev"))
    monkeypatch.setattr(main.uvicorn, "run", fake_uvicorn_run)
    monkeypatch.setattr(settings, "ROOT_PATH", "/api/v1")

    main.run(env=main.EnvironmentEnum.PROD)

    assert captured["root_path"] == "/api/v1"
    assert captured["factory"] is True


def test_docs_and_openapi_respect_asgi_root_path(monkeypatch: pytest.MonkeyPatch) -> None:
    app = main.create_app()
    monkeypatch.setattr(settings, "ROOT_PATH", "/api/v1")

    scoped_client = TestClient(app, root_path="/api/v1")
    openapi_resp = scoped_client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    server_urls = {item.get("url") for item in openapi_resp.json().get("servers", [])}
    assert "/api/v1" in server_urls

    docs_resp = scoped_client.get(settings.DOCS_URL)
    assert docs_resp.status_code == 200
    assert "/api/v1/openapi.json" in docs_resp.text
    assert "/api/v1/docs/oauth2-redirect" in docs_resp.text

    redoc_resp = scoped_client.get(settings.REDOC_URL)
    assert redoc_resp.status_code == 200
    assert "/api/v1/openapi.json" in redoc_resp.text


def test_docs_fallback_and_empty_root_path(monkeypatch: pytest.MonkeyPatch) -> None:
    app = main.create_app()

    monkeypatch.setattr(settings, "ROOT_PATH", "/api/v1")
    unscoped_client = TestClient(app)
    docs_fallback = unscoped_client.get(settings.DOCS_URL)
    assert docs_fallback.status_code == 200
    assert "/api/v1/openapi.json" in docs_fallback.text

    monkeypatch.setattr(settings, "ROOT_PATH", "")
    empty_docs = unscoped_client.get(settings.DOCS_URL)
    assert empty_docs.status_code == 200
    assert "'/openapi.json'" in empty_docs.text or '"/openapi.json"' in empty_docs.text
    assert "/api/v1/openapi.json" not in empty_docs.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scope_root_path", "expected_base_url"),
    [
        ("/api/v1", "http://testserver/api/v1/"),
        ("", "http://testserver/"),
    ],
)
async def test_upload_controller_base_url_with_and_without_root_path(
    scope_root_path: str,
    expected_base_url: str,
) -> None:
    scope = {
        "type": "http",
        "method": "POST",
        "scheme": "http",
        "server": ("testserver", 80),
        "path": "/common/file/upload",
        "root_path": scope_root_path,
        "headers": [],
    }
    request = Request(scope)
    upload = UploadFile(file=io.BytesIO(b"hello"), filename="hello.txt")
    mock_upload = AsyncMock(
        return_value=SimpleNamespace(
            file_name="hello.txt",
            file_path="/app/storage/upload/hello.txt",
            file_url=f"{expected_base_url}common/file/private-upload/hello.txt",
            upload_time="2026-12-30 12:00:00",
        )
    )

    with patch("app.api.v1.module_common.file.controller.FileService.upload_service", mock_upload):
        response = await upload_controller(file=upload, request=request)

    assert response.status_code == 200
    mock_upload.assert_awaited_once()
    assert mock_upload.call_args.kwargs["base_url"] == expected_base_url
