from __future__ import annotations

import re
import time
import ssl
import socket
from functools import partial
from http.client import HTTPConnection, HTTPSConnection
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.request import (
    HTTPRedirectHandler,
    HTTPHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
)

from bs4 import BeautifulSoup

from .config import CrawlConfig, SeedSource
from .extraction import PageExtraction, extract_page
from .policy import (
    CrawlPolicy,
    ValidatedPublicURL,
    validate_public_seed_url,
    validate_public_url_target,
)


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


class _PinnedHTTPConnection(HTTPConnection):
    def __init__(self, *args, validated_target: ValidatedPublicURL, **kwargs):
        self._validated_target = validated_target
        super().__init__(*args, **kwargs)

    def connect(self) -> None:
        self.sock = _connect_validated_target(
            self._validated_target,
            self.timeout,
            self.source_address,
        )
        if self._tunnel_host:
            self._tunnel()


class _PinnedHTTPSConnection(HTTPSConnection):
    def __init__(self, *args, validated_target: ValidatedPublicURL, **kwargs):
        self._validated_target = validated_target
        super().__init__(*args, **kwargs)

    def connect(self) -> None:
        self.sock = _connect_validated_target(
            self._validated_target,
            self.timeout,
            self.source_address,
        )
        server_hostname = self.host
        if self._tunnel_host:
            self._tunnel()
            server_hostname = self._tunnel_host
        self.sock = self._context.wrap_socket(
            self.sock,
            server_hostname=server_hostname,
        )


class _PinnedHTTPHandler(HTTPHandler):
    def __init__(self, targets: "_PinnedTargets") -> None:
        super().__init__()
        self._targets = targets

    def http_open(self, req):
        target = self._targets.get(req.full_url)
        return self.do_open(
            partial(_PinnedHTTPConnection, validated_target=target),
            req,
        )


class _PinnedHTTPSHandler(HTTPSHandler):
    def __init__(self, targets: "_PinnedTargets", context: ssl.SSLContext) -> None:
        super().__init__(context=context)
        self._targets = targets

    def https_open(self, req):
        target = self._targets.get(req.full_url)
        return self.do_open(
            partial(_PinnedHTTPSConnection, validated_target=target),
            req,
            context=self._context,
            check_hostname=self._check_hostname,
        )


class _PinnedTargets:
    def __init__(
        self,
        initial: ValidatedPublicURL,
        validator: Callable[[str], ValidatedPublicURL],
    ) -> None:
        self._validator = validator
        self._targets = {_origin(initial.url): initial}

    def pin(self, url: str) -> str:
        target = self._validator(url)
        self._targets[_origin(target.url)] = target
        return target.url

    def get(self, url: str) -> ValidatedPublicURL:
        try:
            return self._targets[_origin(url)]
        except KeyError as exc:
            raise ValueError("请求目标尚未安全解析") from exc


class PublicSiteCrawler:
    def __init__(
        self,
        config: CrawlConfig,
        *,
        url_validator: Callable[[str], str] | None = None,
        resolver: Callable[..., list[tuple[Any, ...]]] | None = None,
    ):
        self.config = config
        self.policy = CrawlPolicy(config)
        self._resolver = resolver or socket.getaddrinfo
        self._custom_url_validator = url_validator
        self._offline_validator_only = url_validator is not None and resolver is None
        self._url_validator = url_validator or (
            lambda url: validate_public_seed_url(url, resolver=self._resolver)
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
                    if fetcher is None:
                        target = self._validate_target(url)
                        safe_url = target.url
                        html = self._fetch_validated(
                            target,
                            self.config,
                            seed_url=seed.url,
                            depth=depth,
                            pages_seen=pages_seen_before_fetch,
                        )
                    else:
                        safe_url = self._url_validator(url)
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
        target = self._validate_target(url)
        return self._fetch_validated(
            target,
            config,
            seed_url=target.url,
            depth=0,
            pages_seen=0,
        )

    def _fetch_validated(
        self,
        target: ValidatedPublicURL,
        config: CrawlConfig,
        *,
        seed_url: str,
        depth: int,
        pages_seen: int,
    ) -> str:
        safe_url = target.url
        request = Request(safe_url, headers={"User-Agent": config.user_agent, "Accept": "text/html,application/xhtml+xml"})
        context = _verified_ssl_context()
        targets = _PinnedTargets(target, self._validate_target)
        opener = build_opener(
            _PublicRedirectHandler(
                url_validator=targets.pin,
                policy=self.policy,
                seed_url=seed_url,
                depth=depth,
                pages_seen=pages_seen,
            ),
            ProxyHandler({}),
            _PinnedHTTPHandler(targets),
            _PinnedHTTPSHandler(targets, context),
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

    def _validate_target(self, url: str) -> ValidatedPublicURL:
        value = self._custom_url_validator(url) if self._custom_url_validator else url
        if self._offline_validator_only:
            return ValidatedPublicURL(value, ())
        return validate_public_url_target(value, resolver=self._resolver)


def _origin(url: str) -> tuple[str, str, int]:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)
    return scheme, hostname, port


def _connect_validated_target(
    target: ValidatedPublicURL,
    timeout: object,
    source_address: tuple[str, int] | None,
):
    last_error: OSError | None = None
    for family, socktype, proto, _canonname, sockaddr in target.addresses:
        candidate = socket.socket(family, socktype, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                candidate.settimeout(timeout)
            if source_address:
                candidate.bind(source_address)
            candidate.connect(sockaddr)
            return candidate
        except OSError as exc:
            last_error = exc
            candidate.close()
    if last_error is not None:
        raise last_error
    raise OSError("采集入口域名无法安全解析")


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
