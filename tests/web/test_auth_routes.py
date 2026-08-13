import pytest
import base64
from fastapi.testclient import TestClient
import json

from lead_agent.auth import PasswordHasher
from lead_agent.web.app import create_app

from .conftest import TEST_SALES_PASSWORD, _csrf, _login


def test_login_page_establishes_session_and_has_accessible_form(web_client):
    response = web_client.get("/login")

    assert response.status_code == 200
    assert response.cookies.get("session")
    assert 'name="csrf_token" value="' in response.text
    assert 'autocomplete="username"' in response.text
    assert 'autocomplete="current-password"' in response.text
    assert "用户名" in response.text
    assert "密码" in response.text


def test_sales_login_redirects_to_dashboard(web_client, sales_credentials):
    anonymous_csrf = _csrf(web_client)
    response = web_client.post(
        "/login",
        data={**sales_credentials, "csrf_token": anonymous_csrf},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/app"
    assert _csrf(web_client, "/app") != anonymous_csrf


def test_signed_cookie_holds_random_session_token_not_user_id(
    authenticated_sales_client,
):
    signed_cookie = authenticated_sales_client.cookies.get("session")
    assert signed_cookie
    encoded_payload = signed_cookie.split(".", 1)[0]
    payload = json.loads(
        base64.b64decode(encoded_payload + "=" * (-len(encoded_payload) % 4))
    )

    assert "user_id" not in payload
    assert len(payload["auth_session_token"]) >= 43


@pytest.mark.parametrize("csrf_value", [None, "incorrect-csrf-token"])
def test_login_rejects_missing_or_incorrect_csrf(web_client, sales_credentials, csrf_value):
    data = dict(sales_credentials)
    if csrf_value is not None:
        data["csrf_token"] = csrf_value

    response = web_client.post("/login", data=data)

    assert response.status_code == 403
    assert "页面已过期" in response.text


def test_sales_user_cannot_open_admin_page(authenticated_sales_client):
    response = authenticated_sales_client.get("/admin/users")

    assert response.status_code == 403
    assert "没有管理员权限" in response.text


def test_forced_change_login_redirects_directly_to_password_page(web_client):
    repo = web_client.app.state.repository
    repo.create_user(
        "temporary",
        "临时销售",
        PasswordHasher().hash(TEST_SALES_PASSWORD),
        "sales",
        True,
        True,
    )

    response = web_client.post(
        "/login",
        data={
            "username": "temporary",
            "password": TEST_SALES_PASSWORD,
            "csrf_token": _csrf(web_client),
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/account/password"


def test_user_forced_to_change_temporary_password(must_change_password_client):
    response = must_change_password_client.get("/app", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/account/password"
    assert must_change_password_client.get("/healthz").status_code == 200


def test_logged_in_user_visiting_login_does_not_loop(authenticated_sales_client):
    response = authenticated_sales_client.get("/login", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/app"


def test_logout_requires_csrf_before_clearing_session(authenticated_sales_client):
    rejected = authenticated_sales_client.post(
        "/logout",
        data={"csrf_token": "incorrect-csrf-token"},
        follow_redirects=False,
    )

    assert rejected.status_code == 403
    assert authenticated_sales_client.get("/app").status_code == 200

    response = authenticated_sales_client.post(
        "/logout",
        data={"csrf_token": _csrf(authenticated_sales_client, "/app")},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    protected = authenticated_sales_client.get("/app", follow_redirects=False)
    assert protected.status_code == 303
    assert protected.headers["location"] == "/login"


def test_logout_revokes_a_copied_cookie(authenticated_sales_client):
    copied_cookie = authenticated_sales_client.cookies.get("session")
    assert copied_cookie
    copied_client = TestClient(authenticated_sales_client.app)
    copied_client.cookies.set("session", copied_cookie)
    assert copied_client.get("/app").status_code == 200

    response = authenticated_sales_client.post(
        "/logout",
        data={"csrf_token": _csrf(authenticated_sales_client, "/app")},
        follow_redirects=False,
    )

    assert response.status_code == 303
    copied_response = copied_client.get("/app", follow_redirects=False)
    assert copied_response.status_code == 303
    assert copied_response.headers["location"] == "/login"


def test_logging_out_one_device_does_not_revoke_another(
    authenticated_sales_client, sales_credentials, web_settings
):
    with TestClient(create_app(web_settings)) as second_device:
        _login(second_device, sales_credentials["username"], sales_credentials["password"])
        assert authenticated_sales_client.get("/app").status_code == 200
        assert second_device.get("/app").status_code == 200

        logout = authenticated_sales_client.post(
            "/logout",
            data={"csrf_token": _csrf(authenticated_sales_client, "/app")},
            follow_redirects=False,
        )

        assert logout.status_code == 303
        assert second_device.get("/app").status_code == 200


def test_password_page_requires_login(web_client):
    response = web_client.get("/account/password", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_change_password_validates_current_and_new_password(must_change_password_client):
    repo = must_change_password_client.app.state.repository
    original = repo.get_user_by_username("temporary")
    assert original is not None

    wrong_current = must_change_password_client.post(
        "/account/password",
        data={
            "current_password": "WrongPassword!9",
            "new_password": "ChangedPassword!2",
            "csrf_token": _csrf(must_change_password_client, "/account/password"),
        },
    )
    assert wrong_current.status_code == 400
    assert "当前密码不正确" in wrong_current.text

    too_short = must_change_password_client.post(
        "/account/password",
        data={
            "current_password": TEST_SALES_PASSWORD,
            "new_password": "short",
            "csrf_token": _csrf(must_change_password_client, "/account/password"),
        },
    )
    assert too_short.status_code == 400
    assert "密码至少需要 12 个字符" in too_short.text
    unchanged = repo.get_user_by_username("temporary")
    assert unchanged is not None
    assert unchanged["password_hash"] == original["password_hash"]
    assert unchanged["must_change_password"] == 1


def test_change_password_rejects_bad_csrf_before_updating_hash(must_change_password_client):
    repo = must_change_password_client.app.state.repository
    before = repo.get_user_by_username("temporary")
    assert before is not None

    response = must_change_password_client.post(
        "/account/password",
        data={
            "current_password": TEST_SALES_PASSWORD,
            "new_password": "ChangedPassword!2",
            "csrf_token": "incorrect-csrf-token",
        },
    )

    assert response.status_code == 403
    after = repo.get_user_by_username("temporary")
    assert after is not None
    assert after["password_hash"] == before["password_hash"]
    assert after["must_change_password"] == 1


def test_change_password_rotates_session_and_revokes_all_old_cookies(
    must_change_password_client, web_settings
):
    new_password = "ChangedPassword!2"
    old_cookie = must_change_password_client.cookies.get("session")
    old_csrf = _csrf(must_change_password_client, "/account/password")
    assert old_cookie
    with TestClient(create_app(web_settings)) as second_device:
        _login(second_device, "temporary", TEST_SALES_PASSWORD)
        second_cookie = second_device.cookies.get("session")
        assert second_cookie and second_cookie != old_cookie

        response = must_change_password_client.post(
            "/account/password",
            data={
                "current_password": TEST_SALES_PASSWORD,
                "new_password": new_password,
                "csrf_token": old_csrf,
            },
            follow_redirects=False,
        )

        assert response.status_code == 303
        assert response.headers["location"] == "/app"
        assert must_change_password_client.cookies.get("session") != old_cookie
        assert _csrf(must_change_password_client, "/app") != old_csrf
        assert must_change_password_client.get("/app").status_code == 200
        old_second = second_device.get("/app", follow_redirects=False)
        assert old_second.status_code == 303
        assert old_second.headers["location"] == "/login"

    copied_old_device = TestClient(must_change_password_client.app)
    copied_old_device.cookies.set("session", old_cookie)
    copied_response = copied_old_device.get("/app", follow_redirects=False)
    assert copied_response.status_code == 303
    assert copied_response.headers["location"] == "/login"
    user = must_change_password_client.app.state.repository.get_user_by_username("temporary")
    assert user is not None
    assert user["must_change_password"] == 0
    assert PasswordHasher().verify(user["password_hash"], new_password) is True


def test_authentication_failures_do_not_disclose_account_state(web_client, sales_credentials):
    repo = web_client.app.state.repository
    hasher = PasswordHasher()
    repo.create_user(
        "disabled", "停用账号", hasher.hash(TEST_SALES_PASSWORD), "sales", False, False
    )

    bodies = []
    for username, password in (
        ("missing", TEST_SALES_PASSWORD),
        ("disabled", TEST_SALES_PASSWORD),
        (sales_credentials["username"], "WrongPassword!9"),
    ):
        response = web_client.post(
            "/login",
            data={"username": username, "password": password, "csrf_token": _csrf(web_client)},
        )
        assert response.status_code == 401
        assert "用户名或密码错误" in response.text
        assert "不存在" not in response.text
        assert "已停用" not in response.text
        bodies.append(response.text)
    assert len(bodies) == 3


def test_login_rate_limit_returns_429_even_for_correct_password(web_client, sales_credentials):
    token = _csrf(web_client)
    for _ in range(5):
        response = web_client.post(
            "/login",
            data={
                "username": sales_credentials["username"],
                "password": "WrongPassword!9",
                "csrf_token": token,
            },
        )
        assert response.status_code == 401

    limited = web_client.post(
        "/login",
        data={**sales_credentials, "csrf_token": token},
    )

    assert limited.status_code == 429
    assert "登录尝试过于频繁" in limited.text


def test_disabling_account_invalidates_the_next_request(authenticated_sales_client):
    repo = authenticated_sales_client.app.state.repository
    user = repo.get_user_by_username("sales")
    assert user is not None
    copied_cookie = authenticated_sales_client.cookies.get("session")
    assert copied_cookie
    repo.set_user_enabled(int(user["id"]), False)

    response = authenticated_sales_client.get("/app", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    repo.set_user_enabled(int(user["id"]), True)
    still_logged_out = authenticated_sales_client.get("/app", follow_redirects=False)
    assert still_logged_out.status_code == 303
    assert still_logged_out.headers["location"] == "/login"
    copied_client = TestClient(authenticated_sales_client.app)
    copied_client.cookies.set("session", copied_cookie)
    copied_response = copied_client.get("/app", follow_redirects=False)
    assert copied_response.status_code == 303
    assert copied_response.headers["location"] == "/login"
