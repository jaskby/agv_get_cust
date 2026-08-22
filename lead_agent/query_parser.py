from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .models import Company


CAPABILITY_TERMS = (
    "AGV",
    "AMR",
    "无人叉车",
    "WMS",
    "WCS",
    "MES",
    "立体库",
    "货架",
    "输送线",
    "机器人集成",
    "仓储规划",
    "工厂物流",
)
INDUSTRY_TERMS = ("汽车", "锂电", "家电", "食品", "医药", "3C", "物流仓储")
REGION_TERMS = ("华东", "华南", "华中", "华北", "西南", "西北", "东北")
PROVINCE_TERMS = (
    "北京",
    "天津",
    "河北",
    "山西",
    "内蒙古",
    "辽宁",
    "吉林",
    "黑龙江",
    "上海",
    "江苏",
    "浙江",
    "安徽",
    "福建",
    "江西",
    "山东",
    "河南",
    "湖北",
    "湖南",
    "广东",
    "广西",
    "海南",
    "重庆",
    "四川",
    "贵州",
    "云南",
    "西藏",
    "陕西",
    "甘肃",
    "青海",
    "宁夏",
    "新疆",
    "香港",
    "澳门",
)
CITY_TERMS = (
    "北京",
    "天津",
    "上海",
    "重庆",
    "石家庄",
    "太原",
    "呼和浩特",
    "沈阳",
    "大连",
    "长春",
    "哈尔滨",
    "南京",
    "苏州",
    "无锡",
    "常州",
    "南通",
    "杭州",
    "宁波",
    "嘉兴",
    "合肥",
    "芜湖",
    "福州",
    "厦门",
    "泉州",
    "南昌",
    "济南",
    "青岛",
    "烟台",
    "郑州",
    "武汉",
    "长沙",
    "广州",
    "深圳",
    "佛山",
    "东莞",
    "惠州",
    "南宁",
    "海口",
    "成都",
    "绵阳",
    "贵阳",
    "昆明",
    "西安",
    "兰州",
    "西宁",
    "银川",
    "乌鲁木齐",
    "拉萨",
    "香港",
    "澳门",
)
QUERY_FILLERS = (
    "找",
    "家",
    "做",
    "的",
    "公司",
    "企业",
    "系统集成商",
    "集成商",
    "优先",
    "重点",
    "筛选",
    "地区",
    "行业",
    "评分",
    "分",
    "以上",
    "及以上",
    "全国",
    "排除",
    "不要",
    "但",
    "有",
    "和",
    "以及",
)
NEGATIVE_MARKERS = ("没有", "不含", "排除", "不要", "无")
STAGE_TERMS = {
    "待联系": "pending",
    "未联系": "pending",
    "已联系": "contacted",
    "有意向": "interested",
    "报价中": "quoting",
    "已报价": "quoting",
    "已成交": "won",
    "成交": "won",
    "暂无需求": "deferred",
    "暂缓": "deferred",
    "无效客户": "invalid",
    "无效": "invalid",
}

_PROVINCE_SUFFIXES = (
    "维吾尔自治区",
    "壮族自治区",
    "回族自治区",
    "特别行政区",
    "自治区",
    "省",
    "市",
)
_CITY_SUFFIXES = ("地区", "市")
_SUFFIXED_CITY_PATTERN = re.compile(
    r"(?:([\u4e00-\u9fff]{2,9})市|([\u4e00-\u9fff]{2,8})地区)"
)
_SCORE_PATTERN = re.compile(
    r"(?:不少于|不低于|大于等于|>=)\s*(\d{1,3})\s*分?"
    r"|(?P<above>\d{1,3})\s*分?\s*(?:以上|及以上)"
)


