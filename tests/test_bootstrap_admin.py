from __future__ import annotations

import secrets
from pathlib import Path

import pytest

from lead_agent.auth import PasswordHasher
from lead_agent.repository import LeadRepository
from scripts.bootstrap_admin import bootstrap_admin, main


def test_bootstrap_creates_forced_change_admin_and_survives_secret_removal(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "leads.sqlite3"
    password_file = tmp_path / "admin_password"
    password = secrets.token_urlsafe(24)
    password_file.write_text(f"{password}\n", encoding="utf-8")

    user_id = bootstrap_admin(database_path, "admin", password_file)

    repository = LeadRepository(database_path)
    administrator = repository.get_user(user_id)
    assert administrator is not None
    assert administrator["role"] == "admin"
    assert administrator["must_change_password"] == 1
    assert PasswordHasher().verify(str(administrator["password_hash"]), password)
    password_file.unlink()
    assert bootstrap_admin(database_path, "admin", password_file) == user_id


def test_bootstrap_rejects_existing_non_admin_username(tmp_path: Path) -> None:
    database_path = tmp_path / "leads.sqlite3"
    repository = LeadRepository(database_path)
    repository.initialize()
    repository.create_user(
        "admin",
        "同名销售",
        PasswordHasher().hash(secrets.token_urlsafe(24)),
        "sales",
        enabled=True,
        must_change_password=False,
    )

    with pytest.raises(ValueError, match="configured administrator is not an admin"):
        bootstrap_admin(database_path, "admin", tmp_path / "unused")


def test_bootstrap_cli_never_prints_password(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    password = secrets.token_urlsafe(24)
    password_file = tmp_path / "admin_password"
    password_file.write_text(password, encoding="utf-8")

    result = main(
        [
            "--db",
            str(tmp_path / "leads.sqlite3"),
            "--username",
            "admin",
            "--password-file",
            str(password_file),
        ]
    )

    captured = capsys.readouterr()
    assert result == 0
    assert "bootstrap succeeded" in captured.out
    assert password not in captured.out + captured.err
