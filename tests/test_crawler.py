import ssl
import socket
from urllib.request import Request

import pytest

from lead_agent.crawler import PublicSiteCrawler
from lead_agent.config import CrawlConfig, SeedSource
from lead_agent.policy import CrawlPolicy


def test_crawler_skips_external_and_non_html_urls_without_network(monkeypatch, sample_html):
    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=1, max_pages_per_domain=3, delay_seconds=0),
        url_validator=lambda url: url,
    )
    pages = crawler.crawl([SeedSource(url="https://integrator.example/", name="fixture")], fetcher=lambda url, config: sample_html)
    urls = {page.url for page in pages.pages}
    assert "https://integrator.example/" in urls
    assert len(urls) <= 3
    assert any("outside.example" in url for url in pages.skipped_urls)
    assert any("manual.pdf" in url for url in pages.skipped_urls)


def test_custom_fetcher_validates_seed_and_discovered_urls_without_network():
    root_url = "https://public.example/"
    about_url = "https://public.example/about"
    html_by_url = {
        root_url: '<html><body><a href="/about">关于</a></body></html>',
        about_url: "<html><body>公开企业介绍</body></html>",
    }
    validated = []
    fetched = []

    def validator(url):
        validated.append(url)
        return url

    def fetcher(url, config):
        fetched.append(url)
        return html_by_url[url]

    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=1, max_pages_per_domain=2, delay_seconds=0),
        url_validator=validator,
    )
    result = crawler.crawl([SeedSource(root_url)], fetcher=fetcher)

    assert [page.url for page in result.pages] == [root_url, about_url]
    assert validated == [root_url, about_url]
    assert fetched == validated


def test_crawler_accepts_an_injected_resolver_for_offline_validation():
    resolved = []

    def resolver(host, port, *args, **kwargs):
        resolved.append((host, port))
        return [(2, 1, 6, "", ("93.184.216.34", port))]

    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=0, delay_seconds=0),
        resolver=resolver,
    )
    result = crawler.crawl(
        [SeedSource("https://public.example/")],
        fetcher=lambda url, config: "<html><body>公开企业</body></html>",
    )

    assert len(result.pages) == 1
    assert resolved == [("public.example", 443)]


@pytest.mark.parametrize("scheme", ("http", "https"))
def test_network_connection_uses_the_immediately_validated_ip_without_reresolving(
    monkeypatch,
    scheme,
):
    from lead_agent.crawler import _PinnedHTTPConnection, _PinnedHTTPSConnection

    resolver_calls = []

    def rebinding_resolver(host, port, *args, **kwargs):
        resolver_calls.append((host, port))
        address = "93.184.216.34" if len(resolver_calls) == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))]

    connected = []

    class FakeSocket:
        def settimeout(self, timeout):
            self.timeout = timeout

        def bind(self, source_address):
            raise AssertionError("unexpected source bind")

        def connect(self, address):
            connected.append(address)

        def close(self):
            pass

    monkeypatch.setattr("lead_agent.crawler.socket.socket", lambda *args: FakeSocket())
    crawler = PublicSiteCrawler(CrawlConfig(), resolver=rebinding_resolver)
    target = crawler._validate_target(f"{scheme}://public.example/")

    if scheme == "http":
        connection = _PinnedHTTPConnection(
            "public.example",
            timeout=2,
            validated_target=target,
        )
    else:
        wrapped = []

        class FakeContext:
            def wrap_socket(self, sock, server_hostname):
                wrapped.append(server_hostname)
                return sock

        connection = _PinnedHTTPSConnection(
            "public.example",
            timeout=2,
            context=FakeContext(),
            validated_target=target,
        )

    connection.connect()

    assert resolver_calls == [("public.example", 80 if scheme == "http" else 443)]
    assert connected == [("93.184.216.34", 80 if scheme == "http" else 443)]
    if scheme == "https":
        assert wrapped == ["public.example"]


