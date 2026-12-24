import contextlib
import hashlib
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterator
from hmac import compare_digest
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.tracers.langchain import LangChainTracer
from langsmith import Client, address
from langsmith.utils import get_env_var, tracing_is_enabled
from pydantic import ValidationError

from app.config.setting import (
    _LANGSMITH_ENV_FILE_EXPORTS,
    _LANGSMITH_ENV_FILE_EXPORTS_ENV,
    Settings,
    _clear_env_file_exports,
    _load_settings,
    _serialize_env_file_exports,
    get_settings,
)

_LANGCHAIN_TRACING_ENVS = ("LANGCHAIN_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_ENDPOINT")


def _langsmith_env_names() -> set[str]:
    return {
        name
        for name in os.environ
        if name.startswith("LANGSMITH_")
    } | set(_LANGCHAIN_TRACING_ENVS) | {_LANGSMITH_ENV_FILE_EXPORTS_ENV}


@contextlib.contextmanager
def _isolated_langsmith_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    original_names = _langsmith_env_names()
    original_env = {name: os.environ[name] for name in original_names if name in os.environ}
    original_exports = _LANGSMITH_ENV_FILE_EXPORTS.copy()
    try:
        _clear_env_file_exports()
        get_env_var.cache_clear()
        get_settings.cache_clear()
        _LANGSMITH_ENV_FILE_EXPORTS.clear()
        for name in _langsmith_env_names():
            os.environ.pop(name, None)
        yield
    finally:
        get_settings.cache_clear()
        monkeypatch.undo()
        # App writes bypass monkeypatch, so remove every matching name explicitly.
        for name in _langsmith_env_names():
            os.environ.pop(name, None)
        os.environ.update(original_env)
        _LANGSMITH_ENV_FILE_EXPORTS.clear()
        _LANGSMITH_ENV_FILE_EXPORTS.update(original_exports)
        get_env_var.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_langsmith_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    with _isolated_langsmith_environment(monkeypatch):
        yield


def _write_settings(path: Path, langsmith: str = "") -> None:
    path.write_text(
        "ENVIRONMENT=dev\nSECRET_KEY=synthetic-test-secret\nDATABASE_TYPE=sqlite\n" + langsmith,
        encoding="utf-8",
    )


