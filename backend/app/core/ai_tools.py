"""业务模块向 AI Agent 暴露的受控工具。

工具由模块入口显式引用，不扫描目录；装饰器在导入时固定名称、权限和参数模型，
参数 JSON Schema 由 Pydantic 模型生成，避免手写 schema 与校验逻辑漂移。
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

from pydantic import BaseModel

from app.core.base_schema import AuthSchema
from app.core.modules import ModuleSpec, get_modules, resolve_entrypoint

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,63}$")


class WritePreview(Protocol):
    """批准时在当前事务锁定所有 revision 依赖的行，且不修改数据。"""

    def __call__(self, auth: AuthSchema, data: Any, *, for_update: bool) -> Awaitable[dict]: ...


@dataclass(frozen=True)
class AIToolSpec:
    """一个可审计的 AI 工具；写工具必须提供无副作用的预览。"""

    name: str
    description: str
    permission: str
    args_model: type[BaseModel]
    handler: Callable[[AuthSchema, Any], Awaitable[dict]]
    write: bool = False
    title: str = ""
    preview: WritePreview | None = None


def ai_tool(
    *,
    name: str,
    description: str,
    permission: str,
    args_model: type[BaseModel],
    write: bool = False,
    title: str = "",
    preview: WritePreview | None = None,
):
    """声明工具入口；返回原函数，模块通过 ``TOOLS`` 元组显式导出。"""
    if not NAME_PATTERN.match(name):
        raise ValueError(f"AI 工具名称必须匹配 {NAME_PATTERN.pattern}: {name!r}")
    if not description.strip():
        raise ValueError(f"AI 工具 {name} 缺少描述")
    if not permission.strip():
        raise ValueError(f"AI 工具 {name} 缺少权限标识")
    if not (isinstance(args_model, type) and issubclass(args_model, BaseModel)):
        raise TypeError(f"AI 工具 {name} 的参数模型必须是 Pydantic BaseModel")
    if write and preview is None:
        raise ValueError(f"写工具 {name} 必须提供 preview，预览不得产生副作用")
    if write and not title.strip():
        raise ValueError(f"写工具 {name} 必须提供面向用户的操作名称 title")

    def decorator(handler):
        handler.__ai_tool__ = AIToolSpec(
            name=name,
            description=description.strip(),
            permission=permission,
            args_model=args_model,
            handler=handler,
            write=write,
            title=title.strip(),
            preview=preview,
        )
        return handler

    return decorator


def tool_spec(handler) -> AIToolSpec:
    spec = getattr(handler, "__ai_tool__", None)
    if not isinstance(spec, AIToolSpec):
        raise TypeError(f"AI 工具入口不是 @ai_tool 装饰的函数: {handler!r}")
    return spec


def collect_ai_tools(modules: Iterable[ModuleSpec]) -> dict[str, AIToolSpec]:
    """收集并校验已启用模块的工具；名称重复或权限未声明时启动即失败。"""
    tools: dict[str, AIToolSpec] = {}
    for module in modules:
        if not module.active:
            continue
        for entry in module.ai_tools:
            exported = resolve_entrypoint(entry)
            handlers = exported if isinstance(exported, (tuple, list)) else (exported,)
            for handler in handlers:
                spec = tool_spec(handler)
                if spec.name in tools:
                    raise ValueError(f"AI 工具名称重复: {spec.name}")
                if spec.permission not in module.permissions:
                    raise ValueError(f"AI 工具 {spec.name} 的权限 {spec.permission} 未在模块 {module.name} 中声明")
                tools[spec.name] = spec
    return tools


@lru_cache(maxsize=1)
def get_ai_tools() -> dict[str, AIToolSpec]:
    return collect_ai_tools(get_modules())
