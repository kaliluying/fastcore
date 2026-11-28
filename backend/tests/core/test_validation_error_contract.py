"""字段校验失败必须是 422 参数错误，而不是 500 服务器错误。

Pydantic 校验器抛 CustomException 会绕过 ValidationError，被统一异常处理器当作
未捕获异常返回 500；校验器只应抛 ValueError。
"""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.v1.module_system.user.schema import UserCreateSchema
from app.init_app import register_exceptions


@pytest.fixture
async def client():
    app = FastAPI()
    register_exceptions(app)

    @app.post("/users")
    async def create_user(payload: UserCreateSchema):
        return {"ok": True}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"mobile": "123"}, "手机号格式不正确"),
        ({"email": "bad@"}, "邮箱地址格式不正确"),
        ({"username": "1invalid"}, "账号需以字母开头"),
        ({"status": 9}, "状态仅支持 0"),
        ({"password": "123"}, "密码长度不能少于 6 位"),
    ],
)
async def test_invalid_field_is_a_422_with_business_message(client, payload, message) -> None:
    response = await client.post("/users", json=payload)
    assert response.status_code == 422, response.text
    assert message in response.text
