from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_WITH_ENFORCER_TABLE = (
    REPO_ROOT / "AGENTS.md",
    REPO_ROOT / "docs" / "CODE_GUARDRAILS.md",
    REPO_ROOT / "docs" / "ARCHITECTURE_GOVERNANCE.md",
)

# 只校验仓库根相对路径；示例路径、glob 和 app/、src/ 这类相对别名不在此列。
PATH_PATTERN = re.compile(
    r"^(?:backend|frontend|docs|design-system)/[A-Za-z0-9_./-]+\.(?:py|cjs|mjs|ts|js|yml|yaml|toml|json|md)$"
)


def _referenced_paths(doc: Path) -> list[str]:
    return [token for token in re.findall(r"`([^`]+)`", doc.read_text(encoding="utf-8")) if PATH_PATTERN.match(token)]


@pytest.mark.parametrize("doc", DOCS_WITH_ENFORCER_TABLE, ids=lambda path: path.name)
def test_rule_table_points_to_existing_enforcers(doc: Path) -> None:
    missing = sorted({path for path in _referenced_paths(doc) if not (REPO_ROOT / path).exists()})
    assert not missing, f"{doc.name} 的规则表引用了不存在的拦截文件: {missing}"
