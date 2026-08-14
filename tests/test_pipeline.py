import sqlite3

import pytest

from lead_agent.models import Company
from lead_agent.repository import LeadRepository


class CountingRepository(LeadRepository):
    def __init__(self, path):
        super().__init__(path)
        self.connect_calls = 0

    def _connect(self):
        self.connect_calls += 1
        return super()._connect()


@pytest.fixture
def repo(tmp_path):
    repository = LeadRepository(tmp_path / "pipeline.sqlite3")
    repository.initialize()
    return repository


@pytest.fixture
def company_id(repo):
    return repo.upsert_company(Company(name="事务测试客户"))


def _pipeline(repo):
    from lead_agent.pipeline import SalesPipeline

    return SalesPipeline(repo)


def _create_user(repo, *, username="sales", role="sales", enabled=True):
    return repo.create_user(
        username=username,
        display_name=username,
        password_hash="test-hash",
        role=role,
        enabled=enabled,
    )


def _activities(repo, company_id):
    with sqlite3.connect(repo.path) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in db.execute(
                "SELECT * FROM activities WHERE company_id = ? ORDER BY id",
                (company_id,),
            )
        ]


def _record_followup(pipeline, company_id, user_id, **overrides):
    values = {
        "company_id": company_id,
        "user_id": user_id,
        "stage": "contacted",
        "result": "已接通",
        "notes": "确认下周演示",
        "next_action_at": "2026-08-20T09:00:00+00:00",
        "activity_at": "2026-08-14T08:30:00+00:00",
    }
    values.update(overrides)
    return pipeline.record_followup(**values)


def test_record_followup_updates_company_and_appends_stage_audit(repo, company_id):
    user_id = _create_user(repo)

    _record_followup(
        _pipeline(repo),
        company_id,
        user_id,
        stage=" contacted ",
        result=" 已接通 ",
        notes=" 确认下周演示 ",
    )

    company = repo.get_company(company_id)
    assert company["sales_stage"] == "contacted"
    assert company["last_contact_at"] == "2026-08-14T08:30:00+00:00"
    assert company["next_action_at"] == "2026-08-20T09:00:00+00:00"
    assert company["updated_at"] == "2026-08-14T08:30:00+00:00"
    assert _activities(repo, company_id) == [
        {
            "id": 1,
            "company_id": company_id,
            "activity_type": "followup",
            "result": "已接通",
            "activity_at": "2026-08-14T08:30:00+00:00",
            "next_action_at": "2026-08-20T09:00:00+00:00",
            "notes": "确认下周演示",
            "user_id": user_id,
            "stage_from": "pending",
            "stage_to": "contacted",
        }
    ]


def test_record_followup_rejects_unsupported_stage(repo, company_id):
    user_id = _create_user(repo)

    with pytest.raises(ValueError, match="销售阶段"):
        _record_followup(
            _pipeline(repo), company_id, user_id, stage="CONTACTED"
        )

    assert repo.get_company(company_id)["sales_stage"] == "pending"
    assert _activities(repo, company_id) == []


def test_record_followup_requires_result_or_notes(repo, company_id):
    user_id = _create_user(repo)

    with pytest.raises(ValueError, match="结果或备注"):
        _record_followup(
            _pipeline(repo), company_id, user_id, result="  ", notes="\t"
        )


def test_record_followup_rejects_missing_company(repo):
    user_id = _create_user(repo)

    with pytest.raises(KeyError, match="客户不存在"):
        _record_followup(_pipeline(repo), 999, user_id)


def test_record_followup_rejects_missing_user(repo, company_id):
    with pytest.raises(KeyError, match="用户不存在"):
        _record_followup(_pipeline(repo), company_id, 999)


def test_record_followup_rejects_disabled_user(repo, company_id):
    user_id = _create_user(repo, enabled=False)

    with pytest.raises(ValueError, match="用户已禁用"):
        _record_followup(_pipeline(repo), company_id, user_id)


def test_record_followup_rejects_blocked_company(repo, company_id):
    from lead_agent.pipeline import ContactBlockedError

    user_id = _create_user(repo)
    repo.set_contact_blocked(company_id, True)

    with pytest.raises(ContactBlockedError, match="禁止联系"):
        _record_followup(_pipeline(repo), company_id, user_id)


