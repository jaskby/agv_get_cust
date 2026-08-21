from __future__ import annotations

import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lead_agent.auth import PasswordHasher
from lead_agent.models import Company
from lead_agent.web.app import create_app
from lead_agent.web.config import WebSettings
from scripts.backup_sqlite import create_backup
from scripts.restore_sqlite import restore_backup


def _csrf(client: TestClient) -> str:
    response = client.get("/login")
    assert response.status_code == 200
    return response.text.split('name="csrf_token" value="')[1].split('"')[0]


def _login(client: TestClient, username: str, password: str):
    return client.post(
        "/login",
        data={
            "username": username,
            "password": password,
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )


def test_online_backup_restores_login_and_customer_query_workflow(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source_database = tmp_path / "source.sqlite3"
    restored_database = tmp_path / "restored.sqlite3"
    session_secret = secrets.token_urlsafe(48)
    bootstrap_password = secrets.token_urlsafe(24)
    admin_password = secrets.token_urlsafe(24)
    sales_password = secrets.token_urlsafe(24)
    source_settings = WebSettings(
        db_path=source_database,
        session_secret=session_secret,
        secure_cookies=False,
        bootstrap_admin_username="admin-recovery-test",
        bootstrap_admin_password=bootstrap_password,
    )

    with TestClient(create_app(source_settings)) as source_client:
        repository = source_client.app.state.repository
        hasher = PasswordHasher()
        admin = repository.get_user_by_username("admin-recovery-test")
        assert admin is not None
        repository.set_password_hash(
            int(admin["id"]),
            hasher.hash(admin_password),
            must_change_password=False,
        )
        repository.create_user(
            "sales-recovery-test",
            "恢复验收销售",
            hasher.hash(sales_password),
            "sales",
            enabled=True,
            must_change_password=False,
        )
        company_id = repository.upsert_company(
            Company(
                name="恢复验收企业",
                canonical_url="https://recovery-acceptance.example",
                region="华东",
                description="恢复后必须可查询",
            )
        )

    backup = create_backup(
        source_database,
        tmp_path / "backups",
        retain=14,
        now_name="20260821T120000Z",
    )
    assert backup.exists()
    restore_backup(backup, restored_database)

    restored_settings = WebSettings(
        db_path=restored_database,
        session_secret=session_secret,
        secure_cookies=False,
        bootstrap_admin_username="admin-recovery-test",
        bootstrap_admin_password=bootstrap_password,
    )
    with TestClient(create_app(restored_settings)) as restored_client:
        assert restored_client.app.state.repository.path == restored_database
        admin_login = _login(restored_client, "admin-recovery-test", admin_password)
        assert admin_login.status_code == 303
        assert admin_login.headers["location"] == "/app"
        restored_client.cookies.clear()
        sales_login = _login(restored_client, "sales-recovery-test", sales_password)
        assert sales_login.status_code == 303
        assert sales_login.headers["location"] == "/app"

        query_response = restored_client.get(
            "/companies/search",
            params={"q": "华东"},
            headers={"HX-Request": "true"},
        )
        detail_response = restored_client.get(f"/companies/{company_id}")

    captured_output = capsys.readouterr()
    observable_output = captured_output.out + captured_output.err + caplog.text
    for sensitive_value in (
        session_secret,
        bootstrap_password,
        admin_password,
        sales_password,
    ):
        if sensitive_value in observable_output:
            pytest.fail("recovery workflow exposed generated credentials")

    assert query_response.status_code == 200
    assert "恢复验收企业" in query_response.text
    assert detail_response.status_code == 200
    assert "https://recovery-acceptance.example" in detail_response.text
