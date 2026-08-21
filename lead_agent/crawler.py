from __future__ import annotations

import re
import time
import ssl
import socket
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)

from bs4 import BeautifulSoup

from .config import CrawlConfig, SeedSource
from .extraction import PageExtraction, extract_page
from .policy import CrawlPolicy, validate_public_seed_url


@dataclass
class CrawlResult:
    pages: list[PageExtraction] = field(default_factory=list)
    skipped_urls: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


class _PublicRedirectHandler(HTTPRedirectHandler):
    def __init__(
        self,
        *,
        url_validator: Callable[[str], str],
        policy: CrawlPolicy,
        seed_url: str,
        depth: int,
        pages_seen: int,
    ) -> None:
        super().__init__()
        self._url_validator = url_validator
        self._policy = policy
        self._seed_url = seed_url
        self._depth = depth
        self._pages_seen = pages_seen

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe_url = self._url_validator(newurl)
        if not self._policy.can_fetch(
            safe_url,
            self._seed_url,
            self._depth,
            self._pages_seen,
        ):
            raise ValueError("重定向目标不符合采集策略")
        return super().redirect_request(
            req,
            fp,
            code,
            msg,
            headers,
            safe_url,
        )


class PublicSiteCrawler:
    def __init__(
        self,
        config: CrawlConfig,
        *,
        url_validator: Callable[[str], str] | None = None,
        resolver: Callable[..., list[tuple[Any, ...]]] = socket.getaddrinfo,
    ):
        self.config = config
        self.policy = CrawlPolicy(config)
        self._url_validator = url_validator or (
            lambda url: validate_public_seed_url(url, resolver=resolver)
        )

    def crawl(
        self,
        seeds: list[SeedSource],
        fetcher: Callable[[str, CrawlConfig], str] | None = None,
        progress_callback: Callable[[dict[str, int]], None] | None = None,
    ) -> CrawlResult:
        result = CrawlResult()

        def report_progress() -> None:
            if progress_callback is not None:
                progress_callback(
                    {
                        "pages_seen": len(result.pages),
                        "pages_skipped": len(result.skipped_urls),
                        "failures": len(result.failures),
                    }
                )

        for seed in seeds:
            queue: deque[tuple[str, int]] = deque([(self.policy.normalize(seed.url), 0)])
            seen: set[str] = set()
            while queue and len(seen) < self.config.max_pages_per_domain:
                url, depth = queue.popleft()
                if url in seen:
                    continue
                if not self.policy.can_fetch(url, seed.url, depth, len(seen)):
                    result.skipped_urls.append(url)
                    report_progress()
                    continue
                pages_seen_before_fetch = len(seen)
                seen.add(url)
                try:
                    safe_url = self._url_validator(url)
                    if fetcher is None:
                        html = self._fetch_validated(
                            safe_url,
                            self.config,
                            seed_url=seed.url,
                            depth=depth,
                            pages_seen=pages_seen_before_fetch,
                        )
                    else:
                        html = fetcher(safe_url, self.config)
                    interstitial_reason = _access_interstitial_reason(html)
                    if interstitial_reason:
                        result.failures.append(f"{safe_url}: {interstitial_reason}")
                        report_progress()
                        break
                    page = extract_page(safe_url, html)
                    if seed.source_type == "company_url" and seed.name:
                        page.company_name = seed.name
                    result.pages.append(page)
                    result.skipped_urls.extend(page.external_links)
                except Exception as exc:
                    result.failures.append(f"{url}: {exc}")
                    report_progress()
                    continue
                if self.config.delay_seconds:
                    time.sleep(self.config.delay_seconds)
                if depth < self.config.max_depth:
                    for link in page.internal_links:
                        if not self.policy.can_fetch(link, seed.url, depth + 1, len(seen)):
                            result.skipped_urls.append(link)
                        elif link not in seen:
                            queue.append((link, depth + 1))
                report_progress()
        return result

    def _fetch(self, url: str, config: CrawlConfig) -> str:
        safe_url = self._url_validator(url)
        return self._fetch_validated(
            safe_url,
            config,
            seed_url=safe_url,
            depth=0,
            pages_seen=0,
        )

    def _fetch_validated(
        self,
        safe_url: str,
        config: CrawlConfig,
        *,
        seed_url: str,
        depth: int,
        pages_seen: int,
    ) -> str:
        request = Request(safe_url, headers={"User-Agent": config.user_agent, "Accept": "text/html,application/xhtml+xml"})
        context = _verified_ssl_context()
        opener = build_opener(
            _PublicRedirectHandler(
                url_validator=self._url_validator,
                policy=self.policy,
                seed_url=seed_url,
                depth=depth,
                pages_seen=pages_seen,
            ),
            HTTPSHandler(context=context),
        )
        with opener.open(request, timeout=config.timeout_seconds) as response:
            content_type = response.headers.get_content_type()
            if content_type not in {"text/html", "application/xhtml+xml"}:
                raise ValueError(f"unsupported content type: {content_type}")
            raw = response.read(config.max_response_bytes + 1)
            if len(raw) > config.max_response_bytes:
                raise ValueError("response exceeds configured size limit")
            charset = response.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")


def _verified_ssl_context() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def _access_interstitial_reason(html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    if _has_login_structure(soup):
        return "页面需要登录，已停止采集"
    if _has_captcha_structure(soup):
        return "页面要求验证码，已停止采集"

    text = soup.get_text(" ", strip=True).casefold()
    marker_groups = (
        (
            "页面需要登录，已停止采集",
            (
                "请登录后",
                "登录后查看",
                "需要登录",
                "sign in to continue",
                "login required",
                "please log in",
            ),
        ),
        (
            "页面要求验证码，已停止采集",
            (
                "验证码",
                "人机验证",
                "安全验证",
                "captcha",
                "verify you are human",
                "checking your browser",
            ),
        ),
        (
            "页面禁止访问，已停止采集",
            (
                "403 forbidden",
                "access denied",
                "访问被拒绝",
                "禁止访问",
                "无权访问",
            ),
        ),
    )
    for reason, markers in marker_groups:
        if any(marker in text for marker in markers):
            return reason
    return None


def _has_login_structure(soup: BeautifulSoup) -> bool:
    if soup.select_one('input[type="password"], input[autocomplete="current-password"]'):
        return True

    for form in soup.find_all("form"):
        for name in ("id", "class", "name", "action"):
            value = form.get(name)
            if value and _has_login_identifier(value):
                return True
    return False


def _has_login_identifier(value: str | list[str]) -> bool:
    text = " ".join(value) if isinstance(value, list) else value
    tokens = re.findall(r"[a-z0-9]+", text.casefold())
    if any(token in {"login", "signin", "logon", "signon"} for token in tokens):
        return True
    return any(
        pair in {("log", "in"), ("sign", "in"), ("log", "on"), ("sign", "on")}
        for pair in zip(tokens, tokens[1:])
    )


def _has_captcha_structure(soup: BeautifulSoup) -> bool:
    if soup.select_one(
        '[data-sitekey], [data-hcaptcha-widget-id], '
        '[class*="captcha" i], [class*="turnstile" i], '
        '[id*="captcha" i], [id*="turnstile" i]'
    ):
        return True

    iframe_markers = (
        "recaptcha",
        "hcaptcha.com",
        "challenges.cloudflare.com",
        "funcaptcha",
        "arkoselabs",
    )
    for iframe in soup.find_all("iframe"):
        attributes = " ".join(
            str(iframe.get(name, "")) for name in ("src", "title", "name")
        ).casefold()
        if any(marker in attributes for marker in iframe_markers):
            return True
    return False