def test_record_followup_rolls_back_company_when_activity_insert_fails(
    repo, company_id, monkeypatch
):
    user_id = _create_user(repo)

    def fail_activity_insert(db, activity_values):
        raise RuntimeError("activity insert failed")

    monkeypatch.setattr(
        repo, "insert_activity_in_transaction", fail_activity_insert
    )

    with pytest.raises(RuntimeError, match="activity insert failed"):
        _record_followup(_pipeline(repo), company_id, user_id)

    company = repo.get_company(company_id)
    assert company["sales_stage"] == "pending"
    assert company["last_contact_at"] is None
    assert company["next_action_at"] is None
    assert _activities(repo, company_id) == []


@pytest.mark.parametrize("role", ["sales", "admin"])
def test_sales_and_admin_can_block_contact_with_audit(repo, company_id, role):
    user_id = _create_user(repo, username=role, role=role)

    _pipeline(repo).block_contact(company_id, user_id, " 客户明确要求勿扰 ")

    assert repo.get_company(company_id)["contact_blocked"] == 1
    activity = _activities(repo, company_id)[0]
    assert activity["activity_type"] == "contact_blocked"
    assert activity["notes"] == "客户明确要求勿扰"
    assert activity["user_id"] == user_id
    assert activity["stage_from"] == "pending"
    assert activity["stage_to"] == "pending"
    assert activity["activity_at"]


def test_block_contact_requires_reason(repo, company_id):
    user_id = _create_user(repo)

    with pytest.raises(ValueError, match="原因"):
        _pipeline(repo).block_contact(company_id, user_id, "  ")

    assert repo.get_company(company_id)["contact_blocked"] == 0
    assert _activities(repo, company_id) == []


def test_block_contact_is_idempotent_without_duplicate_audit(repo, company_id):
    user_id = _create_user(repo)
    pipeline = _pipeline(repo)

    pipeline.block_contact(company_id, user_id, "首次封禁")
    pipeline.block_contact(company_id, user_id, "重复封禁")

    assert [item["activity_type"] for item in _activities(repo, company_id)] == [
        "contact_blocked"
    ]


def test_sales_user_cannot_forge_role_parameter_to_unblock(repo, company_id):
    user_id = _create_user(repo, role="sales")
    pipeline = _pipeline(repo)
    pipeline.block_contact(company_id, user_id, "暂不联系")

    from lead_agent.pipeline import PermissionDenied

    with pytest.raises(PermissionDenied, match="管理员"):
        pipeline.unblock_contact(company_id, user_id, "admin", "恢复联系")

    assert repo.get_company(company_id)["contact_blocked"] == 1
    assert [item["activity_type"] for item in _activities(repo, company_id)] == [
        "contact_blocked"
    ]


def test_admin_database_role_can_unblock_and_writes_audit(repo, company_id):
    sales_id = _create_user(repo, username="sales", role="sales")
    admin_id = _create_user(repo, username="admin", role="admin")
    pipeline = _pipeline(repo)
    pipeline.block_contact(company_id, sales_id, "暂不联系")

    pipeline.unblock_contact(
        company_id, admin_id, "sales", " 客户重新授权联系 "
    )

    assert repo.get_company(company_id)["contact_blocked"] == 0
    activity = _activities(repo, company_id)[-1]
    assert activity["activity_type"] == "contact_unblocked"
    assert activity["notes"] == "客户重新授权联系"
    assert activity["user_id"] == admin_id
    assert activity["stage_from"] == "pending"
    assert activity["stage_to"] == "pending"


def test_unblock_contact_requires_reason(repo, company_id):
    admin_id = _create_user(repo, username="admin", role="admin")
    repo.set_contact_blocked(company_id, True)

    with pytest.raises(ValueError, match="原因"):
        _pipeline(repo).unblock_contact(company_id, admin_id, "admin", "\n")

    assert repo.get_company(company_id)["contact_blocked"] == 1
    assert _activities(repo, company_id) == []


