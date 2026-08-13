from lead_agent.crawler import PublicSiteCrawler
from lead_agent.config import CrawlConfig, SeedSource
import ssl


def test_crawler_skips_external_and_non_html_urls_without_network(monkeypatch, sample_html):
    crawler = PublicSiteCrawler(CrawlConfig(max_depth=1, max_pages_per_domain=3, delay_seconds=0))
    pages = crawler.crawl([SeedSource(url="https://integrator.example/", name="fixture")], fetcher=lambda url, config: sample_html)
    urls = {page.url for page in pages.pages}
    assert "https://integrator.example/" in urls
    assert len(urls) <= 3
    assert any("outside.example" in url for url in pages.skipped_urls)
    assert any("manual.pdf" in url for url in pages.skipped_urls)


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

    def fake_urlopen(request, **kwargs):
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr("lead_agent.crawler.urlopen", fake_urlopen)
    html = PublicSiteCrawler(CrawlConfig())._fetch("https://example.com/", CrawlConfig())
    assert "<title>ok</title>" in html
    assert captured["context"].verify_mode == ssl.CERT_REQUIRED
    assert captured["context"].check_hostname is True


def test_company_url_seed_name_overrides_ambiguous_page_headings(sample_html):
    noisy_html = sample_html.replace(
        "<header><h1>华智智能物流系统有限公司</h1></header>",
        "<header><h1>让自动化真正落地</h1><h2>核心业务</h2></header>",
    )
    crawler = PublicSiteCrawler(CrawlConfig(max_depth=0, delay_seconds=0))
    result = crawler.crawl(
        [SeedSource("https://integrator.example/", "华智智能物流系统有限公司", "company_url")],
        fetcher=lambda url, config: noisy_html,
    )
    assert result.pages[0].company_name == "华智智能物流系统有限公司"
