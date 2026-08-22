from __future__ import annotations

from collections.abc import Iterable

from .models import Company, Evidence


def score_company(company: Company, tags: Iterable[str], evidences: Iterable[Evidence]) -> tuple[int, dict[str, int]]:
    tag_set = set(tags)
    evidence_list = list(evidences)
    evidence_text = " ".join((item.excerpt or "") + " " + (item.page_title or "") for item in evidence_list)
    breakdown = {
        "automation_capability": 25 if tag_set & {"AGV", "AMR", "无人叉车"} else 0,
        "software_capability": 20 if tag_set & {"WMS", "WCS", "MES"} else 0,
        "warehouse_equipment": 15 if tag_set & {"立体库", "货架", "输送线"} else 0,
        "target_industry": 15 if any(term in evidence_text for term in ("汽车", "锂电", "家电", "食品", "医药", "3C", "物流仓储")) else 0,
        "project_case": 10 if any(item.evidence_type == "case" for item in evidence_list) else 0,
        "public_contact": 5 if company.public_phone or company.public_email else 0,
        "partner_signal": 10 if any(item.evidence_type == "partner" for item in evidence_list) else 0,
    }
    total = min(100, sum(breakdown.values()))
    return total, breakdown
