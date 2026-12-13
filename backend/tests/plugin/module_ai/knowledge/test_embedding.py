from types import SimpleNamespace

import pytest


async def test_create_embedding_client_defaults_to_local_fastembed(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    created: dict[str, object] = {}

    class FakeTextEmbedding:
        def __init__(self, model_name: str, cache_dir: str) -> None:
            created["model_name"] = model_name
            created["cache_dir"] = cache_dir

        def embed(self, texts: list[str], batch_size: int):
            created["texts"] = texts
            created["batch_size"] = batch_size
            return [[0.1, 0.2]]

    monkeypatch.setattr(embedding.settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_CACHE_DIR", "./data/fastembed")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_BATCH_SIZE", 8)
    monkeypatch.setattr(embedding, "TextEmbedding", FakeTextEmbedding)

    client = embedding.create_embedding_client()
    assert await client.embed_texts(["hello"]) == [[0.1, 0.2]]
    assert created == {
        "model_name": "BAAI/bge-small-zh-v1.5",
        "cache_dir": "./data/fastembed",
        "texts": ["hello"],
        "batch_size": 8,
    }


def test_create_embedding_client_can_select_openai_provider(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    monkeypatch.setattr(embedding.settings, "EMBEDDING_PROVIDER", "openai")
    monkeypatch.setattr(embedding.settings, "OPENAI_API_KEY", "test_key")
    monkeypatch.setattr(embedding.settings, "OPENAI_BASE_URL", "https://example.test/v1")
    monkeypatch.setattr(embedding.settings, "OPENAI_EMBEDDING_MODEL", "embed-test")
    monkeypatch.setattr(embedding, "AsyncOpenAI", lambda **kwargs: SimpleNamespace(embeddings=object()))

    assert isinstance(embedding.create_embedding_client(), embedding.OpenAICompatibleEmbeddingClient)


async def test_embedding_client_reports_empty_provider_data(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    class FakeEmbeddings:
        async def create(self, **kwargs):
            return SimpleNamespace(data=[])

    class FakeClient:
        embeddings = FakeEmbeddings()

    monkeypatch.setattr(embedding.settings, "OPENAI_API_KEY", "test_key")
    monkeypatch.setattr(embedding.settings, "OPENAI_BASE_URL", "https://example.test/v1")
    monkeypatch.setattr(embedding.settings, "OPENAI_EMBEDDING_MODEL", "embed-test")
    monkeypatch.setattr(embedding, "AsyncOpenAI", lambda **kwargs: FakeClient())

    with pytest.raises(ValueError, match="Embedding service returned no vectors"):
        await embedding.OpenAICompatibleEmbeddingClient().embed_texts(["hello"])


async def test_embedding_client_reports_vector_count_mismatch(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    class FakeEmbeddings:
        async def create(self, **kwargs):
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2])])

    class FakeClient:
        embeddings = FakeEmbeddings()

    monkeypatch.setattr(embedding.settings, "OPENAI_API_KEY", "test_key")
    monkeypatch.setattr(embedding.settings, "OPENAI_BASE_URL", "https://example.test/v1")
    monkeypatch.setattr(embedding.settings, "OPENAI_EMBEDDING_MODEL", "embed-test")
    monkeypatch.setattr(embedding, "AsyncOpenAI", lambda **kwargs: FakeClient())

    with pytest.raises(ValueError, match="Embedding service returned 1 vectors for 2 texts"):
        await embedding.OpenAICompatibleEmbeddingClient().embed_texts(["hello", "world"])


