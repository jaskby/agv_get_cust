from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import CrawlConfig, SeedSource
from .crawler import CrawlResult, PublicSiteCrawler
from .models import Activity, Company
from .query_parser import LeadQuery, parse_query
from .repository import LeadRepository
from .scoring import score_company


@dataclass
class AgentReport:
    query: LeadQuery
    crawled_pages: int = 0
    saved_companies: int = 0
    skipped_urls: int = 0
    failures: int = 0
    matches: list[dict[str, Any]] | None = None


class LeadAgent:
    def __init__(self, db_path: str | Path):
        self.repository = LeadRepository(db_path)
        self.repository.initialize()

    def run(self, query_text: str, seed_sources: list[SeedSource], crawl_config: CrawlConfig | None = None, fetcher=None) -> AgentReport:
        query = parse_query(query_text)
        result: CrawlResult = PublicSiteCrawler(crawl_config or CrawlConfig()).crawl(seed_sources, fetcher=fetcher)
        saved_keys: set[int] = set()
        for page in result.pages:
            company = Company(
                name=page.company_name or urlparse(page.url).hostname or page.url,
                canonical_url=page.url,
                description=page.description,
                public_phone=page.public_phone,
                public_email=page.public_email,
                contact_form_url=page.contact_form_url,
            )
            score, breakdown = score_company(company, page.tags, page.evidences)
            company.score = score
            company.score_breakdown = breakdown
            company.region = _infer_region(page.text)
            key = self.repository.upsert_company(company)
            saved_keys.add(key)
            self.repository.add_tags(key, page.tags | page.industries)
            for evidence in page.evidences:
                evidence.company_key = str(key)
                self.repository.add_evidence(evidence)
        matches = self.search(query_text)
        return AgentReport(query, len(result.pages), len(saved_keys), len(result.skipped_urls), len(result.failures), matches)

    def search(self, query_text: str, limit: int = 50) -> list[dict[str, Any]]:
        query = parse_query(query_text)
        matches: list[dict[str, Any]] = []
        for row in self.repository.list_companies():
            tags = self.repository.get_tags(row["id"])
            if query.matches(row, tags):
                row["tags"] = tags
                row["score_breakdown"] = row.pop("score_breakdown_json", "{}")
                matches.append(row)
        return matches[:limit]

    def update_status(self, company_id: int, status: str) -> None:
        self.repository.update_status(company_id, status)

    def add_activity(self, activity: Activity) -> None:
        self.repository.add_activity(activity)


def _infer_region(text: str) -> str:
    for region in ("华东", "华南", "华中", "华北", "西南", "西北", "东北"):
        if region in text:
            return region
    return ""
