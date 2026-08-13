from __future__ import annotations

from datetime import datetime, timedelta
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
        from argon2.exceptions import InvalidHashError, VerifyMismatchError

        try:
            return self._hasher.verify(encoded, password)
        except (InvalidHashError, VerifyMismatchError):
            return False


class AuthService:
    def __init__(
        self,
        repository: LeadRepository,
        password_hasher: PasswordHasher | None = None,
    ) -> None:
        self.repository = repository
        self.password_hasher = password_hasher or PasswordHasher()

    def bootstrap_admin(self, username: str, password: str) -> int:
        existing = self.repository.get_user_by_username(username)
        if existing is not None:
            return int(existing["id"])
        return self.repository.create_user(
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
        cutoff = now - timedelta(minutes=15)
        if self.repository.count_recent_login_failures(username, client_ip, cutoff) >= 5:
            raise LoginRateLimited("登录尝试过于频繁，请稍后再试")

        user = self.repository.get_user_by_username(username)
        if (
            user is None
            or not bool(user["enabled"])
            or not self.password_hasher.verify(str(user["password_hash"]), password)
        ):
            self.repository.record_login_failure(username, client_ip, now)
            raise AuthenticationError("用户名或密码错误")

        self.repository.clear_login_failures(username, client_ip)
        return user
