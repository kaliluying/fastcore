import io
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import pytest
from conftest import _mock_redis_sets, _mock_redis_store, create_user_with_permissions
from fastapi import UploadFile
from fastapi.testclient import TestClient
from sqlalchemy import event, update

from app.api.v1.module_system.auth import oauth_service
from app.api.v1.module_system.role.model import RoleModel
from app.api.v1.module_system.role.schema import RoleOutSchema
from app.api.v1.module_system.user.model import UserModel
from app.api.v1.module_system.user.service import UserService
from app.common.enums import RedisInitKeyConfig
from app.config.setting import settings
from app.core import dependencies, permission_cache, session_store
from app.core.base_schema import AuthSchema
from app.core.database import async_db_session, async_engine
from app.core.security import decode_access_token
from app.utils import ip_local_util
from app.utils.ip_local_util import IpLocalUtil


def _login(
    client: TestClient,
    username: str = "admin",
    password: str = "admin123",
    *,
    headers: dict[str, str] | None = None,
    remember: bool | None = None,
):
    form_data: dict[str, str] = {"username": username, "password": password}
    if remember is not None:
        form_data["remember"] = "true" if remember else "false"
    return client.post(
        "/system/auth/login",
        data=form_data,
        headers=headers or {},
    )


def test_permission_cache_hit_and_invalidation(test_client: TestClient) -> None:
    admin_headers = {"Authorization": f"Bearer {_login(test_client).json()['data']['access_token']}"}
    user_id, role_id, username, password = create_user_with_permissions(
        test_client,
        admin_headers,
        permissions=["module_system:online:query"],
        prefix="opt",
    )
    user_access = _login(test_client, username, password).json()["data"]["access_token"]
    user_headers = {"Authorization": f"Bearer {user_access}"}

    # 首次请求未命中缓存，查询并写入 Redis 权限缓存
    _mock_redis_store.pop(f"{permission_cache._PREFIX}{user_id}", None)
    original_loader = dependencies._load_authenticated_user
    load_flags: list[bool] = []

    async def spy_loader(uid: int, db=None, *, load_menus: bool = True):
        if uid == user_id:
            load_flags.append(load_menus)
        return await original_loader(uid, db=db, load_menus=load_menus)

    with patch.object(dependencies, "_load_authenticated_user", side_effect=spy_loader):
        executed_sql: list[str] = []

        def _capture_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
            executed_sql.append(statement)

        event.listen(async_engine.sync_engine, "before_cursor_execute", _capture_sql)
        try:
            assert test_client.get("/system/online/list", headers=user_headers).status_code == 200
            first_menu_sql = [s for s in executed_sql if "platform_menu" in s]
            assert first_menu_sql

            executed_sql.clear()
            assert test_client.get("/system/online/list", headers=user_headers).status_code == 200
            second_menu_sql = [s for s in executed_sql if "platform_menu" in s]
            # 命中权限缓存后，绝不再查询 platform_menu
            assert second_menu_sql == []
            assert load_flags == [True, False]
        finally:
            event.remove(async_engine.sync_engine, "before_cursor_execute", _capture_sql)

        # 角色权限变更后主动失效全部权限缓存，下一次请求重新查库并生效新权限
        assert (
            test_client.put(
                "/system/role/permission",
                headers=admin_headers,
                json={"role_ids": [role_id], "menu_ids": [], "data_scope": 1},
            ).status_code
            == 200
        )
        assert f"{permission_cache._PREFIX}{user_id}" not in _mock_redis_store
        assert test_client.get("/system/online/list", headers=user_headers).status_code == 403
        assert load_flags == [True, False, True]

        failed_clear = AsyncMock(side_effect=RuntimeError("redis unavailable"))
        with (
            patch("app.api.v1.module_system.role.service.clear_permission_cache", failed_clear),
            pytest.raises(BaseException, match="redis unavailable"),
        ):
            test_client.put(
                "/system/role/permission",
                headers=admin_headers,
                json={"role_ids": [role_id], "menu_ids": [], "data_scope": 1},
            )
        failed_clear.assert_awaited_once()