@dataclass
class LeadQuery:
    raw_query: str
    required_tags: set[str] = field(default_factory=set)
    preferred_industries: set[str] = field(default_factory=set)
    regions: set[str] = field(default_factory=set)
    provinces: set[str] = field(default_factory=set)
    cities: set[str] = field(default_factory=set)
    stages: set[str] = field(default_factory=set)
    exclude_stages: set[str] = field(default_factory=set)
    exclude_tags: set[str] = field(default_factory=set)
    min_score: int = 0
    nationwide: bool = False
    limit: int = 50
    unknown_text: str = ""

    def as_filters(self) -> dict[str, object]:
        return {
            "required_tags": sorted(self.required_tags),
            "preferred_industries": sorted(self.preferred_industries),
            "regions": sorted(self.regions),
            "provinces": sorted(self.provinces),
            "cities": sorted(self.cities),
            "stages": sorted(self.stages),
            "exclude_stages": sorted(self.exclude_stages),
            "exclude_tags": sorted(self.exclude_tags),
            "min_score": self.min_score,
            "nationwide": self.nationwide,
            "limit": self.limit,
        }

    def matches(self, company: Company | dict, tags: Iterable[str]) -> bool:
        tag_set = set(tags)
        company_region = str(_company_value(company, "region", "") or "")
        company_province = _normalize_province(
            str(_company_value(company, "province", "") or "")
        )
        company_city = _normalize_city(
            str(_company_value(company, "city", "") or "")
        )
        sales_stage = str(_company_value(company, "sales_stage", "") or "")
        score = int(_company_value(company, "score", 0) or 0)
        if not self.required_tags <= tag_set:
            return False
        if self.exclude_tags & tag_set:
            return False
        if score < self.min_score:
            return False
        if self.regions and company_region not in self.regions:
            return False
        if self.provinces and company_province not in self.provinces:
            return False
        if self.cities and company_city not in self.cities:
            return False
        if self.stages and sales_stage not in self.stages:
            return False
        if sales_stage in self.exclude_stages:
            return False
        return True


def parse_query(raw_query: str) -> LeadQuery:
    query = LeadQuery(raw_query=raw_query)
    consumed = [False] * len(raw_query)

    quantity_match = re.search(r"找\s*(\d+)\s*家", raw_query)
    if quantity_match:
        query.limit = _safe_limit(int(quantity_match.group(1)))
        _consume(consumed, quantity_match.start(), quantity_match.end())

    query.nationwide = "全国" in raw_query
    _consume_literal(raw_query, consumed, "全国")

    for region in REGION_TERMS:
        for occurrence in re.finditer(re.escape(region), raw_query):
            query.regions.add(region)
            end = _include_suffix(raw_query, occurrence.end(), ("地区",))
            _consume(consumed, occurrence.start(), end)

    score_match = _SCORE_PATTERN.search(raw_query)
    if score_match:
        query.min_score = min(
            100,
            int(score_match.group(1) or score_match.group("above")),
        )
        _consume(consumed, score_match.start(), score_match.end())

    capability_occurrences = _non_overlapping_occurrences(
        raw_query,
        CAPABILITY_TERMS,
    )
    capability_spans = [
        (occurrence.start(), occurrence.end())
        for _, occurrence in capability_occurrences
    ]
    for term, occurrence in capability_occurrences:
        marker_span = _negative_marker_span(
            raw_query,
            occurrence.start(),
            capability_spans,
        )
        if marker_span is None:
            query.required_tags.add(term)
        else:
            query.exclude_tags.add(term)
            _consume(consumed, *marker_span)
        _consume(consumed, occurrence.start(), occurrence.end())

    for term in sorted(INDUSTRY_TERMS, key=len, reverse=True):
        for occurrence in re.finditer(re.escape(term), raw_query, flags=re.IGNORECASE):
            query.preferred_industries.add(term)
            _consume(consumed, occurrence.start(), occurrence.end())

    stage_occurrences = _non_overlapping_occurrences(raw_query, STAGE_TERMS)
    stage_spans = [
        (occurrence.start(), occurrence.end())
        for _, occurrence in stage_occurrences
    ]
    for label, occurrence in stage_occurrences:
        stage = STAGE_TERMS[label]
        marker_span = _negative_marker_span(
            raw_query,
            occurrence.start(),
            stage_spans,
        )
        if marker_span is None:
            query.stages.add(stage)
        else:
            query.exclude_stages.add(stage)
            _consume(consumed, *marker_span)
        _consume(consumed, occurrence.start(), occurrence.end())

    for city in sorted(CITY_TERMS, key=len, reverse=True):
        for occurrence in re.finditer(re.escape(city), raw_query):
            query.cities.add(city)
            end = _include_suffix(raw_query, occurrence.end(), _CITY_SUFFIXES)
            _consume(consumed, occurrence.start(), end)

    location_text = _remaining_text(raw_query, consumed)
    for occurrence in _SUFFIXED_CITY_PATTERN.finditer(location_text):
        if not _is_generic_city_boundary(
            raw_query,
            consumed,
            occurrence.end(),
        ):
            continue
        group_index = 1 if occurrence.group(1) is not None else 2
        city, city_offset = _location_fragment(occurrence.group(group_index))
        if len(city) >= 2 and not city.endswith("城"):
            query.cities.add(city)
            city_start = occurrence.start(group_index) + city_offset
            _consume(consumed, city_start, occurrence.end())

    for province in sorted(PROVINCE_TERMS, key=len, reverse=True):
        for occurrence in re.finditer(re.escape(province), raw_query):
            term_span = (occurrence.start(), occurrence.end())
            if (
                any(consumed[term_span[0] : term_span[1]])
                and province not in query.cities
            ):
                continue
            query.provinces.add(province)
            end = _include_suffix(raw_query, occurrence.end(), _PROVINCE_SUFFIXES)
            _consume(consumed, occurrence.start(), end)

    _consume_grammar_fillers(raw_query, consumed)
    query.unknown_text = _normalize_unknown(_remaining_text(raw_query, consumed))
    return query