def test_load_settings_exports_langsmith_values_from_env_file(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env.dev"
    fake_key = "synthetic-not-a-real-key"
    _write_settings(
        env_file,
        "LANGSMITH_TRACING=true\nLANGSMITH_AGENT_ID=file-agent\n"
        "LANGSMITH_AGENT_ENVIRONMENT=development\nLANGSMITH_API_KEY=synthetic-not-a-real-key\n",
    )

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_TRACING is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_AGENT_ID"] == "file-agent"
    assert os.environ["LANGSMITH_AGENT_ENVIRONMENT"] == "development"
    assert compare_digest(settings.LANGSMITH_API_KEY.get_secret_value(), fake_key)
    assert compare_digest(os.environ["LANGSMITH_API_KEY"], fake_key)
    assert tracing_is_enabled() is True
    assert address.address_from_env() == {
        "kind": "AGENT",
        "id": "file-agent",
        "environment": "DEVELOPMENT",
    }


def test_load_settings_preserves_os_environment_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGSMITH_AGENT_ID", "process-agent")
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic-process-key")
    env_file = tmp_path / ".env.dev"
    _write_settings(
        env_file,
        "LANGSMITH_TRACING=true\nLANGSMITH_AGENT_ID=file-agent\n"
        "LANGSMITH_AGENT_ENVIRONMENT=staging\nLANGSMITH_API_KEY=synthetic-file-key\n",
    )

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_TRACING is False
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGSMITH_AGENT_ID"] == "process-agent"
    assert os.environ["LANGSMITH_AGENT_ENVIRONMENT"] == "staging"
    assert compare_digest(settings.LANGSMITH_API_KEY.get_secret_value(), "synthetic-process-key")
    assert compare_digest(os.environ["LANGSMITH_API_KEY"], "synthetic-process-key")
    assert tracing_is_enabled() is False
    assert address.address_from_env() == {
        "kind": "AGENT",
        "id": "process-agent",
        "environment": "STAGING",
    }


def test_load_settings_defaults_tracing_to_false(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_TRACING is False
    assert "LANGSMITH_TRACING" not in os.environ
    assert "LANGSMITH_TRACING_V2" not in os.environ
    assert tracing_is_enabled() is False
    assert address.address_from_env() is None


def test_cache_reload_removes_old_env_file_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.config.setting.ENV_DIR", tmp_path)
    monkeypatch.setenv("ENVIRONMENT", "dev")
    env_file = tmp_path / ".env.dev"
    _write_settings(
        env_file,
        "LANGSMITH_TRACING=true\nLANGSMITH_AGENT_ID=file-agent\n"
        "LANGSMITH_AGENT_ENVIRONMENT=development\nLANGSMITH_API_KEY=synthetic-reload-key\n",
    )
    get_settings.cache_clear()
    get_settings()

    _write_settings(
        env_file,
        "LANGSMITH_AGENT_ID=\nLANGSMITH_AGENT_ENVIRONMENT=\nLANGSMITH_API_KEY=\n",
    )
    child_env = {
        "PATH": os.environ.get("PATH", ""),
        "ENVIRONMENT": "dev",
        "SECRET_KEY": "synthetic-test-secret",
        "DATABASE_TYPE": "sqlite",
        "FASTCORE_LANGSMITH_ENV_FILE_EXPORTS": os.environ[
            "FASTCORE_LANGSMITH_ENV_FILE_EXPORTS"
        ],
        "LANGSMITH_TRACING": "true",
        "LANGSMITH_AGENT_ID": "file-agent",
        "LANGSMITH_AGENT_ENVIRONMENT": "development",
        "LANGSMITH_API_KEY": "synthetic-reload-key",
    }
    child_code = (
        "import json, os, sys; from pathlib import Path; "
        "from app.config import path_conf; path_conf.ENV_DIR = Path(sys.argv[1]).parent; "
        "from app.config.setting import settings; from langsmith import address; "
        "from langsmith.utils import tracing_is_enabled; "
        "print(json.dumps({'tracing': tracing_is_enabled(), 'address': address.address_from_env(), "
        "'has_key': 'LANGSMITH_API_KEY' in os.environ}))"
    )
    child = subprocess.run(
        [sys.executable, "-c", child_code, str(env_file)],
        check=True,
        capture_output=True,
        cwd=Path(__file__).parents[2],
        env=child_env,
        text=True,
    )
    assert json.loads(child.stdout) == {"tracing": False, "address": None, "has_key": False}

    get_settings.cache_clear()
    settings = get_settings()
    get_env_var.cache_clear()

    assert settings.LANGSMITH_TRACING is False
    assert "LANGSMITH_TRACING" not in os.environ
    assert "LANGSMITH_TRACING_V2" not in os.environ
    assert "LANGSMITH_AGENT_ID" not in os.environ
    assert "LANGSMITH_AGENT_ENVIRONMENT" not in os.environ
    assert "LANGSMITH_API_KEY" not in os.environ
    assert tracing_is_enabled() is False
    assert address.address_from_env() is None


@pytest.mark.parametrize("value", ["1", "TRUE"])
def test_tracing_aliases_are_normalized_for_sdk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", value)
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)

    settings = _load_settings(env_file)
    get_env_var.cache_clear()

    assert settings.LANGSMITH_TRACING is True
    assert os.environ["LANGSMITH_TRACING"] == value
    assert os.environ["LANGSMITH_TRACING_V2"] == "true"
    assert tracing_is_enabled() is True


def test_no_tracing_config_preserves_sdk_langchain_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)

    settings = _load_settings(env_file)
    get_env_var.cache_clear()

    assert settings.LANGSMITH_TRACING is False
    assert "LANGSMITH_TRACING" not in os.environ
    assert "LANGSMITH_TRACING_V2" not in os.environ
    assert tracing_is_enabled() is True