def test_redirect_connection_uses_its_validated_answer_not_a_second_dns_answer(
    monkeypatch,
):
    from lead_agent.crawler import (
        _PinnedHTTPConnection,
        _PinnedTargets,
        _PublicRedirectHandler,
    )

    resolver_answers = iter(("93.184.216.34", "93.184.216.35", "127.0.0.1"))
    resolver_calls = []

    def rebinding_resolver(host, port, *args, **kwargs):
        resolver_calls.append((host, port))
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (next(resolver_answers), port),
            )
        ]

    connected = []

    class FakeSocket:
        def settimeout(self, timeout):
            pass

        def connect(self, address):
            connected.append(address)

        def close(self):
            pass

    monkeypatch.setattr("lead_agent.crawler.socket.socket", lambda *args: FakeSocket())
    crawler = PublicSiteCrawler(CrawlConfig(), resolver=rebinding_resolver)
    initial = crawler._validate_target("http://public.example/")
    targets = _PinnedTargets(initial, crawler._validate_target)
    handler = _PublicRedirectHandler(
        url_validator=targets.pin,
        policy=CrawlPolicy(CrawlConfig()),
        seed_url="http://public.example/",
        depth=0,
        pages_seen=1,
    )
    redirect = handler.redirect_request(
        Request("http://public.example/"),
        None,
        302,
        "Found",
        {},
        "http://public.example/next",
    )
    target = targets.get(redirect.full_url)

    _PinnedHTTPConnection(
        "public.example",
        timeout=2,
        validated_target=target,
    ).connect()

    assert resolver_calls == [("public.example", 80), ("public.example", 80)]
    assert connected == [("93.184.216.35", 80)]


def test_https_fetch_uses_a_verified_ca_context(monkeypatch):
    captured = {}

    class Headers:
        def get_content_type(self):
            return "text/html"

        def get_content_charset(self):
            return "utf-8"

    class Response:
        headers = Headers()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, size):
            return b"<html><title>ok</title></html>"

    class Opener:
        def open(self, request, **kwargs):
            captured.update(kwargs)
            return Response()

    def fake_build_opener(*handlers):
        captured["context"] = next(
            handler._context
            for handler in handlers
            if hasattr(handler, "_context")
        )
        return Opener()

    monkeypatch.setattr("lead_agent.crawler.build_opener", fake_build_opener)
    validated = []
    crawler = PublicSiteCrawler(
        CrawlConfig(),
        url_validator=lambda url: validated.append(url) or url,
    )
    html = crawler._fetch("https://example.com/", CrawlConfig())
    assert "<title>ok</title>" in html
    assert validated == ["https://example.com/"]
    assert captured["context"].verify_mode == ssl.CERT_REQUIRED
    assert captured["context"].check_hostname is True


def test_redirects_are_revalidated_before_following(monkeypatch):
    from lead_agent.crawler import _PublicRedirectHandler

    validated = []

    def reject_private_redirect(url):
        validated.append(url)
        raise ValueError("private redirect")

    handler = _PublicRedirectHandler(
        url_validator=reject_private_redirect,
        policy=CrawlPolicy(CrawlConfig()),
        seed_url="https://public.example/",
        depth=0,
        pages_seen=1,
    )
    with pytest.raises(ValueError, match="private redirect"):
        handler.redirect_request(
            Request("https://public.example/"),
            None,
            302,
            "Found",
            {},
            "http://127.0.0.1/admin",
        )
    assert validated == ["http://127.0.0.1/admin"]


@pytest.mark.parametrize(
    "redirect_url",
    (
        "https://outside.example/about",
        "https://public.example/login",
    ),
)
def test_redirects_must_obey_origin_seed_crawl_policy(redirect_url):
    from lead_agent.crawler import _PublicRedirectHandler

    validated = []
    handler = _PublicRedirectHandler(
        url_validator=lambda url: validated.append(url) or url,
        policy=CrawlPolicy(CrawlConfig()),
        seed_url="https://public.example/",
        depth=0,
        pages_seen=1,
    )

    with pytest.raises(ValueError, match="采集策略"):
        handler.redirect_request(
            Request("https://public.example/"),
            None,
            302,
            "Found",
            {},
            redirect_url,
        )
    assert validated == [redirect_url]


def test_company_url_seed_name_overrides_ambiguous_page_headings(sample_html):
    noisy_html = sample_html.replace(
        "<header><h1>华智智能物流系统有限公司</h1></header>",
        "<header><h1>让自动化真正落地</h1><h2>核心业务</h2></header>",
    )
    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=0, delay_seconds=0),
        url_validator=lambda url: url,
    )
    result = crawler.crawl(
        [SeedSource("https://integrator.example/", "华智智能物流系统有限公司", "company_url")],
        fetcher=lambda url, config: noisy_html,
    )
    assert result.pages[0].company_name == "华智智能物流系统有限公司"


