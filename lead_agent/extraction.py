from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

from .models import Evidence
from .policy import normalize_url, same_registered_domain
from .query_parser import CAPABILITY_TERMS, INDUSTRY_TERMS


TAG_TERMS = tuple(CAPABILITY_TERMS)
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}\b", re.I)
PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[-\s]?)?(?:0\d{2,3}[-\s]?)?\d{7,8}(?!\d)")
REJECTED_EMAIL_LOCAL = {"noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon", "postmaster", "webmaster"}
SOCIAL_HOSTS = {"facebook.com", "instagram.com", "linkedin.com", "youtube.com", "twitter.com", "x.com", "tiktok.com"}
PLACEHOLDER_PHONE_DIGITS = {"01088888888", "4008888888", "8008888888"}


@dataclass
class PageExtraction:
    url: str
    title: str = ""
    company_name: str = ""
    description: str = ""
    public_phone: str = ""
    public_email: str = ""
    contact_form_url: str = ""
    tags: set[str] = field(default_factory=set)
    industries: set[str] = field(default_factory=set)
    evidences: list[Evidence] = field(default_factory=list)
    internal_links: list[str] = field(default_factory=list)
    external_links: list[str] = field(default_factory=list)
    text: str = ""


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.heading_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.text_parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self._in_title = False
        self._in_heading = False
        self._in_h1 = False
        self._skip_depth = 0
        self._current_href = ""
        self._current_anchor: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "template"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = True
        if tag in {"h1", "h2", "h3"}:
            self._in_heading = True
        if tag == "h1":
            self._in_h1 = True
        if tag == "a":
            self._current_href = dict(attrs).get("href") or ""
            self._current_anchor = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "template"} and self._skip_depth:
            self._skip_depth -= 1
            return
        if self._skip_depth:
            return
        if tag == "title":
            self._in_title = False
        if tag in {"h1", "h2", "h3"}:
            self._in_heading = False
        if tag == "h1":
            self._in_h1 = False
        if tag == "a" and self._current_href:
            self.links.append((self._current_href, " ".join(self._current_anchor)))
            self._current_href = ""
            self._current_anchor = []

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        clean = " ".join(data.split())
        if not clean:
            return
        self.text_parts.append(clean)
        if self._in_title:
            self.title_parts.append(clean)
        if self._in_heading:
            self.heading_parts.append(clean)
        if self._in_h1:
            self.h1_parts.append(clean)
        if self._current_href:
            self._current_anchor.append(clean)


def extract_page(url: str, html: str) -> PageExtraction:
    parser = _PageParser()
    parser.feed(html)
    text = " ".join(parser.text_parts)
    title = " ".join(parser.title_parts).strip()
    first_h1 = parser.h1_parts[0].strip() if parser.h1_parts else ""
    company_name = first_h1 or title.split("|")[0].split("-")[0].strip()
    tags = {term for term in TAG_TERMS if _contains_term(text, term)}
    industries = {term for term in INDUSTRY_TERMS if _contains_term(text, term)}
    emails = [email.lower() for email in EMAIL_RE.findall(text) if _valid_email(email)]
    explicit_phones = [href[4:].strip() for href, _ in parser.links if href.lower().startswith("tel:")]
    visible_phones = [re.sub(r"\s+", "", phone) for phone in PHONE_RE.findall(text) if "ICP备" not in text[max(0, text.find(phone) - 8):text.find(phone) + len(phone) + 2]]
    phones = [phone for phone in explicit_phones + visible_phones if _valid_phone(phone)]
    internal_links: list[str] = []
    external_links: list[str] = []
    contact_form_url = ""
    for href, anchor in parser.links:
        absolute = normalize_url(urljoin(url, html_lib.unescape(href)))
        if same_registered_domain(absolute, url):
            internal_links.append(absolute)
            if not contact_form_url and ("联系" in anchor or "contact" in absolute.lower() or "form" in absolute.lower()):
                contact_form_url = absolute
        elif urlparse(absolute).scheme in {"http", "https"}:
            external_links.append(absolute)
    internal_links = list(dict.fromkeys(internal_links))
    external_links = list(dict.fromkeys(external_links))
    evidence = _make_evidence(url, title, text, tags | industries)
    return PageExtraction(
        url=url,
        title=title,
        company_name=company_name,
        description=text[:500],
        public_phone=phones[0] if phones else "",
        public_email=emails[0] if emails else "",
        contact_form_url=contact_form_url,
        tags=tags,
        industries=industries,
        evidences=evidence,
        internal_links=internal_links,
        external_links=external_links,
        text=text,
    )


def _contains_term(text: str, term: str) -> bool:
    return term.lower() in text.lower()


def _valid_email(email: str) -> bool:
    local, _, domain = email.lower().partition("@")
    if local in REJECTED_EMAIL_LOCAL or "example.invalid" in domain:
        return False
    return not any(domain == host or domain.endswith("." + host) for host in SOCIAL_HOSTS)


def _valid_phone(phone: str) -> bool:
    digits = re.sub(r"\D", "", phone)
    return 7 <= len(digits) <= 14 and digits not in PLACEHOLDER_PHONE_DIGITS


def _make_evidence(url: str, title: str, text: str, terms: set[str]) -> list[Evidence]:
    evidences: list[Evidence] = []
    lower_url = url.lower()
    evidence_type = "business"
    if any(word in lower_url or word in text for word in ("case", "cases", "案例", "项目")):
        evidence_type = "case"
    elif any(word in lower_url or word in text for word in ("partner", "合作伙伴", "代理")):
        evidence_type = "partner"
    elif any(word in lower_url or word in text for word in ("contact", "联系我们")):
        evidence_type = "contact"
    excerpt = _excerpt(text, terms)
    if excerpt or title:
        evidences.append(Evidence(company_key="", page_url=url, page_title=title, evidence_type=evidence_type, matched_terms=sorted(terms), excerpt=excerpt))
    return evidences


def _excerpt(text: str, terms: set[str]) -> str:
    if not text:
        return ""
    lower = text.lower()
    positions = [lower.find(term.lower()) for term in terms if lower.find(term.lower()) >= 0]
    start = max(0, min(positions) - 80) if positions else 0
    return text[start:start + 240]
