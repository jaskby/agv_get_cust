from __future__ import annotations

import sqlite3


MIGRATION_VERSION = 1


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in db.execute(f"PRAGMA table_info({table})")}


def _add_column(db: sqlite3.Connection, table: str, ddl: str) -> None:
    name = ddl.split()[0]
    if name not in _columns(db, table):
        db.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")


def _table_exists(db: sqlite3.Connection, table: str) -> bool:
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone() is not None


def apply_migrations(db: sqlite3.Connection) -> None:
    """Apply database migrations atomically on the caller's connection."""
    db.execute("SAVEPOINT lead_agent_schema_migration")
    try:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        if db.execute(
            "SELECT 1 FROM schema_migrations WHERE version = ?",
            (MIGRATION_VERSION,),
        ).fetchone():
            db.execute("RELEASE SAVEPOINT lead_agent_schema_migration")
            return

        _apply_version_one(db)
        db.execute(
            "INSERT INTO schema_migrations(version) VALUES (?)",
            (MIGRATION_VERSION,),
        )
    except Exception:
        db.execute("ROLLBACK TO SAVEPOINT lead_agent_schema_migration")
        db.execute("RELEASE SAVEPOINT lead_agent_schema_migration")
        raise
    else:
        db.execute("RELEASE SAVEPOINT lead_agent_schema_migration")


def _apply_version_one(db: sqlite3.Connection) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('admin', 'sales')),
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            must_change_password INTEGER NOT NULL DEFAULT 1
                CHECK (must_change_password IN (0, 1)),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            raw_query TEXT NOT NULL,
            filters_json TEXT NOT NULL DEFAULT '{}',
            unknown_text TEXT NOT NULL DEFAULT '',
            result_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS crawl_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            source_type TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
            created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS crawl_failures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
            source_id INTEGER REFERENCES crawl_sources(id) ON DELETE SET NULL,
            url TEXT NOT NULL,
            error TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            client_ip TEXT NOT NULL,
            succeeded INTEGER NOT NULL DEFAULT 0 CHECK (succeeded IN (0, 1)),
            attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS duplicate_candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            candidate_company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'merged', 'dismissed')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (company_id < candidate_company_id)
        )
        """
    )

    if _table_exists(db, "activities"):
        _add_column(db, "activities", "user_id INTEGER REFERENCES users(id)")
        _add_column(db, "activities", "stage_from TEXT")
        _add_column(db, "activities", "stage_to TEXT")

    if _table_exists(db, "companies"):
        _add_column(
            db,
            "companies",
            "verification_status TEXT NOT NULL DEFAULT 'unverified'",
        )
        _add_column(
            db,
            "companies",
            "sales_stage TEXT NOT NULL DEFAULT 'pending'",
        )
        _add_column(
            db,
            "companies",
            "assigned_user_id INTEGER REFERENCES users(id)",
        )
        _add_column(db, "companies", "last_contact_at TEXT")
        _add_column(db, "companies", "next_action_at TEXT")
        _add_column(
            db,
            "companies",
            "contact_blocked INTEGER NOT NULL DEFAULT 0 CHECK (contact_blocked IN (0, 1))",
        )
        _add_column(
            db,
            "companies",
            "duplicate_of_id INTEGER REFERENCES companies(id)",
        )
        db.execute(
            """
            UPDATE companies SET sales_stage = CASE status
              WHEN 'contacted' THEN 'contacted'
              WHEN 'partnering' THEN 'interested'
              WHEN 'deferred' THEN 'deferred'
              WHEN 'do_not_contact' THEN 'deferred'
              WHEN 'invalid' THEN 'invalid'
              ELSE 'pending'
            END
            """
        )
        db.execute(
            "UPDATE companies SET contact_blocked = 1 WHERE status = 'do_not_contact'"
        )

    if _table_exists(db, "crawl_runs"):
        _add_column(
            db,
            "crawl_runs",
            "requested_by_user_id INTEGER REFERENCES users(id)",
        )

    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_search_history_user_created ON search_history(user_id, created_at DESC)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_crawl_sources_enabled ON crawl_sources(enabled, created_at)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_crawl_failures_run ON crawl_failures(crawl_run_id, created_at)"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_login_attempts_identity_time ON login_attempts(username, client_ip, attempted_at)"
    )
    db.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_duplicate_candidates_company_pair
        ON duplicate_candidates(company_id, candidate_company_id)"""
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS idx_duplicate_candidates_status ON duplicate_candidates(status, created_at)"
    )

    if _table_exists(db, "companies"):
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_companies_sales_queue ON companies(contact_blocked, sales_stage, next_action_at)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_companies_assigned_user ON companies(assigned_user_id, sales_stage)"
        )
