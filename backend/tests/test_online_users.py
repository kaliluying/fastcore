import json
from uuid import uuid4

from conftest import _mock_redis_sets, _mock_redis_store, create_user_with_permissions
from fastapi.testclient import TestClient

from app.common.enums import RedisInitKeyConfig
from app.core.security import decode_access_token


def _login(
    client: TestClient,
    username: str = "admin",
    password: str = "admin123",
    *,
    user_agent: str = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
) -> tuple[str, str, str]:
    resp = client.post(
        "/system/auth/login",
        data={"username": username, "password": password},
        headers={"User-Agent": user_agent},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()["data"]
    access_token = payload["access_token"]
    refresh_token = payload["refresh_token"]
    session_id = decode_access_token(access_token).sub
    return access_token, refresh_token, session_id


def test_online_list_fields_filters_and_pagination(test_client: TestClient) -> None:
    access_1, _, sid_1 = _login(
        test_client,
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) Firefox/128.0",
    )
    _, _, sid_2 = _login(
        test_client,
        user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Chrome/126.0.0.0",
    )
    headers_1 = {"Authorization": f"Bearer {access_1}"}

    resp = test_client.get("/system/online/list", headers=headers_1, params={"page_no": 1, "page_size": 100})
    assert resp.status_code == 200, resp.text
    page_data = resp.json()["data"]
    items = page_data["items"]
    assert page_data["total"] >= 2

    by_sid = {item["session_id"]: item for item in items}
    assert sid_1 in by_sid
    assert sid_2 in by_sid
    assert by_sid[sid_1]["is_current"] is True
    assert by_sid[sid_2]["is_current"] is False
    assert by_sid[sid_1]["user_name"] == "admin"
    assert by_sid[sid_1]["os"]
    assert by_sid[sid_1]["browser"]
    assert by_sid[sid_1]["ipaddr"] is not None
    assert "credential_fingerprint" not in by_sid[sid_1]

    # 筛选与分页
    filtered = test_client.get("/system/online/list", headers=headers_1, params={"name": "admin", "page_size": 1})
    assert filtered.status_code == 200
    assert len(filtered.json()["data"]["items"]) == 1
    assert filtered.json()["data"]["has_next"] is True

    empty = test_client.get("/system/online/list", headers=headers_1, params={"ipaddr": "255.255.255.254"})
    assert empty.status_code == 200
    assert empty.json()["data"]["items"] == []
    assert empty.json()["data"]["total"] == 0


def test_online_overview_and_current_sessions(test_client: TestClient) -> None:
    access, _, sid = _login(test_client)
    headers = {"Authorization": f"Bearer {access}"}

    overview_resp = test_client.get("/system/online/overview", headers=headers)
    assert overview_resp.status_code == 200, overview_resp.text
    overview = overview_resp.json()["data"]
    assert overview["online_sessions"] >= 1
    assert overview["online_users"] >= 1
    assert overview["today_login_count"] >= 1
    assert overview["today_unique_users"] >= 1
    assert overview["today_failed_count"] >= 0

    current_resp = test_client.get("/system/online/current", headers=headers)
    assert current_resp.status_code == 200, current_resp.text
    sessions = current_resp.json()["data"]
    assert any(item["session_id"] == sid and item["is_current"] is True for item in sessions)
    assert all("credential_fingerprint" not in item for item in sessions)


def test_force_logout_single_and_logout_cleanup(test_client: TestClient) -> None:
    admin_access, _, _ = _login(test_client)
    admin_headers = {"Authorization": f"Bearer {admin_access}"}

    target_access, target_refresh, target_sid = _login(test_client)
    target_headers = {"Authorization": f"Bearer {target_access}"}

    # 强制下线目标会话
    del_resp = test_client.request(
        "DELETE",
        "/system/online/delete",
        headers=admin_headers,
        json={"session_id": target_sid},
    )
    assert del_resp.status_code == 200, del_resp.text

    # 被强退的 access_token 与 refresh_token 均失效
    assert test_client.get("/system/user/current/info", headers=target_headers).status_code == 401
    refresh_resp = test_client.post(
        "/system/auth/token/refresh",
        json={"refresh_token": target_refresh},
    )
    assert refresh_resp.status_code != 200
    assert "会话已过期" in refresh_resp.text

    # 再次强退不存在会话返回 404
    missing_resp = test_client.request(
        "DELETE",
        "/system/online/delete",
        headers=admin_headers,
        json={"session_id": target_sid},
    )
    assert missing_resp.status_code == 404

    # 主动退出登录也会从在线列表清理
    self_access, _, self_sid = _login(test_client)
    self_headers = {"Authorization": f"Bearer {self_access}"}
    assert test_client.post("/system/auth/logout", headers=self_headers).status_code == 200
    after_logout = test_client.get("/system/online/list", headers=admin_headers, params={"page_size": 100})
    assert all(item["session_id"] != self_sid for item in after_logout.json()["data"]["items"])


