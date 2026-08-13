from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import hashlib
import sqlite3
import threading

import pytest

from lead_agent.auth import (
    AuthenticationError,
    AuthService,
    AuthSessionService,
    LoginRateLimited,
    PasswordHasher,
)
from lead_agent.repository import LeadRepository


STRONG_PASSWORD = "StrongPassword!1"


class SpyPasswordHasher:
    def __init__(self):
        self.hash_calls = []
        self.verify_calls = []

    def hash(self, password: str) -> str:
        self.hash_calls.append(password)
        return f"hash:{password}"

    def verify(self, encoded: str, password: str) -> bool:
        self.verify_calls.append((encoded, password))
        return encoded == f"hash:{password}"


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


def test_all_authentication_failure_paths_perform_one_password_verify(tmp_path):
    repo = LeadRepository(tmp_path / "constant-verify.sqlite3")
    hasher = SpyPasswordHasher()
    auth = AuthService(repo, password_hasher=hasher)
    assert len(hasher.hash_calls) == 1
    dummy_hash = f"hash:{hasher.hash_calls[0]}"
    repo.create_user("sales", "小林", "hash:CorrectPassword!1", "sales", True, False)
    repo.create_user(
        "disabled", "停用账号", "hash:CorrectPassword!1", "sales", False, False
    )
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)

    attempts = (
        ("missing", "AnyPassword!1", "203.0.113.1", dummy_hash),
        ("disabled", "CorrectPassword!1", "203.0.113.2", "hash:CorrectPassword!1"),
        ("sales", "WrongPassword!9", "203.0.113.3", "hash:CorrectPassword!1"),
    )
    for username, password, client_ip, expected_hash in attempts:
        before = len(hasher.verify_calls)
        with pytest.raises(AuthenticationError, match="^用户名或密码错误$"):
            auth.authenticate(username, password, client_ip, now)
        assert len(hasher.verify_calls) == before + 1
        assert hasher.verify_calls[-1] == (expected_hash, password)

    assert len(hasher.hash_calls) == 1


def test_corrupt_stored_argon_hash_is_a_generic_authentication_failure(tmp_path):
    repo = LeadRepository(tmp_path / "corrupt-hash.sqlite3")
    repo.create_user(
        "corrupt", "损坏密码", "$argon2id$broken", "sales", True, False
    )
    auth = AuthService(repo)

    with pytest.raises(AuthenticationError, match="^用户名或密码错误$"):
        auth.authenticate(
            "corrupt",
            STRONG_PASSWORD,
            "203.0.113.4",
            datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc),
        )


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


def test_repository_reads_only_active_auth_session_with_fresh_user(tmp_path):
    repo = LeadRepository(tmp_path / "auth-sessions.sqlite3")
    user_id = repo.create_user(
        "sales", "小林", "hash", "sales", enabled=True, must_change_password=False
    )
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    expires_at = now + timedelta(hours=12)

    session_id = repo.create_auth_session("a" * 64, user_id, now, expires_at)
    session = repo.get_active_auth_session("a" * 64, now)

    assert session is not None
    assert session["session_id"] == session_id
    assert session["id"] == user_id
    assert session["username"] == "sales"
    repo.set_user_enabled(user_id, False)
    refreshed = repo.get_active_auth_session("a" * 64, now)
    assert refreshed is not None
    assert refreshed["enabled"] == 0


def test_repository_revokes_one_auth_session_without_revoking_another(tmp_path):
    repo = LeadRepository(tmp_path / "single-revoke.sqlite3")
    user_id = repo.create_user("sales", "小林", "hash", "sales", True, False)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    expires_at = now + timedelta(hours=12)
    repo.create_auth_session("a" * 64, user_id, now, expires_at)
    repo.create_auth_session("b" * 64, user_id, now, expires_at)

    repo.revoke_auth_session("a" * 64, now)

    assert repo.get_active_auth_session("a" * 64, now) is None
    assert repo.get_active_auth_session("b" * 64, now) is not None


def test_repository_revokes_all_user_sessions_and_cleans_inactive_rows(tmp_path):
    repo = LeadRepository(tmp_path / "user-revoke.sqlite3")
    first_user = repo.create_user("first", "甲", "hash", "sales", True, False)
    second_user = repo.create_user("second", "乙", "hash", "sales", True, False)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    repo.create_auth_session("a" * 64, first_user, now, now + timedelta(hours=12))
    repo.create_auth_session("b" * 64, first_user, now, now + timedelta(hours=12))
    repo.create_auth_session("c" * 64, second_user, now, now - timedelta(seconds=1))
    repo.create_auth_session("d" * 64, second_user, now, now + timedelta(hours=12))

    repo.revoke_user_auth_sessions(first_user, now)
    deleted = repo.cleanup_auth_sessions(now)

    assert deleted == 3
    assert repo.get_active_auth_session("a" * 64, now) is None
    assert repo.get_active_auth_session("b" * 64, now) is None
    assert repo.get_active_auth_session("c" * 64, now) is None
    assert repo.get_active_auth_session("d" * 64, now) is not None