def test_explicit_false_overrides_langchain_tracing_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)

    settings = _load_settings(env_file)
    get_env_var.cache_clear()

    assert settings.LANGSMITH_TRACING is False
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGSMITH_TRACING_V2"] == "false"
    assert tracing_is_enabled() is False


def test_empty_os_tracing_disables_file_tracing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "")
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file, "LANGSMITH_TRACING=true\n")

    settings = _load_settings(env_file)
    get_env_var.cache_clear()

    assert settings.LANGSMITH_TRACING is False
    assert os.environ["LANGSMITH_TRACING"] == ""
    assert os.environ["LANGSMITH_TRACING_V2"] == "false"
    assert tracing_is_enabled() is False


def test_empty_file_tracing_disables_langchain_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file, "LANGSMITH_TRACING=\n")

    settings = _load_settings(env_file)
    get_env_var.cache_clear()

    assert settings.LANGSMITH_TRACING is False
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGSMITH_TRACING_V2"] == "false"
    assert tracing_is_enabled() is False


@pytest.mark.parametrize(
    ("os_tracing", "os_tracing_v2", "expected"),
    [
        ("true", "false", False),
        ("false", "true", True),
        ("true", "0", False),
        ("true", "FALSE", False),
        ("true", "", True),
    ],
)
def test_os_tracing_alias_conflict_matches_sdk_precedence_without_overwriting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    os_tracing: str,
    os_tracing_v2: str,
    expected: bool,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", os_tracing)
    monkeypatch.setenv("LANGSMITH_TRACING_V2", os_tracing_v2)
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_TRACING is expected
    assert tracing_is_enabled() is expected
    assert os.environ["LANGSMITH_TRACING"] == os_tracing
    assert os.environ["LANGSMITH_TRACING_V2"] == os_tracing_v2
    assert _LANGSMITH_ENV_FILE_EXPORTS == {}
    assert _LANGSMITH_ENV_FILE_EXPORTS_ENV not in os.environ


@pytest.mark.parametrize("v2_value", ["1", "TRUE"])
def test_os_tracing_v2_non_canonical_true_normalizes_and_restores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, v2_value: str
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    monkeypatch.setenv("LANGSMITH_TRACING_V2", v2_value)
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_TRACING is True
    assert tracing_is_enabled() is True
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGSMITH_TRACING_V2"] == "true"

    _clear_env_file_exports()
    assert os.environ["LANGSMITH_TRACING"] == "false"
    assert os.environ["LANGSMITH_TRACING_V2"] == v2_value


@pytest.mark.parametrize(
    ("file_tracing", "file_tracing_v2", "expected"),
    [
        ("true", "false", False),
        ("false", "true", True),
        ("true", "", True),
    ],
)
def test_env_file_tracing_alias_conflict_matches_sdk_precedence(
    tmp_path: Path, file_tracing: str, file_tracing_v2: str, expected: bool
) -> None:
    env_file = tmp_path / ".env.dev"
    _write_settings(
        env_file,
        f"LANGSMITH_TRACING={file_tracing}\nLANGSMITH_TRACING_V2={file_tracing_v2}\n",
    )

    settings = _load_settings(env_file)

    expected_str = str(expected).lower()
    assert settings.LANGSMITH_TRACING is expected
    assert tracing_is_enabled() is expected
    assert os.environ["LANGSMITH_TRACING"] == expected_str
    assert os.environ["LANGSMITH_TRACING_V2"] == expected_str


@pytest.mark.parametrize(
    ("os_key", "os_value", "file_key", "file_value", "expected"),
    [
        ("LANGSMITH_TRACING", "false", "LANGSMITH_TRACING_V2", "true", False),
        ("LANGSMITH_TRACING", "true", "LANGSMITH_TRACING_V2", "false", True),
        ("LANGSMITH_TRACING_V2", "false", "LANGSMITH_TRACING", "true", False),
        ("LANGSMITH_TRACING_V2", "true", "LANGSMITH_TRACING", "false", True),
    ],
)
def test_os_tracing_overrides_conflicting_env_file_alias(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    os_key: str,
    os_value: str,
    file_key: str,
    file_value: str,
    expected: bool,
) -> None:
    monkeypatch.setenv(os_key, os_value)
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file, f"{file_key}={file_value}\n")

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_TRACING is expected
    assert tracing_is_enabled() is expected
    assert os.environ[os_key] == os_value