@pytest.mark.parametrize(
    ("html", "expected_reason"),
    (
        (
            '<html><title>请登录</title><body>请登录后查看<a href="/private">继续</a></body></html>',
            "需要登录",
        ),
        (
            '<html><title>Login required</title><body>Sign in to continue<a href="/private">Continue</a></body></html>',
            "需要登录",
        ),
        (
            '<html><title>安全验证</title><body>请完成验证码<a href="/private">继续</a></body></html>',
            "验证码",
        ),
        (
            '<html><title>Verify you are human</title><body>CAPTCHA challenge<a href="/private">Continue</a></body></html>',
            "验证码",
        ),
        (
            '<html><title>403 Forbidden</title><body>Access denied<a href="/private">Continue</a></body></html>',
            "禁止访问",
        ),
    ),
)
def test_access_interstitial_records_failure_without_counting_or_traversing(
    html,
    expected_reason,
):
    fetched = []
    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=1, max_pages_per_domain=2, delay_seconds=0),
        url_validator=lambda url: url,
    )

    result = crawler.crawl(
        [SeedSource("https://public.example/")],
        fetcher=lambda url, config: fetched.append(url) or html,
    )

    assert result.pages == []
    assert len(result.failures) == 1
    assert expected_reason in result.failures[0]
    assert fetched == ["https://public.example/"]


@pytest.mark.parametrize(
    "login_markup",
    (
        '<form><input name="account"><input type="password"><button>Continue</button></form>',
        '<form class="login-form" action="/session"><input name="account"><button>Continue</button></form>',
    ),
)
def test_form_only_login_interstitial_stops_before_extraction_or_traversal(
    monkeypatch,
    login_markup,
):
    fetched = []
    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=1, max_pages_per_domain=2, delay_seconds=0),
        url_validator=lambda url: url,
    )
    monkeypatch.setattr(
        "lead_agent.crawler.extract_page",
        lambda url, html: pytest.fail("login interstitial was extracted"),
    )
    html = f'<html><body>{login_markup}<a href="/private">Continue</a></body></html>'

    result = crawler.crawl(
        [SeedSource("https://public.example/")],
        fetcher=lambda url, config: fetched.append(url) or html,
    )

    assert result.pages == []
    assert len(result.failures) == 1
    assert "需要登录" in result.failures[0]
    assert fetched == ["https://public.example/"]


@pytest.mark.parametrize(
    "ordinary_form",
    (
        '<form action="/authors/search"><input name="query"><button>Search</button></form>',
        '<form class="session-filter"><select name="year"><option>2026</option></select></form>',
    ),
)
def test_ordinary_auth_or_session_substrings_are_not_login_interstitials(
    ordinary_form,
):
    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=0, delay_seconds=0),
        url_validator=lambda url: url,
    )
    html = f"<html><body><h1>Public directory</h1>{ordinary_form}</body></html>"

    result = crawler.crawl(
        [SeedSource("https://public.example/")],
        fetcher=lambda url, config: html,
    )

    assert [page.url for page in result.pages] == ["https://public.example/"]
    assert result.failures == []


@pytest.mark.parametrize(
    "captcha_markup",
    (
        '<div class="g-recaptcha" data-sitekey="public-key"></div>',
        '<div class="h-captcha" data-sitekey="public-key"></div>',
        '<div class="cf-turnstile" data-sitekey="public-key"></div>',
        '<iframe src="https://www.google.com/recaptcha/api2/anchor"></iframe>',
        '<iframe src="https://newassets.hcaptcha.com/captcha/v1/checkbox"></iframe>',
        '<iframe src="https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile"></iframe>',
    ),
)
def test_captcha_widget_interstitial_stops_before_extraction_or_traversal(
    monkeypatch,
    captcha_markup,
):
    fetched = []
    crawler = PublicSiteCrawler(
        CrawlConfig(max_depth=1, max_pages_per_domain=2, delay_seconds=0),
        url_validator=lambda url: url,
    )
    monkeypatch.setattr(
        "lead_agent.crawler.extract_page",
        lambda url, html: pytest.fail("CAPTCHA interstitial was extracted"),
    )
    html = f'<html><body>{captcha_markup}<a href="/private">Continue</a></body></html>'

    result = crawler.crawl(
        [SeedSource("https://public.example/")],
        fetcher=lambda url, config: fetched.append(url) or html,
    )

    assert result.pages == []
    assert len(result.failures) == 1
    assert "验证码" in result.failures[0]
    assert fetched == ["https://public.example/"]
