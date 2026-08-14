import pytest

from lead_agent.query_parser import LeadQuery, parse_query


def test_parses_nationwide_integrator_query():
    query = parse_query(
        "找全国做 WMS/WCS 和立体库的系统集成商，重点筛选没有无人叉车产品、但有汽车和锂电项目案例的公司，优先 70 分以上"
    )
    assert query.required_tags == {"WMS", "WCS", "立体库"}
    assert query.preferred_industries == {"汽车", "锂电"}
    assert query.exclude_tags == {"无人叉车"}
    assert query.min_score == 70
    assert query.nationwide is True


def test_parses_region_and_capability():
    query = parse_query("华东地区 AGV/AMR 集成商")
    assert query.regions == {"华东"}
    assert query.required_tags == {"AGV", "AMR"}


def test_preserves_unknown_text_without_inventing_filters():
    query = parse_query("找有海外交付经验的优秀集成商")
    assert query.raw_query == "找有海外交付经验的优秀集成商"
    assert query.required_tags == set()
    assert query.preferred_industries == set()
    assert query.min_score == 0
    assert "海外交付经验" in query.unknown_text


def test_parses_sales_query_without_silently_dropping_unknown_text():
    query = parse_query(
        "找50家全国AGV集成商，优先汽车行业，70分以上，排除已成交，有海外交付经验"
    )

    assert query.limit == 50
    assert query.nationwide is True
    assert query.required_tags == {"AGV"}
    assert query.preferred_industries == {"汽车"}
    assert query.min_score == 70
    assert query.exclude_stages == {"won"}
    assert "海外交付经验" in query.unknown_text


def test_parses_province_and_caps_limit_without_splitting_capability():
    query = parse_query("找1000家江苏无人叉车公司")

    assert query.provinces == {"江苏"}
    assert query.limit == 500
    assert query.required_tags == {"无人叉车"}
    assert query.unknown_text == ""


def test_parses_positive_sales_stages_and_suffixed_city_tokens():
    query = parse_query("找12家昆山地区AGV企业，已联系以及报价中")

    assert query.limit == 12
    assert query.cities == {"昆山"}
    assert query.stages == {"contacted", "quoting"}
    assert query.required_tags == {"AGV"}
    assert query.unknown_text == ""


def test_parses_known_city_with_city_suffix_and_exact_province():
    query = parse_query("江苏省苏州市WMS公司")

    assert query.provinces == {"江苏"}
    assert query.cities == {"苏州"}
    assert query.required_tags == {"WMS"}
    assert query.unknown_text == ""


def test_parses_score_above_without_requiring_score_unit():
    query = parse_query("AGV 70以上")

    assert query.min_score == 70
    assert "70" not in query.unknown_text


def test_suffixed_city_preserves_unknown_prefix_without_comma():
    query = parse_query("海外交付经验的昆山市AGV")

    assert query.cities == {"昆山"}
    assert query.required_tags == {"AGV"}
    assert "海外交付经验" in query.unknown_text
    assert "昆山" not in query.unknown_text


def test_suffixed_city_offsets_still_map_after_comma():
    query = parse_query("海外交付经验，昆山市AGV")

    assert query.cities == {"昆山"}
    assert query.required_tags == {"AGV"}
    assert query.unknown_text == "海外交付经验"


@pytest.mark.parametrize(
    ("text", "expected_unknown"),
    [
        ("开拓海外市场的AGV企业", "开拓海外市场"),
        ("有色金属AGV", "有色金属"),
        ("和田客户AGV", "和田客户"),
        ("市场的AGV", "市场"),
    ],
)
def test_unknown_phrases_are_not_consumed_as_grammar_or_cities(
    text, expected_unknown
):
    query = parse_query(text)

    assert query.required_tags == {"AGV"}
    assert query.cities == set()
    assert query.unknown_text == expected_unknown


def test_negative_capability_scope_stops_at_unknown_text():
    query = parse_query("没有无人叉车经验的AGV公司")

    assert query.exclude_tags == {"无人叉车"}
    assert query.required_tags == {"AGV"}


def test_negative_capability_scope_allows_explicit_list_qualifiers():
    query = parse_query("排除AGV公司和WMS")

    assert query.exclude_tags == {"AGV", "WMS"}
    assert query.required_tags == set()


