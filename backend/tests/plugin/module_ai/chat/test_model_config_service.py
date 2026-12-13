from types import SimpleNamespace

import pytest

from app.core.exceptions import CustomException
from app.plugin.module_ai.chat import model_config_service
from app.plugin.module_ai.chat.schema import AiModelConfigUpdateSchema, AiModelListRequestSchema


class _Result:
    def __init__(self, record) -> None:
        self.record = record

    def scalars(self):
        return self

    def first(self):
        return self.record


class _FakeDb:
    def __init__(self) -> None:
        self.record = None

    async def execute(self, _statement):
        return _Result(self.record)

    def add(self, record) -> None:
        self.record = record

    async def flush(self) -> None:
        return None


async def test_update_model_config_encrypts_key_and_keeps_vector_settings_read_only(monkeypatch) -> None:
    import socket

    monkeypatch.setattr(
        "app.plugin.module_ai.config.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    monkeypatch.setattr(model_config_service, "_active_config", None)
    monkeypatch.setattr(model_config_service.settings, "OPENAI_API_KEY", "env-key")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_BASE_URL", "https://embedding.example/v1")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_MODEL", "env-chat")
    monkeypatch.setattr(model_config_service.settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(model_config_service.settings, "LOCAL_EMBEDDING_MODEL", "bge-small")

    db = _FakeDb()
    auth = SimpleNamespace(db=db, user=SimpleNamespace(id=7))
    result = await model_config_service.update_model_config(
        auth,
        AiModelConfigUpdateSchema(
            chat_protocol="anthropic",
            openai_base_url="https://api.anthropic.com",
            openai_model="claude-sonnet-4-6",
            openai_api_key="claude-secret",
        ),
    )

    assert result.chat_protocol == "anthropic"
    assert result.openai_base_url == "https://api.anthropic.com"
    assert result.openai_model == "claude-sonnet-4-6"
    assert result.openai_api_key_configured is True
    assert result.embedding_provider == "local"
    assert result.local_embedding_model == "bge-small"
    assert db.record is not None
    assert db.record.protocol == "anthropic"
    assert db.record.encrypted_api_key != "claude-secret"
    assert "claude-secret" not in db.record.encrypted_api_key


@pytest.mark.parametrize(
    ("protocol", "saved_protocol"),
    [("openai", "openai"), ("openai_responses", "openai"), ("openai", "openai_responses")],
)
async def test_list_openai_models_reuses_saved_key_for_same_endpoint(
    monkeypatch, protocol: str, saved_protocol: str
) -> None:
    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["api.example.test"])

    async def load_config(_auth):
        return model_config_service.ChatModelRuntimeConfig(
            saved_protocol, "https://api.example.test/v1", "old", "saved-key"
        )

    monkeypatch.setattr(model_config_service, "load_runtime_chat_model_config", load_config)
    requests = []

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            pass

        async def get(self, url, **kwargs):
            requests.append((url, kwargs))
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "model-b"}, {"id": "model-a"}]})

    monkeypatch.setattr(model_config_service.httpx, "AsyncClient", FakeClient)
    result = await model_config_service.list_provider_models(
        SimpleNamespace(),
        AiModelListRequestSchema(chat_protocol=protocol, openai_base_url="https://api.example.test/v1"),
    )
    assert result == ["model-a", "model-b"]
    assert requests == [
        ("https://api.example.test/v1/models", {"headers": {"Authorization": "Bearer saved-key"}, "params": None})
    ]


async def test_list_models_requires_new_key_for_changed_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(
        model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["api.example.test", "other.example.test"]
    )

    async def load_config(_auth):
        return model_config_service.ChatModelRuntimeConfig("openai", "https://api.example.test/v1", "old", "saved-key")

    monkeypatch.setattr(model_config_service, "load_runtime_chat_model_config", load_config)
    with pytest.raises(CustomException, match="API Key"):
        await model_config_service.list_provider_models(
            SimpleNamespace(),
            AiModelListRequestSchema(chat_protocol="openai", openai_base_url="https://other.example.test/v1"),
        )


async def test_list_models_uses_entered_key_for_changed_endpoint(monkeypatch) -> None:
    monkeypatch.setattr(
        model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["api.example.test", "other.example.test"]
    )

    async def load_config(_auth):
        return model_config_service.ChatModelRuntimeConfig("openai", "https://api.example.test/v1", "old", "saved-key")

    monkeypatch.setattr(model_config_service, "load_runtime_chat_model_config", load_config)
    requests = []

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            pass

        async def get(self, url, **kwargs):
            requests.append((url, kwargs))
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "new-model"}]})

    monkeypatch.setattr(model_config_service.httpx, "AsyncClient", FakeClient)
    result = await model_config_service.list_provider_models(
        SimpleNamespace(),
        AiModelListRequestSchema(
            chat_protocol="openai_responses", openai_base_url="https://other.example.test/v1", openai_api_key="new-key"
        ),
    )
    assert result == ["new-model"]
    assert requests[0][1]["headers"] == {"Authorization": "Bearer new-key"}


