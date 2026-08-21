import os
from pathlib import Path
import re
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from lead_agent.auth import PasswordHasher
from lead_agent.repository import LeadRepository
from lead_agent.web.app import create_app
from lead_agent.web.config import WebSettings


def test_health_endpoint_uses_explicit_test_settings(tmp_path):
    settings = WebSettings(
        db_path=tmp_path / "web.sqlite3",
        session_secret="s" * 32,
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password="LocalTestPassword!1",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_existing_admin_database_starts_without_bootstrap_password(tmp_path):
    database_path = tmp_path / "existing.sqlite3"
    initial_settings = WebSettings(
        db_path=database_path,
        session_secret="s" * 32,
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password="LocalTestPassword!1",
    )
    with TestClient(create_app(initial_settings)):
        pass
    restart_settings = WebSettings(
        db_path=database_path,
        session_secret="s" * 32,
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password=None,
    )

    with TestClient(create_app(restart_settings)) as client:
        assert client.get("/healthz").status_code == 200


def test_new_database_requires_bootstrap_password(tmp_path):
    settings = WebSettings(
        db_path=tmp_path / "new.sqlite3",
        session_secret="s" * 32,
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password=None,
    )

    with pytest.raises(ValueError, match="bootstrap administrator password is required"):
        with TestClient(create_app(settings)):
            pass


def test_existing_non_admin_username_cannot_satisfy_bootstrap_lifecycle(tmp_path):
    database_path = tmp_path / "invalid-admin.sqlite3"
    repository = LeadRepository(database_path)
    repository.initialize()
    repository.create_user(
        "admin",
        "同名销售",
        PasswordHasher().hash("LocalTestPassword!1"),
        "sales",
        enabled=True,
        must_change_password=False,
    )
    settings = WebSettings(
        db_path=database_path,
        session_secret="s" * 32,
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password=None,
    )

    with pytest.raises(ValueError, match="configured administrator is not an admin"):
        with TestClient(create_app(settings)):
            pass


def test_production_settings_reject_short_session_secret(monkeypatch):
    monkeypatch.setenv("LEAD_AGENT_DB", "/tmp/leads.sqlite3")
    monkeypatch.setenv("LEAD_AGENT_SESSION_SECRET", "short")
    monkeypatch.setenv("LEAD_AGENT_ADMIN_USER", "admin")
    monkeypatch.setenv("LEAD_AGENT_ADMIN_PASSWORD", "LocalTestPassword!1")
    from lead_agent.web.config import load_settings

    try:
        load_settings()
    except ValueError as exc:
        assert "32" in str(exc)
    else:
        raise AssertionError("short session secret was accepted")


def test_app_module_import_does_not_load_production_settings():
    env = os.environ.copy()
    for name in (
        "LEAD_AGENT_DB",
        "LEAD_AGENT_SESSION_SECRET",
        "LEAD_AGENT_SECURE_COOKIES",
        "LEAD_AGENT_ADMIN_USER",
        "LEAD_AGENT_ADMIN_PASSWORD",
    ):
        env.pop(name, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import importlib; "
                "module = importlib.import_module('lead_agent.web.app'); "
                "assert not hasattr(module, 'app')"
            ),
        ],
        cwd=Path(__file__).parents[2],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_dashboard_uses_local_assets_and_mobile_navigation(
    authenticated_sales_client,
):
    response = authenticated_sales_client.get("/app")

    assert response.status_code == 200
    assert 'src="/static/vendor/htmx.min.js"' in response.text
    assert 'src="/static/js/app.js"' in response.text
    assert 'href="/static/css/app.css"' in response.text
    assert 'class="mobile-nav"' in response.text
    assert "https://cdn" not in response.text


def test_company_result_actions_have_mobile_target_hooks():
    template = (
        Path(__file__).parents[2]
        / "lead_agent/web/templates/partials/company_results.html"
    ).read_text(encoding="utf-8")

    assert 'class="company-name"' in template
    assert 'class="company-card-action"' in template


def test_company_search_replaces_the_results_region_as_one_unit():
    template = (
        Path(__file__).parents[2] / "lead_agent/web/templates/companies.html"
    ).read_text(encoding="utf-8")

    assert 'hx-target="#company-results"' in template
    assert 'hx-swap="outerHTML"' in template


def test_company_detail_marks_dynamic_values_as_breakable():
    template = (
        Path(__file__).parents[2] / "lead_agent/web/templates/company_detail.html"
    ).read_text(encoding="utf-8")

    for value in (
        "company.canonical_url",
        "company.public_phone",
        "company.public_email",
        "company.contact_form_url",
        "evidence.excerpt",
        "evidence.page_url",
    ):
        assert re.search(
            rf'class="breakable-content"[^>]*>\s*{{{{ {re.escape(value)}', template
        ), value


def test_static_css_contains_approved_responsive_accessibility_rules(web_client):
    css = web_client.get("/static/css/app.css")

    assert css.status_code == 200
    assert "--warehouse-ink: #172430" in css.text
    assert "--route-blue: #0b69a3" in css.text
    assert "--safety-yellow: #f2a72d" in css.text
    assert "@media (max-width: 48rem)" in css.text
    assert "prefers-reduced-motion" in css.text
    assert ":focus-visible" in css.text
    assert "min-height: 44px" in css.text


def test_local_javascript_is_mounted_and_controls_navigation(web_client):
    script = web_client.get("/static/js/app.js")

    assert script.status_code == 200
    assert "aria-expanded" in script.text
    assert "Escape" in script.text


def test_redistributable_local_font_assets_are_served_as_woff2(web_client):
    for filename in ("body.woff2", "mono.woff2"):
        response = web_client.get(f"/static/fonts/{filename}")

        assert response.status_code == 200
        assert response.headers["content-type"] == "font/woff2"
        assert response.content.startswith(b"wOF2")


def test_font_provenance_documents_misans_fallback_and_pinned_sources(web_client):
    licenses = web_client.get("/static/fonts/LICENSES.md")

    assert licenses.status_code == 200
    assert "MiSans" in licenses.text
    assert "not redistributed" in licenses.text
    assert "Noto Sans SC" in licenses.text
    assert "IBM Plex Mono" in licenses.text
    assert "commit" in licenses.text
    assert "subset" in licenses.text
