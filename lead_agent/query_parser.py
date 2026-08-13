from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .models import Company


CAPABILITY_TERMS = ("AGV", "AMR", "无人叉车", "WMS", "WCS", "MES", "立体库", "货架", "输送线", "机器人集成", "仓储规划", "工厂物流")
INDUSTRY_TERMS = ("汽车", "锂电", "家电", "食品", "医药", "3C", "物流仓储")
REGION_TERMS = ("华东", "华南", "华中", "华北", "西南", "西北", "东北")
NEGATIVE_MARKERS = ("没有", "不含", "排除", "不要", "无")


@dataclass
class LeadQuery:
    raw_query: str
    required_tags: set[str] = field(default_factory=set)
    preferred_industries: set[str] = field(default_factory=set)
    regions: set[str] = field(default_factory=set)
    exclude_tags: set[str] = field(default_factory=set)
    min_score: int = 0
    nationwide: bool = False

    def matches(self, company: Company | dict, tags: Iterable[str]) -> bool:
        tag_set = set(tags)
        company_region = company.region if isinstance(company, Company) else str(company.get("region", ""))
        score = company.score if isinstance(company, Company) else int(company.get("score", 0) or 0)
        if not self.required_tags <= tag_set:
            return False
        if self.exclude_tags & tag_set:
            return False
        if score < self.min_score:
            return False
        if self.regions and not self.nationwide and company_region not in self.regions:
            return False
        return True


def parse_query(raw_query: str) -> LeadQuery:
    query = LeadQuery(raw_query=raw_query)
    lower = raw_query.lower()
    query.nationwide = "全国" in raw_query
    query.regions = {term for term in REGION_TERMS if term in raw_query}
    score_match = re.search(r"(?:不少于|不低于|大于等于|>=)\s*(\d{1,3})\s*分?|(?P<above>\d{1,3})\s*分?\s*(?:以上|及以上)", raw_query)
    if score_match:
        query.min_score = min(100, int(score_match.group(1) or score_match.group("above")))

    for term in CAPABILITY_TERMS:
        occurrences = list(re.finditer(re.escape(term), raw_query, flags=re.IGNORECASE))
        if any(_is_negative(raw_query, occurrence.start()) for occurrence in occurrences):
            query.exclude_tags.add(term)
        if any(not _is_negative(raw_query, occurrence.start()) for occurrence in occurrences):
            query.required_tags.add(term)

    query.preferred_industries = {term for term in INDUSTRY_TERMS if term.lower() in lower}
    return query


def _is_negative(text: str, start: int) -> bool:
    context = text[max(0, start - 8):start]
    return any(marker in context for marker in NEGATIVE_MARKERS)