async def test_save_responses_protocol_reuses_same_endpoint_key_with_intercepted_dns(monkeypatch) -> None:
    import socket

    monkeypatch.setattr(model_config_service, "_active_config", None)
    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", [])
    monkeypatch.setattr(model_config_service.settings, "OPENAI_BASE_URL", "https://api.example.test/v1")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_API_KEY", "saved-key")
    monkeypatch.setattr(
        "app.plugin.module_ai.config.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.125", 443))],
    )

    db = _FakeDb()
    auth = SimpleNamespace(db=db, user=SimpleNamespace(id=7))
    result = await model_config_service.update_model_config(
        auth,
        AiModelConfigUpdateSchema(
            chat_protocol="openai_responses",
            openai_base_url="https://api.example.test/v1",
            openai_model="response-model",
        ),
    )
    assert result.chat_protocol == "openai_responses"
    assert result.openai_model == "response-model"
    assert db.record.encrypted_api_key != "saved-key"


async def test_save_changed_endpoint_requires_fresh_key(monkeypatch) -> None:
    monkeypatch.setattr(model_config_service, "_active_config", None)
    monkeypatch.setattr(
        model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["api.example.test", "other.example.test"]
    )
    monkeypatch.setattr(model_config_service.settings, "OPENAI_BASE_URL", "https://api.example.test/v1")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_API_KEY", "saved-key")

    db = _FakeDb()
    with pytest.raises(CustomException, match="API Key"):
        await model_config_service.update_model_config(
            SimpleNamespace(db=db, user=SimpleNamespace(id=7)),
            AiModelConfigUpdateSchema(
                chat_protocol="openai", openai_base_url="https://other.example.test/v1", openai_model="other-model"
            ),
        )
    assert db.record is None


async def test_list_models_accepts_configured_endpoint_with_local_dns_interception(monkeypatch) -> None:
    import socket

    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", [])
    monkeypatch.setattr(
        "app.plugin.module_ai.config.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.125", 443))],
    )

    async def load_config(_auth):
        return model_config_service.ChatModelRuntimeConfig("openai", "https://api.example.test/v1", "old", "saved-key")

    monkeypatch.setattr(model_config_service, "load_runtime_chat_model_config", load_config)

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            pass

        async def get(self, _url, **_kwargs):
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "model-a"}]})

    monkeypatch.setattr(model_config_service.httpx, "AsyncClient", FakeClient)
    assert await model_config_service.list_provider_models(
        SimpleNamespace(),
        AiModelListRequestSchema(chat_protocol="openai", openai_base_url="https://api.example.test/v1"),
    ) == ["model-a"]

    with pytest.raises(ValueError, match="内网"):
        await model_config_service.list_provider_models(
            SimpleNamespace(),
            AiModelListRequestSchema(
                chat_protocol="openai", openai_base_url="https://other.example.test/v1", openai_api_key="new-key"
            ),
        )


async def test_list_anthropic_models_follows_pages(monkeypatch) -> None:
    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["api.anthropic.test"])

    async def load_config(_auth):
        return model_config_service.ChatModelRuntimeConfig(
            "anthropic", "https://api.anthropic.test", "old", "saved-key"
        )

    monkeypatch.setattr(model_config_service, "load_runtime_chat_model_config", load_config)
    requests = []

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            pass

        async def get(self, url, **kwargs):
            requests.append((url, kwargs))
            payload = (
                {"data": [{"id": "claude-b"}], "has_more": True, "last_id": "claude-b"}
                if len(requests) == 1
                else {"data": [{"id": "claude-a"}], "has_more": False}
            )
            return SimpleNamespace(status_code=200, json=lambda: payload)

    monkeypatch.setattr(model_config_service.httpx, "AsyncClient", FakeClient)
    result = await model_config_service.list_provider_models(
        SimpleNamespace(),
        AiModelListRequestSchema(chat_protocol="anthropic", openai_base_url="https://api.anthropic.test"),
    )
    assert result == ["claude-a", "claude-b"]
    assert requests[0][0] == "https://api.anthropic.test/v1/models"
    assert requests[0][1]["headers"] == {"x-api-key": "saved-key", "anthropic-version": "2023-06-01"}
    assert requests[1][1]["params"]["after_id"] == "claude-b"