async def test_local_embedding_client_respects_configured_batch_size(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    seen_batch_sizes: list[int] = []

    class FakeTextEmbedding:
        def __init__(self, model_name: str, cache_dir: str) -> None:
            self.model_name = model_name
            self.cache_dir = cache_dir

        def embed(self, texts: list[str], batch_size: int):
            seen_batch_sizes.append(batch_size)
            return [[0.1, 0.2] for _ in texts]

    monkeypatch.setattr(embedding.settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_CACHE_DIR", "./data/fastembed")
    monkeypatch.setattr(embedding, "TextEmbedding", FakeTextEmbedding)

    embedding._cached_embedding_client.cache_clear()
    try:
        monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_BATCH_SIZE", 4)
        client_4 = embedding.get_cached_embedding_client()
        assert await client_4.embed_texts(["hello", "world"]) == [[0.1, 0.2], [0.1, 0.2]]
        assert seen_batch_sizes == [4]

        monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_BATCH_SIZE", 12)
        client_12 = embedding.get_cached_embedding_client()
        assert client_12 is not client_4
        assert await client_12.embed_texts(["hello"]) == [[0.1, 0.2]]
        assert seen_batch_sizes == [4, 12]
    finally:
        embedding._cached_embedding_client.cache_clear()


@pytest.mark.parametrize("invalid_batch_size", [0, -1])
def test_local_embedding_client_rejects_non_positive_batch_size(monkeypatch, invalid_batch_size: int) -> None:
    from app.plugin.module_ai.knowledge import embedding

    monkeypatch.setattr(embedding.settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.setattr(embedding.settings, "LOCAL_EMBEDDING_BATCH_SIZE", invalid_batch_size)

    with pytest.raises(ValueError, match="LOCAL_EMBEDDING_BATCH_SIZE must be a positive integer"):
        embedding.create_embedding_client()


def test_set_active_embedding_config_overrides_and_resets_cache(monkeypatch) -> None:
    from app.plugin.module_ai.knowledge import embedding

    created_configs: list[tuple[str, str, str]] = []

    class FakeClient:
        def __init__(self, *, api_key: str, base_url: str, model: str) -> None:
            created_configs.append((api_key, base_url, model))

    monkeypatch.setattr(embedding, "OpenAICompatibleEmbeddingClient", FakeClient)
    monkeypatch.setattr(embedding.settings, "EMBEDDING_PROVIDER", "openai")
    monkeypatch.setattr(embedding.settings, "OPENAI_API_KEY", "env-key")
    monkeypatch.setattr(embedding.settings, "OPENAI_BASE_URL", "https://env.example/v1")
    monkeypatch.setattr(embedding.settings, "OPENAI_EMBEDDING_MODEL", "env-model")
    monkeypatch.setattr(embedding.settings, "EMBEDDING_BASE_URL", "")
    monkeypatch.setattr(embedding.settings, "EMBEDDING_API_KEY", "")

    embedding.set_active_embedding_config(None)
    embedding._cached_embedding_client.cache_clear()
    try:
        client_env = embedding.get_cached_embedding_client()
        assert created_configs[-1] == ("env-key", "https://env.example/v1", "env-model")
        assert embedding.get_cached_embedding_client() is client_env

        override = embedding.EmbeddingModelRuntimeConfig(
            provider="openai",
            local_model="BAAI/bge-small-zh-v1.5",
            base_url="https://override.example/v1",
            model="override-model",
            api_key="override-key",
        )
        embedding.set_active_embedding_config(override)
        client_override = embedding.get_cached_embedding_client()
        assert client_override is not client_env
        assert created_configs[-1] == ("override-key", "https://override.example/v1", "override-model")

        # 传入 None 时恢复动态读取 settings，并清空旧缓存。
        embedding.set_active_embedding_config(None)
        monkeypatch.setattr(embedding.settings, "OPENAI_EMBEDDING_MODEL", "env-model-2")
        client_env_2 = embedding.get_cached_embedding_client()
        assert client_env_2 is not client_override
        assert created_configs[-1] == ("env-key", "https://env.example/v1", "env-model-2")
    finally:
        embedding.set_active_embedding_config(None)
        embedding._cached_embedding_client.cache_clear()


async def test_sync_runtime_embedding_config_invokes_loader_and_survives_errors() -> None:
    from app.plugin.module_ai.knowledge import embedding

    embedding.set_active_embedding_config(None)
    try:

        async def loader():
            return embedding.EmbeddingModelRuntimeConfig(
                provider="openai",
                local_model="BAAI/bge-small-zh-v1.5",
                base_url="https://synced.example/v1",
                model="synced-model",
                api_key="synced-key",
            )

        embedding.register_embedding_config_loader(loader)
        synced = await embedding.sync_runtime_embedding_config()
        assert synced.base_url == "https://synced.example/v1"
        assert synced.model == "synced-model"

        async def broken_loader():
            raise RuntimeError("db unavailable")

        embedding.register_embedding_config_loader(broken_loader)
        retained = await embedding.sync_runtime_embedding_config()
        assert retained.model == "synced-model"
    finally:
        embedding.register_embedding_config_loader(None)
        embedding.set_active_embedding_config(None)
