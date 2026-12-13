import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from fastapi import Query

from app.core.validator import DateTimeStr

if TYPE_CHECKING:
    from app.core.base_crud import SearchOp


@dataclass
class QueryParam:
    """公共基类 —— 自动按 MRO 链式调用所有 __post_init__，子类无需 super()。"""

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        # 收集 MRO 中除 QueryParam 自身外所有显式定义的 __post_init__
        hooks: list = [_unwrap_query_defaults]
        for base in cls.__mro__:
            fn = base.__dict__.get("__post_init__")
            if callable(fn) and fn is not QueryParam.__post_init__:
                hooks.append(fn)

        # 反转后为「子类 → 父类 → _unwrap_query_defaults 兜底」；最后一步负责清掉未赋值的 Query 残留。
        hooks.reverse()

        def chained_post_init(self: object) -> None:
            for hook in hooks:
                hook(self)

        cls.__post_init__ = chained_post_init

    def __post_init__(self) -> None:
        pass

    def set_condition(self, field: str, op: "SearchOp", value: object) -> None:
        """把字段改写为 `(操作符, 值)`，由 `CRUDBase.build_conditions` 翻译成 SQL 条件。

        字段注解表达的是入参类型（FastAPI 用同一份注解生成文档与校验），改写后运行期
        存放的是条件元组；用 setattr 写入，避免让注解同时声称两种形状。
        """
        setattr(self, field, (op, value))


def _unwrap_query_defaults(self: object) -> None:
    """将 @dataclass 字段中残留的 FastAPI Query(...) 默认值替换为 None。"""
    for f in self.__dataclass_fields__:  # type: ignore[attr-defined]
        raw = getattr(self, f)
        if raw is not None and type(raw).__name__ == "Query":
            setattr(self, f, None)


@dataclass
class PaginationQueryParam(QueryParam):
    """分页 —— 自动继承 page_no / page_size / order_by，子类无需重复声明。"""

    page_no: int = Query(default=1, description="当前页码", ge=1)
    page_size: int = Query(default=10, description="每页数量", ge=1, le=100)
    order_by: str | None = Query(
        default=None,
        description="排序字段,格式:[{'field1': 'asc'}, {'field2': 'desc'}]",
    )

    def __post_init__(self) -> None:
        # order_by 入参是 JSON 字符串，解析结果单独存放，避免同一字段两种形状。
        self.order_list: list[dict[str, str]] = [{"id": "desc"}]
        if not self.order_by or not isinstance(self.order_by, str):
            return
        try:
            parsed = json.loads(self.order_by)
        except ValueError:
            return
        # 形状由 CRUDBase._parse_order 校验（非法排序返回 422），这里不吞掉非法值。
        self.order_list = cast("list[dict[str, str]]", parsed)


@dataclass
class BaseQueryParam(QueryParam):
    """created_time + updated_time —— 子类自动继承。"""

    created_time: list[DateTimeStr] | None = Query(
        None,
        description="创建时间范围",
        examples=["2025-01-01 00:00:00", "2025-12-31 23:59:59"],
    )
    updated_time: list[DateTimeStr] | None = Query(
        None,
        description="更新时间范围",
        examples=["2025-01-01 00:00:00", "2025-12-31 23:59:59"],
    )

    def __post_init__(self) -> None:
        ct = self.created_time
        if isinstance(ct, list) and len(ct) == 2:
            self.set_condition("created_time", "between", (ct[0], ct[1]))
        ut = self.updated_time
        if isinstance(ut, list) and len(ut) == 2:
            self.set_condition("updated_time", "between", (ut[0], ut[1]))


@dataclass
class UserByQueryParam(QueryParam):
    """created_id + updated_id —— 子类自动继承。"""

    created_id: int | None = Query(None, description="创建人")
    updated_id: int | None = Query(None, description="更新人")

    def __post_init__(self) -> None:
        if isinstance(self.created_id, int):
            self.set_condition("created_id", "eq", self.created_id)
        if isinstance(self.updated_id, int):
            self.set_condition("updated_id", "eq", self.updated_id)
