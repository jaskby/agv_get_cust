import pytest

from lead_agent.config import CrawlConfig
from lead_agent.policy import CrawlPolicy, validate_public_seed_url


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


def test_seed_validation_rejects_local_private_and_credential_urls():
    def fixture_resolver(host, port, *args, **kwargs):
        mapping = {
            "internal.example": "10.0.0.8",
            "public.example": "93.184.216.34",
        }
        return [(2, 1, 6, "", (mapping.get(host, host), port or 443))]

    unsafe_urls = (
        "file:///etc/passwd",
        "http://localhost/admin",
        "https://service.local/",
        "https://user:pass@example.com/",
        "https://10.0.0.8/",
        "https://internal.example/",
    )
    for url in unsafe_urls:
        with pytest.raises(ValueError):
            validate_public_seed_url(url, resolver=fixture_resolver)

    assert (
        validate_public_seed_url(
            "HTTPS://PUBLIC.EXAMPLE/a/../about/?tracking=1#team",
            resolver=fixture_resolver,
        )
        == "https://public.example/about"
    )


@pytest.mark.parametrize(
    "address",
    (
        "127.0.0.1",
        "0.0.0.0",
        "169.254.10.1",
        "224.0.0.1",
        "192.0.2.10",
        "::1",
        "fe80::1",
        "ff02::1",
        "2001:db8::1",
    ),
)
def test_seed_validation_rejects_special_ip_ranges(address):
    def resolver(host, port, *args, **kwargs):
        return [(2, 1, 6, "", (address, port or 443))]

    with pytest.raises(ValueError):
        validate_public_seed_url("https://special.example/", resolver=resolver)


def test_seed_validation_requires_every_dns_answer_to_be_public():
    def mixed_resolver(host, port, *args, **kwargs):
        return [
            (2, 1, 6, "", ("93.184.216.34", port or 443)),
            (2, 1, 6, "", ("10.10.0.5", port or 443)),
        ]

    with pytest.raises(ValueError):
        validate_public_seed_url(
            "https://mixed.example/",
            resolver=mixed_resolver,
        )


def test_seed_validation_rejects_unresolvable_or_empty_dns_answers():
    def failed_resolver(host, port, *args, **kwargs):
        raise OSError("fixture DNS failure")

    with pytest.raises(ValueError, match="解析"):
        validate_public_seed_url(
            "https://missing.example/",
            resolver=failed_resolver,
        )
    with pytest.raises(ValueError, match="解析"):
        validate_public_seed_url(
            "https://missing.example/",
            resolver=lambda *args, **kwargs: [],
        )
