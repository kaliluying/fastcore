"""项目约定里无法靠代码自明、但可以机制化拦截的部分。

AGENTS.md 中对应的说明已删除；违反时在这里失败，而不是靠人读文档。
"""

import ast
from pathlib import Path

APP_DIR = Path(__file__).parents[1] / "app"
BACKEND_DIR = Path(__file__).parents[1]


def test_business_modules_are_registered_explicitly():
    """业务模块只能显式登记，不允许目录扫描式自动发现或运行时开关。"""
    forbidden = ("pkgutil", "walk_packages", "iter_modules")
    for relative in ("core/modules.py", "config/modules.py", "init_app.py"):
        source = (APP_DIR / relative).read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in source, f"{relative} 引入了目录扫描：{token}"


def _module_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


def test_standalone_scripts_load_settings_only_after_environment_is_set():
    """配置在导入时读取 ENVIRONMENT；独立脚本必须先设置它。"""
    standalone = [BACKEND_DIR / "main.py", *sorted((APP_DIR / "scripts").glob("*.py"))]
    for path in standalone:
        source = path.read_text(encoding="utf-8")
        if path.name != "main.py" and '__name__ == "__main__"' not in source:
            continue
        assert 'os.environ["ENVIRONMENT"]' in source, f"{path.name} 没有设置 ENVIRONMENT"
        assert "app.config.setting" not in _module_level_imports(path), (
            f"{path.name} 在模块顶层导入了 app.config.setting，早于 ENVIRONMENT 设置"
        )


def test_business_modules_do_not_reuse_demo_names():
    """新业务要独立路由与权限前缀，不能复制 demo 的命名。"""
    for package in (APP_DIR / "api/v1").glob("module_*"):
        if package.name in {"module_common", "module_demo"}:
            continue
        for path in package.rglob("*.py"):
            source = path.read_text(encoding="utf-8-sig")
            assert "module_demo:" not in source, f"{path} 复用了 demo 权限前缀"
            assert '"/demo' not in source, f"{path} 复用了 demo 路由前缀"
