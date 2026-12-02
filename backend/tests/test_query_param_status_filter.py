"""状态筛选参数的条件归一契约。

`status` 的 0 表示"启用"，是 falsy 值。这里固定住 0/1 都归一为 ("eq", v) 的行为，
避免后续实现把它改成真值判断后产生"启用筛选到底传了什么"的歧义。
"""

from sqlalchemy import select

from app.api.v1.module_platform.menu.model import MenuModel
from app.api.v1.module_platform.menu.schema import MenuQueryParam
from app.api.v1.module_system.user.model import UserModel
from app.api.v1.module_system.user.schema import UserQueryParam
from app.core.base_crud import build_conditions


def _compiled(model, conditions) -> str:
    """编译查询条件，便于断言生成的 SQL。"""
    statement = select(model.id).where(*conditions)
    return str(statement.compile(compile_kwargs={"literal_binds": True}))


def test_user_query_param_keeps_enabled_status_as_equality_filter() -> None:
    param = UserQueryParam(status=0)
    assert param.status == ("eq", 0)
    assert "sys_user.status = 0" in _compiled(UserModel, build_conditions(UserModel, vars(param)))


def test_user_query_param_distinguishes_disabled_and_absent_status() -> None:
    disabled = UserQueryParam(status=1)
    assert disabled.status == ("eq", 1)
    assert "sys_user.status = 1" in _compiled(UserModel, build_conditions(UserModel, vars(disabled)))

    absent = UserQueryParam()
    assert absent.status is None
    assert "sys_user.status" not in _compiled(UserModel, build_conditions(UserModel, vars(absent)))


def test_menu_query_param_keeps_enabled_status_as_equality_filter() -> None:
    param = MenuQueryParam(status=0)
    assert param.status == ("eq", 0)
    assert "platform_menu.status = 0" in _compiled(MenuModel, build_conditions(MenuModel, vars(param)))
    assert MenuQueryParam().status is None
