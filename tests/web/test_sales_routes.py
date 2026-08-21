import pytest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup
from openpyxl import load_workbook

import lead_agent.web.routes.sales as sales_routes
from lead_agent.models import Company
from lead_agent.pipeline import SalesPipeline
from lead_agent.web.presentation import format_local_datetime, normalize_public_phone

from .conftest import _csrf


def test_dashboard_shows_query_and_due_followups(authenticated_sales_client):
    response = authenticated_sales_client.get("/app")

    assert response.status_code == 200
    assert "今天想找什么客户" in response.text
    assert "今日待跟进" in response.text


def test_dashboard_shows_latest_20_current_user_searches_with_safe_replay_links(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    current_user = repository.get_user_by_username("sales")
    other_user_id = repository.create_user(
        "other-sales", "其他销售", "hash", "sales", True, False
    )
    repository.record_search_history(
        other_user_id, "其他人的私有查询", '{"regions":["华北"]}', "", 99
    )
    for index in range(21):
        repository.record_search_history(
            int(current_user["id"]),
            f"查询 {index}",
            f'{{"limit":{index}}}',
            "",
            index,
        )
    unsafe_query = '\"><script>alert("history")</script>& 全国 AGV'
    repository.record_search_history(
        int(current_user["id"]), unsafe_query, '{"required_tags":["AGV"]}', "", 7
    )

    response = authenticated_sales_client.get("/app")

    assert response.status_code == 200
    soup = BeautifulSoup(response.text, "html.parser")
    history_items = soup.select("#recent-searches li")
    assert len(history_items) == 20
    assert unsafe_query in history_items[0].get_text(" ", strip=True)
    assert "7 个结果" in history_items[0].get_text(" ", strip=True)
    assert "查询 20" in history_items[1].get_text(" ", strip=True)
    assert "查询 2" in history_items[-1].get_text(" ", strip=True)
    assert "查询 1" not in [item.find("a").get_text(strip=True) for item in history_items]
    assert "其他人的私有查询" not in response.text
    assert "<script>" not in response.text
    replay_url = history_items[0].find("a")["href"]
    assert replay_url.startswith("/companies/search?")
    assert parse_qs(urlparse(replay_url).query) == {"q": [unsafe_query]}


def test_dashboard_search_history_has_an_actionable_empty_state(
    authenticated_sales_client,
):
    response = authenticated_sales_client.get("/app")

    assert response.status_code == 200
    assert "还没有最近查询" in response.text
    assert "在上方输入客户条件" in response.text


def test_company_detail_shows_escaped_operator_in_warning_and_timeline(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    company_id = repository.upsert_company(Company(name="协作跟进客户"))
    operator_id = repository.create_user(
        "previous-sales",
        "前任<script>销售</script>",
        "hash",
        "sales",
        True,
        False,
    )
    SalesPipeline(repository).record_followup(
        company_id=company_id,
        user_id=operator_id,
        stage="contacted",
        result="已联系采购",
        notes="避免重复拨打",
        next_action_at="",
        activity_at="2026-08-21T08:00:00+00:00",
    )

    response = authenticated_sales_client.get(f"/companies/{company_id}")

    assert response.status_code == 200
    assert "避免重复联系" in response.text
    assert response.text.count("前任&lt;script&gt;销售&lt;/script&gt;") == 2
    assert "<script>" not in response.text
    assert "已联系采购" in response.text


def test_company_detail_keeps_missing_operator_in_timeline_without_contact_warning(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    company_id = repository.upsert_company(Company(name="缺失操作者客户"))
    with repository.transaction() as db:
        repository.insert_activity_in_transaction(
            db,
            {
                "company_id": company_id,
                "activity_type": "followup",
                "result": "历史跟进",
                "activity_at": "2026-08-21T08:00:00+00:00",
                "user_id": None,
            },
        )

    response = authenticated_sales_client.get(f"/companies/{company_id}")

    assert response.status_code == 200
    assert "避免重复联系" not in response.text
    assert response.text.count("未知操作者") == 1
    assert "历史跟进" in response.text


def test_latest_contact_survives_newer_admin_verify_and_timeline_stays_newest_first(
    authenticated_admin_client,
):
    client = authenticated_admin_client
    repository = client.app.state.repository
    company_id = repository.upsert_company(Company(name="运行时协作客户"))
    admin = repository.get_user_by_username("admin")
    csrf = _csrf(client, f"/companies/{company_id}")

    followup = client.post(
        f"/companies/{company_id}/followups",
        data={
            "csrf_token": csrf,
            "stage": "contacted",
            "result": "已联系采购负责人",
            "notes": "下周发送方案",
            "next_action_at": "",
        },
        follow_redirects=False,
    )
    verified = client.post(
        f"/admin/companies/{company_id}/verify",
        data={"csrf_token": csrf},
    )

    assert followup.status_code == 303
    assert verified.status_code == 200
    activities = repository.list_activities(company_id)
    contact = next(
        activity for activity in activities if activity["activity_type"] == "followup"
    )
    response = client.get(f"/companies/{company_id}")
    soup = BeautifulSoup(response.text, "html.parser")
    warning = soup.select_one('[aria-labelledby="duplicate-contact-title"]')
    timeline = [
        item.get_text(" ", strip=True) for item in soup.select(".activity-log li")
    ]

    assert response.status_code == 200
    assert warning is not None
    warning_text = warning.get_text(" ", strip=True)
    assert str(admin["display_name"]) in warning_text
    assert format_local_datetime(contact["activity_at"]) in warning_text
    assert "已联系采购负责人" in warning_text
    assert "管理员已核验企业公开信息" not in warning_text
    assert "管理员已核验企业公开信息" in timeline[0]
    assert "已联系采购负责人" in timeline[1]


def test_company_detail_has_no_contact_warning_for_audit_only_history(
    authenticated_admin_client,
):
    client = authenticated_admin_client
    repository = client.app.state.repository
    company_id = repository.upsert_company(Company(name="仅核验客户"))
    csrf = _csrf(client, f"/companies/{company_id}")

    verified = client.post(
        f"/admin/companies/{company_id}/verify",
        data={"csrf_token": csrf},
    )
    response = client.get(f"/companies/{company_id}")

    assert verified.status_code == 200
    assert response.status_code == 200
    assert "避免重复联系" not in response.text
    assert "管理员已核验企业公开信息" in response.text


def test_hx_search_returns_recognized_and_unknown_conditions(
    authenticated_sales_client,
):
    response = authenticated_sales_client.get(
        "/companies/search",
        params={"q": "全国AGV，70分以上，有海外交付经验"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "AGV" in response.text
    assert "70" in response.text
    assert "未识别内容" in response.text
    assert "海外交付经验" in response.text
    assert "<!doctype html>" not in response.text.lower()


def test_query_parse_gap_explains_that_unknown_text_is_not_filtered(
    authenticated_sales_client,
):
    response = authenticated_sales_client.get(
        "/companies/search",
        params={"q": "AGV，有海外交付经验"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "未识别内容不会参与筛选。" in response.text


def test_empty_search_result_gives_the_approved_next_step(authenticated_sales_client):
    response = authenticated_sales_client.get(
        "/companies/search",
        params={"q": "AGV，999分以上"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "没有找到符合全部条件的客户。可以降低评分或减少一个行业条件。" in response.text


def test_non_hx_search_returns_full_companies_page(authenticated_sales_client):
    response = authenticated_sales_client.get(
        "/companies/search",
        params={"q": "全国AGV，70分以上，有海外交付经验"},
    )

    assert response.status_code == 200
    assert "<!doctype html>" in response.text.lower()
    assert "客户路线" in response.text
    assert "未识别内容" in response.text


def test_sales_routes_inject_the_shared_repository_into_lead_agent(
    authenticated_sales_client,
    monkeypatch,
):
    constructor_calls = []

    class TrackingLeadAgent:
        def __init__(self, *args, **kwargs):
            constructor_calls.append((args, kwargs))

        def search(self, *args, **kwargs):
            return []

    monkeypatch.setattr(sales_routes, "LeadAgent", TrackingLeadAgent)

    response = authenticated_sales_client.get("/companies")

    assert response.status_code == 200
    assert constructor_calls == [
        ((), {"repository": authenticated_sales_client.app.state.repository})
    ]


def test_search_reads_back_limit_location_required_and_excluded_filters(
    authenticated_sales_client,
):
    response = authenticated_sales_client.get(
        "/companies/search",
        params={"q": "找25家江苏AGV，排除无人叉车，排除已成交"},
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200
    assert "最多25家" in response.text
    assert "江苏" in response.text
    assert "AGV" in response.text
    assert "排除无人叉车" in response.text
    assert "排除已成交" in response.text


def test_blocked_company_has_no_phone_link(
    authenticated_sales_client, blocked_company_id
):
    response = authenticated_sales_client.get(f"/companies/{blocked_company_id}")

    assert response.status_code == 200
    assert 'href="tel:' not in response.text
    assert "禁止联系" in response.text


def test_callable_phone_uses_only_normalized_value(
    authenticated_sales_client, callable_company_id
):
    response = authenticated_sales_client.get(f"/companies/{callable_company_id}")

    assert response.status_code == 200
    assert 'href="tel:+862112345678"' in response.text
    assert "021-12345678" in response.text


def test_public_email_does_not_render_the_no_contact_empty_state(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    company_id = repository.upsert_company(
        Company(
            name="公开邮箱企业",
            canonical_url="https://email.example",
            public_email="sales@email.example",
        )
    )

    response = authenticated_sales_client.get(f"/companies/{company_id}")

    assert response.status_code == 200
    assert "sales@email.example" in response.text
    assert "暂未发现企业公开联系方式" not in response.text


def test_missing_company_returns_chinese_404_without_local_path(
    authenticated_sales_client,
):
    response = authenticated_sales_client.get("/companies/999999")

    assert response.status_code == 404
    assert "客户不存在" in response.text
    assert "/Users/" not in response.text
    assert "lead_agent" not in response.text


def test_invalid_company_detail_does_not_offer_a_reminder(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    company_id = repository.upsert_company(
        Company(name="已判定无效企业", canonical_url="https://invalid-detail.example")
    )
    with repository.transaction() as db:
        db.execute(
            "UPDATE companies SET sales_stage = 'invalid', next_action_at = ? WHERE id = ?",
            ("2099-01-01T01:00:00+00:00", company_id),
        )

    response = authenticated_sales_client.get(f"/companies/{company_id}")

    assert response.status_code == 200
    assert "无效客户不安排提醒" in response.text
    assert "2099-01-01" not in response.text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("(021) 1234-5678, 010-88886666", "+862112345678"),
        ("138 0013 8000/13900139000", "+8613800138000"),
        ("+1 (415) 555-0100；+44 20 7946 0958", "+14155550100"),
        ("010-88886666，021-12345678", "+861088886666"),
        ("0755-1234567;020-12345678", "+867551234567"),
        ("8888 6666", "88886666"),
        ("+123456789012345", "+123456789012345"),
        ("０２１-１２３４５６７８", ""),
        ("+８６ ２１ １２３４ ５６７８", ""),
        ("+1234567890123456", ""),
        ("012345678901234", ""),
        ("021-CALL-NOW", ""),
        ("123456", ""),
        ("javascript:alert(1)", ""),
        ("+86 21 1234 5678<script>", ""),
        (None, ""),
    ],
)
def test_normalize_public_phone_accepts_only_safe_dial_values(value, expected):
    assert normalize_public_phone(value) == expected


@pytest.mark.parametrize(
    "path",
    [
        "/app",
        "/companies",
        "/companies/search?q=AGV",
        "/companies/1",
        "/followups",
        "/exports/leads.csv",
        "/exports/leads.xlsx",
    ],
)
def test_every_sales_get_requires_login(web_client, path):
    response = web_client.get(path, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_sales_user_cannot_unblock_company(
    authenticated_sales_client, blocked_company_id
):
    response = authenticated_sales_client.post(
        f"/companies/{blocked_company_id}/unblock",
        data={"reason": "客户重新同意联系", "csrf_token": _csrf(authenticated_sales_client, f"/companies/{blocked_company_id}")},
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert authenticated_sales_client.app.state.repository.get_company(
        blocked_company_id
    )["contact_blocked"] == 1


@pytest.mark.parametrize(
    ("suffix", "pipeline_method"),
    [
        ("followups", "record_followup"),
        ("block", "block_contact"),
        ("unblock", "unblock_contact"),
    ],
)
def test_anonymous_post_with_valid_csrf_redirects_before_pipeline(
    web_client,
    monkeypatch,
    suffix,
    pipeline_method,
):
    called = False

    def mutation(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(SalesPipeline, pipeline_method, mutation)
    response = web_client.post(
        f"/companies/999/{suffix}",
        data={
            "csrf_token": _csrf(web_client),
            "stage": "contacted",
            "result": "已接通",
            "reason": "测试原因",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/login"
    assert called is False


@pytest.mark.parametrize(
    ("suffix", "pipeline_method"),
    [
        ("followups", "record_followup"),
        ("block", "block_contact"),
        ("unblock", "unblock_contact"),
    ],
)
@pytest.mark.parametrize("csrf_value", [None, "incorrect-token"])
def test_post_rejects_bad_csrf_before_pipeline(
    authenticated_sales_client,
    callable_company_id,
    monkeypatch,
    suffix,
    pipeline_method,
    csrf_value,
):
    called = False

    def mutation(*args, **kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr(SalesPipeline, pipeline_method, mutation)
    data = {
        "stage": "contacted",
        "result": "已接通",
        "reason": "测试原因",
    }
    if csrf_value is not None:
        data["csrf_token"] = csrf_value
    response = authenticated_sales_client.post(
        f"/companies/{callable_company_id}/{suffix}",
        data=data,
        follow_redirects=False,
    )

    assert response.status_code == 403
    assert called is False


def test_followup_success_uses_pipeline_and_redirects_to_detail(
    authenticated_sales_client, callable_company_id
):
    response = authenticated_sales_client.post(
        f"/companies/{callable_company_id}/followups",
        data={
            "csrf_token": _csrf(
                authenticated_sales_client, f"/companies/{callable_company_id}"
            ),
            "stage": "contacted",
            "result": " 已接通采购负责人 ",
            "notes": " 下周发送方案 ",
            "next_action_at": "2026-08-20T09:30",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/companies/{callable_company_id}"
    company = authenticated_sales_client.app.state.repository.get_company(
        callable_company_id
    )
    assert company["sales_stage"] == "contacted"
    assert company["next_action_at"] == "2026-08-20T01:30:00+00:00"
    assert authenticated_sales_client.app.state.repository.list_activities(
        callable_company_id
    )[0]["result"] == "已接通采购负责人"


def test_block_success_uses_pipeline_and_redirects_to_detail(
    authenticated_sales_client, callable_company_id
):
    response = authenticated_sales_client.post(
        f"/companies/{callable_company_id}/block",
        data={
            "csrf_token": _csrf(
                authenticated_sales_client, f"/companies/{callable_company_id}"
            ),
            "reason": " 对方明确拒绝营销联系 ",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/companies/{callable_company_id}"
    assert authenticated_sales_client.app.state.repository.get_company(
        callable_company_id
    )["contact_blocked"] == 1


def test_admin_unblock_success_uses_pipeline_and_redirects_to_detail(
    authenticated_admin_client,
):
    repository = authenticated_admin_client.app.state.repository
    company_id = repository.upsert_company(
        Company(name="可解除企业", canonical_url="https://unblock.example")
    )
    repository.set_contact_blocked(company_id, True)
    response = authenticated_admin_client.post(
        f"/companies/{company_id}/unblock",
        data={
            "csrf_token": _csrf(authenticated_admin_client, f"/companies/{company_id}"),
            "reason": " 已取得新的明确联系许可 ",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/companies/{company_id}"
    assert repository.get_company(company_id)["contact_blocked"] == 0


@pytest.mark.parametrize("suffix", ["followups", "block"])
def test_authenticated_sales_post_to_missing_company_returns_404(
    authenticated_sales_client,
    suffix,
):
    response = authenticated_sales_client.post(
        f"/companies/999999/{suffix}",
        data={
            "csrf_token": _csrf(authenticated_sales_client, "/app"),
            "stage": "contacted",
            "result": "已接通",
            "reason": "客户要求停止联系",
        },
        follow_redirects=False,
    )

    assert response.status_code == 404
    assert "客户不存在" in response.text


def test_admin_unblock_missing_company_returns_404(authenticated_admin_client):
    response = authenticated_admin_client.post(
        "/companies/999999/unblock",
        data={
            "csrf_token": _csrf(authenticated_admin_client, "/app"),
            "reason": "重新取得许可",
        },
        follow_redirects=False,
    )

    assert response.status_code == 404
    assert "客户不存在" in response.text


def test_detail_escapes_public_fields_and_uses_only_normalized_tel_value(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    company_id = repository.upsert_company(
        Company(
            name='恶意<script>alert("name")</script>',
            canonical_url="https://escaped.example",
            description='描述<script>alert("description")</script>',
            public_phone='021-12345678, <script>alert("phone")</script>',
        )
    )

    response = authenticated_sales_client.get(f"/companies/{company_id}")

    assert response.status_code == 200
    assert "<script>" not in response.text
    assert "&lt;script&gt;" in response.text
    assert "&#34;" in response.text
    assert 'href="tel:+862112345678"' in response.text
    assert 'href="tel:021-12345678' not in response.text


def test_sales_blocked_detail_hides_unblock_form(
    authenticated_sales_client,
    blocked_company_id,
):
    response = authenticated_sales_client.get(f"/companies/{blocked_company_id}")

    assert response.status_code == 200
    assert f'action="/companies/{blocked_company_id}/unblock"' not in response.text


def test_admin_blocked_detail_shows_unblock_form(authenticated_admin_client):
    repository = authenticated_admin_client.app.state.repository
    company_id = repository.upsert_company(
        Company(name="管理员安全锁客户", canonical_url="https://admin-blocked.example")
    )
    repository.set_contact_blocked(company_id, True)

    response = authenticated_admin_client.get(f"/companies/{company_id}")

    assert response.status_code == 200
    assert f'action="/companies/{company_id}/unblock"' in response.text


def test_unblocked_detail_hides_unblock_form(
    authenticated_sales_client,
    callable_company_id,
):
    response = authenticated_sales_client.get(f"/companies/{callable_company_id}")

    assert response.status_code == 200
    assert f'action="/companies/{callable_company_id}/unblock"' not in response.text


def test_block_requires_reason_without_changing_state(
    authenticated_sales_client,
    callable_company_id,
):
    response = authenticated_sales_client.post(
        f"/companies/{callable_company_id}/block",
        data={
            "csrf_token": _csrf(
                authenticated_sales_client, f"/companies/{callable_company_id}"
            ),
            "reason": "   ",
        },
    )

    assert response.status_code == 400
    assert "必须填写原因" in response.text
    assert authenticated_sales_client.app.state.repository.get_company(
        callable_company_id
    )["contact_blocked"] == 0


def test_admin_unblock_requires_reason_without_changing_state(
    authenticated_admin_client,
):
    repository = authenticated_admin_client.app.state.repository
    company_id = repository.upsert_company(
        Company(name="保持安全锁客户", canonical_url="https://keep-blocked.example")
    )
    repository.set_contact_blocked(company_id, True)
    response = authenticated_admin_client.post(
        f"/companies/{company_id}/unblock",
        data={
            "csrf_token": _csrf(authenticated_admin_client, f"/companies/{company_id}"),
            "reason": "   ",
        },
    )

    assert response.status_code == 400
    assert "必须填写原因" in response.text
    assert repository.get_company(company_id)["contact_blocked"] == 1


def test_followup_validation_error_is_actionable_and_does_not_mutate(
    authenticated_sales_client, callable_company_id
):
    response = authenticated_sales_client.post(
        f"/companies/{callable_company_id}/followups",
        data={
            "csrf_token": _csrf(
                authenticated_sales_client, f"/companies/{callable_company_id}"
            ),
            "stage": "contacted",
            "result": "   ",
            "notes": "   ",
        },
    )

    assert response.status_code == 400
    assert "跟进结果或备注至少填写一项" in response.text
    assert authenticated_sales_client.app.state.repository.list_activities(
        callable_company_id
    ) == []


def test_followup_validation_preserves_and_escapes_submitted_values(
    authenticated_sales_client,
    callable_company_id,
):
    response = authenticated_sales_client.post(
        f"/companies/{callable_company_id}/followups",
        data={
            "csrf_token": _csrf(
                authenticated_sales_client, f"/companies/{callable_company_id}"
            ),
            "stage": 'unexpected<script>alert("stage")</script>',
            "result": '已沟通<script>alert("result")</script>',
            "notes": '备注<script>alert("notes")</script>',
            "next_action_at": "2026-08-20T09:30",
        },
    )

    assert response.status_code == 400
    assert "不支持的销售阶段" in response.text
    assert "<script>" not in response.text
    assert (
        'value="unexpected&lt;script&gt;alert(&#34;stage&#34;)&lt;/script&gt;" selected'
        in response.text
    )
    assert (
        'value="已沟通&lt;script&gt;alert(&#34;result&#34;)&lt;/script&gt;"'
        in response.text
    )
    assert '备注&lt;script&gt;alert(&#34;notes&#34;)&lt;/script&gt;' in response.text
    assert 'value="2026-08-20T09:30"' in response.text


def test_blocked_followup_shows_safety_instruction_without_500(
    authenticated_sales_client, blocked_company_id
):
    response = authenticated_sales_client.post(
        f"/companies/{blocked_company_id}/followups",
        data={
            "csrf_token": _csrf(
                authenticated_sales_client, f"/companies/{blocked_company_id}"
            ),
            "stage": "contacted",
            "result": "再次拨打",
        },
    )

    assert response.status_code == 400
    assert "禁止联系" in response.text
    assert "请先联系管理员" in response.text


def test_followups_lists_only_current_users_actionable_due_companies(
    authenticated_sales_client,
):
    repository = authenticated_sales_client.app.state.repository
    sales_user = repository.get_user_by_username("sales")
    assert sales_user is not None
    other_user_id = repository.create_user(
        "other-sales", "另一位销售", "hash", "sales", True, False
    )
    company_ids = {
        name: repository.upsert_company(
            Company(name=name, canonical_url=f"https://{index}.example")
        )
        for index, name in enumerate(
            ["我的到期客户", "他人的到期客户", "安全锁客户", "应排除的无效企业", "未来客户"],
            start=1,
        )
    }
    with repository.transaction() as db:
        for name, company_id in company_ids.items():
            owner_id = other_user_id if name == "他人的到期客户" else int(sales_user["id"])
            blocked = int(name == "安全锁客户")
            stage = "invalid" if name == "应排除的无效企业" else "pending"
            next_action = "2099-01-01T00:00:00+00:00" if name == "未来客户" else "2000-01-01T00:00:00+00:00"
            db.execute(
                """UPDATE companies SET assigned_user_id = ?, contact_blocked = ?,
                sales_stage = ?, next_action_at = ? WHERE id = ?""",
                (owner_id, blocked, stage, next_action, company_id),
            )

    response = authenticated_sales_client.get("/followups")

    assert response.status_code == 200
    assert "我的到期客户" in response.text
    assert "他人的到期客户" not in response.text
    assert "安全锁客户" not in response.text
    assert "应排除的无效企业" not in response.text
    assert "未来客户" not in response.text


@pytest.mark.parametrize(
    ("path", "content_type", "filename"),
    [
        ("/exports/leads.csv", "text/csv", "leads.csv"),
        (
            "/exports/leads.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "leads.xlsx",
        ),
    ],
)
def test_exports_have_download_headers_and_match_ui_query(
    authenticated_sales_client, path, content_type, filename
):
    repository = authenticated_sales_client.app.state.repository
    matching_id = repository.upsert_company(
        Company(name="AGV目标企业", canonical_url="https://agv-target.example", score=80)
    )
    repository.add_tags(matching_id, {"AGV"})
    other_id = repository.upsert_company(
        Company(name="WMS其他企业", canonical_url="https://wms-other.example", score=90)
    )
    repository.add_tags(other_id, {"WMS"})
    blocked_id = repository.upsert_company(
        Company(name="AGV安全锁企业", canonical_url="https://agv-blocked.example", score=95)
    )
    repository.add_tags(blocked_id, {"AGV"})
    repository.set_contact_blocked(blocked_id, True)
    query = "AGV，70分以上"
    ui_response = authenticated_sales_client.get(
        "/companies/search", params={"q": query}, headers={"HX-Request": "TRUE"}
    )

    response = authenticated_sales_client.get(path, params={"q": query})

    assert ui_response.status_code == 200
    assert "AGV目标企业" in ui_response.text
    assert "WMS其他企业" not in ui_response.text
    assert "AGV安全锁企业" not in ui_response.text
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(content_type)
    assert f'filename="{filename}"' in response.headers["content-disposition"]
    if filename.endswith(".csv"):
        assert response.content.startswith(b"\xef\xbb\xbf")
        exported = response.content.decode("utf-8-sig")
        assert "AGV目标企业" in exported
        assert "WMS其他企业" not in exported
        assert "AGV安全锁企业" not in exported
    else:
        sheet = load_workbook(BytesIO(response.content), read_only=True).active
        names = [row[0] for row in sheet.iter_rows(min_row=2, values_only=True)]
        assert names == ["AGV目标企业"]


@pytest.mark.parametrize(
    ("path", "exporter_name"),
    [
        ("/exports/leads.csv", "export_csv"),
        ("/exports/leads.xlsx", "export_xlsx"),
    ],
)
def test_empty_export_returns_html_without_creating_or_streaming_file(
    authenticated_sales_client,
    monkeypatch,
    tmp_path,
    path,
    exporter_name,
):
    temp_directory_created = False
    exporter_called = False

    class TrackingTemporaryDirectory:
        def __init__(self, *args, **kwargs):
            nonlocal temp_directory_created
            temp_directory_created = True

        def __enter__(self):
            return str(tmp_path)

        def __exit__(self, *args):
            return False

    def tracking_exporter(rows, output_path):
        nonlocal exporter_called
        exporter_called = True
        target = Path(output_path)
        target.write_bytes(b"unexpected export")
        return target

    monkeypatch.setattr(sales_routes, "TemporaryDirectory", TrackingTemporaryDirectory)
    monkeypatch.setattr(sales_routes, exporter_name, tracking_exporter)

    response = authenticated_sales_client.get(
        path,
        params={"q": "AGV，70分以上"},
    )

    assert response.status_code == 400
    assert response.headers["content-type"].startswith("text/html")
    assert "content-disposition" not in response.headers
    assert "没有可导出的客户" in response.text
    assert "调整筛选条件" in response.text
    assert "联系管理员" in response.text
    assert temp_directory_created is False
    assert exporter_called is False
