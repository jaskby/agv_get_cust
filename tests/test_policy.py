from lead_agent.config import CrawlConfig
from lead_agent.policy import CrawlPolicy


def test_policy_allows_same_domain_html_and_removes_tracking_parts():
    policy = CrawlPolicy(CrawlConfig(max_depth=1))
    assert policy.can_fetch("https://example.com/about#team", "https://example.com/", depth=1, pages_seen=0)
    assert policy.normalize_url("https://example.com/about#team?x=1") == "https://example.com/about"


def test_policy_rejects_cross_domain_auth_and_download_links():
    policy = CrawlPolicy(CrawlConfig(max_depth=1))
    assert not policy.can_fetch("https://other.example/about", "https://example.com/", depth=1, pages_seen=0)
    assert not policy.can_fetch("https://example.com/login", "https://example.com/", depth=1, pages_seen=0)
    assert not policy.can_fetch("https://example.com/file.pdf", "https://example.com/", depth=1, pages_seen=0)


def test_policy_enforces_depth_and_page_limit():
    policy = CrawlPolicy(CrawlConfig(max_depth=1, max_pages_per_domain=2))
    assert not policy.can_fetch("https://example.com/deep/page", "https://example.com/", depth=2, pages_seen=0)
    assert not policy.can_fetch("https://example.com/third", "https://example.com/", depth=1, pages_seen=2)