def test_clear_env_file_exports_restores_literal_dash_and_special_previous_values(
    tmp_path: Path,
) -> None:
    exports: dict[str, tuple[str, str | None]] = {
        "LANGSMITH_AGENT_ID": ("exported-agent", "-"),
        "LANGSMITH_AGENT_ENVIRONMENT": ("exported-env", ""),
        "LANGSMITH_TRACING_V2": ("true", "n"),
        "LANGSMITH_TRACING": ("false", None),
    }
    for name, (exported_value, _) in exports.items():
        os.environ[name] = exported_value
    os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] = _serialize_env_file_exports(exports)
    _LANGSMITH_ENV_FILE_EXPORTS.clear()

    env_file = tmp_path / ".env.dev"
    _write_settings(env_file)
    _load_settings(env_file)

    assert os.environ["LANGSMITH_AGENT_ID"] == "-"
    assert os.environ["LANGSMITH_AGENT_ENVIRONMENT"] == ""
    assert os.environ["LANGSMITH_TRACING_V2"] == "n"
    assert "LANGSMITH_TRACING" not in os.environ
    assert _LANGSMITH_ENV_FILE_EXPORTS_ENV not in os.environ


def test_clear_env_file_exports_does_not_delete_env_on_ambiguous_legacy_dash() -> None:
    os.environ["LANGSMITH_AGENT_ID"] = "exported-agent"
    digest = hashlib.sha256(b"exported-agent").hexdigest()
    os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] = f"LANGSMITH_AGENT_ID:{digest}:-"
    _LANGSMITH_ENV_FILE_EXPORTS.clear()

    _clear_env_file_exports()

    assert os.environ["LANGSMITH_AGENT_ID"] == "exported-agent"
    assert _LANGSMITH_ENV_FILE_EXPORTS_ENV not in os.environ


def test_isolate_langsmith_environment_restores_import_time_exports_and_clears_cache() -> None:
    startup_exports: dict[str, tuple[str, str | None]] = {
        "LANGSMITH_TRACING": ("true", None),
        "LANGSMITH_AGENT_ID": ("startup-agent", "-"),
    }
    startup_serialized = _serialize_env_file_exports(startup_exports)
    os.environ["LANGSMITH_TRACING"] = "true"
    os.environ["LANGSMITH_AGENT_ID"] = "startup-agent"
    os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] = startup_serialized
    _LANGSMITH_ENV_FILE_EXPORTS.clear()
    _LANGSMITH_ENV_FILE_EXPORTS.update(startup_exports)
    get_env_var.cache_clear()
    assert get_env_var("TRACING") == "true"

    inner_monkeypatch = pytest.MonkeyPatch()
    with _isolated_langsmith_environment(inner_monkeypatch):
        assert "LANGSMITH_TRACING" not in os.environ
        assert "LANGSMITH_AGENT_ID" not in os.environ
        assert _LANGSMITH_ENV_FILE_EXPORTS_ENV not in os.environ
        assert _LANGSMITH_ENV_FILE_EXPORTS == {}
        assert get_env_var("TRACING") is None

        os.environ["LANGSMITH_TRACING"] = "false"
        os.environ["LANGSMITH_AGENT_ENVIRONMENT"] = "temp-env"
        _LANGSMITH_ENV_FILE_EXPORTS["LANGSMITH_AGENT_ENVIRONMENT"] = ("temp-env", None)
        get_env_var.cache_clear()
        assert get_env_var("TRACING") == "false"

    assert os.environ["LANGSMITH_TRACING"] == "true"
    assert os.environ["LANGSMITH_AGENT_ID"] == "startup-agent"
    assert os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] == startup_serialized
    assert "LANGSMITH_AGENT_ENVIRONMENT" not in os.environ
    assert _LANGSMITH_ENV_FILE_EXPORTS == startup_exports
    assert get_env_var("TRACING") == "true"