def test_login_failure_reservation_caps_identity_at_five_and_cleans_old_rows(tmp_path):
    repo = LeadRepository(tmp_path / "failure-reservation.sqlite3")
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    repo.record_login_failure("old-user", "203.0.113.1", now - timedelta(minutes=16))

    allowed = [
        repo.reserve_login_failure("sales", "203.0.113.9", now)
        for _ in range(6)
    ]

    assert allowed == [True, True, True, True, True, False]
    assert repo.count_recent_login_failures(
        "sales", "203.0.113.9", now - timedelta(minutes=15)
    ) == 5
    with sqlite3.connect(repo.path) as db:
        assert db.execute(
            "SELECT COUNT(*) FROM login_attempts WHERE username = ?",
            ("old-user",),
        ).fetchone()[0] == 0


def test_login_attempt_storage_bounds_identity_values_without_changing_user_lookup(tmp_path):
    repo = LeadRepository(tmp_path / "bounded-attempts.sqlite3")
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    long_username = "u" * 256
    long_ip = "i" * 128

    assert repo.reserve_login_failure(long_username, long_ip, now) is True

    with sqlite3.connect(repo.path) as db:
        stored = db.execute(
            "SELECT username, client_ip FROM login_attempts"
        ).fetchone()
    assert stored == ("u" * 128, "i" * 64)
    assert repo.get_user_by_username(long_username) is None

    hasher = PasswordHasher()
    repo.create_user(
        long_username,
        "长用户名销售",
        hasher.hash(STRONG_PASSWORD),
        "sales",
        True,
        False,
    )
    user = AuthService(repo, password_hasher=hasher).authenticate(
        long_username,
        STRONG_PASSWORD,
        "203.0.113.55",
        now,
    )
    assert user["username"] == long_username


def test_concurrent_bad_password_attempts_atomically_stop_after_five(tmp_path):
    repo = LeadRepository(tmp_path / "concurrent-rate.sqlite3")
    hasher = PasswordHasher()
    repo.create_user("sales", "小林", hasher.hash(STRONG_PASSWORD), "sales", True, False)
    auth = AuthService(repo, password_hasher=hasher)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    start = threading.Barrier(12)

    def attempt(_: int) -> type[Exception]:
        start.wait()
        try:
            auth.authenticate("sales", "WrongPassword!9", "203.0.113.9", now)
        except (AuthenticationError, LoginRateLimited) as exc:
            return type(exc)
        raise AssertionError("bad password authenticated")

    with ThreadPoolExecutor(max_workers=12) as executor:
        outcomes = list(executor.map(attempt, range(12)))

    assert outcomes.count(AuthenticationError) == 5
    assert outcomes.count(LoginRateLimited) == 7
    assert repo.count_recent_login_failures(
        "sales", "203.0.113.9", now - timedelta(minutes=15)
    ) == 5


def test_concurrent_bootstrap_admin_creates_one_account_without_overwrite(tmp_path):
    repo = LeadRepository(tmp_path / "concurrent-bootstrap.sqlite3")
    auth = AuthService(repo)
    start = threading.Barrier(12)

    def bootstrap(index: int) -> int:
        start.wait()
        return auth.bootstrap_admin("admin", f"BootstrapPassword!{index:02d}")

    with ThreadPoolExecutor(max_workers=12) as executor:
        user_ids = list(executor.map(bootstrap, range(12)))

    assert len(set(user_ids)) == 1
    users = repo.list_users()
    assert len(users) == 1
    assert users[0]["username"] == "admin"
    assert users[0]["role"] == "admin"
    assert users[0]["must_change_password"] == 1


def test_bootstrap_admin_never_overwrites_existing_non_admin_account(tmp_path):
    repo = LeadRepository(tmp_path / "existing-bootstrap.sqlite3")
    existing_id = repo.create_user(
        "admin", "同名销售", "existing-hash", "sales", False, False
    )

    returned_id = AuthService(repo).bootstrap_admin("admin", STRONG_PASSWORD)

    assert returned_id == existing_id
    user = repo.get_user(existing_id)
    assert user is not None
    assert user["display_name"] == "同名销售"
    assert user["password_hash"] == "existing-hash"
    assert user["role"] == "sales"
    assert user["enabled"] == 0
    assert user["must_change_password"] == 0


