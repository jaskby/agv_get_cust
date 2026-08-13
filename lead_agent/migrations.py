from __future__ import annotations

import re
import sqlite3


MIGRATION_VERSION = 1

_MIGRATION_TABLE_DDLS = {
    "users": """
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
    """,
    "search_history": """
        CREATE TABLE IF NOT EXISTS search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            raw_query TEXT NOT NULL,
            filters_json TEXT NOT NULL DEFAULT '{}',
            unknown_text TEXT NOT NULL DEFAULT '',
            result_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "crawl_sources": """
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
    """,
    "crawl_failures": """
        CREATE TABLE IF NOT EXISTS crawl_failures (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            crawl_run_id INTEGER NOT NULL REFERENCES crawl_runs(id) ON DELETE CASCADE,
            source_id INTEGER REFERENCES crawl_sources(id) ON DELETE SET NULL,
            url TEXT NOT NULL,
            error TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "login_attempts": """
        CREATE TABLE IF NOT EXISTS login_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            client_ip TEXT NOT NULL,
            succeeded INTEGER NOT NULL DEFAULT 0 CHECK (succeeded IN (0, 1)),
            attempted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "auth_sessions": """
        CREATE TABLE IF NOT EXISTS auth_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT NOT NULL UNIQUE,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            revoked_at TEXT
        )
    """,
    "duplicate_candidates": """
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
    """,
}

_REQUIRED_COLUMNS = {
    "users": {
        "id", "username", "display_name", "password_hash", "role", "enabled",
        "must_change_password", "created_at", "updated_at",
    },
    "search_history": {
        "id", "user_id", "raw_query", "filters_json", "unknown_text", "result_count",
        "created_at",
    },
    "crawl_sources": {
        "id", "name", "url", "source_type", "enabled", "created_by_user_id",
        "created_at", "updated_at",
    },
    "crawl_failures": {
        "id", "crawl_run_id", "source_id", "url", "error", "created_at",
    },
    "login_attempts": {
        "id", "username", "client_ip", "succeeded", "attempted_at",
    },
    "auth_sessions": {
        "id", "token_hash", "user_id", "created_at", "expires_at", "revoked_at",
    },
    "duplicate_candidates": {
        "id", "company_id", "candidate_company_id", "reason", "status", "created_at",
        "updated_at",
    },
}

_REQUIRED_CHECKS = {
    "users": {
        "check(rolein('admin','sales'))",
        "check(enabledin(0,1))",
        "check(must_change_passwordin(0,1))",
    },
    "crawl_sources": {"check(enabledin(0,1))"},
    "login_attempts": {"check(succeededin(0,1))"},
    "duplicate_candidates": {
        "check(statusin('open','merged','dismissed'))",
        "check(company_id<candidate_company_id)",
    },
}

_REQUIRED_FOREIGN_KEYS = {
    "search_history": {("user_id", "users", "id", "SET NULL")},
    "crawl_sources": {("created_by_user_id", "users", "id", "SET NULL")},
    "crawl_failures": {
        ("crawl_run_id", "crawl_runs", "id", "CASCADE"),
        ("source_id", "crawl_sources", "id", "SET NULL"),
    },
    "auth_sessions": {("user_id", "users", "id", "CASCADE")},
    "duplicate_candidates": {
        ("company_id", "companies", "id", "CASCADE"),
        ("candidate_company_id", "companies", "id", "CASCADE"),
    },
}

_REQUIRED_UNIQUE_KEYS = {
    "users": {("username",)},
    "auth_sessions": {("token_hash",)},
    "duplicate_candidates": {("company_id", "candidate_company_id")},
}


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


def _schema_sql(db: sqlite3.Connection, table: str) -> str:
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return str(row[0] or "") if row else ""


def _foreign_keys(db: sqlite3.Connection, table: str) -> set[tuple[str, str, str, str]]:
    return {
        (str(row[3]), str(row[2]), str(row[4]), str(row[6]).upper())
        for row in db.execute(f"PRAGMA foreign_key_list({table})")
    }


def _unique_keys(db: sqlite3.Connection, table: str) -> set[tuple[str, ...]]:
    keys = set()
    for row in db.execute(f"PRAGMA index_list({table})"):
        if int(row[2]) == 1:
            keys.add(
                tuple(
                    str(column[2])
                    for column in db.execute(f"PRAGMA index_info({row[1]})")
                )
            )
    return keys


def _migration_table_errors(db: sqlite3.Connection, table: str) -> list[str]:
    errors = []
    missing_columns = _REQUIRED_COLUMNS[table] - _columns(db, table)
    if missing_columns:
        errors.append(f"missing columns: {', '.join(sorted(missing_columns))}")

    compact_sql = re.sub(r'[\s"`\[\]]+', "", _schema_sql(db, table).lower())
    missing_checks = {
        check for check in _REQUIRED_CHECKS.get(table, set()) if check not in compact_sql
    }
    if missing_checks:
        errors.append("missing required CHECK constraints")

    missing_foreign_keys = _REQUIRED_FOREIGN_KEYS.get(table, set()) - _foreign_keys(db, table)
    if missing_foreign_keys:
        errors.append("missing required foreign keys")

    missing_unique_keys = _REQUIRED_UNIQUE_KEYS.get(table, set()) - _unique_keys(db, table)
    if missing_unique_keys:
        errors.append("missing required unique keys")

    id_info = next((row for row in db.execute(f"PRAGMA table_info({table})") if row[1] == "id"), None)
    if id_info is None or int(id_info[5]) != 1:
        errors.append("id is not the primary key")
    return errors


def _prepare_migration_tables(db: sqlite3.Connection) -> None:
    empty_incomplete_tables = []
    for table in _MIGRATION_TABLE_DDLS:
        if not _table_exists(db, table):
            continue
        errors = _migration_table_errors(db, table)
        if not errors:
            continue
        if db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            raise sqlite3.OperationalError(
                f"migration-owned table {table} has incompatible schema: {'; '.join(errors)}"
            )
        empty_incomplete_tables.append(table)

    for table in reversed(tuple(_MIGRATION_TABLE_DDLS)):
        if table in empty_incomplete_tables:
            db.execute(f"DROP TABLE {table}")

    for ddl in _MIGRATION_TABLE_DDLS.values():
        db.execute(ddl)
    db.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_duplicate_candidates_company_pair
        ON duplicate_candidates(company_id, candidate_company_id)"""
    )
    db.execute(
        """CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_state
        ON auth_sessions(user_id, revoked_at, expires_at)"""
    )
    db.execute(
        """CREATE INDEX IF NOT EXISTS idx_auth_sessions_expiry
        ON auth_sessions(expires_at, revoked_at)"""
    )


def _validate_migration_tables(db: sqlite3.Connection) -> None:
    for table in _MIGRATION_TABLE_DDLS:
        errors = _migration_table_errors(db, table)
        if errors:
            raise sqlite3.OperationalError(
                f"migration-owned table {table} has incompatible schema: {'; '.join(errors)}"
            )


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
            _prepare_migration_tables(db)
            _validate_migration_tables(db)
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
    _prepare_migration_tables(db)

    if _table_exists(db, "activities"):
        _add_column(db, "activities", "user_id INTEGER REFERENCES users(id)")
        _add_column(db, "activities", "stage_from TEXT")
        _add_column(db, "activities", "stage_to TEXT")

    if _table_exists(db, "companies"):
        sales_stage_added = "sales_stage" not in _columns(db, "companies")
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
        if sales_stage_added:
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
        "CREATE INDEX IF NOT EXISTS idx_duplicate_candidates_status ON duplicate_candidates(status, created_at)"
    )

    if _table_exists(db, "companies"):
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_companies_sales_queue ON companies(contact_blocked, sales_stage, next_action_at)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_companies_assigned_user ON companies(assigned_user_id, sales_stage)"
        )

    _validate_migration_tables(db)
