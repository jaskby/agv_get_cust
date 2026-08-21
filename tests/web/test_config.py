from __future__ import annotations

import secrets
from pathlib import Path

import pytest

from lead_agent.web.config import load_settings


SECRET_ENV_NAMES = (
    "LEAD_AGENT_SESSION_SECRET",
    "LEAD_AGENT_SESSION_SECRET_FILE",
    "LEAD_AGENT_ADMIN_PASSWORD",
    "LEAD_AGENT_ADMIN_PASSWORD_FILE",
)


def _clear_secret_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SECRET_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_settings_read_session_and_bootstrap_password_from_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_secret_environment(monkeypatch)
    session_secret = secrets.token_urlsafe(48)
    admin_password = secrets.token_urlsafe(24)
    session_file = tmp_path / "session_secret"
    admin_file = tmp_path / "admin_password"
    session_file.write_text(f"{session_secret}\n", encoding="utf-8")
    admin_file.write_text(f"{admin_password}\n", encoding="utf-8")
    monkeypatch.setenv("LEAD_AGENT_SESSION_SECRET_FILE", str(session_file))
    monkeypatch.setenv("LEAD_AGENT_ADMIN_PASSWORD_FILE", str(admin_file))

    settings = load_settings()

    assert settings.session_secret == session_secret
    assert settings.bootstrap_admin_password == admin_password


def test_settings_reject_direct_and_file_value_for_same_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_secret_environment(monkeypatch)
    session_file = tmp_path / "session_secret"
    session_file.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    monkeypatch.setenv("LEAD_AGENT_SESSION_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("LEAD_AGENT_SESSION_SECRET_FILE", str(session_file))

    with pytest.raises(ValueError, match="either.*SESSION_SECRET.*SESSION_SECRET_FILE"):
        load_settings()


def test_settings_require_session_secret_but_allow_missing_bootstrap_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_secret_environment(monkeypatch)

    with pytest.raises(ValueError, match="SESSION_SECRET.*required"):
        load_settings()

    monkeypatch.setenv("LEAD_AGENT_SESSION_SECRET", secrets.token_urlsafe(48))
    settings = load_settings()
    assert settings.bootstrap_admin_password is None


def test_settings_reject_missing_secret_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_secret_environment(monkeypatch)
    monkeypatch.setenv(
        "LEAD_AGENT_SESSION_SECRET_FILE",
        str(tmp_path / "missing-session-secret"),
    )

    with pytest.raises(ValueError, match="could not read.*SESSION_SECRET_FILE"):
        load_settings()
