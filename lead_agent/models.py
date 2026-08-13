from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CompanyStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    QUALIFIED = "qualified"
    CONTACTED = "contacted"
    PARTNERING = "partnering"
    DEFERRED = "deferred"
    DO_NOT_CONTACT = "do_not_contact"
    INVALID = "invalid"


class UserRole(StrEnum):
    ADMIN = "admin"
    SALES = "sales"


class SalesStage(StrEnum):
    PENDING = "pending"
    CONTACTED = "contacted"
    INTERESTED = "interested"
    QUOTING = "quoting"
    WON = "won"
    DEFERRED = "deferred"
    INVALID = "invalid"


@dataclass
class Company:
    name: str
    canonical_url: str = ""
    normalized_name: str = ""
    domain: str = ""
    province: str = ""
    city: str = ""
    region: str = ""
    description: str = ""
    public_phone: str = ""
    public_email: str = ""
    contact_form_url: str = ""
    address: str = ""
    score: int = 0
    score_breakdown: dict[str, int] = field(default_factory=dict)
    status: str = CompanyStatus.PENDING_REVIEW
    notes: str = ""
    first_seen_at: str = field(default_factory=utc_now)
    last_crawled_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)


@dataclass
class Evidence:
    company_key: str
    page_url: str
    page_title: str = ""
    evidence_type: str = "business"
    matched_terms: list[str] = field(default_factory=list)
    excerpt: str = ""
    collected_at: str = field(default_factory=utc_now)


@dataclass
class Activity:
    company_key: str
    activity_type: str
    result: str = ""
    activity_at: str = field(default_factory=utc_now)
    next_action_at: str = ""
    notes: str = ""


def dataclass_dict(value: Any) -> dict[str, Any]:
    """Serialize the public dataclass fields without exposing implementation state."""
    return dict(value.__dict__)
