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

MALFORMED_NONEMPTY_TABLES = {
    "users": (
        """CREATE TABLE users (
            id INTEGER PRIMARY KEY, username TEXT
        )""",
        "INSERT INTO users VALUES (1, 'legacy')",
    ),
    "search_history": (
        """CREATE TABLE search_history (
            id INTEGER PRIMARY KEY, user_id INTEGER, raw_query TEXT NOT NULL,
            filters_json TEXT NOT NULL, unknown_text TEXT NOT NULL,
            result_count INTEGER NOT NULL, created_at TEXT NOT NULL
        )""",
        """INSERT INTO search_history VALUES (
            1, NULL, 'legacy query', '{}', '', 1, '2025-01-01'
        )""",
    ),
    "crawl_sources": (
        """CREATE TABLE crawl_sources (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL,
            source_type TEXT NOT NULL, enabled INTEGER NOT NULL,
            created_by_user_id INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""",
        """INSERT INTO crawl_sources VALUES (
            1, 'legacy source', 'https://example.com/', 'company_url', 1,
            NULL, '2025-01-01', '2025-01-01'
        )""",
    ),
    "crawl_failures": (
        """CREATE TABLE crawl_failures (
            id INTEGER PRIMARY KEY, crawl_run_id INTEGER NOT NULL, source_id INTEGER,
            url TEXT NOT NULL, error TEXT NOT NULL, created_at TEXT NOT NULL
        )""",
        """INSERT INTO crawl_failures VALUES (
            1, 99, NULL, 'https://example.com/', 'legacy error', '2025-01-01'
        )""",
    ),
    "login_attempts": (
        """CREATE TABLE login_attempts (
            id INTEGER PRIMARY KEY, username TEXT NOT NULL, client_ip TEXT NOT NULL,
            succeeded INTEGER NOT NULL, attempted_at TEXT NOT NULL
        )""",
        """INSERT INTO login_attempts VALUES (
            1, 'legacy', '203.0.113.1', 0, '2025-01-01'
        )""",
    ),
    "auth_sessions": (
        """CREATE TABLE auth_sessions (
            id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL, user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT
        )""",
        """INSERT INTO auth_sessions VALUES (
            1, 'legacy-token', 99, '2025-01-01', '2025-01-02', NULL
        )""",
    ),
    "duplicate_candidates": (
        """CREATE TABLE duplicate_candidates (
            id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL,
            candidate_company_id INTEGER NOT NULL, reason TEXT NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(company_id, candidate_company_id)
        )""",
        """INSERT INTO duplicate_candidates VALUES (
            1, 2, 1, 'legacy candidate', 'open', '2025-01-01', '2025-01-01'
        )""",
    ),
}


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
            "auth_sessions",
            "duplicate_candidates",
        } <= tables
        assert {
            "id",
            "token_hash",
            "user_id",
            "created_at",
            "expires_at",
            "revoked_at",
        } == {row[1] for row in db.execute("PRAGMA table_info(auth_sessions)")}
        assert {
            (row[3], row[2], row[4], row[6])
            for row in db.execute("PRAGMA foreign_key_list(auth_sessions)")
        } == {("user_id", "users", "id", "CASCADE")}
        unique_auth_session_keys = {
            tuple(
                column[2]
                for column in db.execute(f"PRAGMA index_info({index[1]})")
            )
            for index in db.execute("PRAGMA index_list(auth_sessions)")
            if index[2]
        }
        assert ("token_hash",) in unique_auth_session_keys
        auth_session_indexes = {
            row[1] for row in db.execute("PRAGMA index_list(auth_sessions)")
        }
        assert "idx_auth_sessions_user_state" in auth_session_indexes
        assert "idx_auth_sessions_expiry" in auth_session_indexes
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
                id INTEGER PRIMARY KEY,
                username TEXT
            );
            """
        )

        apply_migrations(db)

        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert "sales_stage" in {row[1] for row in db.execute("PRAGMA table_info(companies)")}
        assert {
            "id",
            "username",
            "display_name",
            "password_hash",
            "role",
            "enabled",
            "must_change_password",
            "created_at",
            "updated_at",
        } == {row[1] for row in db.execute("PRAGMA table_info(users)")}


@pytest.mark.parametrize("table_name", MALFORMED_NONEMPTY_TABLES)
def test_nonempty_incomplete_migration_table_is_preserved_and_version_is_not_written(
    tmp_path, table_name
):
    table_ddl, insert_sql = MALFORMED_NONEMPTY_TABLES[table_name]
    db_path = tmp_path / f"malformed-{table_name}.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute(table_ddl)
        db.execute(insert_sql)
        original_schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()[0]

    with pytest.raises(sqlite3.OperationalError, match=table_name):
        LeadRepository(db_path).initialize()

    with sqlite3.connect(db_path) as db:
        assert db.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0] == 1
        assert db.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()[0] == original_schema
        migration_table_exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
        ).fetchone()
        assert migration_table_exists is None or db.execute(
            "SELECT COUNT(*) FROM schema_migrations"
        ).fetchone()[0] == 0


def test_existing_sales_stage_and_complete_migration_table_data_are_preserved(tmp_path):
    db_path = tmp_path / "existing-sales-stage.sqlite3"
    repo = LeadRepository(db_path)
    company_id = repo.upsert_company(Company(name="人工阶段客户"))
    with sqlite3.connect(db_path) as db:
        db.execute(
            """INSERT INTO users(
                username, display_name, password_hash, role, enabled, must_change_password
            ) VALUES ('existing-sales', '现有销售', 'hash', 'sales', 1, 0)"""
        )
        db.execute(
            "UPDATE companies SET status = 'pending_review', sales_stage = 'won' WHERE id = ?",
            (company_id,),
        )
        db.execute("DELETE FROM schema_migrations")

    repo.initialize()

    with sqlite3.connect(db_path) as db:
        assert db.execute(
            "SELECT sales_stage FROM companies WHERE id = ?", (company_id,)
        ).fetchone()[0] == "won"
        assert db.execute(
            "SELECT display_name FROM users WHERE username = 'existing-sales'"
        ).fetchone()[0] == "现有销售"
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]


def test_recorded_version_rebuilds_empty_incomplete_migration_table(tmp_path):
    db_path = tmp_path / "versioned-empty-users.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO schema_migrations(version) VALUES (1);
            CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);
            """
        )

    LeadRepository(db_path).initialize()

    with sqlite3.connect(db_path) as db:
        assert {
            "id",
            "username",
            "display_name",
            "password_hash",
            "role",
            "enabled",
            "must_change_password",
            "created_at",
            "updated_at",
        } == {row[1] for row in db.execute("PRAGMA table_info(users)")}
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]