@pytest.mark.asyncio
async def test_ip_local_util_offline_and_fallback(monkeypatch, tmp_path) -> None:
    ip_local_util._reset_searcher()
    assert IpLocalUtil.is_valid_ip("8.8.8.8") is True
    assert IpLocalUtil.is_valid_ip("2001:4860:4860::8888") is True
    assert IpLocalUtil.is_valid_ip("testclient") is False
    assert IpLocalUtil.is_private_ip("127.0.0.1") is True
    assert IpLocalUtil.is_private_ip("192.168.1.10") is True
    assert IpLocalUtil.is_private_ip("8.8.8.8") is False
    assert ip_local_util._format_region("中国|广东省|深圳市|电信|CN") == "广东省 深圳市 电信"
    assert (
        ip_local_util._format_region("United States|California|0|Google LLC|US")
        == "United States California Google LLC"
    )

    # 离线库文件缺失时安全降级为「未知」
    monkeypatch.setattr(settings, "IP_LOCATION_ENABLE", True)
    monkeypatch.setattr(settings, "IP2REGION_DB_PATH", str(tmp_path / "missing.xdb"))
    ip_local_util._reset_searcher()
    assert await IpLocalUtil.resolve_location_for_log("8.8.8.8") == "未知"
    assert await IpLocalUtil.resolve_location_for_log("127.0.0.1") == "内网IP"

    # 关闭归属地查询时返回固定提示
    monkeypatch.setattr(settings, "IP_LOCATION_ENABLE", False)
    assert await IpLocalUtil.resolve_location_for_log("8.8.8.8") == "未解析(已关闭归属地查询)"

    # 存在模拟 searcher 时离线格式化返回结果
    monkeypatch.setattr(settings, "IP_LOCATION_ENABLE", True)
    monkeypatch.setattr(
        ip_local_util, "_get_searcher", lambda: SimpleNamespace(search=lambda _ip: "中国|浙江省|杭州市|阿里云|CN")
    )
    assert await IpLocalUtil.get_ip_location("1.2.3.4") == "浙江省 杭州市 阿里云"
    ip_local_util._reset_searcher()


def test_web_httponly_cookie_login_refresh_and_logout(test_client: TestClient) -> None:
    login_resp = _login(test_client, headers={"X-Auth-Client": "web"})
    assert login_resp.status_code == 200, login_resp.text
    data = login_resp.json()["data"]
    assert data["access_token"]
    # Web 客户端响应体不回传明文 refresh_token，只写入 HttpOnly Cookie
    assert data["refresh_token"] == ""
    cookie_val = login_resp.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert cookie_val
    set_cookie_header = login_resp.headers.get("set-cookie", "")
    assert "HttpOnly" in set_cookie_header

    # 不传 body，仅靠 HttpOnly Cookie 即可刷新并轮换
    test_client.cookies.set(settings.REFRESH_COOKIE_NAME, cookie_val)
    refresh_resp = test_client.post(
        "/system/auth/token/refresh",
        headers={"X-Auth-Client": "web"},
        json={},
    )
    assert refresh_resp.status_code == 200, refresh_resp.text
    refresh_data = refresh_resp.json()["data"]
    assert refresh_data["access_token"]
    assert refresh_data["refresh_token"] == ""
    new_cookie_val = refresh_resp.cookies.get(settings.REFRESH_COOKIE_NAME)
    assert new_cookie_val and new_cookie_val != cookie_val

    # 登出清除 Cookie
    logout_resp = test_client.post(
        "/system/auth/logout",
        headers={"Authorization": f"Bearer {refresh_data['access_token']}"},
    )
    assert logout_resp.status_code == 200
    assert f'{settings.REFRESH_COOKIE_NAME}=""' in logout_resp.headers.get(
        "set-cookie", ""
    ) or "Max-Age=0" in logout_resp.headers.get("set-cookie", "")
    test_client.cookies.clear()

    # remember=False 时下发无 Max-Age 的会话 Cookie，刷新后仍保持会话 Cookie；remember=True 则带 Max-Age
    session_login = _login(test_client, headers={"X-Auth-Client": "web"}, remember=False)
    assert session_login.status_code == 200
    session_cookie_hdr = session_login.headers.get("set-cookie", "")
    assert "HttpOnly" in session_cookie_hdr
    assert "Max-Age=" not in session_cookie_hdr

    test_client.cookies.set(settings.REFRESH_COOKIE_NAME, session_login.cookies.get(settings.REFRESH_COOKIE_NAME) or "")
    session_refresh = test_client.post("/system/auth/token/refresh", headers={"X-Auth-Client": "web"}, json={})
    assert session_refresh.status_code == 200
    assert "Max-Age=" not in session_refresh.headers.get("set-cookie", "")
    test_client.cookies.clear()

    persisted_login = _login(test_client, headers={"X-Auth-Client": "web"}, remember=True)
    assert persisted_login.status_code == 200
    assert "Max-Age=" in persisted_login.headers.get("set-cookie", "")