def test_ai_model_config_mapper_resolves_user_model():
    from sqlalchemy.orm import class_mapper

    from app.plugin.module_ai.chat.model import AiModelConfigModel

    mapper = class_mapper(AiModelConfigModel)
    assert mapper is not None
    assert "created_by" in mapper.relationships
    assert mapper.relationships["created_by"].mapper.class_.__name__ == "UserModel"


async def test_update_embedding_config_saves_openai_and_encrypts_key_without_chat_record(monkeypatch) -> None:
    import socket

    from app.plugin.module_ai.chat.schema import AiEmbeddingModelConfigUpdateSchema
    from app.plugin.module_ai.knowledge import embedding

    monkeypatch.setattr(
        "app.plugin.module_ai.config.socket.getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    monkeypatch.setattr(model_config_service, "_active_config", None)
    monkeypatch.setattr(model_config_service.settings, "OPENAI_BASE_URL", "")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_MODEL", "")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_API_KEY", "")
    monkeypatch.setattr(model_config_service.settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(model_config_service.settings, "EMBEDDING_BASE_URL", "")
    monkeypatch.setattr(model_config_service.settings, "EMBEDDING_API_KEY", "")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_EMBEDDING_MODEL", "")
    embedding.set_active_embedding_config(None)

    try:
        db = _FakeDb()
        auth = SimpleNamespace(db=db, user=SimpleNamespace(id=7))
        result = await model_config_service.update_embedding_model_config(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="openai",
                embedding_base_url="https://embed.example/v1/",
                openai_embedding_model="text-embedding-3-small",
                embedding_api_key="embed-secret",
            ),
        )

        assert result.embedding_provider == "openai"
        assert result.embedding_base_url == "https://embed.example/v1"
        assert result.openai_embedding_model == "text-embedding-3-small"
        assert result.embedding_api_key_configured is True
        assert result.openai_base_url == ""
        assert db.record is not None
        assert db.record.embedding_provider == "openai"
        assert db.record.encrypted_embedding_api_key is not None
        assert "embed-secret" not in db.record.encrypted_embedding_api_key

        # 验证从空 chat_base_url 的记录重新加载不会崩溃，且恢复向量配置。
        embedding.set_active_embedding_config(None)
        await model_config_service.load_runtime_chat_model_config(auth)
        active_emb = embedding.get_active_embedding_config()
        assert active_emb.provider == "openai"
        assert active_emb.base_url == "https://embed.example/v1"
        assert active_emb.model == "text-embedding-3-small"
        assert active_emb.api_key == "embed-secret"
    finally:
        model_config_service._active_config = None
        embedding.set_active_embedding_config(None)


async def test_update_embedding_config_switches_local_and_retains_remote_credentials(monkeypatch) -> None:
    from app.plugin.module_ai.chat.schema import AiEmbeddingModelConfigUpdateSchema
    from app.plugin.module_ai.knowledge import embedding

    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["embed.example.test"])
    monkeypatch.setattr(model_config_service, "_active_config", None)
    embedding.set_active_embedding_config(None)

    try:
        db = _FakeDb()
        auth = SimpleNamespace(db=db, user=SimpleNamespace(id=7))
        await model_config_service.update_embedding_model_config(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="openai",
                embedding_base_url="https://embed.example.test/v1",
                openai_embedding_model="bge-large",
                embedding_api_key="embed-secret",
            ),
        )
        local_result = await model_config_service.update_embedding_model_config(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="local",
                local_embedding_model="BAAI/bge-m3",
            ),
        )
        assert local_result.embedding_provider == "local"
        assert local_result.local_embedding_model == "BAAI/bge-m3"
        assert local_result.embedding_base_url == "https://embed.example.test/v1"
        assert local_result.openai_embedding_model == "bge-large"
        assert local_result.embedding_api_key_configured is True

        # 切回同端点远程模式时，未填 API Key 可复用此前保留的加密密钥。
        reused = await model_config_service.update_embedding_model_config(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="openai",
                embedding_base_url="https://embed.example.test/v1",
                openai_embedding_model="bge-large-v1.5",
            ),
        )
        assert reused.embedding_provider == "openai"
        assert reused.openai_embedding_model == "bge-large-v1.5"
        assert embedding.get_active_embedding_config().api_key == "embed-secret"
    finally:
        model_config_service._active_config = None
        embedding.set_active_embedding_config(None)


