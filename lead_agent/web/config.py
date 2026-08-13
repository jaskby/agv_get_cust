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
    bootstrap_admin_password: str


def load_settings() -> WebSettings:
    secret = os.environ.get("LEAD_AGENT_SESSION_SECRET", "")
    password = os.environ.get("LEAD_AGENT_ADMIN_PASSWORD", "")
    if len(secret) < 32:
        raise ValueError("LEAD_AGENT_SESSION_SECRET must contain at least 32 characters")
    if len(password) < 12:
        raise ValueError("LEAD_AGENT_ADMIN_PASSWORD must contain at least 12 characters")
    return WebSettings(
        db_path=Path(os.environ.get("LEAD_AGENT_DB", "data/leads.sqlite3")),
        session_secret=secret,
        secure_cookies=os.environ.get("LEAD_AGENT_SECURE_COOKIES", "1") != "0",
        bootstrap_admin_username=os.environ.get("LEAD_AGENT_ADMIN_USER", "admin"),
        bootstrap_admin_password=password,
    )
