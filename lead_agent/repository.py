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
            return [dict(row) for row in db.execute("SELECT * FROM activities WHERE company_id=? ORDER BY activity_at DESC", (company_id,)).fetchall()]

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
        self.initialize()
        with self._connect() as db:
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
        self.initialize()
        with self._connect() as db:
            db.execute(
                """INSERT INTO users(
                    username, display_name, password_hash, role, enabled,
                    must_change_password, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(username) DO NOTHING""",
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
            row = db.execute(
                "SELECT id FROM users WHERE username = ?",
                (username,),
            ).fetchone()
            if row is None:
                raise sqlite3.IntegrityError("user insert did not produce a row")
            return int(row[0])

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
