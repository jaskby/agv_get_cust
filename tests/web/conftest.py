import pytest
from fastapi.testclient import TestClient

from lead_agent.auth import PasswordHasher
from lead_agent.models import Company
from lead_agent.web.app import create_app
from lead_agent.web.config import WebSettings


TEST_ADMIN_PASSWORD = "AdminPassword!1"
TEST_SALES_PASSWORD = "SalesPassword!1"


def _csrf(client: TestClient, path: str = "/login") -> str:
    page = client.get(path)
    assert page.status_code == 200
    return page.text.split('name="csrf_token" value="')[1].split('"')[0]


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post(
        "/login",
        data={"username": username, "password": password, "csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert response.status_code == 303


@pytest.fixture
def web_settings(tmp_path):
    return WebSettings(
        db_path=tmp_path / "web.sqlite3",
        session_secret="test-session-secret-with-32-characters",
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password=TEST_ADMIN_PASSWORD,
    )


@pytest.fixture
def web_client(web_settings):
    with TestClient(create_app(web_settings)) as client:
        yield client


@pytest.fixture
def sales_credentials(web_client):
    repo = web_client.app.state.repository
    if repo.get_user_by_username("sales") is None:
        repo.create_user(
            "sales",
            "小林",
            PasswordHasher().hash(TEST_SALES_PASSWORD),
            "sales",
            True,
            False,
        )
    return {"username": "sales", "password": TEST_SALES_PASSWORD}


@pytest.fixture
def authenticated_sales_client(web_settings):
    with TestClient(create_app(web_settings)) as client:
        repo = client.app.state.repository
        if repo.get_user_by_username("sales") is None:
            repo.create_user(
                "sales",
                "小林",
                PasswordHasher().hash(TEST_SALES_PASSWORD),
                "sales",
                True,
                False,
            )
        _login(client, "sales", TEST_SALES_PASSWORD)
        yield client


@pytest.fixture
def authenticated_admin_client(web_client):
    _login(web_client, "admin", TEST_ADMIN_PASSWORD)
    token = _csrf(web_client, "/account/password")
    changed = web_client.post(
        "/account/password",
        data={
            "current_password": TEST_ADMIN_PASSWORD,
            "new_password": "ChangedAdminPassword!2",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert changed.status_code == 303
    return web_client


@pytest.fixture
def must_change_password_client(web_client):
    repo = web_client.app.state.repository
    repo.create_user(
        "temporary", "临时销售", PasswordHasher().hash(TEST_SALES_PASSWORD), "sales", True, True,
    )
    _login(web_client, "temporary", TEST_SALES_PASSWORD)
    return web_client


@pytest.fixture
def sales_user_id(web_client):
    repo = web_client.app.state.repository
    user = repo.get_user_by_username("sales")
    if user is None:
        return repo.create_user(
            "sales", "小林", PasswordHasher().hash(TEST_SALES_PASSWORD), "sales", True, False,
        )
    return int(user["id"])


@pytest.fixture
def blocked_company_id(authenticated_sales_client):
    repo = authenticated_sales_client.app.state.repository
    company_id = repo.upsert_company(
        Company(name="禁止联系企业", canonical_url="https://blocked.example", public_phone="021-12345678")
    )
    repo.set_contact_blocked(company_id, True)
    return company_id


@pytest.fixture
def callable_company_id(authenticated_sales_client):
    repo = authenticated_sales_client.app.state.repository
    return repo.upsert_company(
        Company(name="可联系企业", canonical_url="https://callable.example", public_phone="021-12345678")
    )


@pytest.fixture
def seeded_duplicate_ids(authenticated_admin_client):
    repo = authenticated_admin_client.app.state.repository
    first = repo.upsert_company(
        Company(name="同名智能装备有限公司", canonical_url="https://first.example", address="苏州工业园区")
    )
    second = repo.upsert_company(
        Company(name="同名智能装备有限公司", canonical_url="https://second.example", address="苏州高新区")
    )
    return first, second