def test_auth_session_service_stores_only_sha256_hash_and_expires_after_twelve_hours(tmp_path):
    repo = LeadRepository(tmp_path / "session-service.sqlite3")
    user_id = repo.create_user("sales", "小林", "hash", "sales", True, False)
    sessions = AuthSessionService(repo)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)

    first_token = sessions.create(user_id, now)
    second_token = sessions.create(user_id, now)

    assert first_token != second_token
    assert len(first_token) >= 43
    assert sessions.resolve(first_token, now + timedelta(hours=11, minutes=59)) is not None
    assert sessions.resolve(first_token, now + timedelta(hours=12)) is None
    with sqlite3.connect(repo.path) as db:
        stored = db.execute(
            "SELECT token_hash FROM auth_sessions ORDER BY id"
        ).fetchall()
    assert stored == [
        (hashlib.sha256(first_token.encode()).hexdigest(),),
        (hashlib.sha256(second_token.encode()).hexdigest(),),
    ]
    assert all(first_token not in row[0] and second_token not in row[0] for row in stored)


def test_auth_session_service_revokes_one_device_or_all_user_devices(tmp_path):
    repo = LeadRepository(tmp_path / "session-revocation-service.sqlite3")
    first_user = repo.create_user("first", "甲", "hash", "sales", True, False)
    second_user = repo.create_user("second", "乙", "hash", "sales", True, False)
    sessions = AuthSessionService(repo)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    first_device = sessions.create(first_user, now)
    second_device = sessions.create(first_user, now)
    other_user_device = sessions.create(second_user, now)

    sessions.revoke(first_device, now)

    assert sessions.resolve(first_device, now) is None
    assert sessions.resolve(second_device, now) is not None
    sessions.revoke_user(first_user, now)
    assert sessions.resolve(second_device, now) is None
    assert sessions.resolve(other_user_device, now) is not None


def test_password_change_rolls_back_credentials_and_sessions_when_rotation_fails(
    tmp_path,
):
    repo = LeadRepository(tmp_path / "atomic-password-rotation.sqlite3")
    user_id = repo.create_user(
        "sales", "小林", "old-password-hash", "sales", True, True
    )
    sessions = AuthSessionService(repo)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    old_token = sessions.create(user_id, now)

    with sqlite3.connect(repo.path) as db:
        db.execute(
            """CREATE TRIGGER abort_password_rotation
            BEFORE INSERT ON auth_sessions
            BEGIN
                SELECT RAISE(ABORT, 'forced auth session insert failure');
            END"""
        )

    with pytest.raises(sqlite3.IntegrityError, match="forced auth session insert failure"):
        sessions.rotate_after_password_change(
            user_id,
            "new-password-hash",
            must_change_password=False,
            now=now + timedelta(minutes=1),
        )

    unchanged = repo.get_user(user_id)
    assert unchanged is not None
    assert unchanged["password_hash"] == "old-password-hash"
    assert unchanged["must_change_password"] == 1
    assert sessions.resolve(old_token, now + timedelta(minutes=1)) is not None
    with sqlite3.connect(repo.path) as db:
        assert db.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0] == 1
        db.execute("DROP TRIGGER abort_password_rotation")

    new_token = sessions.rotate_after_password_change(
        user_id,
        "new-password-hash",
        must_change_password=False,
        now=now + timedelta(minutes=2),
    )

    updated = repo.get_user(user_id)
    assert updated is not None
    assert updated["password_hash"] == "new-password-hash"
    assert updated["must_change_password"] == 0
    assert sessions.resolve(old_token, now + timedelta(minutes=2)) is None
    assert sessions.resolve(new_token, now + timedelta(minutes=2)) is not None
    with sqlite3.connect(repo.path) as db:
        rows = db.execute(
            "SELECT token_hash, revoked_at FROM auth_sessions ORDER BY id"
        ).fetchall()
    assert rows[0][1] is not None
    assert rows[1] == (hashlib.sha256(new_token.encode()).hexdigest(), None)
    assert new_token not in rows[1][0]


def test_atomic_password_rotation_rejects_missing_user(tmp_path):
    repo = LeadRepository(tmp_path / "missing-password-user.sqlite3")
    repo.initialize()
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="用户不存在"):
        repo.rotate_password_and_sessions(
            999_999,
            "new-password-hash",
            False,
            now,
            "a" * 64,
            now,
            now + timedelta(hours=12),
        )


def test_auth_session_service_cleans_expired_and_revoked_sessions(tmp_path):
    repo = LeadRepository(tmp_path / "session-cleanup-service.sqlite3")
    user_id = repo.create_user("sales", "小林", "hash", "sales", True, False)
    sessions = AuthSessionService(repo)
    now = datetime(2026, 8, 14, 9, 0, tzinfo=timezone.utc)
    revoked = sessions.create(user_id, now)
    sessions.create(user_id, now - timedelta(hours=13))
    active = sessions.create(user_id, now)
    sessions.revoke(revoked, now)

    assert sessions.cleanup(now) == 2
    assert sessions.resolve(active, now) is not None
