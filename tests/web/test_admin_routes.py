import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
import pytest

from lead_agent.auth import PasswordHasher
from lead_agent.crawl_manager import CrawlManager
from lead_agent.models import Activity, Company, Evidence
from lead_agent.repository import LeadRepository
from lead_agent.web.app import create_app


def _csrf(page_text: str) -> str:
    return page_text.split('name="csrf_token" value="')[1].split('"')[0]


def _temporary_password(response_text: str) -> str:
    match = re.search(
        r'<code id="temporary-password">([^<]+)</code>',
        response_text,
    )
    assert match is not None
    return match.group(1)


def test_admin_can_add_source_and_sales_cannot(
    authenticated_admin_client,
    authenticated_sales_client,
):
    authenticated_admin_client.app.state.seed_url_validator = lambda url: (
        "https://example.com/"
    )
    page = authenticated_admin_client.get("/admin/sources")
    assert page.status_code == 200
    csrf = _csrf(page.text)
    response = authenticated_admin_client.post(
        "/admin/sources",
        data={
            "name": "公开企业官网",
            "url": "HTTPS://EXAMPLE.COM/a/../",
            "source_type": "company_url",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert authenticated_sales_client.get("/admin/sources").status_code == 403
    source = authenticated_admin_client.app.state.repository.list_crawl_sources()[0]
    assert source["url"] == "https://example.com/"


def test_source_edit_toggle_and_csrf_are_enforced(authenticated_admin_client):
    client = authenticated_admin_client
    repo = client.app.state.repository
    admin_id = int(repo.get_user_by_username("admin")["id"])
    source_id = repo.create_crawl_source(
        "旧入口",
        "https://old.example/",
        "company_url",
        admin_id,
    )
    client.app.state.seed_url_validator = lambda url: "https://new.example/"
    csrf = _csrf(client.get("/admin/sources").text)

    missing_csrf = client.post(
        "/admin/sources",
        data={
            "source_id": source_id,
            "name": "不应保存",
            "url": "https://new.example/",
            "source_type": "company_url",
        },
    )
    assert missing_csrf.status_code == 403
    assert repo.get_crawl_source(source_id)["name"] == "旧入口"

    edited = client.post(
        "/admin/sources",
        data={
            "source_id": source_id,
            "name": "新入口",
            "url": "https://new.example/",
            "source_type": "company_url",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert edited.status_code == 303
    assert repo.get_crawl_source(source_id)["name"] == "新入口"

    toggled = client.post(
        f"/admin/sources/{source_id}/toggle",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert toggled.status_code == 303
    assert repo.get_crawl_source(source_id)["enabled"] == 0


def test_admin_crawl_routes_start_show_details_and_retry_failures(
    authenticated_admin_client,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    admin_id = int(repo.get_user_by_username("admin")["id"])
    source_id = repo.create_crawl_source(
        "公开入口",
        "https://public.example/",
        "company_url",
        admin_id,
    )

    def runner(seeds, run_id):
        return {
            "pages_seen": 1,
            "companies_saved": 1,
            "skipped_urls": 0,
            "failures": [
                {
                    "source_id": source_id,
                    "url": "https://public.example/contact",
                    "error": "timeout",
                }
            ],
        }

    manager = CrawlManager(repo, runner=runner, url_validator=lambda url: url)
    client.app.state.crawl_manager = manager
    page = client.get("/admin/crawls")
    assert page.status_code == 200
    csrf = _csrf(page.text)
    started = client.post(
        "/admin/crawls",
        data={"source_ids": str(source_id), "csrf_token": csrf},
        follow_redirects=False,
    )
    assert started.status_code == 303
    run_id = int(started.headers["location"].rsplit("/", 1)[1])
    manager.wait(run_id, timeout=2)

    detail = client.get(f"/admin/crawls/{run_id}")
    assert detail.status_code == 200
    assert "https://public.example/contact" in detail.text
    retried = client.post(
        f"/admin/crawls/{run_id}/retry-failures",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert retried.status_code == 303
    retry_run_id = int(retried.headers["location"].rsplit("/", 1)[1])
    manager.wait(retry_run_id, timeout=2)


def test_running_crawl_detail_exposes_htmx_polling_with_local_asset(
    authenticated_admin_client,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    admin_id = int(repo.get_user_by_username("admin")["id"])
    run_id = repo.create_crawl_run(admin_id, [])

    detail = client.get(f"/admin/crawls/{run_id}")

    assert detail.status_code == 200
    assert 'id="crawl-run-detail"' in detail.text
    assert f'hx-get="/admin/crawls/{run_id}"' in detail.text
    assert 'hx-trigger="every 2s"' in detail.text
    assert 'hx-select="#crawl-run-detail"' in detail.text
    assert 'src="/static/vendor/htmx.min.js"' in detail.text


def test_partial_crawl_failure_explains_that_successful_data_is_kept(
    authenticated_admin_client,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    admin_id = int(repo.get_user_by_username("admin")["id"])
    run_id = repo.create_crawl_run(admin_id, [])
    repo.finish_crawl_run(run_id, "partial", 2, 1, 0, 1, "部分网址失败")
    repo.add_crawl_failure(run_id, None, "https://fail.example/", "timeout")

    detail = client.get(f"/admin/crawls/{run_id}")

    assert detail.status_code == 200
    assert "成功数据已保存，可在失败详情中单独重试。" in detail.text


def test_sales_user_creation_and_reset_show_temporary_password_once(
    authenticated_admin_client,
    caplog,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    page = client.get("/admin/users")
    csrf = _csrf(page.text)
    created = client.post(
        "/admin/users",
        data={
            "username": "new-sales",
            "display_name": "新销售",
            "csrf_token": csrf,
        },
        follow_redirects=False,
    )
    assert created.status_code == 303
    assert created.headers["cache-control"] == "no-store"
    assert created.headers["location"] == "/admin/users"

    create_result = client.get(created.headers["location"])
    assert create_result.status_code == 200
    assert create_result.headers["cache-control"] == "no-store"
    temporary_password = _temporary_password(create_result.text)
    assert len(temporary_password) == 16
    assert create_result.text.count(temporary_password) == 1
    user = repo.get_user_by_username("new-sales")
    assert user["password_hash"].startswith("$argon2id$")
    assert temporary_password not in user["password_hash"]
    assert PasswordHasher().verify(user["password_hash"], temporary_password)
    assert user["must_change_password"] == 1
    assert temporary_password not in caplog.text
    created_hash = user["password_hash"]

    refreshed_create = client.get("/admin/users")
    assert 'id="temporary-password"' not in refreshed_create.text
    assert repo.get_user(int(user["id"]))["password_hash"] == created_hash

    reset = client.post(
        f"/admin/users/{user['id']}/reset-password",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert reset.status_code == 303
    assert reset.headers["cache-control"] == "no-store"
    assert reset.headers["location"] == "/admin/users"

    reset_result = client.get(reset.headers["location"])
    assert reset_result.status_code == 200
    assert reset_result.headers["cache-control"] == "no-store"
    reset_password = _temporary_password(reset_result.text)
    assert len(reset_password) == 16
    assert reset_result.text.count(reset_password) == 1
    reset_user = repo.get_user(int(user["id"]))
    assert PasswordHasher().verify(reset_user["password_hash"], reset_password)
    assert reset_user["must_change_password"] == 1
    assert reset_password not in caplog.text
    reset_hash = reset_user["password_hash"]

    refreshed_reset = client.get("/admin/users")
    assert 'id="temporary-password"' not in refreshed_reset.text
    assert repo.get_user(int(user["id"]))["password_hash"] == reset_hash


def test_sales_user_requires_unique_username_and_display_name(
    authenticated_admin_client,
):
    client = authenticated_admin_client
    page = client.get("/admin/users")
    csrf = _csrf(page.text)
    first = client.post(
        "/admin/users",
        data={
            "username": "sales-one",
            "display_name": "销售一",
            "csrf_token": csrf,
        },
    )
    assert first.status_code == 200
    duplicate_username = client.post(
        "/admin/users",
        data={
            "username": "sales-one",
            "display_name": "销售二",
            "csrf_token": csrf,
        },
    )
    duplicate_display = client.post(
        "/admin/users",
        data={
            "username": "sales-two",
            "display_name": "销售一",
            "csrf_token": csrf,
        },
    )
    assert duplicate_username.status_code == 400
    assert "用户名已存在" in duplicate_username.text
    assert duplicate_display.status_code == 400
    assert "显示名称已存在" in duplicate_display.text
    assert len(client.app.state.repository.list_users()) == 2


def test_repository_atomically_rejects_concurrent_duplicate_display_names(
    tmp_path,
):
    repo = LeadRepository(tmp_path / "concurrent-display-name.sqlite3")
    start = Barrier(2)

    def create_sales_user(index):
        start.wait()
        try:
            user_id = repo.create_user(
                f"sales-{index}",
                "同一销售",
                "hash",
                "sales",
                True,
                True,
            )
        except ValueError as exc:
            return "conflict", str(exc)
        return "created", user_id

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(create_sales_user, range(2)))

    assert [outcome[0] for outcome in outcomes].count("created") == 1
    assert [outcome[0] for outcome in outcomes].count("conflict") == 1
    assert next(
        outcome[1] for outcome in outcomes if outcome[0] == "conflict"
    ) == "显示名称已存在"
    assert sum(
        user["display_name"] == "同一销售" for user in repo.list_users()
    ) == 1


def test_admin_can_toggle_sales_user_and_missing_csrf_is_rejected(
    authenticated_admin_client,
    sales_user_id,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    missing = client.post(f"/admin/users/{sales_user_id}/toggle")
    assert missing.status_code == 403
    assert repo.get_user(sales_user_id)["enabled"] == 1

    csrf = _csrf(client.get("/admin/users").text)
    toggled = client.post(
        f"/admin/users/{sales_user_id}/toggle",
        data={"csrf_token": csrf},
        follow_redirects=False,
    )
    assert toggled.status_code == 303
    assert repo.get_user(sales_user_id)["enabled"] == 0


def test_admin_assigns_verifies_and_merges_duplicate_transactionally(
    authenticated_admin_client,
    seeded_duplicate_ids,
    sales_user_id,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    kept_id, duplicate_id = seeded_duplicate_ids
    admin_id = int(repo.get_user_by_username("admin")["id"])
    repo.add_tags(kept_id, {"AGV"})
    repo.add_tags(duplicate_id, {"WMS"})
    repo.add_evidence(
        Evidence(
            company_key=str(kept_id),
            page_url="https://shared.example/about",
            evidence_type="business",
            excerpt="保留项证据",
        )
    )
    repo.add_evidence(
        Evidence(
            company_key=str(duplicate_id),
            page_url="https://shared.example/about",
            evidence_type="business",
            excerpt="重复项冲突证据",
        )
    )
    repo.add_evidence(
        Evidence(
            company_key=str(duplicate_id),
            page_url="https://second.example/cases",
            evidence_type="case",
            excerpt="重复项独有证据",
        )
    )
    repo.add_activity(
        Activity(
            company_key=str(duplicate_id),
            activity_type="followup",
            result="历史活动",
        )
    )
    page = client.get(f"/companies/{kept_id}")
    assert f'/admin/companies/{kept_id}/assign' in page.text
    assert f'/admin/companies/{kept_id}/verify' in page.text
    csrf = _csrf(page.text)

    assigned = client.post(
        f"/admin/companies/{kept_id}/assign",
        data={"assigned_user_id": sales_user_id, "csrf_token": csrf},
    )
    assert assigned.status_code == 200
    verified = client.post(
        f"/admin/companies/{kept_id}/verify",
        data={"csrf_token": csrf},
    )
    assert verified.status_code == 200
    merged = client.post(
        f"/admin/companies/{duplicate_id}/merge",
        data={
            "keep_company_id": kept_id,
            "reason": "官网和地址一致",
            "csrf_token": csrf,
        },
    )
    assert merged.status_code == 200
    assert "已合并" in merged.text

    kept = repo.get_company(kept_id)
    duplicate = repo.get_company(duplicate_id)
    assert kept["assigned_user_id"] == sales_user_id
    assert kept["verification_status"] == "verified"
    assert duplicate["duplicate_of_id"] == kept_id
    assert duplicate["sales_stage"] == "invalid"
    assert set(repo.get_tags(kept_id)) == {"AGV", "WMS"}
    assert repo.get_tags(duplicate_id) == []
    assert {
        evidence["page_url"] for evidence in repo.list_evidence(kept_id)
    } == {"https://shared.example/about", "https://second.example/cases"}
    assert repo.list_evidence(duplicate_id) == []
    activities = repo.list_activities(kept_id)
    assert any(activity["result"] == "历史活动" for activity in activities)
    assert any(
        activity["activity_type"] == "company_verified"
        for activity in activities
    )
    merge_audit = next(
        activity
        for activity in activities
        if activity["activity_type"] == "company_merged"
    )
    assert merge_audit["user_id"] == admin_id
    assert str(duplicate_id) in merge_audit["notes"]
    assert "官网和地址一致" in merge_audit["notes"]
    assert {
        candidate["status"] for candidate in repo.list_duplicate_candidates()
    } == {"merged"}


def test_assign_rejects_disabled_user(authenticated_admin_client, sales_user_id):
    client = authenticated_admin_client
    repo = client.app.state.repository
    company_id = repo.upsert_company(Company(name="待分配客户"))
    repo.set_user_enabled(sales_user_id, False)
    csrf = _csrf(client.get(f"/companies/{company_id}").text)

    response = client.post(
        f"/admin/companies/{company_id}/assign",
        data={"assigned_user_id": sales_user_id, "csrf_token": csrf},
    )
    assert response.status_code == 400
    assert repo.get_company(company_id)["assigned_user_id"] is None


def test_merge_rejects_invalid_input_and_rolls_back_if_audit_fails(
    tmp_path,
    monkeypatch,
):
    repo = LeadRepository(tmp_path / "merge-rollback.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    kept_id = repo.upsert_company(Company(name="保留企业"))
    duplicate_id = repo.upsert_company(Company(name="重复企业"))
    repo.add_tags(duplicate_id, {"WMS"})

    with pytest.raises(ValueError):
        repo.merge_company(kept_id, kept_id, admin_id, "同一个 ID")
    with pytest.raises(ValueError):
        repo.merge_company(duplicate_id, kept_id, admin_id, " ")

    def fail_audit(*args, **kwargs):
        raise RuntimeError("fixture audit failure")

    monkeypatch.setattr(repo, "insert_activity_in_transaction", fail_audit)
    with pytest.raises(RuntimeError, match="fixture audit failure"):
        repo.merge_company(duplicate_id, kept_id, admin_id, "应回滚")

    assert repo.get_company(duplicate_id)["duplicate_of_id"] is None
    assert repo.get_company(duplicate_id)["sales_stage"] == "pending"
    assert repo.get_tags(duplicate_id) == ["WMS"]
    assert repo.get_tags(kept_id) == []


def test_merge_rejects_reverse_merges_and_chains(tmp_path):
    repo = LeadRepository(tmp_path / "merge-cycles.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    company_a = repo.upsert_company(Company(name="企业 A"))
    company_b = repo.upsert_company(Company(name="企业 B"))
    company_c = repo.upsert_company(Company(name="企业 C"))

    repo.merge_company(company_a, company_b, admin_id, "A 合并到 B")

    with pytest.raises(ValueError, match="已合并"):
        repo.merge_company(company_b, company_a, admin_id, "反向合并")
    with pytest.raises(ValueError, match="已合并"):
        repo.merge_company(company_b, company_c, admin_id, "形成合并链")
    with pytest.raises(ValueError, match="已合并"):
        repo.merge_company(company_c, company_a, admin_id, "保留项不是根")

    assert repo.get_company(company_a)["duplicate_of_id"] == company_b
    assert repo.get_company(company_b)["duplicate_of_id"] is None
    assert repo.get_company(company_c)["duplicate_of_id"] is None


def test_duplicate_candidate_can_be_dismissed_with_audit(
    authenticated_admin_client,
    seeded_duplicate_ids,
):
    client = authenticated_admin_client
    repo = client.app.state.repository
    first_id, second_id = seeded_duplicate_ids
    candidates = repo.list_duplicate_candidates("open")
    assert len(candidates) == 1
    candidate_id = int(candidates[0]["id"])
    page = client.get("/admin/sources")
    assert "同名智能装备有限公司" in page.text
    csrf = _csrf(page.text)

    dismissed = client.post(
        f"/admin/duplicates/{candidate_id}/dismiss",
        data={"csrf_token": csrf},
    )
    assert dismissed.status_code == 200
    assert "不是同一企业" in dismissed.text
    assert repo.list_duplicate_candidates()[0]["status"] == "dismissed"
    audit = next(
        activity
        for activity in repo.list_activities(first_id)
        if activity["activity_type"] == "duplicate_dismissed"
    )
    assert str(second_id) in audit["notes"]


def test_sales_user_cannot_call_admin_company_actions(
    authenticated_sales_client,
    callable_company_id,
    sales_user_id,
):
    client = authenticated_sales_client
    detail = client.get(f"/companies/{callable_company_id}")
    assert "/admin/companies/" not in detail.text
    csrf = _csrf(detail.text)
    response = client.post(
        f"/admin/companies/{callable_company_id}/assign",
        data={"assigned_user_id": sales_user_id, "csrf_token": csrf},
    )
    assert response.status_code == 403


def test_sales_is_denied_before_admin_form_validation(authenticated_sales_client):
    response = authenticated_sales_client.post(
        "/admin/companies/1/assign",
        data={},
    )
    assert response.status_code == 403


def test_admin_csrf_is_checked_before_required_action_fields(
    authenticated_admin_client,
):
    response = authenticated_admin_client.post(
        "/admin/companies/1/assign",
        data={},
    )
    assert response.status_code == 403
    assert "页面已过期" in response.text


def test_application_startup_registers_manager_and_recovers_stale_runs(
    web_settings,
):
    repo = LeadRepository(web_settings.db_path)
    admin_id = repo.create_user(
        "existing-admin",
        "管理员",
        PasswordHasher().hash("ExistingPassword!1"),
        "admin",
        True,
        False,
    )
    stale_run = repo.create_crawl_run(admin_id, [])

    with TestClient(create_app(web_settings)) as client:
        assert isinstance(client.app.state.crawl_manager, CrawlManager)
        recovered = client.app.state.repository.get_crawl_run(stale_run)
        assert recovered["status"] == "failed"
        assert recovered["message"] == "服务重启，任务未完成"