@pytest.mark.parametrize(
    ("invalid_value", "secret_token"),
    [
        (["synthetic-key-do-not-log"], "synthetic-key-do-not-log"),
        ({"token": "synthetic-key-do-not-log"}, "synthetic-key-do-not-log"),
        (987654321, "987654321"),
        (None, "synthetic-key-do-not-log"),
        (b"\xffsynthetic-key-do-not-log", "synthetic-key-do-not-log"),
    ],
)
def test_invalid_api_key_error_does_not_include_input_value_on_init_and_model_validate(
    invalid_value: object, secret_token: str
) -> None:
    payload = {
        "ENVIRONMENT": "dev",
        "SECRET_KEY": "synthetic-test-secret",
        "DATABASE_TYPE": "sqlite",
        "LANGSMITH_API_KEY": invalid_value,
    }
    for loader in (lambda: Settings(**payload), lambda: Settings.model_validate(payload)):
        with pytest.raises(ValidationError) as exc_info:
            loader()

        error = exc_info.value
        assert secret_token not in str(error)
        assert secret_token not in repr(error.errors())
        assert secret_token not in error.json()


@pytest.mark.parametrize(
    ("invalid_value", "secret_token"),
    [
        (["synthetic-json-key-do-not-log"], "synthetic-json-key-do-not-log"),
        ({"token": "synthetic-json-key-do-not-log"}, "synthetic-json-key-do-not-log"),
        (987654321, "987654321"),
        (None, "synthetic-json-key-do-not-log"),
        (True, "synthetic-json-key-do-not-log"),
    ],
)
def test_invalid_api_key_error_does_not_include_input_value_on_model_validate_json(
    invalid_value: object, secret_token: str
) -> None:
    raw_json = json.dumps(
        {
            "ENVIRONMENT": "dev",
            "SECRET_KEY": "synthetic-test-secret",
            "DATABASE_TYPE": "sqlite",
            "LANGSMITH_API_KEY": invalid_value,
        }
    )
    with pytest.raises(ValidationError) as exc_info:
        Settings.model_validate_json(raw_json)

    error = exc_info.value
    assert secret_token not in str(error)
    assert secret_token not in repr(error.errors())
    assert secret_token not in error.json()


def test_valid_utf8_bytes_api_key_is_accepted_as_secret_str() -> None:
    fake_key = "synthetic-utf8-bytes-key"
    cfg = Settings(
        ENVIRONMENT="dev",
        SECRET_KEY="synthetic-test-secret",
        DATABASE_TYPE="sqlite",
        LANGSMITH_API_KEY=fake_key.encode("utf-8"),
    )
    assert compare_digest(cfg.LANGSMITH_API_KEY.get_secret_value(), fake_key)


def test_load_settings_exports_langsmith_endpoint_from_env_file(
    tmp_path: Path,
) -> None:
    env_file = tmp_path / ".env.dev"
    endpoint = "https://aws.api.smith.langchain.com"
    _write_settings(
        env_file,
        f"LANGSMITH_ENDPOINT={endpoint}\nLANGSMITH_API_KEY=synthetic-not-a-real-key\n",
    )

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_ENDPOINT == endpoint
    assert os.environ["LANGSMITH_ENDPOINT"] == endpoint
    assert get_env_var("ENDPOINT") == endpoint
    assert Client(auto_batch_tracing=False, disable_prompt_cache=True).api_url == endpoint