def test_unblock_contact_is_idempotent_without_duplicate_audit(repo, company_id):
    sales_id = _create_user(repo, username="sales", role="sales")
    admin_id = _create_user(repo, username="admin", role="admin")
    pipeline = _pipeline(repo)
    pipeline.block_contact(company_id, sales_id, "暂不联系")

    pipeline.unblock_contact(company_id, admin_id, "admin", "恢复联系")
    pipeline.unblock_contact(company_id, admin_id, "admin", "重复解禁")

    assert [item["activity_type"] for item in _activities(repo, company_id)] == [
        "contact_blocked",
        "contact_unblocked",
    ]


def test_list_due_followups_filters_owner_blocked_future_and_sorts(repo):
    owner_id = _create_user(repo, username="owner")
    other_id = _create_user(repo, username="other")
    overdue_id = repo.upsert_company(Company(name="逾期客户"))
    first_due_id = repo.upsert_company(Company(name="今日较早客户"))
    second_due_id = repo.upsert_company(Company(name="今日同刻客户"))
    future_id = repo.upsert_company(Company(name="未来客户"))
    other_owner_id = repo.upsert_company(Company(name="他人客户"))
    blocked_id = repo.upsert_company(Company(name="封禁客户"))
    no_action_id = repo.upsert_company(Company(name="无计划客户"))

    assignments = [
        (owner_id, "2026-08-13T09:00:00+00:00", 0, overdue_id),
        (owner_id, "2026-08-14T09:00:00+00:00", 0, first_due_id),
        (owner_id, "2026-08-14T09:00:00+00:00", 0, second_due_id),
        (owner_id, "2026-08-15T09:00:00+00:00", 0, future_id),
        (other_id, "2026-08-14T08:00:00+00:00", 0, other_owner_id),
        (owner_id, "2026-08-14T07:00:00+00:00", 1, blocked_id),
        (owner_id, None, 0, no_action_id),
    ]
    with sqlite3.connect(repo.path) as db:
        db.executemany(
            """UPDATE companies SET assigned_user_id = ?, next_action_at = ?,
            contact_blocked = ? WHERE id = ?""",
            assignments,
        )

    pipeline = _pipeline(repo)
    before = "2026-08-14T12:00:00+00:00"
    assert [
        row["id"] for row in pipeline.list_due_followups(owner_id, before)
    ] == [overdue_id, first_due_id, second_due_id]
    assert [
        row["id"]
        for row in pipeline.list_due_followups(
            owner_id, before, include_overdue=False
        )
    ] == [first_due_id, second_due_id]


def test_transaction_context_commits_rolls_back_and_closes(repo, company_id):
    with repo.transaction() as db:
        db.execute(
            "UPDATE companies SET sales_stage = ? WHERE id = ?",
            ("contacted", company_id),
        )

    assert repo.get_company(company_id)["sales_stage"] == "contacted"
    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")

    with pytest.raises(RuntimeError, match="rollback"):
        with repo.transaction() as rollback_db:
            rollback_db.execute(
                "UPDATE companies SET sales_stage = ? WHERE id = ?",
                ("won", company_id),
            )
            raise RuntimeError("rollback")

    assert repo.get_company(company_id)["sales_stage"] == "contacted"


def test_transaction_initializes_new_schema_with_one_connection(tmp_path):
    repo = CountingRepository(tmp_path / "new-transaction.sqlite3")
    calls_before_transaction = repo.connect_calls

    with repo.transaction() as db:
        assert repo.connect_calls - calls_before_transaction == 1
        db.execute(
            """INSERT INTO users(username, display_name, password_hash, role)
            VALUES (?, ?, ?, ?)""",
            ("new-sales", "新销售", "hash", "sales"),
        )

    assert repo.connect_calls - calls_before_transaction == 1
    with sqlite3.connect(repo.path) as db:
        assert db.execute(
            "SELECT username FROM users WHERE username = ?", ("new-sales",)
        ).fetchone() == ("new-sales",)


def test_transaction_uses_one_connection_after_preinitialization(tmp_path):
    repo = CountingRepository(tmp_path / "initialized-transaction.sqlite3")
    repo.initialize()
    calls_before_transaction = repo.connect_calls

    with repo.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        assert repo.connect_calls - calls_before_transaction == 1

    assert repo.connect_calls - calls_before_transaction == 1
