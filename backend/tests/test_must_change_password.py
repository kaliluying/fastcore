"""首次登录强制改密的 API 回归检查。"""

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.config.setting import settings


def _fresh_admin_headers(test_client: TestClient) -> dict[str, str]:
    login = test_client.post("/system/auth/login", data={"username": "admin", "password": "admin123"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['data']['access_token']}"}


def test_must_change_password_blocks_other_apis_until_password_changed(test_client: TestClient) -> None:
    headers = _fresh_admin_headers(test_client)
    username = f"first_login_{uuid4().hex[:10]}"
    initial_password = "Initial123"
    new_password = "Changed123"
    created = test_client.post(
        "/system/user/create",
        headers=headers,
        json={
            "username": username,
            "name": "首次登录账号",
            "password": initial_password,
            "status": 0,
            "must_change_password": True,
        },
    )
    assert created.status_code == 200, created.text
    # 接口不允许创建超管；改为超管才能把 403 明确归因于改密拦截而不是 RBAC。
    engine = create_engine(settings.DB_URI)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE sys_user SET is_superuser = 1 WHERE username = :username"), {"username": username}
            )
    finally:
        engine.dispose()
    try:
        login = test_client.post("/system/auth/login", data={"username": username, "password": initial_password})
        assert login.status_code == 200, login.text
        payload = login.json()["data"]
        assert payload["user_info"]["must_change_password"] is True
        own_headers = {"Authorization": f"Bearer {payload['access_token']}"}

        blocked = test_client.get("/system/user/list", headers=own_headers)
        assert blocked.status_code == 403, blocked.text
        assert blocked.json()["code"] == 10403
        assert blocked.json()["msg"] == "请先修改密码"

        current = test_client.get("/system/user/current/info", headers=own_headers)
        assert current.status_code == 200, current.text
        assert current.json()["data"]["username"] == username

        # 强制改密落地的个人中心页需要读取自己的在线会话。
        online = test_client.get("/system/online/current", headers=own_headers)
        assert online.status_code == 200, online.text

        changed = test_client.put(
            "/system/user/password/change",
            headers=own_headers,
            json={"old_password": initial_password, "new_password": new_password},
        )
        assert changed.status_code == 200, changed.text

        relogin = test_client.post("/system/auth/login", data={"username": username, "password": new_password})
        assert relogin.status_code == 200, relogin.text
        assert relogin.json()["data"]["user_info"]["must_change_password"] is False
        new_headers = {"Authorization": f"Bearer {relogin.json()['data']['access_token']}"}
        assert test_client.get("/system/user/list", headers=new_headers).status_code == 200
    finally:
        user_id = created.json()["data"]["id"]
        test_client.patch("/system/user/status/batch", headers=headers, json={"ids": [user_id], "status": 1})
        test_client.request("DELETE", "/system/user/delete", headers=headers, json=[user_id])
