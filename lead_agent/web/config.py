from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WebSettings:
    db_path: Path
    session_secret: str
    secure_cookies: bool
    bootstrap_admin_username: str
    bootstrap_admin_password: str | None


def _secret_from_environment(
    value_name: str,
    file_name: str,
    *,
    required: bool,
) -> str | None:
    direct_value = os.environ.get(value_name, "")
    secret_file = os.environ.get(file_name, "")
    if direct_value and secret_file:
        raise ValueError(f"use either {value_name} or {file_name}, not both")
    if secret_file:
        try:
            value = Path(secret_file).read_text(encoding="utf-8").rstrip("\r\n")
        except OSError as exc:
            raise ValueError(f"could not read secret from {file_name}") from exc
    else:
        value = direct_value
    if not value:
        if required:
            raise ValueError(f"{value_name} or {file_name} is required")
        return None
    return value


def load_settings() -> WebSettings:
    secret = _secret_from_environment(
        "LEAD_AGENT_SESSION_SECRET",
        "LEAD_AGENT_SESSION_SECRET_FILE",
        required=True,
    )
    password = _secret_from_environment(
        "LEAD_AGENT_ADMIN_PASSWORD",
        "LEAD_AGENT_ADMIN_PASSWORD_FILE",
        required=False,
    )
    assert secret is not None
    if len(secret) < 32:
        raise ValueError("LEAD_AGENT_SESSION_SECRET must contain at least 32 characters")
    if password is not None and len(password) < 12:
        raise ValueError("LEAD_AGENT_ADMIN_PASSWORD must contain at least 12 characters")
    return WebSettings(
        db_path=Path(os.environ.get("LEAD_AGENT_DB", "data/leads.sqlite3")),
        session_secret=secret,
        secure_cookies=os.environ.get("LEAD_AGENT_SECURE_COOKIES", "1") != "0",
        bootstrap_admin_username=os.environ.get("LEAD_AGENT_ADMIN_USER", "admin"),
        bootstrap_admin_password=password,
    )