def test_negative_stage_scope_keeps_recognized_lists():
    query = parse_query("排除已成交和无效客户")

    assert query.exclude_stages == {"won", "invalid"}
    assert query.stages == set()


def test_same_name_province_with_city_suffix_keeps_city_filter():
    query = parse_query("吉林市AGV")

    assert "吉林" in query.cities
    assert query.required_tags == {"AGV"}
    assert "市" not in query.unknown_text


def test_municipality_filters_match_suffixed_company_values():
    query = LeadQuery(raw_query="北京", provinces={"北京"}, cities={"北京"})

    assert query.matches(
        {"province": "北京市", "city": "北京市", "score": 0},
        set(),
    )


def test_nationwide_does_not_disable_explicit_region_filter():
    query = parse_query("全国华东AGV")
    outside_region = {
        "region": "华南",
        "province": "广东",
        "city": "深圳",
        "score": 80,
    }

    assert query.nationwide is True
    assert query.regions == {"华东"}
    assert query.matches(outside_region, {"AGV"}) is False


@pytest.mark.parametrize("text", ["昆山市公司", "昆山市AGV"])
def test_generic_city_requires_a_valid_suffix_boundary(text):
    query = parse_query(text)

    assert query.cities == {"昆山"}
    assert "昆山" not in query.unknown_text


@pytest.mark.parametrize(
    ("text", "expected_unknown"),
    [
        ("城市AGV", "城市"),
        ("上市公司AGV", "上市"),
        ("智慧城市AGV", "智慧城市"),
    ],
)
def test_generic_city_rejects_common_non_location_words(text, expected_unknown):
    query = parse_query(text)

    assert query.required_tags == {"AGV"}
    assert query.cities == set()
    assert query.unknown_text == expected_unknown


def test_limit_has_a_lower_bound_and_invalid_quantity_keeps_default():
    assert parse_query("找0家AGV企业").limit == 1

    invalid = parse_query("找很多家AGV企业")
    assert invalid.limit == 50
    assert invalid.unknown_text == "很多"


def test_as_filters_is_json_serializable_and_sorts_sets():
    query = LeadQuery(
        raw_query="筛选",
        required_tags={"WMS", "AGV"},
        preferred_industries={"食品", "汽车"},
        regions={"华南", "华东"},
        provinces={"广东", "江苏"},
        cities={"深圳", "苏州"},
        stages={"interested", "contacted"},
        exclude_stages={"won", "invalid"},
        exclude_tags={"无人叉车"},
        min_score=70,
        nationwide=False,
        limit=25,
        unknown_text="海外经验",
    )

    assert query.as_filters() == {
        "required_tags": ["AGV", "WMS"],
        "preferred_industries": ["汽车", "食品"],
        "regions": ["华东", "华南"],
        "provinces": ["广东", "江苏"],
        "cities": ["深圳", "苏州"],
        "stages": ["contacted", "interested"],
        "exclude_stages": ["invalid", "won"],
        "exclude_tags": ["无人叉车"],
        "min_score": 70,
        "nationwide": False,
        "limit": 25,
    }


def test_matches_supports_sales_filters_without_using_preferences_or_unknown_text():
    query = LeadQuery(
        raw_query="海外交付经验",
        required_tags={"AGV"},
        preferred_industries={"汽车"},
        regions={"华东"},
        provinces={"江苏"},
        cities={"苏州"},
        stages={"interested"},
        exclude_stages={"won"},
        min_score=70,
        unknown_text="海外交付经验",
    )
    company = {
        "region": "华东",
        "province": "江苏",
        "city": "苏州",
        "sales_stage": "interested",
        "score": 80,
    }

    assert query.matches(company, {"AGV"}) is True
    assert query.matches({**company, "sales_stage": "won"}, {"AGV"}) is False
    assert query.matches({**company, "province": "浙江"}, {"AGV"}) is False
    assert query.matches({**company, "city": "南京"}, {"AGV"}) is False
    assert query.matches({**company, "score": 69}, {"AGV"}) is False
    assert query.matches({**company, "region": "华南"}, {"AGV"}) is False
    assert query.matches(company, {"WMS", "汽车"}) is False
