"""Keep AI dependency directions and common infrastructure boundaries explicit."""

import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path

import pytest

APP = Path(__file__).parents[1] / "app"
AI = "app.plugin.module_ai"
AI_DEPENDENCIES = {
    "shared": set(),
    "agent": {"shared", "knowledge.public", "memory.public"},
    "chat": {"shared", "agent.public", "memory.public", "knowledge.public"},
    "memory": set(),
    "knowledge": set(),
    "quality": {"shared", "chat.public", "knowledge.public", "knowledge.service", "knowledge.schema"},
}


def imports(source: str, module: str, *, package: bool = False, top_level_only: bool = False):
    parent = module if package else module.rpartition(".")[0]
    tree = ast.parse(source)
    nodes = tree.body if top_level_only else ast.walk(tree)
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        elif isinstance(node, ast.ImportFrom):
            base = "." * node.level + (node.module or "")
            base = resolve_name(base, parent) if node.level else base
            if top_level_only:
                if node.module or base != module:
                    yield base, node.lineno
                continue
            for alias in node.names:
                yield f"{base}.{alias.name}", node.lineno


def module_name(path: Path) -> str:
    module = "app." + ".".join(path.relative_to(APP).with_suffix("").parts)
    return module.removesuffix(".__init__")


def file_imports(path: Path, *, top_level_only: bool = False):
    return imports(
        path.read_text(encoding="utf-8-sig"),
        module_name(path),
        package=path.name == "__init__.py",
        top_level_only=top_level_only,
    )


def test_explicit_top_level_app_imports_are_acyclic():
    files = {module_name(path): path for path in APP.rglob("*.py")}
    graph = TopologicalSorter()
    for name, path in files.items():
        for target, _ in file_imports(path, top_level_only=True):
            if target in files:
                graph.add(name, target)
    graph.prepare()


def test_top_level_graph_uses_named_modules_not_guesses_about_package_attributes():
    source = "import app.consumer\nfrom .package import config\nif optional:\n    import app.other"
    assert list(imports(source, "app.consumer", top_level_only=True)) == [("app.consumer", 1), ("app.package", 2)]


def test_ai_dependency_graph_is_strict_dag():
    graph = TopologicalSorter()
    for source, allowed_targets in AI_DEPENDENCIES.items():
        deps = {target.split(".")[0] for target in allowed_targets}
        graph.add(source, *deps)
    order = list(graph.static_order())
    assert order.index("shared") < order.index("agent") < order.index("chat") < order.index("quality")


@pytest.mark.parametrize("source", AI_DEPENDENCIES)
def test_ai_submodules_use_public_interfaces_in_one_direction(source):
    violations = []
    for path in (APP / "plugin/module_ai" / source).rglob("*.py"):
        for target, line in file_imports(path):
            if not target.startswith(f"{AI}."):
                continue
            sibling = target.removeprefix(f"{AI}.").split(".")[0]
            if sibling not in AI_DEPENDENCIES or sibling == source:
                continue
            if not any(
                target == f"{AI}.{allowed}" or target.startswith(f"{AI}.{allowed}.")
                for allowed in AI_DEPENDENCIES[source]
            ):
                violations.append(f"{path.relative_to(APP)}:{line} -> {target}")
    assert not violations, "\n".join(violations)


def test_common_infrastructure_does_not_import_business_modules():
    violations = []
    for path in (APP / "api/v1/module_common").rglob("*.py"):
        for target, line in file_imports(path):
            if target.startswith("app.plugin.module_ai") or (
                target.startswith("app.api.v1.module_") and not target.startswith("app.api.v1.module_common")
            ):
                violations.append(f"{path.relative_to(APP)}:{line} -> {target}")
    assert not violations, "\n".join(violations)


@pytest.mark.parametrize(
    "statement",
    [
        "from app.plugin.module_ai.chat.model import ChatSessionModel",
        "from ..chat.model import ChatSessionModel",
        "from ..chat import model",
        "from .. import chat",
        "import app.plugin.module_ai.chat.model as chat_model",
        "def load():\n    from ..chat import model",
    ],
)
def test_import_check_resolves_absolute_relative_and_local_imports(statement):
    targets = {target for target, _ in imports(statement, f"{AI}.memory.worker")}
    assert any(target == f"{AI}.chat" or target.startswith(f"{AI}.chat.") for target in targets)
