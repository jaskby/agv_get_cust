import json
import sqlite3

import lead_agent.service as service
import pytest
from lead_agent.config import CrawlConfig, SeedSource
from lead_agent.models import Company
from lead_agent.repository import LeadRepository
from lead_agent.service import LeadAgent


def _fixture_url(url):
    return url


def test_agent_crawls_saves_scores_and_searches_without_duplicates(tmp_path, sample_html):
    agent = LeadAgent(tmp_path / "leads.sqlite3")
    seeds = [SeedSource("https://integrator.example/", "fixture")]
    first = agent.run(
        "全国 WMS WCS 立体库，70 分以上",
        seeds,
        CrawlConfig(max_depth=0, delay_seconds=0),
        fetcher=lambda url, config: sample_html,
        url_validator=_fixture_url,
    )
    second = agent.run(
        "全国 WMS WCS 立体库",
        seeds,
        CrawlConfig(max_depth=0, delay_seconds=0),
        fetcher=lambda url, config: sample_html,
        url_validator=_fixture_url,
    )
    assert first.saved_companies == 1
    assert second.saved_companies == 1
    assert len(agent.repository.list_companies()) == 1
    assert agent.search("全国 WMS WCS 立体库", 10)[0]["name"] == "华智智能物流系统有限公司"


def test_agent_accepts_repository_injection_without_reinitializing(
    tmp_path,
    monkeypatch,
):
    repository = LeadRepository(tmp_path / "injected.sqlite3")
    repository.initialize()
    initialize_called = False

    def unexpected_initialize():
        nonlocal initialize_called
        initialize_called = True

    monkeypatch.setattr(repository, "initialize", unexpected_initialize)
    try:
        agent = LeadAgent(repository=repository)
    except TypeError:
        agent = None

    assert agent is not None
    assert agent.repository is repository
    assert initialize_called is False


def test_search_ranks_preferred_industry_and_excludes_blocked(tmp_path):
    agent = LeadAgent(tmp_path / "search.sqlite3")
    auto = agent.repository.upsert_company(
        Company(
            name="汽车项目集成商",
            canonical_url="https://auto.example",
            score=80,
        )
    )
    food = agent.repository.upsert_company(
        Company(
            name="食品项目集成商",
            canonical_url="https://food.example",
            score=90,
        )
    )
    blocked = agent.repository.upsert_company(
        Company(
            name="禁止联系企业",
            canonical_url="https://blocked.example",
            score=99,
        )
    )
    agent.repository.add_tags(auto, {"AGV", "汽车"})
    agent.repository.add_tags(food, {"AGV", "食品"})
    agent.repository.add_tags(blocked, {"AGV", "汽车"})
    agent.repository.set_contact_blocked(blocked, True)
    user_id = agent.repository.create_user(
        "sales-search",
        "搜索销售",
        "hash",
        "sales",
        True,
        False,
    )

    rows = agent.search("全国AGV，优先汽车行业", user_id=user_id)

    assert [row["id"] for row in rows] == [auto, food]
    history = agent.repository.list_search_history(user_id, limit=20)
    assert history[0]["result_count"] == 2
    assert history[0]["raw_query"] == "全国AGV，优先汽车行业"

    included = agent.search("全国AGV，优先汽车行业", include_blocked=True)
    assert [row["id"] for row in included] == [blocked, auto, food]


def test_search_batches_tag_reads_with_bounded_connections(tmp_path, monkeypatch):
    agent = LeadAgent(tmp_path / "bounded-search.sqlite3")
    for index in range(30):
        company_id = agent.repository.upsert_company(
            Company(
                name=f"批量AGV企业{index}",
                canonical_url=f"https://bounded-search-{index}.example",
                score=100 - index,
            )
        )
        agent.repository.add_tags(company_id, {"AGV", f"能力{index}"})

    connection_count = 0
    tag_selects = []
    original_connect = agent.repository._connect

    def counted_connect():
        nonlocal connection_count
        connection_count += 1
        connection = original_connect()
        connection.set_trace_callback(
            lambda statement: tag_selects.append(statement)
            if statement.lstrip().upper().startswith("SELECT")
            and "COMPANY_TAGS" in statement.upper()
            else None
        )
        return connection

    monkeypatch.setattr(agent.repository, "_connect", counted_connect)

    rows = agent.search("AGV", limit=30)

    assert len(rows) == 30
    assert connection_count <= 3
    assert len(tag_selects) == 1


def test_search_filters_location_stage_and_limit_and_records_unknown_text(tmp_path):
    agent = LeadAgent(tmp_path / "filtered-search.sqlite3")
    first = agent.repository.upsert_company(
        Company(
            name="苏州汽车一号",
            canonical_url="https://suzhou-one.example",
            province="江苏",
            city="苏州",
            region="华东",
            score=85,
        )
    )
    second = agent.repository.upsert_company(
        Company(
            name="苏州汽车二号",
            canonical_url="https://suzhou-two.example",
            province="江苏",
            city="苏州",
            region="华东",
            score=80,
        )
    )
    won = agent.repository.upsert_company(
        Company(
            name="苏州已成交",
            canonical_url="https://suzhou-won.example",
            province="江苏",
            city="苏州",
            region="华东",
            score=99,
        )
    )
    outside = agent.repository.upsert_company(
        Company(
            name="深圳汽车项目",
            canonical_url="https://shenzhen.example",
            province="广东",
            city="深圳",
            region="华南",
            score=100,
        )
    )
    for company_id in (first, second, won, outside):
        agent.repository.add_tags(company_id, {"AGV", "汽车"})
    with sqlite3.connect(agent.repository.path) as db:
        db.executemany(
            "UPDATE companies SET sales_stage = ? WHERE id = ?",
            [
                ("interested", first),
                ("interested", second),
                ("won", won),
                ("interested", outside),
            ],
        )
    user_id = agent.repository.create_user(
        "sales-filter",
        "筛选销售",
        "hash",
        "sales",
        True,
        False,
    )

    rows = agent.search(
        "找50家华东江苏省苏州市AGV有意向，排除已成交，有海外交付经验",
        limit=1,
        user_id=user_id,
    )

    assert [row["id"] for row in rows] == [first]
    history = agent.repository.list_search_history(user_id, limit=1)[0]
    filters = json.loads(history["filters_json"])
    assert filters["regions"] == ["华东"]
    assert filters["provinces"] == ["江苏"]
    assert filters["cities"] == ["苏州"]
    assert filters["stages"] == ["interested"]
    assert filters["exclude_stages"] == ["won"]
    assert filters["limit"] == 50
    assert "海外交付经验" in history["unknown_text"]
    assert history["result_count"] == 1