def test_clear_online_exclude_current_and_full_clear(test_client: TestClient) -> None:
    admin_access, _, admin_sid = _login(test_client)
    admin_headers = {"Authorization": f"Bearer {admin_access}"}
    other_access, _, other_sid = _login(test_client)
    other_headers = {"Authorization": f"Bearer {other_access}"}

    # 默认 exclude_current=True：强退其他会话但保留当前管理员
    clear_others = test_client.delete("/system/online/clear", headers=admin_headers)
    assert clear_others.status_code == 200, clear_others.text
    assert clear_others.json()["data"]["cleared_count"] >= 1
    assert test_client.get("/system/user/current/info", headers=other_headers).status_code == 401
    assert test_client.get("/system/user/current/info", headers=admin_headers).status_code == 200

    listed = test_client.get("/system/online/list", headers=admin_headers, params={"page_size": 100})
    sids = [item["session_id"] for item in listed.json()["data"]["items"]]
    assert admin_sid in sids
    assert other_sid not in sids

    # 快照后测试 exclude_current=False 全部强退
    store_backup = dict(_mock_redis_store)
    sets_backup = {k: set(v) for k, v in _mock_redis_sets.items()}
    try:
        clear_all = test_client.delete("/system/online/clear", headers=admin_headers, params={"exclude_current": False})
        assert clear_all.status_code == 200, clear_all.text
        assert clear_all.json()["data"]["cleared_count"] >= 1
        assert test_client.get("/system/user/current/info", headers=admin_headers).status_code == 401
    finally:
        _mock_redis_store.clear()
        _mock_redis_store.update(store_backup)
        _mock_redis_sets.clear()
        _mock_redis_sets.update(sets_backup)


def test_online_index_rebuild_and_corrupt_session_cleanup(test_client: TestClient) -> None:
    admin_access, _, admin_sid = _login(test_client)
    admin_headers = {"Authorization": f"Bearer {admin_access}"}

    # 模拟索引被清空且存在损坏 JSON 会话
    corrupt_sid = "corrupt-session-test"
    _mock_redis_store[f"{RedisInitKeyConfig.USER_SESSION.key}:{corrupt_sid}"] = "{bad-json"
    _mock_redis_store[f"{RedisInitKeyConfig.ACCESS_TOKEN.key}:{corrupt_sid}"] = "tok"
    _mock_redis_sets.pop(RedisInitKeyConfig.ONLINE_SESSIONS.key, None)
    _mock_redis_store.pop(f"{RedisInitKeyConfig.ONLINE_SESSIONS.key}:ready", None)

    resp = test_client.get("/system/online/list", headers=admin_headers, params={"page_size": 100})
    assert resp.status_code == 200, resp.text
    sids = [item["session_id"] for item in resp.json()["data"]["items"]]
    assert admin_sid in sids
    assert corrupt_sid not in sids
    assert not any(corrupt_sid in str(k) for k in _mock_redis_store)
    assert admin_sid in _mock_redis_sets.get(RedisInitKeyConfig.ONLINE_SESSIONS.key, set())


