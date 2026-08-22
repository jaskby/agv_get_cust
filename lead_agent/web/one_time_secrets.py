from __future__ import annotations

import secrets
import time
from threading import Lock


class OneTimeSecretStore:
    def __init__(self, ttl_seconds: float = 300) -> None:
        self._ttl_seconds = ttl_seconds
        self._values: dict[str, tuple[float, str]] = {}
        self._lock = Lock()

    def put(self, value: str) -> str:
        token = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            self._discard_expired(now)
            self._values[token] = (now + self._ttl_seconds, value)
        return token

    def pop(self, token: str) -> str:
        now = time.monotonic()
        with self._lock:
            self._discard_expired(now)
            stored = self._values.pop(token, None)
        return stored[1] if stored is not None else ""

    def _discard_expired(self, now: float) -> None:
        expired = [
            token
            for token, (expires_at, _value) in self._values.items()
            if expires_at <= now
        ]
        for token in expired:
            del self._values[token]
