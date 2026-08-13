from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse


@dataclass(frozen=True)
class CrawlConfig:
    max_depth: int = 1
    max_pages_per_domain: int = 30
    delay_seconds: float = 1.5
    timeout_seconds: float = 15.0
    max_response_bytes: int = 2_000_000
    max_retries: int = 1
    user_agent: str = "IntegratorLeadAgent/0.1 (public business research)"

    def __post_init__(self) -> None:
        if self.max_depth < 0:
            raise ValueError("max_depth must be non-negative")
        if self.max_pages_per_domain <= 0:
            raise ValueError("max_pages_per_domain must be positive")
        if self.delay_seconds < 0:
            raise ValueError("delay_seconds must be non-negative")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")


@dataclass(frozen=True)
class SeedSource:
    url: str
    name: str = ""
    source_type: str = "manual"

    def __post_init__(self) -> None:
        parsed = urlparse(self.url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"seed URL must be an absolute HTTP(S) URL: {self.url}")


@dataclass(frozen=True)
class SeedConfig:
    seeds: tuple[SeedSource, ...] = field(default_factory=tuple)
    crawl: CrawlConfig = field(default_factory=CrawlConfig)


def load_seed_config(path: str | Path) -> SeedConfig:
    """Load the small seed YAML shape, with a standard-library fallback."""
    content = Path(path).read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
    except ImportError:
        return _load_simple_yaml(content)

    raw = yaml.safe_load(content) or {}
    seeds = tuple(
        SeedSource(str(item["url"]), str(item.get("name", "")), str(item.get("source_type", "manual")))
        for item in raw.get("seeds", [])
    )
    crawl_raw = raw.get("crawl", {})
    crawl = CrawlConfig(**{key: crawl_raw[key] for key in CrawlConfig.__dataclass_fields__ if key in crawl_raw})
    return SeedConfig(seeds=seeds, crawl=crawl)


def _load_simple_yaml(content: str) -> SeedConfig:
    seeds: list[SeedSource] = []
    crawl_values: dict[str, object] = {}
    current: dict[str, str] | None = None
    section = ""
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith(":") and not line.startswith("-"):
            section = line[:-1]
            current = None
            continue
        if line.startswith("-"):
            current = {}
            if section == "seeds":
                seeds.append(SeedSource(url="https://example.com/"))
                current = {"url": "https://example.com/"}
            continue
        if ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        value = value.strip(" '\"")
        if section == "crawl":
            crawl_values[key] = _coerce_scalar(value)
        elif section == "seeds" and current is not None:
            current[key] = value
            if seeds:
                seeds[-1] = SeedSource(current.get("url", "https://example.com/"), current.get("name", ""), current.get("source_type", "manual"))
    crawl_keys = set(CrawlConfig.__dataclass_fields__)
    crawl = CrawlConfig(**{key: value for key, value in crawl_values.items() if key in crawl_keys})
    return SeedConfig(tuple(seeds), crawl)


def _coerce_scalar(value: str) -> object:
    try:
        return float(value) if "." in value else int(value)
    except ValueError:
        return value
