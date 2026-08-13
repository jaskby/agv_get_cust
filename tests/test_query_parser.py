from lead_agent.query_parser import parse_query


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