def _company_value(company: Company | dict, key: str, default: object) -> object:
    if isinstance(company, Company):
        return getattr(company, key, default)
    return company.get(key, default)


def _safe_limit(value: int) -> int:
    return max(1, min(500, value))


def _normalize_province(value: str) -> str:
    for suffix in _PROVINCE_SUFFIXES:
        if value.endswith(suffix):
            return value[: -len(suffix)]
    return value


def _normalize_city(value: str) -> str:
    for suffix in _CITY_SUFFIXES:
        if value.endswith(suffix):
            return value[: -len(suffix)]
    return value


def _non_overlapping_occurrences(
    text: str,
    terms: Iterable[str],
) -> list[tuple[str, re.Match[str]]]:
    occupied = [False] * len(text)
    matches: list[tuple[str, re.Match[str]]] = []
    for term in sorted(terms, key=len, reverse=True):
        for occurrence in re.finditer(re.escape(term), text, flags=re.IGNORECASE):
            if any(occupied[occurrence.start() : occurrence.end()]):
                continue
            for index in range(occurrence.start(), occurrence.end()):
                occupied[index] = True
            matches.append((term, occurrence))
    return sorted(matches, key=lambda item: item[1].start())


def _negative_marker_span(
    text: str,
    start: int,
    recognized_spans: Iterable[tuple[int, int]],
) -> tuple[int, int] | None:
    context_start = 0
    context = text[:start]
    boundary = max(
        (
            context.rfind(marker)
            for marker in ("。", "；", ";", "！", "!", "？", "?", "但")
        ),
        default=-1,
    )
    if boundary >= 0:
        context_start += boundary + 1
        context = context[boundary + 1 :]
    candidates: list[tuple[int, int]] = []
    for marker in sorted(NEGATIVE_MARKERS, key=len, reverse=True):
        for match in re.finditer(re.escape(marker), context):
            marker_span = (
                context_start + match.start(),
                context_start + match.end(),
            )
            if any(_spans_overlap(marker_span, span) for span in recognized_spans):
                continue
            if not _negative_gap_is_grammar(
                text,
                marker_span[1],
                start,
                recognized_spans,
            ):
                continue
            candidates.append(marker_span)
    if not candidates:
        return None
    return max(candidates, key=lambda span: (span[1], span[1] - span[0]))


