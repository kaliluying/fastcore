"""搜索条件操作符词表的契约测试：唯一权威实现是 base_crud.build_conditions。"""

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import sqlite

from app.api.v1.module_system.role.model import RoleModel
from app.core.base_crud import build_conditions
from app.core.exceptions import CustomException


def compiled(search: dict) -> str:
    statement = select(RoleModel).where(*build_conditions(RoleModel, search))
    return str(statement.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}))


def test_tuples_are_translated_to_the_declared_operators() -> None:
    assert "LIKE '%ad%'" in compiled({"name": ("like", "ad")})
    assert "IN (1, 2)" in compiled({"id": ("in", [1, 2])})
    assert "BETWEEN 1 AND 3" in compiled({"id": ("between", (1, 3))})
    assert "id > 1" in compiled({"id": ("gt", 1)})
    assert "id <= 3" in compiled({"id": ("le", 3)})
    assert "id = 2" in compiled({"id": ("eq", 2)})
    assert "id != 2" in compiled({"id": ("ne", 2)})


def test_plain_values_compare_for_equality_and_empty_values_are_skipped() -> None:
    assert "id = 2" in compiled({"id": 2})
    assert "id = 2" not in compiled({"id": None, "name": ""})


def test_empty_in_list_matches_nothing() -> None:
    assert "0 = 1" in compiled({"id": ("in", [])})


def test_unknown_operator_or_bad_tuple_is_rejected_loudly() -> None:
    with pytest.raises(CustomException, match="不支持的查询操作符"):
        build_conditions(RoleModel, {"name": ("likee", "ad")})
    with pytest.raises(CustomException, match="查询条件格式错误"):
        build_conditions(RoleModel, {"name": ("like", "ad", "extra")})