async def test_update_embedding_config_blocks_ssrf_and_cross_endpoint_key_reuse(monkeypatch) -> None:
    import socket

    from app.plugin.module_ai.chat.schema import AiEmbeddingModelConfigUpdateSchema
    from app.plugin.module_ai.knowledge import embedding

    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", [])
    monkeypatch.setattr(model_config_service.settings, "OPENAI_BASE_URL", "https://chat.example.test/v1")
    monkeypatch.setattr(model_config_service.settings, "OPENAI_API_KEY", "chat-key")
    monkeypatch.setattr(model_config_service.settings, "EMBEDDING_BASE_URL", "https://embed.example.test/v1")
    monkeypatch.setattr(model_config_service.settings, "EMBEDDING_API_KEY", "embed-key")
    embedding.set_active_embedding_config(None)

    try:
        db = _FakeDb()
        auth = SimpleNamespace(db=db, user=SimpleNamespace(id=7))
        # 不应借用对话密钥或跨端点密钥。
        monkeypatch.setattr(
            "app.plugin.module_ai.config.socket.getaddrinfo",
            lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
        )
        with pytest.raises(CustomException, match="API Key"):
            await model_config_service.update_embedding_model_config(
                auth,
                AiEmbeddingModelConfigUpdateSchema(
                    embedding_provider="openai",
                    embedding_base_url="https://chat.example.test/v1",
                    openai_embedding_model="embed-model",
                ),
            )

        monkeypatch.setattr(
            "app.plugin.module_ai.config.socket.getaddrinfo",
            lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
        )
        with pytest.raises(ValueError, match="内网"):
            await model_config_service.update_embedding_model_config(
                auth,
                AiEmbeddingModelConfigUpdateSchema(
                    embedding_provider="openai",
                    embedding_base_url="https://evil.example.test/v1",
                    openai_embedding_model="embed-model",
                    embedding_api_key="embed-key",
                ),
            )
    finally:
        model_config_service._active_config = None
        embedding.set_active_embedding_config(None)


async def test_list_embedding_models_uses_embedding_credentials_only(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    monkeypatch.setattr(
        model_config_service.settings,
        "MODEL_ALLOWED_HOSTS",
        ["chat.example.test", "embed.example.test"],
    )

    async def load_config(_auth):
        embedding.set_active_embedding_config(
            embedding.EmbeddingModelRuntimeConfig(
                provider="openai",
                local_model="BAAI/bge-small-zh-v1.5",
                base_url="https://embed.example.test/v1",
                model="embed-old",
                api_key="embed-key",
            )
        )
        return model_config_service.ChatModelRuntimeConfig(
            "openai", "https://chat.example.test/v1", "chat-model", "chat-key"
        )

    monkeypatch.setattr(model_config_service, "load_runtime_chat_model_config", load_config)
    requests = []

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args) -> None:
            pass

        async def get(self, url, **kwargs):
            requests.append((url, kwargs))
            return SimpleNamespace(status_code=200, json=lambda: {"data": [{"id": "text-embedding-3-large"}]})

    monkeypatch.setattr(model_config_service.httpx, "AsyncClient", FakeClient)
    try:
        models = await model_config_service.list_provider_models(
            SimpleNamespace(),
            AiModelListRequestSchema(
                chat_protocol="openai",
                openai_base_url="https://embed.example.test/v1",
                scope="embedding",
            ),
        )
        assert models == ["text-embedding-3-large"]
        assert requests == [
            ("https://embed.example.test/v1/models", {"headers": {"Authorization": "Bearer embed-key"}, "params": None})
        ]

        # 向量 scope 不得复用对话接口的密钥。
        with pytest.raises(CustomException, match="API Key"):
            await model_config_service.list_provider_models(
                SimpleNamespace(),
                AiModelListRequestSchema(
                    chat_protocol="openai",
                    openai_base_url="https://chat.example.test/v1",
                    scope="embedding",
                ),
            )
    finally:
        embedding.set_active_embedding_config(None)


@pytest.mark.parametrize("bad_model", ["", "   ", "../secret", "BAAI/../bad", "/abs/path", "BAAI/.", "bad model"])
def test_embedding_schema_rejects_invalid_local_model(bad_model: str) -> None:
    from pydantic import ValidationError

    from app.plugin.module_ai.chat.schema import AiEmbeddingModelConfigUpdateSchema

    with pytest.raises(ValidationError):
        AiEmbeddingModelConfigUpdateSchema(embedding_provider="local", local_embedding_model=bad_model)