def test_session_max_lifetime_enforced(test_client: TestClient) -> None:
    login_data = _login(test_client).json()["data"]
    access_token = login_data["access_token"]
    refresh_token = login_data["refresh_token"]
    session_id = decode_access_token(access_token).sub

    session_key = f"{RedisInitKeyConfig.USER_SESSION.key}:{session_id}"
    session_obj = json.loads(_mock_redis_store[session_key])
    session_obj["created_at"] = (
        datetime.now(UTC) - timedelta(seconds=settings.SESSION_MAX_LIFETIME_SECONDS + 60)
    ).isoformat()
    _mock_redis_store[session_key] = json.dumps(session_obj)

    assert (
        test_client.get("/system/user/current/info", headers={"Authorization": f"Bearer {access_token}"}).status_code
        == 401
    )
    # 即使拿 refresh_token 也无法继续续期
    login_data_2 = _login(test_client).json()["data"]
    sid_2 = decode_access_token(login_data_2["access_token"]).sub
    skey_2 = f"{RedisInitKeyConfig.USER_SESSION.key}:{sid_2}"
    obj_2 = json.loads(_mock_redis_store[skey_2])
    obj_2["created_at"] = (
        datetime.now(UTC) - timedelta(seconds=settings.SESSION_MAX_LIFETIME_SECONDS + 60)
    ).isoformat()
    _mock_redis_store[skey_2] = json.dumps(obj_2)
    refresh_resp = test_client.post("/system/auth/token/refresh", json={"refresh_token": login_data_2["refresh_token"]})
    assert refresh_resp.status_code == 401
    assert refresh_token


def test_user_disable_password_reset_and_self_device_revoke(test_client: TestClient) -> None:
    admin_headers = {"Authorization": f"Bearer {_login(test_client).json()['data']['access_token']}"}
    user_id, _, username, password = create_user_with_permissions(
        test_client,
        admin_headers,
        permissions=[],
        prefix="opt",
    )

    # 普通用户登录两个设备
    tok_a = _login(test_client, username, password).json()["data"]["access_token"]
    tok_b = _login(test_client, username, password).json()["data"]["access_token"]
    sid_a = decode_access_token(tok_a).sub
    sid_b = decode_access_token(tok_b).sub
    headers_a = {"Authorization": f"Bearer {tok_a}"}
    headers_b = {"Authorization": f"Bearer {tok_b}"}

    # 设备 A 只能下线自己的设备 B，不能下线管理员会话
    admin_sid = decode_access_token(admin_headers["Authorization"].split(" ")[1]).sub
    assert (
        test_client.request(
            "DELETE", "/system/online/current", headers=headers_a, json={"session_id": admin_sid}
        ).status_code
        == 404
    )
    assert (
        test_client.request(
            "DELETE", "/system/online/current", headers=headers_a, json={"session_id": sid_b}
        ).status_code
        == 200
    )
    assert test_client.get("/system/user/current/info", headers=headers_b).status_code == 401

    # 停用用户会立即清理其全部在线会话
    other_key = f"{RedisInitKeyConfig.USER_SESSION.key}:other-user-session"
    _mock_redis_store[other_key] = json.dumps({"user_id": user_id + 1000, "session_id": "other-user-session"})
    scanned: list[str] = []
    original_scan = session_store.scan_session_keys

    async def tracking_scan(redis):
        scanned.append("scan")
        return await original_scan(redis)

    with patch.object(session_store, "scan_session_keys", side_effect=tracking_scan):
        assert (
            test_client.patch(
                "/system/user/status/batch", headers=admin_headers, json={"ids": [user_id], "status": 1}
            ).status_code
            == 200
        )
    assert scanned == []
    assert test_client.get("/system/user/current/info", headers=headers_a).status_code == 401
    assert f"{RedisInitKeyConfig.USER_SESSION.key}:{sid_a}" not in _mock_redis_store
    assert other_key in _mock_redis_store


def test_unloaded_audit_relations_do_not_trigger_sql_or_noload() -> None:
    role = RoleModel(id=10, name="只读角色", code="readonly_test", order=1, status=0, data_scope=1, is_deleted=False)
    out = RoleOutSchema.model_validate(role)
    assert out.created_by is None
    assert out.updated_by is None
    assert out.deleted_by is None