def test_explicit_search_limit_is_safely_capped(tmp_path):
    agent = LeadAgent(tmp_path / "limit.sqlite3")
    company_ids = []
    for index in range(3):
        company_id = agent.repository.upsert_company(
            Company(
                name=f"AGV企业{index}",
                canonical_url=f"https://limit-{index}.example",
                score=100 - index,
            )
        )
        agent.repository.add_tags(company_id, {"AGV"})
        company_ids.append(company_id)

    user_id = agent.repository.create_user(
        "sales-zero-limit",
        "零结果销售",
        "hash",
        "sales",
        True,
        False,
    )

    assert agent.search("找3家AGV企业", limit=0, user_id=user_id) == []
    assert agent.search("找3家AGV企业", limit=-10) == []
    assert len(agent.search("找1家AGV企业", limit=None)) == 1
    assert len(agent.search("找1家AGV企业", limit=999)) == 3
    assert agent.repository.list_search_history(user_id, limit=1)[0][
        "result_count"
    ] == 0


def test_search_history_is_newest_first_and_has_a_safe_limit(tmp_path):
    agent = LeadAgent(tmp_path / "history.sqlite3")
    user_id = agent.repository.create_user(
        "sales-history",
        "历史销售",
        "hash",
        "sales",
        True,
        False,
    )
    agent.search("第一次查询", user_id=user_id)
    agent.search("第二次查询", user_id=user_id)

    newest = agent.repository.list_search_history(user_id, limit=0)

    assert len(newest) == 1
    assert newest[0]["raw_query"] == "第二次查询"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("地址：江苏苏州，服务北京客户", ("江苏", "苏州")),
        ("服务北京客户。公司地址：江苏省苏州市工业园区", ("江苏", "苏州")),
        ("江苏省苏州市工业园区", ("江苏", "苏州")),
        ("江苏苏州，服务北京客户", ("江苏", "苏州")),
        ("地址：北京市朝阳区", ("北京", "北京")),
    ],
)
def test_infer_location_prefers_address_context_and_text_order(text, expected):
    assert service.infer_location(text) == expected


def test_infer_region_prioritizes_known_province_over_other_service_regions():
    assert service._infer_region(
        "地址：江苏苏州；服务华南客户",
        "江苏",
    ) == "华东"


def test_infer_location_and_crawl_populate_province_and_city(tmp_path, sample_html):
    localized_html = sample_html.replace(
        "服务汽车、锂电、家电制造客户",
        "地址：江苏省苏州市工业园区。服务汽车、锂电、家电制造客户",
    )
    assert service.infer_location("地址：江苏省苏州市工业园区") == ("江苏", "苏州")
    agent = LeadAgent(tmp_path / "location.sqlite3")
    agent.run(
        "全国 AGV",
        [SeedSource("https://location.example/", "苏州集成商", "company_url")],
        CrawlConfig(max_depth=0, delay_seconds=0),
        fetcher=lambda url, config: localized_html,
        url_validator=_fixture_url,
    )

    rows = agent.search("江苏苏州AGV")

    assert len(rows) == 1
    assert rows[0]["province"] == "江苏"
    assert rows[0]["city"] == "苏州"


def test_recrawl_does_not_overwrite_existing_location(tmp_path, sample_html):
    first_html = sample_html.replace(
        "服务汽车、锂电、家电制造客户",
        "地址：江苏省苏州市工业园区；服务华南客户及汽车、锂电、家电制造客户",
    )
    later_html = sample_html.replace(
        "服务汽车、锂电、家电制造客户",
        "服务北京和华北客户，也提供汽车、锂电、家电解决方案",
    )
    agent = LeadAgent(tmp_path / "stable-location.sqlite3")
    seeds = [
        SeedSource(
            "https://stable-location.example/",
            "稳定地点集成商",
            "company_url",
        )
    ]
    config = CrawlConfig(max_depth=0, delay_seconds=0)

    agent.run(
        "全国 AGV",
        seeds,
        config,
        fetcher=lambda url, config: first_html,
        url_validator=_fixture_url,
    )
    company_id = agent.repository.list_companies()[0]["id"]
    first_company = agent.repository.get_company(company_id)
    assert (
        first_company["province"],
        first_company["city"],
        first_company["region"],
    ) == ("江苏", "苏州", "华东")

    agent.run(
        "全国 AGV",
        seeds,
        config,
        fetcher=lambda url, config: later_html,
        url_validator=_fixture_url,
    )

    company = agent.repository.get_company(company_id)
    assert (company["province"], company["city"], company["region"]) == (
        "江苏",
        "苏州",
        "华东",
    )
    assert [row["id"] for row in agent.search("华东江苏苏州AGV")] == [company_id]
