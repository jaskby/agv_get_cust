from types import SimpleNamespace
from threading import Event

import pytest

from lead_agent.crawl_manager import CrawlAlreadyRunning, CrawlManager
from lead_agent.config import CrawlConfig, SeedSource
from lead_agent.repository import LeadRepository
from lead_agent.service import LeadAgent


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


def test_running_counts_are_persisted_before_the_runner_finishes(tmp_path):
    repo = LeadRepository(tmp_path / "progress.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )
    progress_reported, release = Event(), Event()

    def runner(seeds, run_id, progress):
        progress(
            {
                "pages_seen": 2,
                "companies_saved": 1,
                "skipped_urls": 3,
                "failures": 1,
                "message": "正在采集",
            }
        )
        progress_reported.set()
        assert release.wait(timeout=2)
        return {
            "pages_seen": 4,
            "companies_saved": 2,
            "skipped_urls": 3,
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
    assert progress_reported.wait(timeout=1)

    running = repo.get_crawl_run(run_id)
    assert running["status"] == "running"
    assert (
        running["pages_seen"],
        running["pages_saved"],
        running["pages_skipped"],
        running["failures"],
        running["message"],
    ) == (2, 1, 3, 1, "正在采集")

    release.set()
    manager.wait(run_id, timeout=2)
    finished = repo.get_crawl_run(run_id)
    assert finished["status"] == "partial"
    assert (finished["pages_seen"], finished["pages_saved"]) == (4, 2)


def test_runner_exception_preserves_incremental_progress_maxima(tmp_path):
    repo = LeadRepository(tmp_path / "failed-progress.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source(
        "入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )

    def runner(seeds, run_id, progress):
        progress(
            {
                "pages_seen": 5,
                "companies_saved": 3,
                "skipped_urls": 2,
                "failures": 1,
            }
        )
        progress(
            {
                "pages_seen": 4,
                "companies_saved": 2,
                "skipped_urls": 1,
                "failures": 0,
            }
        )
        raise RuntimeError("runner stopped after progress")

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
    ) == (5, 3, 2, 1)


def test_lead_agent_reports_crawl_and_save_progress_to_production_callback(
    tmp_path,
):
    repo = LeadRepository(tmp_path / "agent-progress.sqlite3")
    updates = []

    report = LeadAgent(repository=repo).run(
        "",
        [SeedSource("https://93.184.216.34/", "公开企业", "company_url")],
        crawl_config=CrawlConfig(max_depth=0, delay_seconds=0),
        fetcher=lambda url, config: "<html><body>公开企业介绍</body></html>",
        progress_callback=updates.append,
        url_validator=_public_url,
    )

    assert report.crawled_pages == 1
    assert any(update["pages_seen"] == 1 for update in updates)
    assert updates[-1]["companies_saved"] == 1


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

    def fake_run(
        agent,
        query_text,
        seeds,
        crawl_config=None,
        fetcher=None,
        progress_callback=None,
    ):
        captured["repository"] = agent.repository
        captured["query_text"] = query_text
        captured["seeds"] = seeds
        captured["progress_callback"] = progress_callback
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
    assert callable(captured["progress_callback"])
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
