from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .migrations import apply_migrations
from .models import Activity, Company, Evidence, dataclass_dict, utc_now


class ActiveCrawlRunError(RuntimeError):
    """Raised when persistence already contains an active crawl run."""


class UserConflictError(ValueError):
    """Raised when a username or display name is already assigned."""


class LeadRepository:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_connection(self, db: sqlite3.Connection) -> None:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS companies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                domain TEXT NOT NULL DEFAULT '',
                canonical_url TEXT NOT NULL DEFAULT '',
                province TEXT NOT NULL DEFAULT '',
                city TEXT NOT NULL DEFAULT '',
                region TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                public_phone TEXT NOT NULL DEFAULT '',
                public_email TEXT NOT NULL DEFAULT '',
                contact_form_url TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                score INTEGER NOT NULL DEFAULT 0,
                score_breakdown_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending_review',
                notes TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_crawled_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_companies_domain
                ON companies(domain) WHERE domain <> '';
            CREATE INDEX IF NOT EXISTS idx_companies_name_address
                ON companies(normalized_name, address);
            CREATE INDEX IF NOT EXISTS idx_companies_filter
                ON companies(score, status, region);

            CREATE TABLE IF NOT EXISTS company_tags (
                company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
                tag TEXT NOT NULL,
                PRIMARY KEY(company_id, tag)
            );
            CREATE TABLE IF NOT EXISTS evidences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
                page_url TEXT NOT NULL,
                page_title TEXT NOT NULL DEFAULT '',
                evidence_type TEXT NOT NULL DEFAULT 'business',
                matched_terms_json TEXT NOT NULL DEFAULT '[]',
                excerpt TEXT NOT NULL DEFAULT '',
                collected_at TEXT NOT NULL,
                UNIQUE(company_id, page_url, evidence_type)
            );
            CREATE TABLE IF NOT EXISTS activities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
                activity_type TEXT NOT NULL,
                result TEXT NOT NULL DEFAULT '',
                activity_at TEXT NOT NULL,
                next_action_at TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS crawl_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                pages_seen INTEGER NOT NULL DEFAULT 0,
                pages_saved INTEGER NOT NULL DEFAULT 0,
                pages_skipped INTEGER NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT ''
            );
            """
        )
        apply_migrations(db)

    def initialize(self) -> None:
        with self._connect() as db:
            self._initialize_connection(db)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield one explicitly managed connection for an atomic write."""
        db = self._connect()
        try:
            self._initialize_connection(db)
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def insert_activity_in_transaction(
        self,
        db: sqlite3.Connection,
        activity_values: Mapping[str, Any],
    ) -> int:
        """Insert an activity on the caller's transaction without committing."""
        cursor = db.execute(
            """INSERT INTO activities(
                company_id, activity_type, result, activity_at, next_action_at,
                notes, user_id, stage_from, stage_to
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                activity_values["company_id"],
                activity_values["activity_type"],
                activity_values.get("result", ""),
                activity_values["activity_at"],
                activity_values.get("next_action_at", ""),
                activity_values.get("notes", ""),
                activity_values.get("user_id"),
                activity_values.get("stage_from"),
                activity_values.get("stage_to"),
            ),
        )
        return int(cursor.lastrowid)

    def list_due_followups(
        self,
        user_id: int,
        before: str,
        not_before: str | None = None,
    ) -> list[dict[str, Any]]:
        self.initialize()
        clauses = [
            "assigned_user_id = ?",
            "contact_blocked = 0",
            "sales_stage <> 'invalid'",
            "next_action_at IS NOT NULL",
            "next_action_at <> ''",
            "julianday(next_action_at) IS NOT NULL",
            "julianday(next_action_at) <= julianday(?)",
        ]
        params: list[Any] = [user_id, before]
        if not_before is not None:
            clauses.append("julianday(next_action_at) >= julianday(?)")
            params.append(not_before)
        with self._connect() as db:
            rows = db.execute(
                f"""SELECT * FROM companies
                WHERE {' AND '.join(clauses)}
                ORDER BY julianday(next_action_at) ASC, id ASC""",
                params,
            ).fetchall()
            return [dict(row) for row in rows]

    def upsert_company(self, company: Company) -> int:
        self.initialize()
        normalized_name = company.normalized_name or _normalize_name(company.name)
        domain = company.domain or _domain(company.canonical_url)
        with self._connect() as db:
            row = None
            if domain:
                row = db.execute("SELECT * FROM companies WHERE domain = ?", (domain,)).fetchone()
            if row is None and not domain and company.address:
                row = db.execute(
                    "SELECT * FROM companies WHERE normalized_name = ? AND address = ?",
                    (normalized_name, company.address),
                ).fetchone()
            values = dataclass_dict(company)
            values.update(normalized_name=normalized_name, domain=domain, score_breakdown_json=json.dumps(company.score_breakdown, ensure_ascii=False))
            if row is None:
                candidate_ids = [
                    int(candidate["id"])
                    for candidate in db.execute(
                        "SELECT id FROM companies WHERE normalized_name = ? ORDER BY id",
                        (normalized_name,),
                    )
                ]
                columns = ["name", "normalized_name", "domain", "canonical_url", "province", "city", "region", "description", "public_phone", "public_email", "contact_form_url", "address", "score", "score_breakdown_json", "first_seen_at", "last_crawled_at", "updated_at"]
                db.execute(
                    f"INSERT INTO companies ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                    tuple(values.get(column, "") for column in columns),
                )
                company_id = int(db.execute("SELECT last_insert_rowid()").fetchone()[0])
                db.executemany(
                    """INSERT OR IGNORE INTO duplicate_candidates(
                        company_id, candidate_company_id, reason, status
                    ) VALUES (?, ?, 'same_normalized_name', 'open')""",
                    [tuple(sorted((candidate_id, company_id))) for candidate_id in candidate_ids],
                )
                return company_id

            company_id = int(row["id"])
            harvested_columns = (
                "name", "normalized_name", "domain", "canonical_url", "province", "city",
                "region", "description", "public_phone", "public_email", "contact_form_url",
                "address", "score", "last_crawled_at",
            )
            merged = {
                key: (values[key] if values.get(key) not in (None, "", 0, {}) else row[key])
                for key in harvested_columns
            }
            if row["province"] or row["city"]:
                for location_field in ("province", "city", "region"):
                    merged[location_field] = row[location_field]
            merged["updated_at"] = utc_now()
            merged["score_breakdown_json"] = values["score_breakdown_json"] if company.score_breakdown else row["score_breakdown_json"]
            db.execute(
                """UPDATE companies SET name=:name, normalized_name=:normalized_name, domain=:domain,
                canonical_url=:canonical_url, province=:province, city=:city, region=:region,
                description=:description, public_phone=:public_phone, public_email=:public_email,
                contact_form_url=:contact_form_url, address=:address, score=:score,
                score_breakdown_json=:score_breakdown_json,
                last_crawled_at=:last_crawled_at, updated_at=:updated_at WHERE id=:id""",
                {**merged, "id": company_id},
            )
            return company_id

    def add_tags(self, company_id: int, tags: set[str]) -> None:
        with self._connect() as db:
            db.executemany("INSERT OR IGNORE INTO company_tags(company_id, tag) VALUES (?, ?)", [(company_id, tag) for tag in sorted(tags)])

    def get_tags(self, company_id: int) -> list[str]:
        with self._connect() as db:
            return [row[0] for row in db.execute("SELECT tag FROM company_tags WHERE company_id=? ORDER BY tag", (company_id,))]

    def get_tags_for_companies(
        self,
        company_ids: Iterable[int],
    ) -> dict[int, list[str]]:
        ids = _company_ids(company_ids)
        tags_by_company = {company_id: [] for company_id in ids}
        if not ids:
            return tags_by_company
        with self._connect() as db:
            rows = db.execute(
                f"""SELECT company_id, tag FROM company_tags
                WHERE company_id IN ({','.join('?' for _ in ids)})
                ORDER BY company_id, tag""",
                ids,
            ).fetchall()
        for row in rows:
            tags_by_company[int(row["company_id"])].append(str(row["tag"]))
        return tags_by_company

    def add_evidence(self, evidence: Evidence) -> None:
        with self._connect() as db:
            db.execute(
                """INSERT INTO evidences(company_id,page_url,page_title,evidence_type,matched_terms_json,excerpt,collected_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(company_id,page_url,evidence_type) DO UPDATE SET
                page_title=excluded.page_title, matched_terms_json=excluded.matched_terms_json,
                excerpt=excluded.excerpt, collected_at=excluded.collected_at""",
                (int(evidence.company_key), evidence.page_url, evidence.page_title, evidence.evidence_type, json.dumps(evidence.matched_terms, ensure_ascii=False), evidence.excerpt, evidence.collected_at),
            )

    def list_evidence(self, company_id: int) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM evidences WHERE company_id=? ORDER BY collected_at DESC", (company_id,)).fetchall()
            return [dict(row) for row in rows]

    def list_evidence_for_companies(
        self,
        company_ids: Iterable[int],
    ) -> dict[int, list[dict[str, Any]]]:
        ids = _company_ids(company_ids)
        evidence_by_company = {company_id: [] for company_id in ids}
        if not ids:
            return evidence_by_company
        with self._connect() as db:
            rows = db.execute(
                f"""SELECT * FROM evidences
                WHERE company_id IN ({','.join('?' for _ in ids)})
                ORDER BY company_id, collected_at DESC""",
                ids,
            ).fetchall()
        for row in rows:
            item = dict(row)
            evidence_by_company[int(item["company_id"])].append(item)
        return evidence_by_company

    def add_activity(self, activity: Activity) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO activities(company_id,activity_type,result,activity_at,next_action_at,notes) VALUES(?,?,?,?,?,?)", (int(activity.company_key), activity.activity_type, activity.result, activity.activity_at, activity.next_action_at, activity.notes))

    def list_activities(self, company_id: int) -> list[dict[str, Any]]:
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT activities.*,
                    users.display_name AS operator_display_name
                    FROM activities
                    LEFT JOIN users ON users.id = activities.user_id
                    WHERE activities.company_id = ?
                    ORDER BY activities.activity_at DESC, activities.id DESC""",
                    (company_id,),
                ).fetchall()
            ]

    def get_company(self, company_id: int) -> dict[str, Any]:
        self.initialize()
        with self._connect() as db:
            row = db.execute("SELECT * FROM companies WHERE id=?", (company_id,)).fetchone()
            if row is None:
                raise KeyError(company_id)
            result = dict(row)
            result["score_breakdown"] = json.loads(result.pop("score_breakdown_json") or "{}")
            result["tags"] = self.get_tags(company_id)
            return result

    def list_companies(self, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        self.initialize()
        filters = filters or {}
        clauses, params = [], []
        if filters.get("min_score") is not None:
            clauses.append("score >= ?"); params.append(int(filters["min_score"]))
        if filters.get("status"):
            clauses.append("status = ?"); params.append(filters["status"])
        if filters.get("region"):
            clauses.append("region = ?"); params.append(filters["region"])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self._connect() as db:
            return [dict(row) for row in db.execute(f"SELECT * FROM companies{where} ORDER BY score DESC, updated_at DESC", params).fetchall()]

    def update_status(self, company_id: int, status: str) -> None:
        with self._connect() as db:
            db.execute(
                """UPDATE companies SET
                    status = :status,
                    sales_stage = CASE :status
                        WHEN 'contacted' THEN 'contacted'
                        WHEN 'partnering' THEN 'interested'
                        WHEN 'deferred' THEN 'deferred'
                        WHEN 'do_not_contact' THEN 'deferred'
                        WHEN 'invalid' THEN 'invalid'
                        ELSE 'pending'
                    END,
                    contact_blocked = CASE
                        WHEN :status = 'do_not_contact' THEN 1
                        ELSE contact_blocked
                    END,
                    updated_at = :updated_at
                WHERE id = :company_id""",
                {"status": status, "updated_at": utc_now(), "company_id": company_id},
            )

    def update_notes(self, company_id: int, notes: str) -> None:
        with self._connect() as db:
            db.execute("UPDATE companies SET notes=?, updated_at=? WHERE id=?", (notes, utc_now(), company_id))

    def set_contact_blocked(self, company_id: int, blocked: bool) -> None:
        self.initialize()
        with self._connect() as db:
            db.execute(
                "UPDATE companies SET contact_blocked = ?, updated_at = ? WHERE id = ?",
                (int(blocked), utc_now(), company_id),
            )

    def record_search_history(
        self,
        user_id: int,
        raw_query: str,
        filters_json: str,
        unknown_text: str,
        result_count: int,
    ) -> int:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """INSERT INTO search_history(
                    user_id, raw_query, filters_json, unknown_text, result_count
                ) VALUES (?, ?, ?, ?, ?)""",
                (user_id, raw_query, filters_json, unknown_text, result_count),
            )
            return int(cursor.lastrowid)

    def list_search_history(
        self,
        user_id: int,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        self.initialize()
        safe_limit = max(1, min(500, int(limit)))
        with self._connect() as db:
            rows = db.execute(
                """SELECT * FROM search_history
                WHERE user_id = ?
                ORDER BY created_at DESC, id DESC
                LIMIT ?""",
                (user_id, safe_limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def create_user(
        self,
        username: str,
        display_name: str,
        password_hash: str,
        role: str,
        enabled: bool = True,
        must_change_password: bool = True,
    ) -> int:
        with self.transaction() as db:
            if role == "sales":
                self._assert_user_identity_available(db, username, display_name)
            cursor = db.execute(
                """INSERT INTO users(
                    username, display_name, password_hash, role, enabled,
                    must_change_password, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    username,
                    display_name,
                    password_hash,
                    role,
                    int(enabled),
                    int(must_change_password),
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def create_user_if_absent(
        self,
        username: str,
        display_name: str,
        password_hash: str,
        role: str,
        enabled: bool = True,
        must_change_password: bool = True,
    ) -> int:
        with self.transaction() as db:
            row = db.execute(
                "SELECT id FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if row is not None:
                return int(row["id"])
            if role == "sales":
                self._assert_user_identity_available(db, username, display_name)
            cursor = db.execute(
                """INSERT INTO users(
                    username, display_name, password_hash, role, enabled,
                    must_change_password, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    username,
                    display_name,
                    password_hash,
                    role,
                    int(enabled),
                    int(must_change_password),
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def _assert_user_identity_available(
        self,
        db: sqlite3.Connection,
        username: str,
        display_name: str,
    ) -> None:
        if db.execute(
            "SELECT 1 FROM users WHERE username = ? LIMIT 1",
            (username,),
        ).fetchone() is not None:
            raise UserConflictError("用户名已存在")
        if db.execute(
            "SELECT 1 FROM users WHERE display_name = ? LIMIT 1",
            (display_name,),
        ).fetchone() is not None:
            raise UserConflictError("显示名称已存在")

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as db:
            row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row is not None else None

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            return dict(row) if row is not None else None

    def get_user_by_display_name(self, display_name: str) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM users WHERE display_name = ?",
                (display_name,),
            ).fetchone()
            return dict(row) if row is not None else None

    def list_users(self) -> list[dict[str, Any]]:
        self.initialize()
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute("SELECT * FROM users ORDER BY username, id").fetchall()
            ]

    def set_user_enabled(self, user_id: int, enabled: bool) -> None:
        self.initialize()
        with self._connect() as db:
            db.execute(
                "UPDATE users SET enabled = ?, updated_at = ? WHERE id = ?",
                (int(enabled), utc_now(), user_id),
            )

    def set_password_hash(
        self,
        user_id: int,
        password_hash: str,
        must_change_password: bool = False,
    ) -> None:
        self.initialize()
        with self._connect() as db:
            db.execute(
                """UPDATE users
                SET password_hash = ?, must_change_password = ?, updated_at = ?
                WHERE id = ?""",
                (password_hash, int(must_change_password), utc_now(), user_id),
            )

    def reset_user_password(
        self,
        user_id: int,
        password_hash: str,
        revoked_at: datetime | str,
    ) -> None:
        revoked_at_text = _timestamp(revoked_at)
        with self.transaction() as db:
            cursor = db.execute(
                """UPDATE users SET
                    password_hash = ?, must_change_password = 1, updated_at = ?
                WHERE id = ?""",
                (password_hash, revoked_at_text, user_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(user_id)
            db.execute(
                """UPDATE auth_sessions SET revoked_at = ?
                WHERE user_id = ? AND revoked_at IS NULL""",
                (revoked_at_text, user_id),
            )

    def rotate_password_and_sessions(
        self,
        user_id: int,
        password_hash: str,
        must_change_password: bool,
        revoked_at: datetime | str,
        new_token_hash: str,
        created_at: datetime | str,
        expires_at: datetime | str,
    ) -> int:
        self.initialize()
        revoked_at_text = _timestamp(revoked_at)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            updated = db.execute(
                """UPDATE users
                SET password_hash = ?, must_change_password = ?, updated_at = ?
                WHERE id = ?""",
                (
                    password_hash,
                    int(must_change_password),
                    revoked_at_text,
                    user_id,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("用户不存在")
            db.execute(
                """UPDATE auth_sessions SET revoked_at = ?
                WHERE user_id = ? AND revoked_at IS NULL""",
                (revoked_at_text, user_id),
            )
            inserted = db.execute(
                """INSERT INTO auth_sessions(
                    token_hash, user_id, created_at, expires_at
                ) VALUES (?, ?, ?, ?)""",
                (
                    new_token_hash,
                    user_id,
                    _timestamp(created_at),
                    _timestamp(expires_at),
                ),
            )
            return int(inserted.lastrowid)

    def record_login_failure(
        self,
        username: str,
        client_ip: str,
        attempted_at: datetime | str,
    ) -> None:
        self.initialize()
        stored_username, stored_client_ip = _login_attempt_identity(username, client_ip)
        with self._connect() as db:
            db.execute(
                """INSERT INTO login_attempts(
                    username, client_ip, succeeded, attempted_at
                ) VALUES (?, ?, 0, ?)""",
                (stored_username, stored_client_ip, _timestamp(attempted_at)),
            )

    def reserve_login_failure(
        self,
        username: str,
        client_ip: str,
        attempted_at: datetime,
        window: timedelta = timedelta(minutes=15),
        limit: int = 5,
    ) -> bool:
        self.initialize()
        stored_username, stored_client_ip = _login_attempt_identity(username, client_ip)
        attempted_at_text = _timestamp(attempted_at)
        cutoff_text = _timestamp(attempted_at - window)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM login_attempts WHERE attempted_at < ?",
                (cutoff_text,),
            )
            count = int(
                db.execute(
                    """SELECT COUNT(*) FROM login_attempts
                    WHERE username = ? AND client_ip = ? AND succeeded = 0
                        AND attempted_at >= ?""",
                    (stored_username, stored_client_ip, cutoff_text),
                ).fetchone()[0]
            )
            if count >= limit:
                return False
            db.execute(
                """INSERT INTO login_attempts(
                    username, client_ip, succeeded, attempted_at
                ) VALUES (?, ?, 0, ?)""",
                (stored_username, stored_client_ip, attempted_at_text),
            )
            return True

    def count_recent_login_failures(
        self,
        username: str,
        client_ip: str,
        since: datetime | str,
    ) -> int:
        self.initialize()
        stored_username, stored_client_ip = _login_attempt_identity(username, client_ip)
        with self._connect() as db:
            row = db.execute(
                """SELECT COUNT(*) FROM login_attempts
                WHERE username = ? AND client_ip = ? AND succeeded = 0
                    AND attempted_at >= ?""",
                (stored_username, stored_client_ip, _timestamp(since)),
            ).fetchone()
            return int(row[0])

    def clear_login_failures(self, username: str, client_ip: str) -> None:
        self.initialize()
        stored_username, stored_client_ip = _login_attempt_identity(username, client_ip)
        with self._connect() as db:
            db.execute(
                """DELETE FROM login_attempts
                WHERE username = ? AND client_ip = ? AND succeeded = 0""",
                (stored_username, stored_client_ip),
            )

    def create_auth_session(
        self,
        token_hash: str,
        user_id: int,
        created_at: datetime | str,
        expires_at: datetime | str,
    ) -> int:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """INSERT INTO auth_sessions(
                    token_hash, user_id, created_at, expires_at
                ) VALUES (?, ?, ?, ?)""",
                (
                    token_hash,
                    user_id,
                    _timestamp(created_at),
                    _timestamp(expires_at),
                ),
            )
            return int(cursor.lastrowid)

    def get_active_auth_session(
        self,
        token_hash: str,
        now: datetime | str,
    ) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as db:
            row = db.execute(
                """SELECT sessions.id AS session_id, users.*
                FROM auth_sessions AS sessions
                JOIN users ON users.id = sessions.user_id
                WHERE sessions.token_hash = ?
                    AND sessions.revoked_at IS NULL
                    AND sessions.expires_at > ?""",
                (token_hash, _timestamp(now)),
            ).fetchone()
            return dict(row) if row is not None else None

    def revoke_auth_session(
        self,
        token_hash: str,
        revoked_at: datetime | str,
    ) -> None:
        self.initialize()
        with self._connect() as db:
            db.execute(
                """UPDATE auth_sessions SET revoked_at = ?
                WHERE token_hash = ? AND revoked_at IS NULL""",
                (_timestamp(revoked_at), token_hash),
            )

    def revoke_user_auth_sessions(
        self,
        user_id: int,
        revoked_at: datetime | str,
    ) -> None:
        self.initialize()
        with self._connect() as db:
            db.execute(
                """UPDATE auth_sessions SET revoked_at = ?
                WHERE user_id = ? AND revoked_at IS NULL""",
                (_timestamp(revoked_at), user_id),
            )

    def cleanup_auth_sessions(self, now: datetime | str) -> int:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """DELETE FROM auth_sessions
                WHERE revoked_at IS NOT NULL OR expires_at <= ?""",
                (_timestamp(now),),
            )
            return int(cursor.rowcount)

    def create_crawl_source(
        self,
        name: str,
        url: str,
        source_type: str,
        created_by_user_id: int,
        enabled: bool = True,
    ) -> int:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """INSERT INTO crawl_sources(
                    name, url, source_type, enabled, created_by_user_id,
                    updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    name,
                    url,
                    source_type,
                    int(enabled),
                    created_by_user_id,
                    utc_now(),
                ),
            )
            return int(cursor.lastrowid)

    def update_crawl_source(
        self,
        source_id: int,
        name: str,
        url: str,
        source_type: str,
    ) -> None:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE crawl_sources
                SET name = ?, url = ?, source_type = ?, updated_at = ?
                WHERE id = ?""",
                (name, url, source_type, utc_now(), source_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(source_id)

    def get_crawl_source(self, source_id: int) -> dict[str, Any]:
        self.initialize()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM crawl_sources WHERE id = ?",
                (source_id,),
            ).fetchone()
            if row is None:
                raise KeyError(source_id)
            return dict(row)

    def list_crawl_sources(
        self,
        source_ids: Iterable[int] | None = None,
        enabled_only: bool = False,
    ) -> list[dict[str, Any]]:
        self.initialize()
        ids = _company_ids(source_ids)
        if source_ids is not None and not ids:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if ids:
            clauses.append(f"id IN ({','.join('?' for _ in ids)})")
            params.extend(ids)
        if enabled_only:
            clauses.append("enabled = 1")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    f"SELECT * FROM crawl_sources {where} ORDER BY id",
                    params,
                ).fetchall()
            ]
        if ids:
            order = {source_id: index for index, source_id in enumerate(ids)}
            rows.sort(key=lambda row: order[int(row["id"])])
        return rows

    def set_crawl_source_enabled(self, source_id: int, enabled: bool) -> None:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE crawl_sources
                SET enabled = ?, updated_at = ?
                WHERE id = ?""",
                (int(enabled), utc_now(), source_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(source_id)

    def create_crawl_run(
        self,
        requested_by_user_id: int,
        source_ids: Iterable[int],
    ) -> int:
        del source_ids  # Sources are represented by their failure rows in version 1.
        self.initialize()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(
                "SELECT id FROM crawl_runs WHERE status = 'running' LIMIT 1"
            ).fetchone()
            if active is not None:
                raise ActiveCrawlRunError(int(active["id"]))
            cursor = db.execute(
                """INSERT INTO crawl_runs(
                    started_at, status, requested_by_user_id
                ) VALUES (?, 'running', ?)""",
                (utc_now(), requested_by_user_id),
            )
            return int(cursor.lastrowid)

    def finish_crawl_run(
        self,
        run_id: int,
        status: str,
        pages_seen: int,
        pages_saved: int,
        pages_skipped: int,
        failures: int,
        message: str,
    ) -> None:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE crawl_runs SET
                    finished_at = ?, status = ?,
                    pages_seen = MAX(pages_seen, ?),
                    pages_saved = MAX(pages_saved, ?),
                    pages_skipped = MAX(pages_skipped, ?),
                    failures = MAX(failures, ?), message = ?
                WHERE id = ?""",
                (
                    utc_now(),
                    status,
                    max(0, int(pages_seen)),
                    max(0, int(pages_saved)),
                    max(0, int(pages_skipped)),
                    max(0, int(failures)),
                    message,
                    run_id,
                ),
            )
            if cursor.rowcount != 1:
                raise KeyError(run_id)

    def update_crawl_run_progress(
        self,
        run_id: int,
        pages_seen: int,
        pages_saved: int,
        pages_skipped: int,
        failures: int,
        message: str = "",
    ) -> bool:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE crawl_runs SET
                    pages_seen = MAX(pages_seen, ?),
                    pages_saved = MAX(pages_saved, ?),
                    pages_skipped = MAX(pages_skipped, ?),
                    failures = MAX(failures, ?),
                    message = CASE WHEN ? <> '' THEN ? ELSE message END
                WHERE id = ? AND status = 'running'""",
                (
                    max(0, int(pages_seen)),
                    max(0, int(pages_saved)),
                    max(0, int(pages_skipped)),
                    max(0, int(failures)),
                    message,
                    message,
                    run_id,
                ),
            )
            return cursor.rowcount == 1

    def get_crawl_run(self, run_id: int) -> dict[str, Any]:
        self.initialize()
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM crawl_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise KeyError(run_id)
            return dict(row)

    def list_crawl_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        self.initialize()
        safe_limit = max(1, min(500, int(limit)))
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM crawl_runs
                    ORDER BY started_at DESC, id DESC LIMIT ?""",
                    (safe_limit,),
                ).fetchall()
            ]

    def add_crawl_failure(
        self,
        run_id: int,
        source_id: int | None,
        url: str,
        error: str,
    ) -> int:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """INSERT INTO crawl_failures(
                    crawl_run_id, source_id, url, error
                ) VALUES (?, ?, ?, ?)""",
                (run_id, source_id, url, error),
            )
            return int(cursor.lastrowid)

    def list_crawl_failures(self, run_id: int) -> list[dict[str, Any]]:
        self.initialize()
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT * FROM crawl_failures
                    WHERE crawl_run_id = ? ORDER BY id""",
                    (run_id,),
                ).fetchall()
            ]

    def mark_stale_crawls_failed(
        self,
        message: str = "服务重启，任务未完成",
    ) -> int:
        self.initialize()
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE crawl_runs
                SET status = 'failed', finished_at = ?, message = ?
                WHERE status = 'running'""",
                (utc_now(), message),
            )
            return int(cursor.rowcount)

    def assign_company(
        self,
        company_id: int,
        user_id: int,
        db: sqlite3.Connection | None = None,
    ) -> None:
        if db is None:
            with self.transaction() as transaction_db:
                self.assign_company(company_id, user_id, transaction_db)
            return
        user = db.execute(
            """SELECT role, enabled FROM users WHERE id = ?""",
            (user_id,),
        ).fetchone()
        if user is None or not bool(user["enabled"]) or user["role"] not in {
            "sales",
            "admin",
        }:
            raise ValueError("负责人必须是已启用的销售或管理员")
        cursor = db.execute(
            """UPDATE companies
            SET assigned_user_id = ?, updated_at = ?
            WHERE id = ?""",
            (user_id, utc_now(), company_id),
        )
        if cursor.rowcount != 1:
            raise KeyError(company_id)

    def verify_company(
        self,
        company_id: int,
        db: sqlite3.Connection | None = None,
    ) -> None:
        if db is None:
            with self.transaction() as transaction_db:
                self.verify_company(company_id, transaction_db)
            return
        timestamp = utc_now()
        cursor = db.execute(
            """UPDATE companies
            SET verification_status = 'verified', updated_at = ?
            WHERE id = ?""",
            (timestamp, company_id),
        )
        if cursor.rowcount != 1:
            raise KeyError(company_id)
        self.insert_activity_in_transaction(
            db,
            {
                "company_id": company_id,
                "activity_type": "company_verified",
                "result": "管理员已核验企业公开信息",
                "activity_at": timestamp,
            },
        )

    def merge_company(
        self,
        duplicate_id: int,
        keep_id: int,
        admin_user_id: int,
        reason: str,
    ) -> None:
        normalized_reason = reason.strip()
        if duplicate_id == keep_id:
            raise ValueError("重复项和保留项不能是同一企业")
        if not normalized_reason:
            raise ValueError("请填写合并原因")
        with self.transaction() as db:
            admin = db.execute(
                """SELECT role, enabled FROM users WHERE id = ?""",
                (admin_user_id,),
            ).fetchone()
            if (
                admin is None
                or admin["role"] != "admin"
                or not bool(admin["enabled"])
            ):
                raise ValueError("只有已启用的管理员可以合并企业")
            companies = db.execute(
                "SELECT id, duplicate_of_id FROM companies WHERE id IN (?, ?)",
                (duplicate_id, keep_id),
            ).fetchall()
            if len(companies) != 2:
                missing_id = (
                    duplicate_id
                    if not any(int(row["id"]) == duplicate_id for row in companies)
                    else keep_id
                )
                raise KeyError(missing_id)
            if any(row["duplicate_of_id"] is not None for row in companies):
                raise ValueError("已合并的企业不能再次参与合并")
            merged_descendant = db.execute(
                "SELECT id FROM companies WHERE duplicate_of_id = ? LIMIT 1",
                (duplicate_id,),
            ).fetchone()
            if merged_descendant is not None:
                raise ValueError("该企业已有已合并项，不能形成合并链")

            db.execute(
                """INSERT OR IGNORE INTO company_tags(company_id, tag)
                SELECT ?, tag FROM company_tags WHERE company_id = ?""",
                (keep_id, duplicate_id),
            )
            db.execute(
                "DELETE FROM company_tags WHERE company_id = ?",
                (duplicate_id,),
            )
            db.execute(
                """INSERT OR IGNORE INTO evidences(
                    company_id, page_url, page_title, evidence_type,
                    matched_terms_json, excerpt, collected_at
                )
                SELECT ?, page_url, page_title, evidence_type,
                    matched_terms_json, excerpt, collected_at
                FROM evidences WHERE company_id = ?""",
                (keep_id, duplicate_id),
            )
            db.execute(
                "DELETE FROM evidences WHERE company_id = ?",
                (duplicate_id,),
            )
            db.execute(
                "UPDATE activities SET company_id = ? WHERE company_id = ?",
                (keep_id, duplicate_id),
            )
            timestamp = utc_now()
            db.execute(
                """UPDATE companies SET
                    duplicate_of_id = ?, sales_stage = 'invalid', updated_at = ?
                WHERE id = ?""",
                (keep_id, timestamp, duplicate_id),
            )
            first_id, second_id = sorted((duplicate_id, keep_id))
            db.execute(
                """UPDATE duplicate_candidates
                SET status = 'merged', updated_at = ?
                WHERE company_id = ? AND candidate_company_id = ?""",
                (timestamp, first_id, second_id),
            )
            self.insert_activity_in_transaction(
                db,
                {
                    "company_id": keep_id,
                    "user_id": admin_user_id,
                    "activity_type": "company_merged",
                    "result": "已合并重复企业",
                    "notes": (
                        f"重复企业 ID {duplicate_id} 已合并；原因：{normalized_reason}"
                    ),
                    "activity_at": timestamp,
                },
            )

    def list_duplicate_candidates(
        self,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        self.initialize()
        where = "WHERE candidates.status = ?" if status is not None else ""
        params: tuple[Any, ...] = (status,) if status is not None else ()
        with self._connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    f"""SELECT candidates.*,
                    companies.name AS company_name,
                    possible_duplicate.name AS candidate_company_name
                    FROM duplicate_candidates AS candidates
                    JOIN companies ON companies.id = candidates.company_id
                    JOIN companies AS possible_duplicate
                        ON possible_duplicate.id = candidates.candidate_company_id
                    {where}
                    ORDER BY candidates.created_at, candidates.id""",
                    params,
                ).fetchall()
            ]

    def dismiss_duplicate_candidate(
        self,
        candidate_id: int,
        admin_user_id: int,
    ) -> None:
        with self.transaction() as db:
            admin = db.execute(
                "SELECT role, enabled FROM users WHERE id = ?",
                (admin_user_id,),
            ).fetchone()
            if (
                admin is None
                or admin["role"] != "admin"
                or not bool(admin["enabled"])
            ):
                raise ValueError("只有已启用的管理员可以处理重复候选")
            candidate = db.execute(
                "SELECT * FROM duplicate_candidates WHERE id = ?",
                (candidate_id,),
            ).fetchone()
            if candidate is None:
                raise KeyError(candidate_id)
            if candidate["status"] != "open":
                raise ValueError("该重复候选已经处理")
            timestamp = utc_now()
            db.execute(
                """UPDATE duplicate_candidates
                SET status = 'dismissed', updated_at = ? WHERE id = ?""",
                (timestamp, candidate_id),
            )
            self.insert_activity_in_transaction(
                db,
                {
                    "company_id": int(candidate["company_id"]),
                    "user_id": admin_user_id,
                    "activity_type": "duplicate_dismissed",
                    "result": "管理员确认不是同一企业",
                    "notes": (
                        "重复候选企业 ID "
                        f"{int(candidate['candidate_company_id'])}：不是同一企业"
                    ),
                    "activity_at": timestamp,
                },
            )

    def record_crawl_run(self, values: dict[str, Any]) -> int:
        with self._connect() as db:
            columns = ["started_at", "finished_at", "status", "pages_seen", "pages_saved", "pages_skipped", "failures", "message"]
            data = {column: values.get(column, "") for column in columns}
            db.execute(f"INSERT INTO crawl_runs ({','.join(columns)}) VALUES ({','.join(':'+column for column in columns)})", data)
            return int(db.execute("SELECT last_insert_rowid()").fetchone()[0])

    def export_rows(
        self,
        filters: Mapping[str, Any] | None = None,
        include_blocked: bool = False,
    ) -> list[dict[str, Any]]:
        self.initialize()
        filters = filters or {}
        company_ids = _company_ids(filters.get("company_ids"))
        if "company_ids" in filters and not company_ids:
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if not include_blocked:
            clauses.append("companies.contact_blocked = 0")
        if company_ids:
            clauses.append(
                f"companies.id IN ({','.join('?' for _ in company_ids)})"
            )
            params.extend(company_ids)
        if filters.get("min_score") is not None:
            clauses.append("companies.score >= ?")
            params.append(_bounded_int(filters["min_score"], 0, 100))
        _add_in_filter(clauses, params, "companies.region", filters.get("regions"))
        _add_in_filter(clauses, params, "companies.province", filters.get("provinces"))
        _add_in_filter(clauses, params, "companies.city", filters.get("cities"))
        _add_in_filter(clauses, params, "companies.sales_stage", filters.get("stages"))
        _add_not_in_filter(
            clauses,
            params,
            "companies.sales_stage",
            filters.get("exclude_stages"),
        )
        for tag in _text_filter_values(filters.get("required_tags")):
            clauses.append(
                """EXISTS (SELECT 1 FROM company_tags AS required_tag
                WHERE required_tag.company_id = companies.id
                    AND required_tag.tag = ?)"""
            )
            params.append(tag)
        excluded_tags = _text_filter_values(filters.get("exclude_tags"))
        if excluded_tags:
            clauses.append(
                f"""NOT EXISTS (SELECT 1 FROM company_tags AS excluded_tag
                WHERE excluded_tag.company_id = companies.id
                    AND excluded_tag.tag IN ({','.join('?' for _ in excluded_tags)}))"""
            )
            params.extend(excluded_tags)
        if filters.get("status"):
            clauses.append("companies.status = ?")
            params.append(str(filters["status"]).strip())
        if filters.get("region"):
            clauses.append("companies.region = ?")
            params.append(str(filters["region"]).strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        limit = (
            _bounded_int(filters["limit"], 0, 500)
            if "limit" in filters
            else None
        )
        sql_limit = ""
        query_params = list(params)
        if limit is not None and not company_ids:
            sql_limit = "LIMIT ?"
            query_params.append(limit)
        with self._connect() as db:
            rows = [
                dict(row)
                for row in db.execute(
                    f"""SELECT companies.id, companies.name,
                    companies.canonical_url, companies.region, companies.province,
                    companies.city, companies.description, companies.public_phone,
                    companies.public_email, companies.contact_form_url, companies.score,
                    companies.score_breakdown_json, companies.verification_status,
                    companies.sales_stage, users.display_name AS assigned_user,
                    companies.last_contact_at, companies.next_action_at, companies.notes,
                    companies.last_crawled_at
                    FROM companies
                    LEFT JOIN users ON users.id = companies.assigned_user_id
                    {where}
                    ORDER BY companies.score DESC, companies.updated_at DESC,
                        companies.id ASC
                    {sql_limit}""",
                    query_params,
                ).fetchall()
            ]
        if company_ids:
            order = {company_id: index for index, company_id in enumerate(company_ids)}
            rows.sort(key=lambda row: order[int(row["id"])])
            if limit is not None:
                rows = rows[:limit]
        selected_ids = [int(row["id"]) for row in rows]
        tags_by_company = self.get_tags_for_companies(selected_ids)
        evidence_by_company = self.list_evidence_for_companies(selected_ids)
        for row in rows:
            company_id = int(row["id"])
            row["tags"] = ", ".join(tags_by_company.get(company_id, []))
            row["source_urls"] = "\n".join(
                item["page_url"]
                for item in evidence_by_company.get(company_id, [])
            )
            row["data_use_note"] = "信息来自公开企业页面，需要人工核验，不代表对方已同意营销联系。"
            row.pop("id", None)
        return rows


def _normalize_name(name: str) -> str:
    return "".join(name.lower().split()).replace("（", "(").replace("）", ")")


def _domain(url: str) -> str:
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _timestamp(value: datetime | str) -> str:
    return value.isoformat() if isinstance(value, datetime) else value


def _login_attempt_identity(username: str, client_ip: str) -> tuple[str, str]:
    return username[:128], client_ip[:64]


def _company_ids(values: object) -> list[int]:
    if values is None or isinstance(values, (str, bytes)):
        return []
    if not isinstance(values, Iterable):
        return []
    result: list[int] = []
    for value in values:
        try:
            company_id = int(value)
        except (TypeError, ValueError):
            continue
        if company_id not in result:
            result.append(company_id)
    return result


def _text_filter_values(values: object) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        candidates = [values]
    elif isinstance(values, Iterable) and not isinstance(values, Mapping):
        candidates = list(values)
    else:
        return []
    result: list[str] = []
    for value in candidates:
        text = str(value).strip()
        if text and text not in result:
            result.append(text)
    return result


def _add_in_filter(
    clauses: list[str],
    params: list[Any],
    column: str,
    values: object,
) -> None:
    accepted = _text_filter_values(values)
    if not accepted:
        return
    clauses.append(f"{column} IN ({','.join('?' for _ in accepted)})")
    params.extend(accepted)


def _add_not_in_filter(
    clauses: list[str],
    params: list[Any],
    column: str,
    values: object,
) -> None:
    excluded = _text_filter_values(values)
    if not excluded:
        return
    clauses.append(f"{column} NOT IN ({','.join('?' for _ in excluded)})")
    params.extend(excluded)


def _bounded_int(value: object, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = minimum
    return max(minimum, min(maximum, parsed))
