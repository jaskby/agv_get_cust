from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import secrets
from typing import Any

from .repository import LeadRepository


class AuthenticationError(ValueError):
    pass


class LoginRateLimited(AuthenticationError):
    pass


class PasswordHasher:
    def __init__(self) -> None:
        from argon2 import PasswordHasher as Argon2Hasher

        self._hasher = Argon2Hasher()

    def hash(self, password: str) -> str:
        if len(password) < 12:
            raise ValueError("密码至少需要 12 个字符")
        return self._hasher.hash(password)

    def verify(self, encoded: str, password: str) -> bool:
        from argon2.exceptions import InvalidHashError, VerificationError

        try:
            return self._hasher.verify(encoded, password)
        except (InvalidHashError, VerificationError):
            return False


class AuthSessionService:
    def __init__(
        self,
        repository: LeadRepository,
        max_age: timedelta = timedelta(hours=12),
    ) -> None:
        self.repository = repository
        self.max_age = max_age

    def create(self, user_id: int, now: datetime) -> str:
        raw_token = secrets.token_urlsafe(32)
        self.repository.create_auth_session(
            _token_hash(raw_token),
            user_id,
            now,
            now + self.max_age,
        )
        return raw_token

    def resolve(self, raw_token: str, now: datetime) -> dict[str, Any] | None:
        if not raw_token:
            return None
        return self.repository.get_active_auth_session(_token_hash(raw_token), now)

    def revoke(self, raw_token: str, now: datetime) -> None:
        if raw_token:
            self.repository.revoke_auth_session(_token_hash(raw_token), now)

    def revoke_user(self, user_id: int, now: datetime) -> None:
        self.repository.revoke_user_auth_sessions(user_id, now)

    def rotate_after_password_change(
        self,
        user_id: int,
        password_hash: str,
        must_change_password: bool,
        now: datetime,
    ) -> str:
        raw_token = secrets.token_urlsafe(32)
        self.repository.rotate_password_and_sessions(
            user_id,
            password_hash,
            must_change_password,
            now,
            _token_hash(raw_token),
            now,
            now + self.max_age,
        )
        return raw_token

    def cleanup(self, now: datetime) -> int:
        return self.repository.cleanup_auth_sessions(now)


class AuthService:
    def __init__(
        self,
        repository: LeadRepository,
        password_hasher: PasswordHasher | None = None,
    ) -> None:
        self.repository = repository
        self.password_hasher = password_hasher or PasswordHasher()
        self.sessions = AuthSessionService(repository)
        self._dummy_hash = self.password_hasher.hash(secrets.token_urlsafe(32))

    def bootstrap_admin(self, username: str, password: str) -> int:
        existing = self.repository.get_user_by_username(username)
        if existing is not None:
            return int(existing["id"])
        return self.repository.create_user_if_absent(
            username=username,
            display_name="管理员",
            password_hash=self.password_hasher.hash(password),
            role="admin",
            enabled=True,
            must_change_password=True,
        )

    def authenticate(
        self,
        username: str,
        password: str,
        client_ip: str,
        now: datetime,
    ) -> dict[str, Any]:
        if not self.repository.reserve_login_failure(username, client_ip, now):
            raise LoginRateLimited("登录尝试过于频繁，请稍后再试")

        user = self.repository.get_user_by_username(username)
        encoded = self._dummy_hash if user is None else str(user["password_hash"])
        password_valid = self.password_hasher.verify(encoded, password)
        if user is None or not bool(user["enabled"]) or not password_valid:
            raise AuthenticationError("用户名或密码错误")

        self.repository.clear_login_failures(username, client_ip)
        return user


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
