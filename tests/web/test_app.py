from fastapi.testclient import TestClient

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