def test_load_settings_preserves_os_langsmith_endpoint_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process_endpoint = "https://process.endpoint.example"
    file_endpoint = "https://file.endpoint.example"
    monkeypatch.setenv("LANGSMITH_ENDPOINT", process_endpoint)
    env_file = tmp_path / ".env.dev"
    _write_settings(
        env_file,
        f"LANGSMITH_ENDPOINT={file_endpoint}\nLANGSMITH_API_KEY=synthetic-not-a-real-key\n",
    )

    settings = _load_settings(env_file)

    assert settings.LANGSMITH_ENDPOINT == process_endpoint
    assert os.environ["LANGSMITH_ENDPOINT"] == process_endpoint
    assert get_env_var("ENDPOINT") == process_endpoint
    assert Client(auto_batch_tracing=False, disable_prompt_cache=True).api_url == process_endpoint
    assert "LANGSMITH_ENDPOINT" not in _LANGSMITH_ENV_FILE_EXPORTS

    _clear_env_file_exports()
    assert os.environ["LANGSMITH_ENDPOINT"] == process_endpoint


@pytest.mark.parametrize("updated_langsmith", ["LANGSMITH_ENDPOINT=\n", ""])
def test_cache_reload_removes_old_langsmith_endpoint_from_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updated_langsmith: str
) -> None:
    monkeypatch.setattr("app.config.setting.ENV_DIR", tmp_path)
    monkeypatch.setenv("ENVIRONMENT", "dev")
    endpoint = "https://aws.api.smith.langchain.com"
    env_file = tmp_path / ".env.dev"
    _write_settings(env_file, f"LANGSMITH_ENDPOINT={endpoint}\n")

    get_settings.cache_clear()
    initial = get_settings()
    assert initial.LANGSMITH_ENDPOINT == endpoint
    assert os.environ["LANGSMITH_ENDPOINT"] == endpoint
    assert get_env_var("ENDPOINT") == endpoint

    _write_settings(env_file, updated_langsmith)
    child_env = {
        "PATH": os.environ.get("PATH", ""),
        "ENVIRONMENT": "dev",
        "SECRET_KEY": "synthetic-test-secret",
        "DATABASE_TYPE": "sqlite",
        "FASTCORE_LANGSMITH_ENV_FILE_EXPORTS": os.environ[
            "FASTCORE_LANGSMITH_ENV_FILE_EXPORTS"
        ],
        "LANGSMITH_ENDPOINT": endpoint,
    }
    child_code = (
        "import json, os, sys; from pathlib import Path; "
        "from app.config import path_conf; path_conf.ENV_DIR = Path(sys.argv[1]).parent; "
        "from app.config.setting import settings; from langsmith.utils import get_env_var; "
        "print(json.dumps({'setting': settings.LANGSMITH_ENDPOINT, "
        "'in_env': 'LANGSMITH_ENDPOINT' in os.environ, 'sdk': get_env_var('ENDPOINT')}))"
    )
    child = subprocess.run(
        [sys.executable, "-c", child_code, str(env_file)],
        check=True,
        capture_output=True,
        cwd=Path(__file__).parents[2],
        env=child_env,
        text=True,
    )
    assert json.loads(child.stdout) == {"setting": "", "in_env": False, "sdk": None}

    get_settings.cache_clear()
    reloaded = get_settings()

    assert reloaded.LANGSMITH_ENDPOINT == ""
    assert "LANGSMITH_ENDPOINT" not in os.environ
    assert get_env_var("ENDPOINT") is None


def test_isolate_langsmith_environment_restores_endpoint_and_clears_cache() -> None:
    startup_endpoint = "https://startup.endpoint.example"
    startup_exports: dict[str, tuple[str, str | None]] = {
        "LANGSMITH_ENDPOINT": (startup_endpoint, None),
    }
    startup_serialized = _serialize_env_file_exports(startup_exports)
    os.environ["LANGSMITH_ENDPOINT"] = startup_endpoint
    os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] = startup_serialized
    _LANGSMITH_ENV_FILE_EXPORTS.clear()
    _LANGSMITH_ENV_FILE_EXPORTS.update(startup_exports)
    get_env_var.cache_clear()
    assert get_env_var("ENDPOINT") == startup_endpoint

    inner_monkeypatch = pytest.MonkeyPatch()
    with _isolated_langsmith_environment(inner_monkeypatch):
        assert "LANGSMITH_ENDPOINT" not in os.environ
        assert get_env_var("ENDPOINT") is None

        os.environ["LANGSMITH_ENDPOINT"] = "https://temp.endpoint.example"
        get_env_var.cache_clear()
        assert get_env_var("ENDPOINT") == "https://temp.endpoint.example"

    assert os.environ["LANGSMITH_ENDPOINT"] == startup_endpoint
    assert os.environ[_LANGSMITH_ENV_FILE_EXPORTS_ENV] == startup_serialized
    assert _LANGSMITH_ENV_FILE_EXPORTS == startup_exports
    assert get_env_var("ENDPOINT") == startup_endpoint