def test_password_change_revokes_sessions_when_user_index_is_missing(test_client: TestClient) -> None:
    admin_access, _, _ = _login(test_client)
    admin_headers = {"Authorization": f"Bearer {admin_access}"}
    username = f"index_gap_{uuid4().hex[:8]}"
    password = "Index123"
    created = test_client.post(
        "/system/user/create",
        headers=admin_headers,
        json={"username": username, "name": "索引缺失账号", "password": password, "status": 0},
    )
    assert created.status_code == 200, created.text
    user_id = created.json()["data"]["id"]
    first_access, _, first_sid = _login(test_client, username=username, password=password)
    second_access, _, second_sid = _login(test_client, username=username, password=password)

    # 索引重建只回写全局集合，用户集合可能已缺失；改密仍必须踢掉全部会话。
    user_index = _mock_redis_sets.get(f"{RedisInitKeyConfig.ONLINE_SESSIONS.key}:user:{user_id}", set())
    user_index.discard(first_sid)
    user_index.discard(second_sid)
    changed = test_client.put(
        "/system/user/password/change",
        headers={"Authorization": f"Bearer {first_access}"},
        json={"old_password": password, "new_password": "Changed123"},
    )
    assert changed.status_code == 200, changed.text
    for access in (first_access, second_access):
        assert (
            test_client.get("/system/user/current/info", headers={"Authorization": f"Bearer {access}"}).status_code
            == 401
        )
    # 会话键也要清掉，避免索引缺失时在线列表残留已失效会话。
    for sid in (first_sid, second_sid):
        assert not any(sid in str(key) for key in _mock_redis_store)


def test_online_rbac_permissions(test_client: TestClient) -> None:
    admin_access, _, _ = _login(test_client)
    admin_headers = {"Authorization": f"Bearer {admin_access}"}

    # 无任何在线用户权限的用户
    _, _, plain_user, plain_pwd = create_user_with_permissions(
        test_client,
        admin_headers,
        permissions=[],
        prefix="online",
    )
    plain_access, _, plain_sid = _login(test_client, plain_user, plain_pwd)
    plain_headers = {"Authorization": f"Bearer {plain_access}"}

    assert test_client.get("/system/online/list", headers=plain_headers).status_code == 403
    assert test_client.get("/system/online/overview", headers=plain_headers).status_code == 403
    assert test_client.get("/system/online/login-records", headers=plain_headers).status_code == 403
    assert (
        test_client.request(
            "DELETE", "/system/online/delete", headers=plain_headers, json={"session_id": plain_sid}
        ).status_code
        == 403
    )
    assert test_client.delete("/system/online/clear", headers=plain_headers).status_code == 403
    # 任意已登录用户可查看自己的在线会话
    current_resp = test_client.get("/system/online/current", headers=plain_headers)
    assert current_resp.status_code == 200
    assert len(current_resp.json()["data"]) == 1
    assert current_resp.json()["data"][0]["session_id"] == plain_sid

    # 仅有查询权限的用户：可查询列表、概览和登录记录，不能强退
    _, _, reader_user, reader_pwd = create_user_with_permissions(
        test_client,
        admin_headers,
        permissions=["module_system:online:query"],
        prefix="online",
    )
    reader_access, _, reader_sid = _login(test_client, reader_user, reader_pwd)
    reader_headers = {"Authorization": f"Bearer {reader_access}"}

    assert test_client.get("/system/online/list", headers=reader_headers).status_code == 200
    assert test_client.get("/system/online/overview", headers=reader_headers).status_code == 200
    records_resp = test_client.get(
        "/system/online/login-records",
        headers=reader_headers,
        params={"page_no": 1, "page_size": 10, "username": reader_user},
    )
    assert records_resp.status_code == 200, records_resp.text
    records_data = records_resp.json()["data"]
    assert records_data["total"] >= 1
    assert all(reader_user in item["username"] for item in records_data["items"])
    assert (
        test_client.request(
            "DELETE", "/system/online/delete", headers=reader_headers, json={"session_id": reader_sid}
        ).status_code
        == 403
    )
    assert test_client.delete("/system/online/clear", headers=reader_headers).status_code == 403


def test_online_json_key_encoding_compatibility(test_client: TestClient) -> None:
    # 确认现有会话内容在 Redis 中为合法 JSON
    admin_access, _, admin_sid = _login(test_client)
    raw = _mock_redis_store.get(f"{RedisInitKeyConfig.USER_SESSION.key}:{admin_sid}".encode()) or _mock_redis_store.get(
        f"{RedisInitKeyConfig.USER_SESSION.key}:{admin_sid}"
    )
    assert raw is not None
    decoded = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    assert decoded["session_id"] == admin_sid
    assert "ipaddr" in decoded
    assert "os" in decoded
    assert "browser" in decoded
    assert (
        test_client.get("/system/online/current", headers={"Authorization": f"Bearer {admin_access}"}).status_code
        == 200
    )
