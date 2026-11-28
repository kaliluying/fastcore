"""状态 / 账号校验规则只有一份实现（app/core/validator.py），所有 schema 共用。"""

import pytest
from pydantic import ValidationError

from app.api.v1.module_platform.menu.schema import MenuCreateSchema, MenuUpdateSchema
from app.api.v1.module_system.role.schema import RoleCreateSchema
from app.api.v1.module_system.user.schema import UserCreateSchema, UserUpdateSchema

STATUS_CASES = [
    lambda status: UserCreateSchema(status=status),
    lambda status: UserUpdateSchema(status=status),
    lambda status: RoleCreateSchema(name="角色", code="role_code", status=status),
    lambda status: MenuCreateSchema(name="菜单", type=3, order=1, permission="a:b:c", status=status),
    lambda status: MenuUpdateSchema(status=status),
]


@pytest.mark.parametrize("build", STATUS_CASES)
def test_status_out_of_range_is_rejected_everywhere(build) -> None:
    assert build(1) is not None
    with pytest.raises(ValidationError, match="状态仅支持 0"):
        build(5)


@pytest.mark.parametrize("schema", [UserCreateSchema, UserUpdateSchema])
def test_account_rule_is_rejected_everywhere(schema) -> None:
    assert schema(username="  user_1 ").username == "user_1"
    with pytest.raises(ValidationError, match="账号需以字母开头"):
        schema(username="1invalid")