@pytest.mark.asyncio
async def test_after_commit_callback_failure_does_not_skip_later_callbacks() -> None:
    called: list[str] = []

    async def failing_callback() -> None:
        called.append("failed")
        raise RuntimeError("cache backend unavailable")

    async def succeeding_callback() -> None:
        called.append("succeeded")

    with (
        patch.object(dependencies.logger, "exception") as log_exception,
        pytest.raises(RuntimeError, match="cache backend unavailable"),
    ):
        await dependencies._run_after_commit_callbacks([failing_callback, succeeding_callback])

    assert called == ["failed", "succeeded"]
    log_exception.assert_called_once_with("事务提交后回调执行失败")


@pytest.mark.asyncio
async def test_rollback_does_not_revoke_redis_session_and_stale_clear_count_is_accurate(
    test_client: TestClient,
) -> None:
    admin_access = _login(test_client).json()["data"]["access_token"]
    admin_sid = decode_access_token(admin_access).sub
    admin_headers = {"Authorization": f"Bearer {admin_access}"}

    # 模拟写请求异常回滚：db_getter 丢弃已注册的 after-commit 回调，不误删 Redis 会话
    async with async_db_session() as db:
        db.info["_managed_by_db_getter"] = True
        await dependencies.schedule_after_commit(
            db,
            lambda: session_store.delete_session_keys(test_client.app.state.redis, admin_sid),
        )
        db.info.pop("_after_commit", None)
        await db.rollback()
    assert f"{RedisInitKeyConfig.USER_SESSION.key}:{admin_sid}" in _mock_redis_store

    # 个人中心下线当前设备会清除 Refresh Cookie
    self_revoke = test_client.request(
        "DELETE",
        "/system/online/current",
        headers=admin_headers,
        json={"session_id": admin_sid},
    )
    assert self_revoke.status_code == 200
    assert "Max-Age=0" in self_revoke.headers.get(
        "set-cookie", ""
    ) or f'{settings.REFRESH_COOKIE_NAME}=""' in self_revoke.headers.get("set-cookie", "")

    # 存在已过期索引条目时，clear_online 不将其计入 cleared_count
    fresh_access = _login(test_client).json()["data"]["access_token"]
    fresh_headers = {"Authorization": f"Bearer {fresh_access}"}
    # 先清掉其他测试残留，只保留当前会话与一条已过期的孤立索引
    assert test_client.delete("/system/online/clear", headers=fresh_headers).status_code == 200
    _mock_redis_sets.setdefault(RedisInitKeyConfig.ONLINE_SESSIONS.key, set()).add("stale-expired-sid")
    cleared = test_client.delete("/system/online/clear", headers=fresh_headers)
    assert cleared.status_code == 200
    assert cleared.json()["data"]["cleared_count"] == 0
    assert "stale-expired-sid" not in _mock_redis_sets.get(RedisInitKeyConfig.ONLINE_SESSIONS.key, set())


