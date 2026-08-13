from lead_agent.config import CrawlConfig, SeedSource
from lead_agent.service import LeadAgent


def test_agent_crawls_saves_scores_and_searches_without_duplicates(tmp_path, sample_html):
    agent = LeadAgent(tmp_path / "leads.sqlite3")
    seeds = [SeedSource("https://integrator.example/", "fixture")]
    first = agent.run("全国 WMS WCS 立体库，70 分以上", seeds, CrawlConfig(max_depth=0, delay_seconds=0), fetcher=lambda url, config: sample_html)
    second = agent.run("全国 WMS WCS 立体库", seeds, CrawlConfig(max_depth=0, delay_seconds=0), fetcher=lambda url, config: sample_html)
    assert first.saved_companies == 1
    assert second.saved_companies == 1
    assert len(agent.repository.list_companies()) == 1
    assert agent.search("全国 WMS WCS 立体库", 10)[0]["name"] == "华智智能物流系统有限公司"