def test_security_validation_error_does_not_leak_langsmith_api_key() -> None:
    fake_key = "synthetic-key-do-not-leak-on-model-error"
    payload = {
        "ENVIRONMENT": "dev",
        "SECRET_KEY": "",
        "DATABASE_TYPE": "sqlite",
        "LANGSMITH_API_KEY": fake_key,
    }
    for loader in (
        lambda: Settings(**payload),
        lambda: Settings.model_validate(payload),
        lambda: Settings.model_validate_json(json.dumps(payload)),
    ):
        with pytest.raises(ValidationError) as exc_info:
            loader()

        error = exc_info.value
        assert fake_key not in str(error)
        assert fake_key not in repr(error.errors())
        assert fake_key not in error.json()


def test_langchain_tracer_uses_agent_address_without_session_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LANGCHAIN_PROJECT", raising=False)
    monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
    env_file = tmp_path / ".env.dev"
    _write_settings(
        env_file,
        "LANGSMITH_TRACING=true\n"
        "LANGSMITH_AGENT_ID=synthetic-agent\n"
        "LANGSMITH_AGENT_ENVIRONMENT=local\n"
        "LANGSMITH_API_KEY=synthetic-not-a-real-key\n",
    )

    _load_settings(env_file)
    get_env_var.cache_clear()

    captured: list[tuple[str, str, dict[str, object]]] = []

    def fake_request(method: str, url: str, **kwargs: object) -> MagicMock:
        raw_body = kwargs.get("data") or kwargs.get("json")
        body = (
            json.loads(raw_body.decode("utf-8"))
            if isinstance(raw_body, (bytes, bytearray))
            else raw_body
        )
        assert isinstance(body, dict)
        captured.append((method, url, body))
        response = MagicMock()
        response.status_code = 202
        response.text = "{}"
        response.content = b"{}"
        response.json.return_value = {}
        response.raise_for_status.return_value = None
        return response

    client = Client(
        api_url="https://offline.langsmith.invalid",
        api_key="synthetic-not-a-real-key",
        auto_batch_tracing=False,
        disable_prompt_cache=True,
    )
    monkeypatch.setattr(client.session, "request", fake_request)

    tracer = LangChainTracer(client=client)
    assert tracer.project_name is None

    chain_id = uuid.uuid4()
    llm_id = uuid.uuid4()
    chain_run = tracer.on_chain_start({"name": "RunnableSequence"}, {"input": "hi"}, run_id=chain_id)
    llm_run = tracer.on_chat_model_start(
        {"name": "ChatOpenAI"},
        [[HumanMessage(content="hi")]],
        run_id=llm_id,
        parent_run_id=chain_id,
    )
    tracer.on_llm_end(
        LLMResult(generations=[[ChatGeneration(message=AIMessage(content="hello"))]]),
        run_id=llm_id,
    )
    tracer.on_chain_end({"output": "hello"}, run_id=chain_id)

    assert chain_run.session_name is None
    assert llm_run.session_name is None
    assert chain_run.address == {"kind": "AGENT", "id": "synthetic-agent", "environment": "LOCAL"}
    assert llm_run.address == {"kind": "AGENT", "id": "synthetic-agent", "environment": "LOCAL"}
    assert len(captured) == 4
    for _, _, body in captured:
        assert body.get("address") == "lrn:agents/synthetic-agent/environments/local"
        assert "session_name" not in body
        assert "session_id" not in body
        assert "project_name" not in body