@pytest.mark.asyncio
async def test_batch_import_update_invalidates_cache_and_revokes_disabled_user(test_client: TestClient) -> None:
    from openpyxl import Workbook

    admin_headers = {"Authorization": f"Bearer {_login(test_client).json()['data']['access_token']}"}
    user_id, _, username, password = create_user_with_permissions(
        test_client,
        admin_headers,
        permissions=["module_system:online:query"],
        prefix="opt",
    )
    user_access = _login(test_client, username, password).json()["data"]["access_token"]
    user_headers = {"Authorization": f"Bearer {user_access}"}
    assert test_client.get("/system/online/list", headers=user_headers).status_code == 200
    assert f"{permission_cache._PREFIX}{user_id}" in _mock_redis_store

    wb = Workbook()
    ws = wb.active
    ws.append(["账号", "昵称", "邮箱", "手机号", "性别", "状态"])
    ws.append([username, "导入停用", "", "", "未知", "停用"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    upload = UploadFile(filename="users.xlsx", file=buf)

    async with async_db_session() as db:
        from sqlalchemy import select

        from app.api.v1.module_system.user.model import UserModel

        admin_user = (await db.execute(select(UserModel).where(UserModel.username == "admin"))).scalar_one()
        auth = AuthSchema(db=db, redis=test_client.app.state.redis, check_data_scope=False)
        auth.user = admin_user
        result = await UserService(auth).batch_import(upload, update_support=True)
        await db.commit()
        assert result["success_count"] == 1

    assert f"{permission_cache._PREFIX}{user_id}" not in _mock_redis_store
    assert test_client.get("/system/user/current/info", headers=user_headers).status_code == 401


@pytest.mark.asyncio
async def test_web_oauth_and_auto_login_preserve_remembered_cookie_on_refresh(test_client: TestClient) -> None:
    admin_headers = {"Authorization": f"Bearer {_login(test_client).json()['data']['access_token']}"}
    user_id, _, _, _ = create_user_with_permissions(
        test_client,
        admin_headers,
        permissions=[],
        prefix="oauth_rem",
    )
    github_login = f"gh_rem_{user_id}"
    async with async_db_session() as db:
        await db.execute(update(UserModel).where(UserModel.id == user_id).values(github_login=github_login))
        await db.commit()

    # 1. OAuth 回调签发 ticket，再由 Web 客户端兑换，会话需记录 remember=True，刷新后仍保留 Max-Age
    state = "oauth-state-remember"
    _mock_redis_store[f"{oauth_service.STATE_PREFIX}{state}"] = json.dumps(
        {"provider": "github", "frontend_redirect": settings.OAUTH_FRONTEND_FALLBACK}
    )
    with (
        patch.object(oauth_service, "_require_credentials", return_value=("cid", "csec")),
        patch.object(oauth_service, "exchange_github_token", new=AsyncMock(return_value="gh-access")),
        patch.object(
            oauth_service, "fetch_github_profile", new=AsyncMock(return_value=(github_login, "GH User", None))
        ),
    ):
        callback_resp = test_client.get(
            "/system/auth/oauth/github/callback",
            params={"code": "gh-code", "state": state},
            follow_redirects=False,
        )
    assert callback_resp.status_code == 302
    location = urlparse(callback_resp.headers["location"])
    assert location.fragment.startswith("/login?")
    ticket = parse_qs(urlparse(location.fragment).query)["oauth_ticket"][0]

    exchange_resp = test_client.post(
        "/system/auth/oauth/exchange",
        headers={"X-Auth-Client": "web"},
        json={"ticket": ticket},
    )
    assert exchange_resp.status_code == 200, exchange_resp.text
    exchange_data = exchange_resp.json()["data"]
    assert exchange_data["access_token"]
    assert exchange_data["refresh_token"] == ""
    assert "Max-Age=" in exchange_resp.headers.get("set-cookie", "")
    oauth_sid = decode_access_token(exchange_data["access_token"]).sub
    assert json.loads(_mock_redis_store[f"{RedisInitKeyConfig.USER_SESSION.key}:{oauth_sid}"])["remember"] is True

    oauth_refresh = test_client.post("/system/auth/token/refresh", headers={"X-Auth-Client": "web"})
    assert oauth_refresh.status_code == 200, oauth_refresh.text
    assert oauth_refresh.json()["data"]["refresh_token"] == ""
    assert "Max-Age=" in oauth_refresh.headers.get("set-cookie", "")

    # 2. 免登录同样记录 remember=True，刷新后 Cookie 不被降级
    token_resp = test_client.post("/system/auth/auto-login/token", headers=admin_headers, params={"user_id": user_id})
    assert token_resp.status_code == 200, token_resp.text
    auto_token = token_resp.json()["data"]["token"]

    auto_login_resp = test_client.post(
        "/system/auth/auto-login",
        headers={"X-Auth-Client": "web"},
        params={"token": auto_token},
    )
    assert auto_login_resp.status_code == 200, auto_login_resp.text
    auto_data = auto_login_resp.json()["data"]
    assert auto_data["refresh_token"] == ""
    assert "Max-Age=" in auto_login_resp.headers.get("set-cookie", "")
    auto_sid = decode_access_token(auto_data["access_token"]).sub
    assert json.loads(_mock_redis_store[f"{RedisInitKeyConfig.USER_SESSION.key}:{auto_sid}"])["remember"] is True

    auto_refresh = test_client.post("/system/auth/token/refresh", headers={"X-Auth-Client": "web"})
    assert auto_refresh.status_code == 200, auto_refresh.text
    assert auto_refresh.json()["data"]["refresh_token"] == ""
    assert "Max-Age=" in auto_refresh.headers.get("set-cookie", "")