async def test_check_embedding_model_remote_local_and_security(monkeypatch) -> None:
    import socket
    import threading

    from app.plugin.module_ai.chat import capabilities
    from app.plugin.module_ai.chat.schema import AiEmbeddingModelConfigUpdateSchema
    from app.plugin.module_ai.knowledge import embedding

    loop_thread = threading.get_ident()
    seen_threads: list[int] = []
    monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", ["embed.example.test"])
    monkeypatch.setattr(capabilities, "load_runtime_chat_model_config", lambda _auth: _async_noop())

    async def _async_noop():
        return None

    embedding.set_active_embedding_config(
        embedding.EmbeddingModelRuntimeConfig(
            provider="openai",
            local_model="BAAI/bge-small-zh-v1.5",
            base_url="https://embed.example.test/v1",
            model="text-embedding-3-small",
            api_key="embed-secret",
        )
    )

    class FakeRemoteClient:
        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            assert texts == ["embedding probe"]
            return [[0.1, 0.2, 0.3]]

    class FakeLocalClient:
        async def embed_texts(self, texts: list[str]) -> list[list[float]]:
            assert texts == ["embedding probe"]
            return [[0.1, 0.2, 0.3, 0.4]]

    def fake_factory(provider=None, *, config=None):
        if provider == "local":
            seen_threads.append(threading.get_ident())
            return FakeLocalClient()
        assert config.api_key == "embed-secret"
        return FakeRemoteClient()

    monkeypatch.setattr(capabilities, "create_embedding_client", fake_factory)

    try:
        auth = SimpleNamespace(db=SimpleNamespace(rollback=lambda: _async_noop()))
        remote_res = await capabilities.check_embedding_model(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="openai",
                embedding_base_url="https://embed.example.test/v1",
                openai_embedding_model="text-embedding-3-small",
            ),
        )
        assert remote_res["status"] == "passed"
        assert remote_res["dimensions"] == 3

        local_res = await capabilities.check_embedding_model(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="local",
                local_embedding_model="BAAI/bge-small-zh-v1.5",
            ),
        )
        assert local_res["status"] == "passed"
        assert local_res["dimensions"] == 4
        assert seen_threads and all(tid != loop_thread for tid in seen_threads)

        # 异常信息脱敏与超时提示。
        class FailingClient:
            async def embed_texts(self, _texts):
                raise RuntimeError("secret-token leaked")

        monkeypatch.setattr(capabilities, "create_embedding_client", lambda *_a, **_kw: FailingClient())
        fail_res = await capabilities.check_embedding_model(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="openai",
                embedding_base_url="https://embed.example.test/v1",
                openai_embedding_model="text-embedding-3-small",
            ),
        )
        assert fail_res["status"] == "failed"
        assert "secret-token" not in fail_res["message"]

        class TimeoutClient:
            async def embed_texts(self, _texts):
                raise TimeoutError("timed out")

        monkeypatch.setattr(capabilities, "create_embedding_client", lambda *_a, **_kw: TimeoutClient())
        timeout_res = await capabilities.check_embedding_model(
            auth,
            AiEmbeddingModelConfigUpdateSchema(
                embedding_provider="openai",
                embedding_base_url="https://embed.example.test/v1",
                openai_embedding_model="text-embedding-3-small",
            ),
        )
        assert timeout_res["status"] == "failed"
        assert timeout_res["message"] == "验证超时"

        # Query / fragment 与 DNS SSRF 检查。
        with pytest.raises(CustomException, match="查询参数或片段"):
            await capabilities.check_embedding_model(
                auth,
                AiEmbeddingModelConfigUpdateSchema(
                    embedding_provider="openai",
                    embedding_base_url="https://embed.example.test/v1?token=secret",
                    openai_embedding_model="text-embedding-3-small",
                    embedding_api_key="k",
                ),
            )

        monkeypatch.setattr(model_config_service.settings, "MODEL_ALLOWED_HOSTS", [])
        dns_threads: list[int] = []

        def resolve(*_args, **_kwargs):
            dns_threads.append(threading.get_ident())
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

        monkeypatch.setattr("app.plugin.module_ai.config.socket.getaddrinfo", resolve)
        with pytest.raises(ValueError, match="本机或内网"):
            await capabilities.check_embedding_model(
                auth,
                AiEmbeddingModelConfigUpdateSchema(
                    embedding_provider="openai",
                    embedding_base_url="https://other.example.test/v1",
                    openai_embedding_model="text-embedding-3-small",
                    embedding_api_key="k",
                ),
            )
        assert dns_threads and all(tid != loop_thread for tid in dns_threads)
    finally:
        embedding.set_active_embedding_config(None)
