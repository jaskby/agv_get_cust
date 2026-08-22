from __future__ import annotations

import ipaddress
import posixpath
import socket
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin, urlparse, urlunparse

from .config import CrawlConfig


BLOCKED_PATH_PARTS = {"login", "signin", "sign-in", "account", "admin", "wp-admin", "register"}
NON_HTML_EXTENSIONS = {
    ".7z", ".avi", ".css", ".csv", ".doc", ".docx", ".gif", ".ico", ".jpg", ".jpeg",
    ".js", ".json", ".mp3", ".mp4", ".pdf", ".png", ".rar", ".svg", ".tar", ".tgz",
    ".txt", ".xls", ".xlsx", ".xml", ".zip",
}


@dataclass(frozen=True)
class ValidatedPublicURL:
    url: str
    addresses: tuple[tuple[Any, ...], ...]


def validate_public_seed_url(
    url: str,
    resolver: Callable[..., list[tuple[Any, ...]]] = socket.getaddrinfo,
) -> str:
    """Return a normalized public HTTP(S) URL or reject it as unsafe."""
    return validate_public_url_target(url, resolver=resolver).url


def validate_public_url_target(
    url: str,
    resolver: Callable[..., list[tuple[Any, ...]]] = socket.getaddrinfo,
) -> ValidatedPublicURL:
    """Return a normalized URL and the exact public addresses validated for it."""
    value = str(url)
    if value != value.strip() or any(ord(character) < 32 for character in value):
        raise ValueError("采集入口必须是完整的 HTTP 或 HTTPS 地址")
    parsed = urlparse(value)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError("采集入口必须是完整的 HTTP 或 HTTPS 地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("采集入口不能包含用户名或密码")

    hostname = (parsed.hostname or "").lower().rstrip(".")
    if (
        not hostname
        or hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname == "local"
        or hostname.endswith(".local")
    ):
        raise ValueError("采集入口不能指向本地地址")
    try:
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    except ValueError as exc:
        raise ValueError("采集入口端口无效") from exc

    try:
        answers = resolver(hostname, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise ValueError("采集入口域名无法安全解析") from exc
    if not answers:
        raise ValueError("采集入口域名无法安全解析")

    for answer in answers:
        try:
            address_text = str(answer[4][0]).split("%", 1)[0]
            address = ipaddress.ip_address(address_text)
        except (IndexError, TypeError, ValueError) as exc:
            raise ValueError("采集入口域名返回了无效地址") from exc
        if (
            not address.is_global
            or address.is_loopback
            or address.is_private
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise ValueError("采集入口不能解析到本地、私有或特殊地址")
    return ValidatedPublicURL(normalize_url(value), tuple(answers))


def normalize_url(url: str) -> str:
    parsed = urlparse(url)
    path = posixpath.normpath(parsed.path or "/")
    if not path.startswith("/"):
        path = "/" + path
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", "", ""))


def same_registered_domain(candidate: str, seed: str) -> bool:
    candidate_host = (urlparse(candidate).hostname or "").lower().removeprefix("www.")
    seed_host = (urlparse(seed).hostname or "").lower().removeprefix("www.")
    return bool(candidate_host and seed_host and (candidate_host == seed_host or candidate_host.endswith("." + seed_host)))


def is_allowed_path(url: str) -> bool:
    parsed = urlparse(url)
    path_parts = {part.lower() for part in parsed.path.split("/") if part}
    if path_parts & BLOCKED_PATH_PARTS:
        return False
    lower_path = parsed.path.lower()
    return not any(lower_path.endswith(extension) for extension in NON_HTML_EXTENSIONS)


class CrawlPolicy:
    def __init__(self, config: CrawlConfig):
        self.config = config

    @staticmethod
    def normalize(url: str) -> str:
        return normalize_url(url)

    @staticmethod
    def normalize_url(url: str) -> str:
        return normalize_url(url)

    def can_fetch(self, url: str, seed_url: str, depth: int, pages_seen: int) -> bool:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return False
        if not same_registered_domain(url, seed_url):
            return False
        if not is_allowed_path(url):
            return False
        if depth > self.config.max_depth or pages_seen >= self.config.max_pages_per_domain:
            return False
        return True

    def resolve(self, link: str, base_url: str) -> str:
        return normalize_url(urljoin(base_url, link))