def _negative_gap_is_grammar(
    text: str,
    start: int,
    end: int,
    recognized_spans: Iterable[tuple[int, int]],
) -> bool:
    gap = list(text[start:end])
    for span_start, span_end in recognized_spans:
        overlap_start = max(start, span_start)
        overlap_end = min(end, span_end)
        for index in range(overlap_start, overlap_end):
            gap[index - start] = " "
    normalized = "".join(gap)
    for grammar_term in (
        "公司",
        "企业",
        "产品",
        "客户",
        "以及",
        "和",
        "及",
        "与",
    ):
        normalized = normalized.replace(grammar_term, " ")
    normalized = re.sub(r"[\s,，、/\\.。;；:：!！?？()（）\-]+", "", normalized)
    return normalized == ""


def _spans_overlap(first: tuple[int, int], second: tuple[int, int]) -> bool:
    return first[0] < second[1] and second[0] < first[1]


def _include_suffix(text: str, end: int, suffixes: Iterable[str]) -> int:
    for suffix in sorted(suffixes, key=len, reverse=True):
        if text.startswith(suffix, end):
            return end + len(suffix)
    return end


def _consume(consumed: list[bool], start: int, end: int) -> None:
    for index in range(start, end):
        consumed[index] = True


def _consume_literal(text: str, consumed: list[bool], literal: str) -> None:
    for occurrence in re.finditer(re.escape(literal), text, flags=re.IGNORECASE):
        _consume(consumed, occurrence.start(), occurrence.end())


def _remaining_text(text: str, consumed: list[bool]) -> str:
    return "".join(" " if consumed[index] else character for index, character in enumerate(text))


def _location_fragment(value: str) -> tuple[str, int]:
    boundary = 0
    for filler in sorted(QUERY_FILLERS, key=len, reverse=True):
        for occurrence in re.finditer(re.escape(filler), value):
            boundary = max(boundary, occurrence.end())
    return value[boundary:], boundary


def _is_generic_city_boundary(
    text: str,
    consumed: list[bool],
    end: int,
) -> bool:
    if end >= len(text) or consumed[end] or not _is_chinese(text[end]):
        return True
    grammar_terms = (
        *CAPABILITY_TERMS,
        *INDUSTRY_TERMS,
        *REGION_TERMS,
        *STAGE_TERMS,
        *QUERY_FILLERS,
        *PROVINCE_TERMS,
        *CITY_TERMS,
        "全国",
    )
    return any(text.startswith(term, end) for term in grammar_terms)


def _is_chinese(value: str) -> bool:
    return "\u4e00" <= value <= "\u9fff"


def _consume_grammar_fillers(text: str, consumed: list[bool]) -> None:
    changed = True
    while changed:
        changed = False
        for filler in sorted(QUERY_FILLERS, key=len, reverse=True):
            for occurrence in re.finditer(re.escape(filler), text):
                start, end = occurrence.span()
                if any(consumed[start:end]):
                    continue
                left = _neighbor_index(text, start - 1, -1)
                right = _neighbor_index(text, end, 1)
                left_consumed = left >= 0 and consumed[left]
                right_consumed = right < len(text) and consumed[right]
                should_consume = left_consumed or right_consumed
                if filler == "和":
                    should_consume = left_consumed and right_consumed
                elif filler == "有":
                    should_consume = right_consumed
                elif filler == "找" and left < 0:
                    should_consume = True
                if should_consume:
                    _consume(consumed, start, end)
                    changed = True


def _neighbor_index(text: str, index: int, step: int) -> int:
    while 0 <= index < len(text) and not _is_chinese(text[index]) and not text[index].isalnum():
        index += step
    return index


def _normalize_unknown(value: str) -> str:
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", value)
