from __future__ import annotations

import time
import ssl
from collections import deque
from dataclasses import dataclass, field
from typing import Callable
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    Request,
    build_opener,
)

from .config import CrawlConfig, SeedSource
from .extraction import PageExtraction, extract_page
from .policy import CrawlPolicy, validate_public_seed_url


@dataclass
class CrawlResult:
    pages: list[PageExtraction] = field(default_factory=list)
    skipped_urls: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)


class _PublicRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        safe_url = validate_public_seed_url(newurl)
        return super().redirect_request(
            req,
            fp,
            code,
            msg,
            headers,
            safe_url,
        )


class PublicSiteCrawler:
    def __init__(self, config: CrawlConfig):
        self.config = config
        self.policy = CrawlPolicy(config)

    def crawl(self, seeds: list[SeedSource], fetcher: Callable[[str, CrawlConfig], str] | None = None) -> CrawlResult:
        result = CrawlResult()
        fetcher = fetcher or self._fetch
        for seed in seeds:
            queue: deque[tuple[str, int]] = deque([(self.policy.normalize(seed.url), 0)])
            seen: set[str] = set()
            while queue and len(seen) < self.config.max_pages_per_domain:
                url, depth = queue.popleft()
                if url in seen:
                    continue
                if not self.policy.can_fetch(url, seed.url, depth, len(seen)):
                    result.skipped_urls.append(url)
                    continue
                seen.add(url)
                try:
                    html = fetcher(url, self.config)
                    page = extract_page(url, html)
                    if seed.source_type == "company_url" and seed.name:
                        page.company_name = seed.name
                    result.pages.append(page)
                    result.skipped_urls.extend(page.external_links)
                except Exception as exc:
                    result.failures.append(f"{url}: {exc}")
                    continue
                if self.config.delay_seconds:
                    time.sleep(self.config.delay_seconds)
                if depth < self.config.max_depth:
                    for link in page.internal_links:
                        if not self.policy.can_fetch(link, seed.url, depth + 1, len(seen)):
                            result.skipped_urls.append(link)
                        elif link not in seen:
                            queue.append((link, depth + 1))
        return result

    def _fetch(self, url: str, config: CrawlConfig) -> str:
        safe_url = validate_public_seed_url(url)
        request = Request(safe_url, headers={"User-Agent": config.user_agent, "Accept": "text/html,application/xhtml+xml"})
        context = _verified_ssl_context()
        opener = build_opener(
            _PublicRedirectHandler(),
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
