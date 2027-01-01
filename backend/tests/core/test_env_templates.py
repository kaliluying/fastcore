"""确保 .env 示例模板不含已废弃且会被 extra="ignore" 静默丢弃的配置项。"""

from __future__ import annotations

import re
from pathlib import Path

from app.config.setting import Settings
from app.plugin.module_ai.config import AiPluginSettings

ENV_DIR = Path(__file__).resolve().parents[2] / "env"
_ENV_KEY_RE = re.compile(r"^([A-Z][A-Z0-9_]+)\s*=")
_KNOWN_KEYS = frozenset(Settings.model_fields) | frozenset(AiPluginSettings.model_fields)


def _active_keys(path: Path) -> set[str]:
    keys: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if match := _ENV_KEY_RE.match(stripped):
            keys.add(match.group(1))
    return keys


def test_env_templates_only_declare_known_settings_fields() -> None:
    for template_name in (".env.dev.example", ".env.prod.example"):
        unknown = sorted(_active_keys(ENV_DIR / template_name) - _KNOWN_KEYS)
        assert not unknown, f"{template_name} 包含未在 Settings/AiPluginSettings 中声明的无效配置项: {unknown}"
