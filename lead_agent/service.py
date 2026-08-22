from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .config import CrawlConfig, SeedSource
from .crawler import CrawlResult, PublicSiteCrawler
from .models import Activity, Company
from .query_parser import CITY_TERMS, PROVINCE_TERMS, LeadQuery, parse_query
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
    failure_messages: list[str] | None = None


class LeadAgent:
    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        repository: LeadRepository | None = None,
    ):
        if repository is not None:
            self.repository = repository
            return
        if db_path is None:
            raise ValueError("必须提供数据库路径或仓储")
        self.repository = LeadRepository(db_path)
        self.repository.initialize()

    def run(
        self,
        query_text: str,
        seed_sources: list[SeedSource],
        crawl_config: CrawlConfig | None = None,
        fetcher=None,
        progress_callback=None,
        url_validator=None,
    ) -> AgentReport:
        query = parse_query(query_text)
        saved_keys: set[int] = set()

        def report_progress(crawl_progress: dict[str, int]) -> None:
            if progress_callback is not None:
                progress_callback(
                    {
                        **crawl_progress,
                        "companies_saved": len(saved_keys),
                    }
                )

        result: CrawlResult = PublicSiteCrawler(
            crawl_config or CrawlConfig(),
            url_validator=url_validator,
        ).crawl(
            seed_sources,
            fetcher=fetcher,
            progress_callback=report_progress,
        )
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
            company.province, company.city = infer_location(page.text)
            company.region = _infer_region(page.text, company.province)
            key = self.repository.upsert_company(company)
            saved_keys.add(key)
            self.repository.add_tags(key, page.tags | page.industries)
            for evidence in page.evidences:
                evidence.company_key = str(key)
                self.repository.add_evidence(evidence)
            report_progress(
                {
                    "pages_seen": len(result.pages),
                    "pages_skipped": len(result.skipped_urls),
                    "failures": len(result.failures),
                }
            )
        matches = self.search(query_text)
        return AgentReport(
            query=query,
            crawled_pages=len(result.pages),
            saved_companies=len(saved_keys),
            skipped_urls=len(result.skipped_urls),
            failures=len(result.failures),
            matches=matches,
            failure_messages=list(result.failures),
        )

    def search(
        self,
        query_text: str,
        limit: int | None = None,
        user_id: int | None = None,
        include_blocked: bool = False,
    ) -> list[dict[str, Any]]:
        query = parse_query(query_text)
        matches: list[dict[str, Any]] = []
        company_rows = self.repository.list_companies()
        tags_by_company = self.repository.get_tags_for_companies(
            [int(row["id"]) for row in company_rows]
        )
        for row in company_rows:
            if not include_blocked and int(row.get("contact_blocked", 0) or 0):
                continue
            tags = tags_by_company.get(int(row["id"]), [])
            if query.matches(row, tags):
                row["tags"] = tags
                row["score_breakdown"] = row.pop("score_breakdown_json", "{}")
                matches.append(row)
        matches.sort(key=lambda row: int(row["id"]))
        matches.sort(key=lambda row: str(row.get("updated_at", "")), reverse=True)
        matches.sort(key=lambda row: int(row.get("score", 0) or 0), reverse=True)
        matches.sort(
            key=lambda row: bool(query.preferred_industries & set(row["tags"])),
            reverse=True,
        )
        result_limit = query.limit if limit is None else _safe_limit(limit)
        results = matches[:result_limit]
        if user_id is not None:
            self.repository.record_search_history(
                user_id,
                query.raw_query,
                json.dumps(query.as_filters(), ensure_ascii=False),
                query.unknown_text,
                len(results),
            )
        return results

    def update_status(self, company_id: int, status: str) -> None:
        self.repository.update_status(company_id, status)

    def add_activity(self, activity: Activity) -> None:
        self.repository.add_activity(activity)


def infer_location(text: str) -> tuple[str, str]:
    address_match = re.search(
        r"(?:公司地址|所在地|地址)\s*[：:]?\s*([^，,。；;\r\n]+)",
        text,
    )
    location_text = address_match.group(1) if address_match else text
    province = _first_location_term(location_text, PROVINCE_TERMS)
    city = _first_location_term(location_text, CITY_TERMS)
    return province, city


def _safe_limit(value: int) -> int:
    return max(0, min(500, int(value)))


def _first_location_term(text: str, terms: tuple[str, ...]) -> str:
    occurrences = [
        (position, -len(term), term)
        for term in terms
        if (position := text.find(term)) >= 0
    ]
    return min(occurrences)[2] if occurrences else ""


_PROVINCE_REGIONS = {
    "北京": "华北",
    "天津": "华北",
    "河北": "华北",
    "山西": "华北",
    "内蒙古": "华北",
    "辽宁": "东北",
    "吉林": "东北",
    "黑龙江": "东北",
    "上海": "华东",
    "江苏": "华东",
    "浙江": "华东",
    "安徽": "华东",
    "福建": "华东",
    "江西": "华东",
    "山东": "华东",
    "河南": "华中",
    "湖北": "华中",
    "湖南": "华中",
    "广东": "华南",
    "广西": "华南",
    "海南": "华南",
    "香港": "华南",
    "澳门": "华南",
    "重庆": "西南",
    "四川": "西南",
    "贵州": "西南",
    "云南": "西南",
    "西藏": "西南",
    "陕西": "西北",
    "甘肃": "西北",
    "青海": "西北",
    "宁夏": "西北",
    "新疆": "西北",
}


def _infer_region(text: str, province: str = "") -> str:
    if province in _PROVINCE_REGIONS:
        return _PROVINCE_REGIONS[province]
    for region in ("华东", "华南", "华中", "华北", "西南", "西北", "东北"):
        if region in text:
            return region
    return ""
