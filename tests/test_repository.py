import sqlite3

import pytest

from lead_agent.models import Activity, Company, Evidence
from lead_agent.repository import LeadRepository


def test_repository_initializes_upserts_deduplicates_and_persists(tmp_path):
    db = tmp_path / "leads.sqlite3"
    repo = LeadRepository(db)
    repo.initialize()
    first = Company(name="华智智能物流系统有限公司", canonical_url="https://huazhi.example/", public_email="info@huazhi.example")
    key = repo.upsert_company(first)
    repo.add_tags(key, {"WMS", "WCS"})
    repo.add_evidence(Evidence(company_key=key, page_url="https://huazhi.example/cases", page_title="案例", evidence_type="case", matched_terms=["WMS"], excerpt="案例"))
    second = Company(name="华智智能物流系统有限公司", canonical_url="https://www.huazhi.example/", public_phone="021-12345678")
    assert repo.upsert_company(second) == key
    repo.update_status(key, "contacted")
    repo.add_activity(Activity(company_key=key, activity_type="电话", result="待回复", notes="首次沟通"))

    reopened = LeadRepository(db)
    row = reopened.get_company(key)
    assert row["public_email"] == "info@huazhi.example"
    assert row["public_phone"] == "021-12345678"
    assert set(reopened.get_tags(key)) == {"WMS", "WCS"}
    assert row["status"] == "contacted"
    assert len(reopened.list_evidence(key)) == 1
    assert len(reopened.list_activities(key)) == 1


def test_list_activities_includes_operator_display_name_and_keeps_newest_first(
    tmp_path,
):
    repo = LeadRepository(tmp_path / "activity-operators.sqlite3")
    company_id = repo.upsert_company(Company(name="协作客户"))
    user_id = repo.create_user(
        "sales-operator", "销售<script>一</script>", "hash", "sales", True, False
    )
    with repo.transaction() as db:
        repo.insert_activity_in_transaction(
            db,
            {
                "company_id": company_id,
                "activity_type": "followup",
                "result": "首次联系",
                "activity_at": "2026-08-20T08:00:00+00:00",
                "user_id": user_id,
            },
        )
        repo.insert_activity_in_transaction(
            db,
            {
                "company_id": company_id,
                "activity_type": "followup",
                "result": "再次联系",
                "activity_at": "2026-08-21T08:00:00+00:00",
                "user_id": user_id,
            },
        )

    activities = repo.list_activities(company_id)

    assert [activity["result"] for activity in activities] == ["再次联系", "首次联系"]
    assert activities[0]["operator_display_name"] == "销售<script>一</script>"


def test_list_activities_keeps_activity_when_operator_is_missing(tmp_path):
    repo = LeadRepository(tmp_path / "missing-activity-operator.sqlite3")
    company_id = repo.upsert_company(Company(name="历史客户"))
    with repo.transaction() as db:
        repo.insert_activity_in_transaction(
            db,
            {
                "company_id": company_id,
                "activity_type": "followup",
                "result": "历史联系",
                "activity_at": "2026-08-21T08:00:00+00:00",
                "user_id": None,
            },
        )

    activities = repo.list_activities(company_id)

    assert len(activities) == 1
    assert activities[0]["operator_display_name"] is None


def test_upsert_preserves_sales_owned_fields(tmp_path):
    db = tmp_path / "sales-fields.sqlite3"
    repo = LeadRepository(db)
    key = repo.upsert_company(
        Company(
            name="华智智能物流系统有限公司",
            canonical_url="https://huazhi.example/",
            public_phone="021-11111111",
        )
    )
    with sqlite3.connect(db) as connection:
        cursor = connection.execute(
            """INSERT INTO users(username, display_name, password_hash, role)
            VALUES ('sales-1', '销售一', 'hash', 'sales')"""
        )
        assigned_user_id = int(cursor.lastrowid)
        connection.execute(
            """UPDATE companies SET
                sales_stage = 'won', contact_blocked = 1, assigned_user_id = ?,
                notes = '销售备注', last_contact_at = '2026-08-01T09:00:00+00:00',
                next_action_at = '2026-08-20T09:00:00+00:00'
            WHERE id = ?""",
            (assigned_user_id, key),
        )

    assert repo.upsert_company(
        Company(
            name="华智智能物流系统有限公司",
            canonical_url="https://www.huazhi.example/",
            public_phone="021-22222222",
            notes="采集内容不应覆盖销售备注",
        )
    ) == key

    row = repo.get_company(key)
    assert row["public_phone"] == "021-22222222"
    assert row["sales_stage"] == "won"
    assert row["contact_blocked"] == 1
    assert row["assigned_user_id"] == assigned_user_id
    assert row["notes"] == "销售备注"
    assert row["last_contact_at"] == "2026-08-01T09:00:00+00:00"
    assert row["next_action_at"] == "2026-08-20T09:00:00+00:00"


def test_same_name_with_insufficient_identity_evidence_creates_ordered_candidate(tmp_path):
    db = tmp_path / "duplicates.sqlite3"
    repo = LeadRepository(db)
    first_id = repo.upsert_company(
        Company(name="同名系统集成商", canonical_url="https://first.example/")
    )
    second_id = repo.upsert_company(
        Company(name="同名系统集成商", canonical_url="https://second.example/")
    )

    assert second_id != first_id
    assert len(repo.list_companies()) == 2
    ordered_pair = tuple(sorted((first_id, second_id)))
    with sqlite3.connect(db) as connection:
        candidate = connection.execute(
            """SELECT company_id, candidate_company_id, reason, status
            FROM duplicate_candidates"""
        ).fetchone()
        assert candidate == (*ordered_pair, "same_normalized_name", "open")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO duplicate_candidates(
                    company_id, candidate_company_id, reason, status
                ) VALUES (?, ?, 'same_normalized_name', 'open')""",
                ordered_pair,
            )


def test_new_crawler_company_does_not_seed_sales_notes(tmp_path):
    repo = LeadRepository(tmp_path / "new-company-notes.sqlite3")

    company_id = repo.upsert_company(
        Company(name="新采集客户", notes="这是采集内容，不是销售备注")
    )

    assert repo.get_company(company_id)["notes"] == ""


@pytest.mark.parametrize(
    ("legacy_status", "sales_stage"),
    [
        ("contacted", "contacted"),
        ("partnering", "interested"),
        ("deferred", "deferred"),
        ("do_not_contact", "deferred"),
        ("invalid", "invalid"),
        ("pending_review", "pending"),
        ("qualified", "pending"),
        ("unknown", "pending"),
    ],
)
def test_update_status_synchronizes_legacy_and_sales_stages(
    tmp_path, legacy_status, sales_stage
):
    repo = LeadRepository(tmp_path / f"status-{legacy_status}.sqlite3")
    company_id = repo.upsert_company(Company(name=f"{legacy_status} 客户"))

    repo.update_status(company_id, legacy_status)

    row = repo.get_company(company_id)
    assert row["status"] == legacy_status
    assert row["sales_stage"] == sales_stage


def test_update_status_blocks_do_not_contact_without_implicitly_unblocking(tmp_path):
    repo = LeadRepository(tmp_path / "contact-block.sqlite3")
    company_id = repo.upsert_company(Company(name="禁止联系客户"))

    repo.update_status(company_id, "do_not_contact")
    blocked = repo.get_company(company_id)
    assert blocked["contact_blocked"] == 1

    repo.update_status(company_id, "contacted")
    contacted = repo.get_company(company_id)
    assert contacted["sales_stage"] == "contacted"
    assert contacted["contact_blocked"] == 1
