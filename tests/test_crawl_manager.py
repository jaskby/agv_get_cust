from types import SimpleNamespace
from threading import Event

import pytest

from lead_agent.crawl_manager import CrawlAlreadyRunning, CrawlManager
from lead_agent.repository import LeadRepository


def _public_url(url: str) -> str:
    return url


def test_only_one_crawl_runs_and_failures_are_persisted(tmp_path):
    repo = LeadRepository(tmp_path / "crawl.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "测试入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )
    started, release = Event(), Event()

    def runner(*args, **kwargs):
        started.set()
        release.wait(timeout=2)
        raise RuntimeError("fixture failure")

    manager = CrawlManager(repo, runner=runner, url_validator=_public_url)
    run_id = manager.start([source_id], requested_by_user_id=admin_id)
    assert started.wait(timeout=1)
    with pytest.raises(CrawlAlreadyRunning):
        manager.start([source_id], requested_by_user_id=admin_id)
    release.set()
    manager.wait(run_id, timeout=2)

    run = repo.get_crawl_run(run_id)
    assert run["status"] == "failed"
    assert run["failures"] == 1
    assert "fixture failure" in run["message"]
    failures = repo.list_crawl_failures(run_id)
    assert len(failures) == 1
    assert failures[0]["source_id"] == source_id
    assert failures[0]["url"] == "https://public.example/"
    assert failures[0]["error"] == "fixture failure"


def test_runner_counts_and_individual_failures_are_persisted(tmp_path):
    repo = LeadRepository(tmp_path / "counts.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )

    def runner(seeds, run_id):
        assert [seed.url for seed in seeds] == ["https://public.example/"]
        return {
            "pages_seen": 3,
            "companies_saved": 2,
            "skipped_urls": 4,
            "failures": [
                {
                    "source_id": source_id,
                    "url": "https://public.example/contact",
                    "error": "timeout",
                }
            ],
        }

    manager = CrawlManager(repo, runner=runner, url_validator=_public_url)
    run_id = manager.start([source_id], requested_by_user_id=admin_id)
    manager.wait(run_id, timeout=2)

    run = repo.get_crawl_run(run_id)
    assert run["status"] == "partial"
    assert (
        run["pages_seen"],
        run["pages_saved"],
        run["pages_skipped"],
        run["failures"],
    ) == (3, 2, 4, 1)
    failure = repo.list_crawl_failures(run_id)[0]
    assert failure["source_id"] == source_id
    assert failure["url"] == "https://public.example/contact"
    assert failure["error"] == "timeout"


def test_retry_failures_creates_a_new_run_for_only_revalidated_failed_urls(tmp_path):
    repo = LeadRepository(tmp_path / "retry.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )
    old_run = repo.create_crawl_run(admin_id, [source_id])
    repo.finish_crawl_run(old_run, "partial", 1, 0, 0, 1, "部分失败")
    repo.add_crawl_failure(
        old_run,
        source_id,
        "https://public.example/contact",
        "timeout",
    )
    captured = []
    validated = []

    def validator(url: str) -> str:
        validated.append(url)
        return url

    manager = CrawlManager(
        repo,
        runner=lambda seeds, run_id: captured.extend(seed.url for seed in seeds),
        url_validator=validator,
    )
    new_run = manager.retry_failures(old_run, requested_by_user_id=admin_id)
    manager.wait(new_run, timeout=2)

    assert validated == ["https://public.example/contact"]
    assert captured == ["https://public.example/contact"]
    assert repo.get_crawl_run(new_run)["status"] == "completed"


def test_retry_rejects_a_failed_url_that_is_no_longer_public(tmp_path):
    repo = LeadRepository(tmp_path / "unsafe-retry.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )
    old_run = repo.create_crawl_run(admin_id, [source_id])
    repo.finish_crawl_run(old_run, "failed", 0, 0, 0, 1, "失败")
    repo.add_crawl_failure(
        old_run,
        source_id,
        "https://public.example/contact",
        "timeout",
    )

    def reject(url: str) -> str:
        raise ValueError("now private")

    manager = CrawlManager(repo, runner=lambda *args: None, url_validator=reject)
    with pytest.raises(ValueError, match="now private"):
        manager.retry_failures(old_run, requested_by_user_id=admin_id)
    assert len(repo.list_crawl_runs()) == 1


def test_stale_running_crawls_are_failed_for_startup_recovery(tmp_path):
    repo = LeadRepository(tmp_path / "stale.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    stale_run = repo.create_crawl_run(admin_id, [])
    manager = CrawlManager(repo, runner=lambda *args: None, url_validator=_public_url)

    assert manager.mark_stale_crawls_failed() == 1
    run = repo.get_crawl_run(stale_run)
    assert run["status"] == "failed"
    assert run["finished_at"]
    assert run["message"] == "服务重启，任务未完成"


def test_production_runner_uses_lead_agent_and_persists_report(monkeypatch, tmp_path):
    repo = LeadRepository(tmp_path / "production-runner.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "生产入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )
    captured = {}

    def fake_run(agent, query_text, seeds, crawl_config=None, fetcher=None):
        captured["repository"] = agent.repository
        captured["query_text"] = query_text
        captured["seeds"] = seeds
        return SimpleNamespace(
            crawled_pages=5,
            saved_companies=2,
            skipped_urls=3,
            failures=1,
            failure_messages=["https://public.example/contact: timeout"],
        )

    monkeypatch.setattr("lead_agent.crawl_manager.LeadAgent.run", fake_run)
    manager = CrawlManager(repo, url_validator=_public_url)
    run_id = manager.start([source_id], requested_by_user_id=admin_id)
    manager.wait(run_id, timeout=2)

    assert captured["repository"] is repo
    assert captured["query_text"] == ""
    assert [seed.url for seed in captured["seeds"]] == ["https://public.example/"]
    run = repo.get_crawl_run(run_id)
    assert run["status"] == "partial"
    assert (run["pages_seen"], run["pages_saved"], run["pages_skipped"]) == (
        5,
        2,
        3,
    )
    failure = repo.list_crawl_failures(run_id)[0]
    assert failure["source_id"] == source_id
    assert failure["url"] == "https://public.example/contact"
