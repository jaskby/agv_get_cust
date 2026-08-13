import sqlite3

import pytest

from lead_agent.models import Company
from lead_agent.repository import LeadRepository


LEGACY_COMPANIES_DDL = """
CREATE TABLE companies (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, normalized_name TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT '', canonical_url TEXT NOT NULL DEFAULT '',
    province TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '', public_phone TEXT NOT NULL DEFAULT '',
    public_email TEXT NOT NULL DEFAULT '', contact_form_url TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '', score INTEGER NOT NULL DEFAULT 0,
    score_breakdown_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '', first_seen_at TEXT NOT NULL,
    last_crawled_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""


def test_legacy_do_not_contact_becomes_blocked_without_losing_company(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE companies (
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, normalized_name TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT '', canonical_url TEXT NOT NULL DEFAULT '',
                province TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', region TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '', public_phone TEXT NOT NULL DEFAULT '',
                public_email TEXT NOT NULL DEFAULT '', contact_form_url TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '', score INTEGER NOT NULL DEFAULT 0,
                score_breakdown_json TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '', first_seen_at TEXT NOT NULL,
                last_crawled_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            INSERT INTO companies VALUES (
                1, '旧客户', '旧客户', 'old.example', 'https://old.example/', '', '', '', '',
                '021-12345678', '', '', '', 50, '{}', 'do_not_contact', '',
                '2025-01-01T00:00:00+00:00', '2025-01-01T00:00:00+00:00', '2025-01-01T00:00:00+00:00'
            );
            """
        )
    repo = LeadRepository(db_path)
    repo.initialize()
    row = repo.get_company(1)
    assert row["sales_stage"] == "deferred"
    assert row["contact_blocked"] == 1
    repo.initialize()
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 1


def test_sales_enums_have_exact_values():
    from lead_agent.models import SalesStage, UserRole

    assert [role.value for role in UserRole] == ["admin", "sales"]
    assert [stage.value for stage in SalesStage] == [
        "pending",
        "contacted",
        "interested",
        "quoting",
        "won",
        "deferred",
        "invalid",
    ]


def test_all_legacy_statuses_map_exactly(tmp_path):
    db_path = tmp_path / "legacy-statuses.sqlite3"
    statuses = [
        "contacted",
        "partnering",
        "deferred",
        "do_not_contact",
        "invalid",
        "pending_review",
        "qualified",
        "unknown",
    ]
    with sqlite3.connect(db_path) as db:
        db.executescript(LEGACY_COMPANIES_DDL)
        db.executemany(
            """INSERT INTO companies (
                id, name, normalized_name, status, first_seen_at, last_crawled_at, updated_at
            ) VALUES (?, ?, ?, ?, '2025-01-01', '2025-01-01', '2025-01-01')""",
            [(index, status, status, status) for index, status in enumerate(statuses, start=1)],
        )

    LeadRepository(db_path).initialize()

    with sqlite3.connect(db_path) as db:
        actual = {
            row[0]: (row[1], row[2])
            for row in db.execute("SELECT status, sales_stage, contact_blocked FROM companies")
        }
    assert actual == {
        "contacted": ("contacted", 0),
        "partnering": ("interested", 0),
        "deferred": ("deferred", 0),
        "do_not_contact": ("deferred", 1),
        "invalid": ("invalid", 0),
        "pending_review": ("pending", 0),
        "qualified": ("pending", 0),
        "unknown": ("pending", 0),
    }


def test_current_database_gets_versioned_schema_and_legal_sales_stage_default(tmp_path):
    db_path = tmp_path / "current.sqlite3"
    repo = LeadRepository(db_path)
    repo.initialize()
    company_id = repo.upsert_company(Company(name="新客户"))

    with sqlite3.connect(db_path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {
            "schema_migrations",
            "users",
            "search_history",
            "crawl_sources",
            "crawl_failures",
            "login_attempts",
            "duplicate_candidates",
        } <= tables
        company_columns = {row[1] for row in db.execute("PRAGMA table_info(companies)")}
        assert {
            "verification_status",
            "sales_stage",
            "assigned_user_id",
            "last_contact_at",
            "next_action_at",
            "contact_blocked",
            "duplicate_of_id",
        } <= company_columns
        activity_columns = {row[1] for row in db.execute("PRAGMA table_info(activities)")}
        assert {"user_id", "stage_from", "stage_to"} <= activity_columns
        crawl_run_columns = {row[1] for row in db.execute("PRAGMA table_info(crawl_runs)")}
        assert "requested_by_user_id" in crawl_run_columns
        assert db.execute("SELECT sales_stage FROM companies WHERE id = ?", (company_id,)).fetchone()[0] == "pending"


def test_migration_skips_alters_for_absent_optional_legacy_tables():
    from lead_agent.migrations import apply_migrations

    with sqlite3.connect(":memory:") as db:
        db.executescript(LEGACY_COMPANIES_DDL)
        apply_migrations(db)
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert "sales_stage" in {row[1] for row in db.execute("PRAGMA table_info(companies)")}


def test_version_record_does_not_mask_a_partially_failed_migration():
    from lead_agent.migrations import apply_migrations

    with sqlite3.connect(":memory:") as db:
        db.executescript(
            LEGACY_COMPANIES_DDL
            + """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TRIGGER reject_migration_version
            BEFORE INSERT ON schema_migrations
            BEGIN
                SELECT RAISE(ABORT, 'stop version record');
            END;
            """
        )

        with pytest.raises(sqlite3.IntegrityError, match="stop version record"):
            apply_migrations(db)

        assert "sales_stage" not in {row[1] for row in db.execute("PRAGMA table_info(companies)")}
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='users'").fetchone()[0] == 0


def test_unversioned_partial_schema_can_resume_idempotently():
    from lead_agent.migrations import apply_migrations

    with sqlite3.connect(":memory:") as db:
        db.executescript(
            LEGACY_COMPANIES_DDL
            + """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )

        apply_migrations(db)

        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert "sales_stage" in {row[1] for row in db.execute("PRAGMA table_info(companies)")}