def test_recorded_version_one_creates_missing_auth_sessions_without_new_version(tmp_path):
    db_path = tmp_path / "versioned-missing-auth-sessions.sqlite3"
    repo = LeadRepository(db_path)
    repo.initialize()
    with sqlite3.connect(db_path) as db:
        db.execute("DROP TABLE auth_sessions")
        assert db.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall() == [(1,)]

    repo.initialize()

    with sqlite3.connect(db_path) as db:
        assert {
            "id", "token_hash", "user_id", "created_at", "expires_at", "revoked_at"
        } == {row[1] for row in db.execute("PRAGMA table_info(auth_sessions)")}
        assert db.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall() == [(1,)]


def test_recorded_version_preserves_nonempty_incomplete_table_and_version(tmp_path):
    db_path = tmp_path / "versioned-nonempty-users.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO schema_migrations(version) VALUES (1);
            CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);
            INSERT INTO users VALUES (1, 'legacy');
            """
        )

    with pytest.raises(sqlite3.OperationalError, match="users"):
        LeadRepository(db_path).initialize()

    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT * FROM users").fetchall() == [(1, "legacy")]
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]


def test_recorded_version_preserves_complete_tables_and_manual_sales_stage(tmp_path):
    db_path = tmp_path / "versioned-complete.sqlite3"
    repo = LeadRepository(db_path)
    company_id = repo.upsert_company(Company(name="已版本化客户"))
    with sqlite3.connect(db_path) as db:
        db.execute(
            """INSERT INTO users(
                username, display_name, password_hash, role, enabled, must_change_password
            ) VALUES ('versioned-sales', '已版本化销售', 'hash', 'sales', 1, 0)"""
        )
        db.execute(
            "UPDATE companies SET status = 'pending_review', sales_stage = 'won' WHERE id = ?",
            (company_id,),
        )

    repo.initialize()

    with sqlite3.connect(db_path) as db:
        assert db.execute(
            "SELECT display_name FROM users WHERE username = 'versioned-sales'"
        ).fetchone()[0] == "已版本化销售"
        assert db.execute(
            "SELECT sales_stage FROM companies WHERE id = ?", (company_id,)
        ).fetchone()[0] == "won"
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
