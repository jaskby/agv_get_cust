from datetime import datetime, timedelta, timezone

import pytest

from lead_agent.auth import (
    AuthenticationError,
    AuthService,
    LoginRateLimited,
    PasswordHasher,
)
from lead_agent.repository import LeadRepository


STRONG_PASSWORD = "StrongPassword!1"


def test_argon2_hash_never_contains_plain_password():
    hasher = PasswordHasher()

    encoded = hasher.hash(STRONG_PASSWORD)

    assert STRONG_PASSWORD not in encoded
    assert encoded.startswith("$argon2id$")
    assert hasher.verify(encoded, STRONG_PASSWORD) is True
    assert hasher.verify(encoded, "wrong") is False


def test_password_hasher_rejects_short_password_and_invalid_hash():
    hasher = PasswordHasher()

    with pytest.raises(ValueError, match="密码至少需要 12 个字符"):
        hasher.hash("too-short")
    assert hasher.verify("not-an-argon2-hash", STRONG_PASSWORD) is False


def test_bootstrap_admin_is_idempotent_and_requires_password_change(tmp_path):
    repo = LeadRepository(tmp_path / "auth.sqlite3")
    auth = AuthService(repo)

    first = auth.bootstrap_admin("admin", STRONG_PASSWORD)
    second = auth.bootstrap_admin("admin", "DifferentPassword!2")

    assert first == second
    user = repo.get_user_by_username("admin")
    assert user is not None
    assert user["role"] == "admin"
    assert user["must_change_password"] == 1
    assert auth.password_hasher.verify(user["password_hash"], STRONG_PASSWORD) is True
    assert auth.password_hasher.verify(user["password_hash"], "DifferentPassword!2") is False


def test_repository_user_operations_have_consistent_return_values(tmp_path):
    repo = LeadRepository(tmp_path / "users.sqlite3")

    sales_id = repo.create_user(
        "sales", "小林", "first-hash", "sales", enabled=True, must_change_password=False
    )
    admin_id = repo.create_user(
        "admin", "管理员", "admin-hash", "admin", enabled=False, must_change_password=True
    )

    assert repo.get_user(sales_id) == repo.get_user_by_username("sales")
    assert repo.get_user(999_999) is None
    assert repo.get_user_by_username("missing") is None
    assert [user["id"] for user in repo.list_users()] == [admin_id, sales_id]

    repo.set_user_enabled(sales_id, False)
    repo.set_password_hash(sales_id, "second-hash", must_change_password=True)
    updated = repo.get_user(sales_id)
    assert updated is not None
    assert updated["enabled"] == 0
    assert updated["password_hash"] == "second-hash"
    assert updated["must_change_password"] == 1


def test_authentication_uses_same_error_for_unknown_disabled_and_wrong_password(tmp_path):
    repo = LeadRepository(tmp_path / "generic-errors.sqlite3")
    hasher = PasswordHasher()
    auth = AuthService(repo, password_hasher=hasher)
    repo.create_user("sales", "小林", hasher.hash(STRONG_PASSWORD), "sales", True, False)
    disabled_id = repo.create_user(
        "disabled", "停用账号", hasher.hash(STRONG_PASSWORD), "sales", False, False
    )
    assert disabled_id > 0
    now = datetime(2026, 8, 13, 9, 0, tzinfo=timezone.utc)

    for username, password, ip_address in (
        ("missing", STRONG_PASSWORD, "203.0.113.1"),
        ("disabled", STRONG_PASSWORD, "203.0.113.2"),
        ("sales", "WrongPassword!9", "203.0.113.3"),
    ):
        with pytest.raises(AuthenticationError, match="^用户名或密码错误$"):
            auth.authenticate(username, password, ip_address, now)
        assert repo.count_recent_login_failures(
            username, ip_address, now - timedelta(minutes=15)
        ) == 1


def test_successful_authentication_clears_only_matching_identity_failures(tmp_path):
    repo = LeadRepository(tmp_path / "clear-failures.sqlite3")
    hasher = PasswordHasher()
    auth = AuthService(repo, password_hasher=hasher)
    repo.create_user("sales", "小林", hasher.hash(STRONG_PASSWORD), "sales", True, False)
    now = datetime(2026, 8, 13, 9, 0, tzinfo=timezone.utc)
    repo.record_login_failure("sales", "203.0.113.8", now)
    repo.record_login_failure("sales", "203.0.113.9", now)

    user = auth.authenticate("sales", STRONG_PASSWORD, "203.0.113.8", now)

    assert user["username"] == "sales"
    cutoff = now - timedelta(minutes=15)
    assert repo.count_recent_login_failures("sales", "203.0.113.8", cutoff) == 0
    assert repo.count_recent_login_failures("sales", "203.0.113.9", cutoff) == 1


def test_five_recent_failures_rate_limit_the_same_user_and_ip(tmp_path):
    repo = LeadRepository(tmp_path / "rate.sqlite3")
    auth = AuthService(repo)
    auth.bootstrap_admin("admin", STRONG_PASSWORD)
    now = datetime(2026, 8, 13, 9, 0, tzinfo=timezone.utc)

    for _ in range(5):
        with pytest.raises(AuthenticationError, match="^用户名或密码错误$"):
            auth.authenticate("admin", "WrongPassword!9", "203.0.113.9", now)

    with pytest.raises(LoginRateLimited):
        auth.authenticate("admin", STRONG_PASSWORD, "203.0.113.9", now)


def test_rate_limit_ignores_old_failures_and_other_identity(tmp_path):
    repo = LeadRepository(tmp_path / "rate-scope.sqlite3")
    auth = AuthService(repo)
    auth.bootstrap_admin("admin", STRONG_PASSWORD)
    now = datetime(2026, 8, 13, 9, 0, tzinfo=timezone.utc)

    for _ in range(5):
        repo.record_login_failure("admin", "203.0.113.9", now - timedelta(minutes=16))
        repo.record_login_failure("other", "203.0.113.9", now)
        repo.record_login_failure("admin", "203.0.113.10", now)

    user = auth.authenticate("admin", STRONG_PASSWORD, "203.0.113.9", now)

    assert user["username"] == "admin"
