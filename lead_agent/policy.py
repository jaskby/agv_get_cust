from __future__ import annotations

import posixpath
from urllib.parse import urljoin, urlparse, urlunparse

from .config import CrawlConfig


BLOCKED_PATH_PARTS = {"login", "signin", "sign-in", "account", "admin", "wp-admin", "register"}
NON_HTML_EXTENSIONS = {
    ".7z", ".avi", ".css", ".csv", ".doc", ".docx", ".gif", ".ico", ".jpg", ".jpeg",
    ".js", ".json", ".mp3", ".mp4", ".pdf", ".png", ".rar", ".svg", ".tar", ".tgz",
    ".txt", ".xls", ".xlsx", ".xml", ".zip",
}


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
