# AGV 集成商获客销售端 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把现有本地单用户获客工具改造成管理员和销售可通过手机、电脑登录使用的 FastAPI 响应式销售网站。

**Architecture:** 保留 `lead_agent` 的公开网页采集、提取、评分与导出核心，在同一 Python 包内增加数据库迁移、认证、销售管道、采集编排和 FastAPI Web 层。首版使用单实例 FastAPI + SQLite，Caddy 提供 HTTPS，所有写操作通过服务层事务执行，页面使用 Jinja2、HTMX 和自定义响应式 CSS。

**Tech Stack:** Python 3.11+、FastAPI、Starlette SessionMiddleware、Jinja2、HTMX 2.x（本地静态文件）、SQLite、Argon2id、pytest、FastAPI TestClient、Docker Compose、Caddy。

**Project root:** `/Users/jaskby/Documents/New project/integrator_lead_agent`

---

## Planned file structure

```text
lead_agent/
├── auth.py                 # 密码、登录限流、会话用户与角色
├── migrations.py           # 现有 SQLite 数据库的幂等迁移
├── pipeline.py             # 跟进、阶段、禁止联系事务
├── query_parser.py         # 扩展规则查询语言
├── repository.py           # 客户、用户、来源、活动和任务持久化
├── crawl_manager.py        # 单任务后台采集编排
└── web/
    ├── app.py              # FastAPI 应用工厂与中间件
    ├── config.py           # 环境配置和生产安全校验
    ├── dependencies.py     # 当前用户、角色和 CSRF 依赖
    ├── presentation.py     # 公开电话等 UI 安全格式化
    ├── routes/
    │   ├── auth.py
    │   ├── sales.py
    │   └── admin.py
    ├── templates/
    │   ├── base.html
    │   ├── login.html
    │   ├── dashboard.html
    │   ├── companies.html
    │   ├── company_detail.html
    │   ├── followups.html
    │   ├── errors/403.html
    │   └── admin/{sources,crawls,users}.html
    └── static/
        ├── css/app.css
        ├── js/app.js
        ├── vendor/htmx.min.js
        └── fonts/
tests/
├── web/conftest.py
├── web/test_app.py
├── web/test_auth_routes.py
├── web/test_sales_routes.py
├── web/test_admin_routes.py
├── test_auth.py
├── test_migrations.py
├── test_pipeline.py
├── test_query_parser.py
├── test_crawl_manager.py
└── test_backup.py
scripts/
├── backup_sqlite.py
└── restore_sqlite.py
deploy/
├── Caddyfile
└── crontab.example
Dockerfile
compose.yaml
.dockerignore
```

The existing `app.py` Streamlit entry remains available during migration. The production entry becomes `lead_agent.web.app:create_app` and is documented in `README.md`.

---

### Task 1: FastAPI foundation and safe settings

**Files:**
- Modify: `pyproject.toml`
- Create: `lead_agent/web/__init__.py`
- Create: `lead_agent/web/config.py`
- Create: `lead_agent/web/app.py`
- Create: `lead_agent/web/templates/base.html`
- Create: `lead_agent/web/templates/health.html`
- Create: `tests/web/__init__.py`
- Create: `tests/web/test_app.py`

- [ ] **Step 1: Add the failing application-factory tests**

```python
# tests/web/test_app.py
from fastapi.testclient import TestClient

from lead_agent.web.app import create_app
from lead_agent.web.config import WebSettings


def test_health_endpoint_uses_explicit_test_settings(tmp_path):
    settings = WebSettings(
        db_path=tmp_path / "web.sqlite3",
        session_secret="s" * 32,
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password="LocalTestPassword!1",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_production_settings_reject_short_session_secret(monkeypatch):
    monkeypatch.setenv("LEAD_AGENT_DB", "/tmp/leads.sqlite3")
    monkeypatch.setenv("LEAD_AGENT_SESSION_SECRET", "short")
    monkeypatch.setenv("LEAD_AGENT_ADMIN_USER", "admin")
    monkeypatch.setenv("LEAD_AGENT_ADMIN_PASSWORD", "LocalTestPassword!1")
    from lead_agent.web.config import load_settings

    try:
        load_settings()
    except ValueError as exc:
        assert "32" in str(exc)
    else:
        raise AssertionError("short session secret was accepted")
```

- [ ] **Step 2: Run the tests and verify the missing Web package failure**

Run: `pytest tests/web/test_app.py -v`

Expected: collection fails with `ModuleNotFoundError: No module named 'lead_agent.web'`.

- [ ] **Step 3: Add pinned Web dependencies and the minimal app factory**

Add these runtime dependencies to `pyproject.toml` while retaining the existing crawler and Streamlit dependencies:

```toml
"fastapi>=0.116,<1",
"uvicorn[standard]>=0.35,<1",
"jinja2>=3.1,<4",
"python-multipart>=0.0.20,<1",
"argon2-cffi>=25,<26",
"itsdangerous>=2.2,<3",
"httpx>=0.28,<1",
```

Create the settings object with exact environment names:

```python
# lead_agent/web/config.py
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class WebSettings:
    db_path: Path
    session_secret: str
    secure_cookies: bool
    bootstrap_admin_username: str
    bootstrap_admin_password: str


def load_settings() -> WebSettings:
    secret = os.environ.get("LEAD_AGENT_SESSION_SECRET", "")
    password = os.environ.get("LEAD_AGENT_ADMIN_PASSWORD", "")
    if len(secret) < 32:
        raise ValueError("LEAD_AGENT_SESSION_SECRET must contain at least 32 characters")
    if len(password) < 12:
        raise ValueError("LEAD_AGENT_ADMIN_PASSWORD must contain at least 12 characters")
    return WebSettings(
        db_path=Path(os.environ.get("LEAD_AGENT_DB", "data/leads.sqlite3")),
        session_secret=secret,
        secure_cookies=os.environ.get("LEAD_AGENT_SECURE_COOKIES", "1") != "0",
        bootstrap_admin_username=os.environ.get("LEAD_AGENT_ADMIN_USER", "admin"),
        bootstrap_admin_password=password,
    )
```

Create the app factory:

```python
# lead_agent/web/app.py
from __future__ import annotations

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from .config import WebSettings, load_settings


def create_app(settings: WebSettings | None = None) -> FastAPI:
    settings = settings or load_settings()
    app = FastAPI(title="叉路 · AGV 销售获客")
    app.state.settings = settings
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        https_only=settings.secure_cookies,
        same_site="lax",
        max_age=60 * 60 * 12,
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app


```

Do not instantiate production settings or export a module-level `app` at import time; Uvicorn will use `--factory lead_agent.web.app:create_app`.

- [ ] **Step 4: Install dependencies and run the focused tests**

Run: `python -m pip install -e '.[test]' && pytest tests/web/test_app.py -v`

Expected: `2 passed`.

- [ ] **Step 5: Run the existing regression suite**

Run: `pytest -q`

Expected: all existing 16 tests plus the two new tests pass.

- [ ] **Step 6: Commit the foundation**

```bash
git add pyproject.toml lead_agent/web tests/web
git commit -m "feat: add FastAPI application foundation"
```

---

### Task 2: Idempotent schema migrations and legacy status protection

**Files:**
- Modify: `lead_agent/models.py`
- Create: `lead_agent/migrations.py`
- Modify: `lead_agent/repository.py`
- Create: `tests/test_migrations.py`
- Modify: `tests/test_repository.py`

- [ ] **Step 1: Write the failing legacy-migration test**

```python
# tests/test_migrations.py
import sqlite3

from lead_agent.repository import LeadRepository


def test_legacy_do_not_contact_becomes_blocked_without_losing_company(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript("""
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
        """)

    repo = LeadRepository(db_path)
    repo.initialize()
    row = repo.get_company(1)
    assert row["sales_stage"] == "deferred"
    assert row["contact_blocked"] == 1

    repo.initialize()
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 1
```

- [ ] **Step 2: Run the migration test and verify the missing-column failure**

Run: `pytest tests/test_migrations.py -v`

Expected: FAIL because `sales_stage` does not exist.

- [ ] **Step 3: Add enums and a single versioned migration**

Add exact enums to `models.py`:

```python
class UserRole(StrEnum):
    ADMIN = "admin"
    SALES = "sales"


class SalesStage(StrEnum):
    PENDING = "pending"
    CONTACTED = "contacted"
    INTERESTED = "interested"
    QUOTING = "quoting"
    WON = "won"
    DEFERRED = "deferred"
    INVALID = "invalid"
```

Implement `apply_migrations(db)` in `migrations.py`. Migration version 1 must:

1. Create `schema_migrations` and skip version 1 if already recorded.
2. Create `users`, `search_history`, `crawl_sources`, `crawl_failures`, `login_attempts`, and `duplicate_candidates`.
3. Add nullable `activities.user_id` plus `stage_from` and `stage_to` columns.
4. Add `companies.verification_status`, `sales_stage`, `assigned_user_id`, `last_contact_at`, `next_action_at`, `contact_blocked`, and `duplicate_of_id` only when each column is absent.
5. Add `crawl_runs.requested_by_user_id` only when absent.
6. Map legacy states exactly as specified in the design document.
7. Insert version 1 only after all operations succeed in one transaction.

Use these helpers to keep the migration idempotent:

```python
def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in db.execute(f"PRAGMA table_info({table})")}


def _add_column(db: sqlite3.Connection, table: str, ddl: str) -> None:
    name = ddl.split()[0]
    if name not in _columns(db, table):
        db.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
```

The status mapping SQL must use:

```sql
UPDATE companies SET sales_stage = CASE status
  WHEN 'contacted' THEN 'contacted'
  WHEN 'partnering' THEN 'interested'
  WHEN 'deferred' THEN 'deferred'
  WHEN 'do_not_contact' THEN 'deferred'
  WHEN 'invalid' THEN 'invalid'
  ELSE 'pending'
END;
UPDATE companies SET contact_blocked = 1 WHERE status = 'do_not_contact';
```

`duplicate_candidates` has `id`, `company_id`, `candidate_company_id`, `reason`, `status` (`open`, `merged`, `dismissed`), and timestamps, with a unique index on the ordered company pair. During a new company insert, if another row has the same `normalized_name` but the domain/address evidence is insufficient for exact matching, insert an `open` candidate instead of auto-merging.

Call `apply_migrations(db)` at the end of `LeadRepository.initialize()`.

- [ ] **Step 4: Preserve sales fields during crawler upserts**

Extend `tests/test_repository.py` so a second `upsert_company()` leaves `sales_stage`, `contact_blocked`, `assigned_user_id`, notes, and last/next contact timestamps unchanged. Modify `upsert_company()` to update only harvested fields and never write those sales-owned columns.

- [ ] **Step 5: Run migration and repository tests**

Run: `pytest tests/test_migrations.py tests/test_repository.py -v`

Expected: all migration and repository tests pass.

- [ ] **Step 6: Run the full suite and commit**

```bash
pytest -q
git add lead_agent/models.py lead_agent/migrations.py lead_agent/repository.py tests/test_migrations.py tests/test_repository.py
git commit -m "feat: migrate lead database for sales workflow"
```

---

### Task 3: Password authentication, CSRF, rate limiting, and roles

**Files:**
- Create: `lead_agent/auth.py`
- Modify: `lead_agent/repository.py`
- Create: `lead_agent/web/dependencies.py`
- Create: `lead_agent/web/routes/__init__.py`
- Create: `lead_agent/web/routes/auth.py`
- Create: `lead_agent/web/templates/login.html`
- Create: `lead_agent/web/templates/change_password.html`
- Create: `lead_agent/web/templates/errors/403.html`
- Modify: `lead_agent/web/app.py`
- Create: `tests/test_auth.py`
- Create: `tests/web/conftest.py`
- Create: `tests/web/test_auth_routes.py`

- [ ] **Step 1: Write failing password and bootstrap tests**

```python
# tests/test_auth.py
from lead_agent.auth import AuthService, PasswordHasher
from lead_agent.repository import LeadRepository


def test_argon2_hash_never_contains_plain_password():
    service = PasswordHasher()
    encoded = service.hash("StrongPassword!1")
    assert "StrongPassword!1" not in encoded
    assert encoded.startswith("$argon2id$")
    assert service.verify(encoded, "StrongPassword!1") is True
    assert service.verify(encoded, "wrong") is False


def test_bootstrap_admin_is_idempotent_and_requires_password_change(tmp_path):
    repo = LeadRepository(tmp_path / "auth.sqlite3")
    auth = AuthService(repo)
    first = auth.bootstrap_admin("admin", "StrongPassword!1")
    second = auth.bootstrap_admin("admin", "DifferentPassword!2")
    assert first == second
    user = repo.get_user_by_username("admin")
    assert user["role"] == "admin"
    assert user["must_change_password"] == 1


def test_five_recent_failures_rate_limit_the_same_user_and_ip(tmp_path):
    from datetime import datetime, timezone
    from lead_agent.auth import LoginRateLimited

    repo = LeadRepository(tmp_path / "rate.sqlite3")
    auth = AuthService(repo)
    auth.bootstrap_admin("admin", "StrongPassword!1")
    now = datetime.now(timezone.utc)
    for _ in range(5):
        try:
            auth.authenticate("admin", "wrong", "203.0.113.9", now)
        except Exception:
            pass
    try:
        auth.authenticate("admin", "StrongPassword!1", "203.0.113.9", now)
    except LoginRateLimited:
        pass
    else:
        raise AssertionError("five failures did not trigger the 15-minute limit")
```

- [ ] **Step 2: Run the tests and verify imports fail**

Run: `pytest tests/test_auth.py -v`

Expected: FAIL because `lead_agent.auth` is missing.

- [ ] **Step 3: Implement authentication services and repository methods**

Create `PasswordHasher` around `argon2.PasswordHasher` and `AuthService` with:

```python
class AuthenticationError(ValueError):
    pass


class LoginRateLimited(AuthenticationError):
    pass


class PasswordHasher:
    def __init__(self) -> None:
        from argon2 import PasswordHasher as Argon2Hasher
        self._hasher = Argon2Hasher()

    def hash(self, password: str) -> str:
        if len(password) < 12:
            raise ValueError("密码至少需要 12 个字符")
        return self._hasher.hash(password)

    def verify(self, encoded: str, password: str) -> bool:
        from argon2.exceptions import InvalidHashError, VerifyMismatchError
        try:
            return self._hasher.verify(encoded, password)
        except (InvalidHashError, VerifyMismatchError):
            return False
```

Add repository methods `create_user`, `get_user`, `get_user_by_username`, `list_users`, `set_user_enabled`, `set_password_hash`, `record_login_failure`, `count_recent_login_failures`, and `clear_login_failures`. Parameterize every SQL value.

`AuthService.authenticate(username, password, client_ip, now)` must reject five failures within 15 minutes, record failed attempts, clear them on success, and always raise the same `AuthenticationError("用户名或密码错误")` for an absent user, disabled user, or wrong password.

- [ ] **Step 4: Write failing Web login and role tests**

```python
# tests/web/test_auth_routes.py
def test_sales_login_redirects_to_dashboard(web_client, sales_credentials):
    login_page = web_client.get("/login")
    token = login_page.cookies.get("session")
    assert token
    csrf = login_page.text.split('name="csrf_token" value="')[1].split('"')[0]
    response = web_client.post(
        "/login",
        data={**sales_credentials, "csrf_token": csrf},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/app"


def test_sales_user_cannot_open_admin_page(authenticated_sales_client):
    response = authenticated_sales_client.get("/admin/users")
    assert response.status_code == 403
    assert "没有管理员权限" in response.text


def test_login_rejects_missing_csrf(web_client, sales_credentials):
    response = web_client.post("/login", data=sales_credentials)
    assert response.status_code == 403
    assert "页面已过期" in response.text


def test_user_forced_to_change_temporary_password(must_change_password_client):
    response = must_change_password_client.get("/app", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/account/password"
```

- [ ] **Step 5: Implement session, CSRF, and role dependencies**

`dependencies.py` must provide:

```python
def csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return str(token)


def validate_csrf(request: Request, supplied: str) -> None:
    expected = str(request.session.get("csrf_token", ""))
    if not expected or not secrets.compare_digest(expected, supplied):
        raise HTTPException(status_code=403, detail="页面已过期，请刷新后重试")
```

Add `current_user(request)`, `require_user(request)`, and `require_admin(request)`; all three read the user fresh from SQLite so disabling an account invalidates its next request. A user with `must_change_password=1` may only access logout, static assets, health, and `/account/password`; other authenticated routes redirect there. Register auth routes for GET/POST `/login`, POST `/logout`, and GET/POST `/account/password`. Every POST validates CSRF before changing state.

In the application lifespan, initialize the repository and call `AuthService.bootstrap_admin()` with the explicit settings.

Create the shared Web fixtures exactly as follows after the lifespan exposes `app.state.repository`:

```python
# tests/web/conftest.py
import pytest
from fastapi.testclient import TestClient

from lead_agent.auth import PasswordHasher
from lead_agent.models import Company
from lead_agent.web.app import create_app
from lead_agent.web.config import WebSettings


TEST_ADMIN_PASSWORD = "AdminPassword!1"
TEST_SALES_PASSWORD = "SalesPassword!1"


def _csrf(client: TestClient, path: str = "/login") -> str:
    page = client.get(path)
    assert page.status_code == 200
    return page.text.split('name="csrf_token" value="')[1].split('"')[0]


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post(
        "/login",
        data={"username": username, "password": password, "csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert response.status_code == 303


@pytest.fixture
def web_settings(tmp_path):
    return WebSettings(
        db_path=tmp_path / "web.sqlite3",
        session_secret="test-session-secret-with-32-characters",
        secure_cookies=False,
        bootstrap_admin_username="admin",
        bootstrap_admin_password=TEST_ADMIN_PASSWORD,
    )


@pytest.fixture
def web_client(web_settings):
    with TestClient(create_app(web_settings)) as client:
        yield client


@pytest.fixture
def sales_credentials(web_client):
    repo = web_client.app.state.repository
    repo.create_user(
        "sales", "小林", PasswordHasher().hash(TEST_SALES_PASSWORD), "sales", True, False,
    )
    return {"username": "sales", "password": TEST_SALES_PASSWORD}


@pytest.fixture
def authenticated_sales_client(web_client, sales_credentials):
    _login(web_client, sales_credentials["username"], sales_credentials["password"])
    return web_client


@pytest.fixture
def authenticated_admin_client(web_client):
    _login(web_client, "admin", TEST_ADMIN_PASSWORD)
    token = _csrf(web_client, "/account/password")
    changed = web_client.post(
        "/account/password",
        data={
            "current_password": TEST_ADMIN_PASSWORD,
            "new_password": "ChangedAdminPassword!2",
            "csrf_token": token,
        },
        follow_redirects=False,
    )
    assert changed.status_code == 303
    return web_client


@pytest.fixture
def must_change_password_client(web_client):
    repo = web_client.app.state.repository
    repo.create_user(
        "temporary", "临时销售", PasswordHasher().hash(TEST_SALES_PASSWORD), "sales", True, True,
    )
    _login(web_client, "temporary", TEST_SALES_PASSWORD)
    return web_client


@pytest.fixture
def sales_user_id(web_client):
    repo = web_client.app.state.repository
    user = repo.get_user_by_username("sales")
    if user is None:
        return repo.create_user(
            "sales", "小林", PasswordHasher().hash(TEST_SALES_PASSWORD), "sales", True, False,
        )
    return int(user["id"])


@pytest.fixture
def blocked_company_id(authenticated_sales_client):
    repo = authenticated_sales_client.app.state.repository
    company_id = repo.upsert_company(
        Company(name="禁止联系企业", canonical_url="https://blocked.example", public_phone="021-12345678")
    )
    repo.set_contact_blocked(company_id, True)
    return company_id


@pytest.fixture
def callable_company_id(authenticated_sales_client):
    repo = authenticated_sales_client.app.state.repository
    return repo.upsert_company(
        Company(name="可联系企业", canonical_url="https://callable.example", public_phone="021-12345678")
    )


@pytest.fixture
def seeded_duplicate_ids(authenticated_admin_client):
    repo = authenticated_admin_client.app.state.repository
    first = repo.upsert_company(
        Company(name="同名智能装备有限公司", canonical_url="https://first.example", address="苏州工业园区")
    )
    second = repo.upsert_company(
        Company(name="同名智能装备有限公司", canonical_url="https://second.example", address="苏州高新区")
    )
    return first, second
```

The login POST redirects a forced-change user to `/account/password`; `_login()` only asserts the shared 303 behavior. Each authenticated fixture gets its own function-scoped `web_client` and temporary database, so admin and sales cookies never contaminate the same test.

- [ ] **Step 6: Run focused and full tests**

```bash
pytest tests/test_auth.py tests/web/test_auth_routes.py -v
pytest -q
```

Expected: authentication tests pass and no crawler regression fails.

- [ ] **Step 7: Commit authentication**

```bash
git add lead_agent/auth.py lead_agent/repository.py lead_agent/web tests/test_auth.py tests/web
git commit -m "feat: add secure user authentication and roles"
```

---

### Task 4: Deterministic Chinese query language and search history

**Files:**
- Modify: `lead_agent/query_parser.py`
- Modify: `lead_agent/repository.py`
- Modify: `lead_agent/service.py`
- Modify: `tests/test_query_parser.py`
- Modify: `tests/test_service.py`

- [ ] **Step 1: Add failing parser tests for quantity, stages, province, and unknown text**

```python
def test_parses_sales_query_without_silently_dropping_unknown_text():
    query = parse_query("找50家全国AGV集成商，优先汽车行业，70分以上，排除已成交，有海外交付经验")
    assert query.limit == 50
    assert query.nationwide is True
    assert query.required_tags == {"AGV"}
    assert query.preferred_industries == {"汽车"}
    assert query.min_score == 70
    assert query.exclude_stages == {"won"}
    assert "海外交付经验" in query.unknown_text


def test_parses_province_and_caps_limit():
    query = parse_query("找1000家江苏无人叉车公司")
    assert query.provinces == {"江苏"}
    assert query.limit == 500
```

- [ ] **Step 2: Run parser tests and verify the missing fields fail**

Run: `pytest tests/test_query_parser.py -v`

Expected: FAIL because `LeadQuery` has no `limit`, `exclude_stages`, `provinces`, or `unknown_text`.

- [ ] **Step 3: Extend the query model and parser**

Add these fields:

```python
preferred_industries: set[str] = field(default_factory=set)
provinces: set[str] = field(default_factory=set)
cities: set[str] = field(default_factory=set)
stages: set[str] = field(default_factory=set)
exclude_stages: set[str] = field(default_factory=set)
limit: int = 50
unknown_text: str = ""
```

Add explicit dictionaries for Chinese stage labels and a maintained province/city vocabulary. Parse `找 N 家`, cap at 500, and remove recognized terms plus a small set of connector words from a copy of the original string. The remaining normalized text becomes `unknown_text`; do not use it as a hidden filter.

Use this exact first-version vocabulary:

```python
PROVINCE_TERMS = (
    "北京", "天津", "河北", "山西", "内蒙古", "辽宁", "吉林", "黑龙江",
    "上海", "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南",
    "湖北", "湖南", "广东", "广西", "海南", "重庆", "四川", "贵州",
    "云南", "西藏", "陕西", "甘肃", "青海", "宁夏", "新疆", "香港", "澳门",
)
CITY_TERMS = (
    "北京", "天津", "上海", "重庆", "石家庄", "太原", "呼和浩特", "沈阳", "大连",
    "长春", "哈尔滨", "南京", "苏州", "无锡", "常州", "南通", "杭州", "宁波",
    "嘉兴", "合肥", "芜湖", "福州", "厦门", "泉州", "南昌", "济南", "青岛",
    "烟台", "郑州", "武汉", "长沙", "广州", "深圳", "佛山", "东莞", "惠州",
    "南宁", "海口", "成都", "绵阳", "贵阳", "昆明", "西安", "兰州", "西宁",
    "银川", "乌鲁木齐", "拉萨", "香港", "澳门",
)
QUERY_FILLERS = (
    "找", "家", "做", "的", "公司", "企业", "系统集成商", "集成商", "优先", "重点",
    "筛选", "地区", "行业", "评分", "分", "以上", "及以上", "全国", "排除", "不要",
    "但", "有", "和", "以及",
)
```

Also recognize any 2–10 Chinese-character token ending in `市` or `地区`; remove the suffix before comparing with the company `city` field. Strip punctuation and connector slashes before producing `unknown_text`.

Add `LeadQuery.as_filters()` returning JSON-serializable values with sorted lists. Keep the existing `matches()` method compatible with existing tests.

- [ ] **Step 4: Add failing service tests for industry ranking, blocked exclusion, and history**

```python
def test_search_ranks_preferred_industry_and_excludes_blocked(tmp_path):
    agent = LeadAgent(tmp_path / "search.sqlite3")
    auto = agent.repository.upsert_company(Company(name="汽车项目集成商", canonical_url="https://auto.example", score=80))
    food = agent.repository.upsert_company(Company(name="食品项目集成商", canonical_url="https://food.example", score=90))
    blocked = agent.repository.upsert_company(Company(name="禁止联系企业", canonical_url="https://blocked.example", score=99))
    agent.repository.add_tags(auto, {"AGV", "汽车"})
    agent.repository.add_tags(food, {"AGV", "食品"})
    agent.repository.add_tags(blocked, {"AGV", "汽车"})
    agent.repository.set_contact_blocked(blocked, True)

    rows = agent.search("全国AGV，优先汽车行业", user_id=7)
    assert [row["id"] for row in rows] == [auto, food]
    history = agent.repository.list_search_history(7, limit=20)
    assert history[0]["result_count"] == 2


def test_search_filters_province_and_city_populated_by_crawl(tmp_path, sample_html):
    localized_html = sample_html.replace(
        "服务汽车、锂电、家电制造客户",
        "地址：江苏省苏州市工业园区。服务汽车、锂电、家电制造客户",
    )
    agent = LeadAgent(tmp_path / "location.sqlite3")
    agent.run(
        "全国 AGV",
        [SeedSource("https://location.example/", "苏州集成商", "company_url")],
        CrawlConfig(max_depth=0, delay_seconds=0),
        fetcher=lambda url, config: localized_html,
    )
    assert len(agent.search("江苏苏州AGV")) == 1
```

- [ ] **Step 5: Implement filtering, preference ranking, and persisted history**

Change `LeadAgent.search(query_text, limit=None, user_id=None, include_blocked=False)` to:

1. Parse once.
2. Exclude `contact_blocked=1` unless `include_blocked=True`.
3. Apply required tags, stage filters, exclusions, score, region, province, and city.
4. Sort by preferred-industry hit first, then score, then `updated_at`.
5. Use the explicit limit argument or parsed limit.
6. Save raw query, `json.dumps(query.as_filters())`, unknown text, and result count when `user_id` is provided.

Add `record_search_history()` and `list_search_history()` repository methods.

Add `infer_location(text) -> tuple[str, str]` in `service.py` using the exact `PROVINCE_TERMS` and `CITY_TERMS` vocabulary. During `LeadAgent.run()`, populate `Company.province`, `Company.city`, and the existing broad `Company.region` from every extracted page before `upsert_company()`. Province/city filtering must therefore operate on harvested company fields, not only on tags.

- [ ] **Step 6: Run focused and full tests, then commit**

```bash
pytest tests/test_query_parser.py tests/test_service.py -v
pytest -q
git add lead_agent/query_parser.py lead_agent/repository.py lead_agent/service.py tests/test_query_parser.py tests/test_service.py
git commit -m "feat: extend deterministic sales query language"
```

---

### Task 5: Transactional sales pipeline and contact protection

**Files:**
- Create: `lead_agent/pipeline.py`
- Modify: `lead_agent/repository.py`
- Create: `tests/test_pipeline.py`

- [ ] **Step 1: Write failing transaction and contact-block tests**

```python
# tests/test_pipeline.py
from datetime import datetime, timezone

import pytest

from lead_agent.models import Company
from lead_agent.pipeline import ContactBlockedError, PermissionDenied, SalesPipeline
from lead_agent.repository import LeadRepository


def test_followup_updates_stage_and_appends_activity_atomically(tmp_path):
    repo = LeadRepository(tmp_path / "pipeline.sqlite3")
    company_id = repo.upsert_company(Company(name="目标企业", canonical_url="https://target.example"))
    user_id = repo.create_user("sales", "销售", "hash", "sales", True, False)
    pipeline = SalesPipeline(repo)
    pipeline.record_followup(
        company_id=company_id,
        user_id=user_id,
        stage="interested",
        result="对无人叉车感兴趣",
        notes="下周发送方案",
        next_action_at="2026-08-20T09:00:00+08:00",
        activity_at=datetime.now(timezone.utc).isoformat(),
    )
    company = repo.get_company(company_id)
    assert company["sales_stage"] == "interested"
    assert company["next_action_at"] == "2026-08-20T09:00:00+08:00"
    assert repo.list_activities(company_id)[0]["user_id"] == user_id


def test_blocked_company_rejects_contact_and_only_admin_can_unblock(tmp_path):
    repo = LeadRepository(tmp_path / "blocked.sqlite3")
    company_id = repo.upsert_company(Company(name="禁联企业", canonical_url="https://stop.example"))
    sales_id = repo.create_user("sales", "销售", "hash", "sales", True, False)
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    pipeline = SalesPipeline(repo)
    pipeline.block_contact(company_id, sales_id, "对方明确拒绝")
    with pytest.raises(ContactBlockedError):
        pipeline.record_followup(company_id, sales_id, "contacted", "再次致电", "", "", "2026-08-13T00:00:00+00:00")
    with pytest.raises(PermissionDenied):
        pipeline.unblock_contact(company_id, sales_id, "sales", "误操作")
    pipeline.unblock_contact(company_id, admin_id, "admin", "管理员核验后解除")
    assert repo.get_company(company_id)["contact_blocked"] == 0
```

- [ ] **Step 2: Run tests and verify the missing service failure**

Run: `pytest tests/test_pipeline.py -v`

Expected: FAIL because `lead_agent.pipeline` is missing.

- [ ] **Step 3: Implement the pipeline with one transaction per action**

`SalesPipeline.record_followup()` must reject an unsupported stage, require `result.strip() or notes.strip()`, reject contact actions when blocked, and execute these statements in one repository transaction:

```sql
UPDATE companies
SET sales_stage=?, last_contact_at=?, next_action_at=?, updated_at=?
WHERE id=?;

INSERT INTO activities
(company_id, user_id, activity_type, result, activity_at, next_action_at, notes, stage_from, stage_to)
VALUES (?, ?, 'followup', ?, ?, ?, ?, ?, ?);
```

Read the current stage in the same transaction before updating, then persist it as `stage_from` and the requested stage as `stage_to`. `block_contact()` sets the flag and appends `contact_blocked`; `unblock_contact()` requires role `admin`, requires a non-empty reason, clears the flag, and appends `contact_unblocked`. Expose `list_due_followups(user_id, before, include_overdue=True)` ordered by `next_action_at`.

Implement a repository `transaction()` context manager so the service never opens two connections for one logical write.

- [ ] **Step 4: Test rollback explicitly**

Add this test and expose the narrow repository injection point it uses:

```python
def test_followup_rolls_back_when_activity_insert_fails(tmp_path, monkeypatch):
    repo = LeadRepository(tmp_path / "rollback.sqlite3")
    company_id = repo.upsert_company(Company(name="回滚企业", canonical_url="https://rollback.example"))
    user_id = repo.create_user("sales", "销售", "hash", "sales", True, False)
    pipeline = SalesPipeline(repo)

    def fail_insert(*args, **kwargs):
        raise RuntimeError("fixture insert failure")

    monkeypatch.setattr(repo, "insert_activity_in_transaction", fail_insert)
    with pytest.raises(RuntimeError, match="fixture insert failure"):
        pipeline.record_followup(
            company_id, user_id, "interested", "有意向", "", "",
            "2026-08-13T00:00:00+00:00",
        )
    assert repo.get_company(company_id)["sales_stage"] == "pending"
    assert repo.list_activities(company_id) == []
```

`insert_activity_in_transaction(db, activity_values)` executes the parameterized activity `INSERT` on the caller's connection and never commits. Run:

`pytest tests/test_pipeline.py -v`

Expected: all pipeline tests pass, including rollback.

- [ ] **Step 5: Run full tests and commit**

```bash
pytest -q
git add lead_agent/pipeline.py lead_agent/repository.py tests/test_pipeline.py
git commit -m "feat: add transactional customer follow-up pipeline"
```

---

### Task 6: Sales dashboard, customer pages, follow-ups, and exports

**Files:**
- Create: `lead_agent/web/routes/sales.py`
- Create: `lead_agent/web/presentation.py`
- Create: `lead_agent/web/templates/dashboard.html`
- Create: `lead_agent/web/templates/partials/company_results.html`
- Create: `lead_agent/web/templates/companies.html`
- Create: `lead_agent/web/templates/company_detail.html`
- Create: `lead_agent/web/templates/followups.html`
- Modify: `lead_agent/web/templates/base.html`
- Modify: `lead_agent/web/app.py`
- Modify: `lead_agent/export.py`
- Create: `tests/web/test_sales_routes.py`
- Modify: `tests/test_export.py`

- [ ] **Step 1: Write failing dashboard and search-route tests**

```python
# tests/web/test_sales_routes.py
def test_dashboard_shows_query_and_due_followups(authenticated_sales_client):
    response = authenticated_sales_client.get("/app")
    assert response.status_code == 200
    assert "今天想找什么客户" in response.text
    assert "今日待跟进" in response.text


def test_search_returns_recognized_and_unknown_conditions(authenticated_sales_client):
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


def test_blocked_company_has_no_phone_link(authenticated_sales_client, blocked_company_id):
    response = authenticated_sales_client.get(f"/companies/{blocked_company_id}")
    assert response.status_code == 200
    assert 'href="tel:' not in response.text
    assert "禁止联系" in response.text


def test_public_phone_link_is_sanitized(authenticated_sales_client, callable_company_id):
    response = authenticated_sales_client.get(f"/companies/{callable_company_id}")
    assert 'href="tel:+862112345678"' in response.text
```

- [ ] **Step 2: Run route tests and verify 404 failures**

Run: `pytest tests/web/test_sales_routes.py -v`

Expected: FAIL because `/app` and sales routes are not registered.

- [ ] **Step 3: Implement authenticated sales routes**

Register these routes with `require_user` on every handler:

```text
GET  /app
GET  /companies
GET  /companies/search?q={query}
GET  /companies/{company_id}
POST /companies/{company_id}/followups
POST /companies/{company_id}/block
POST /companies/{company_id}/unblock     # require_admin
GET  /followups
GET  /exports/leads.csv
GET  /exports/leads.xlsx
```

POST handlers must validate CSRF and call `SalesPipeline`; they must not execute SQL directly. For HTMX requests, return `partials/company_results.html`; otherwise render the full page. A missing company returns 404. A blocked company never renders a `tel:` anchor.

Implement `normalize_public_phone(value)` in `presentation.py`: select the first phone when multiple values are separated by comma, slash, semicolon, or newline; remove spaces, parentheses, and hyphens; convert a leading Chinese fixed-line `0` number to `+86` plus the digits; convert an 11-digit mobile number to `+86` plus the digits; accept an existing leading `+`; return an empty string for any value containing letters or fewer than seven digits. Templates use only this return value in `tel:` URLs and show the original public text separately.

- [ ] **Step 4: Add failing export-safety tests**

```python
def test_export_columns_include_sales_and_source_fields_but_not_auth_fields(tmp_path):
    rows = [{
        "name": "目标企业", "sales_stage": "interested", "assigned_user": "小林",
        "last_contact_at": "2026-08-13", "next_action_at": "2026-08-20",
        "source_urls": "https://target.example/about", "password_hash": "never-export",
    }]
    output = export_csv(rows, tmp_path / "leads.csv").read_text(encoding="utf-8-sig")
    assert "sales_stage" in output
    assert "source_urls" in output
    assert "never-export" not in output
    assert "公开企业页面" in output
```

- [ ] **Step 5: Update export columns and filtered repository export**

Use this safe column list:

```python
EXPORT_COLUMNS = [
    "name", "canonical_url", "region", "province", "city", "tags", "description",
    "public_phone", "public_email", "contact_form_url", "score", "score_breakdown_json",
    "verification_status", "sales_stage", "assigned_user", "last_contact_at",
    "next_action_at", "notes", "source_urls", "last_crawled_at", "data_use_note",
]
```

`LeadRepository.export_rows(filters, include_blocked=False)` must export the same filtered set shown in the UI and default to excluding blocked companies. Set `data_use_note` to `信息来自公开企业页面，需要人工核验，不代表对方已同意营销联系。`.

`export._prepare_row()` must also apply that disclaimer as a default so direct CSV/XLSX exports cannot omit it.

- [ ] **Step 6: Run focused tests and full regression**

```bash
pytest tests/web/test_sales_routes.py tests/test_export.py -v
pytest -q
```

- [ ] **Step 7: Commit sales functionality**

```bash
git add lead_agent/web/routes/sales.py lead_agent/web/templates lead_agent/web/app.py lead_agent/export.py lead_agent/repository.py tests/web/test_sales_routes.py tests/test_export.py
git commit -m "feat: add sales dashboard follow-ups and exports"
```

---

### Task 7: Admin users, safe source management, and single crawl runner

**Files:**
- Modify: `lead_agent/policy.py`
- Create: `lead_agent/crawl_manager.py`
- Modify: `lead_agent/repository.py`
- Create: `lead_agent/web/routes/admin.py`
- Create: `lead_agent/web/templates/admin/sources.html`
- Create: `lead_agent/web/templates/admin/crawls.html`
- Create: `lead_agent/web/templates/admin/users.html`
- Modify: `lead_agent/web/app.py`
- Create: `tests/test_crawl_manager.py`
- Create: `tests/web/test_admin_routes.py`

- [ ] **Step 1: Write failing public-source validation tests**

```python
def test_seed_validation_rejects_local_private_and_credential_urls(monkeypatch):
    from lead_agent.policy import validate_public_seed_url

    def fixture_resolver(host, port, *args, **kwargs):
        mapping = {
            "internal.example": "10.0.0.8",
            "public.example": "93.184.216.34",
        }
        return [(2, 1, 6, "", (mapping.get(host, host), port or 443))]

    for url in ("file:///etc/passwd", "http://localhost/admin", "https://user:pass@example.com/", "https://10.0.0.8/", "https://internal.example/"):
        try:
            validate_public_seed_url(url, resolver=fixture_resolver)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe URL accepted: {url}")
    assert validate_public_seed_url("https://public.example/", resolver=fixture_resolver) == "https://public.example/"
```

- [ ] **Step 2: Run the test and verify the function is missing**

Run: `pytest tests/test_policy.py -v`

Expected: FAIL importing `validate_public_seed_url`.

- [ ] **Step 3: Implement network-safe seed validation**

`validate_public_seed_url(url, resolver=socket.getaddrinfo)` must:

- accept only absolute HTTP/HTTPS URLs;
- reject URL usernames and passwords;
- reject `localhost`, `.localhost`, `.local`, and empty hostnames;
- resolve all addresses and reject any loopback, private, link-local, multicast, reserved, or unspecified IP;
- return the normalized URL only when every resolved address is public.

Call the same validation immediately before every network fetch, not only when saving the source, to reduce DNS-rebinding risk.

- [ ] **Step 4: Write failing crawl-manager concurrency and failure tests**

```python
# tests/test_crawl_manager.py
from threading import Event

from lead_agent.crawl_manager import CrawlAlreadyRunning, CrawlManager
from lead_agent.repository import LeadRepository


def test_only_one_crawl_runs_and_failures_are_persisted(tmp_path):
    repo = LeadRepository(tmp_path / "crawl.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source("测试入口", "https://public.example/", "company_url", admin_id)
    started, release = Event(), Event()

    def runner(*args, **kwargs):
        started.set()
        release.wait(timeout=2)
        raise RuntimeError("fixture failure")

    manager = CrawlManager(repo, runner=runner)
    run_id = manager.start([source_id], requested_by_user_id=admin_id)
    assert started.wait(timeout=1)
    try:
        manager.start([source_id], requested_by_user_id=admin_id)
    except CrawlAlreadyRunning:
        pass
    else:
        raise AssertionError("second crawl was accepted")
    release.set()
    manager.wait(run_id, timeout=2)
    assert repo.get_crawl_run(run_id)["status"] == "failed"


def test_retry_failures_creates_a_new_run_for_failed_urls(tmp_path):
    repo = LeadRepository(tmp_path / "retry.sqlite3")
    admin_id = repo.create_user("admin", "管理员", "hash", "admin", True, False)
    source_id = repo.create_crawl_source("入口", "https://public.example/", "company_url", admin_id)
    old_run = repo.create_crawl_run(admin_id, [source_id])
    repo.finish_crawl_run(old_run, "partial", 1, 0, 0, 1, "部分失败")
    repo.add_crawl_failure(old_run, source_id, "https://public.example/contact", "timeout")
    captured = []
    manager = CrawlManager(repo, runner=lambda seeds, run_id: captured.extend(seed.url for seed in seeds))
    new_run = manager.retry_failures(old_run, requested_by_user_id=admin_id)
    manager.wait(new_run, timeout=2)
    assert captured == ["https://public.example/contact"]
```

- [ ] **Step 5: Implement `CrawlManager` and persistent run updates**

Use one `threading.Lock` and one daemon worker thread. `start()` creates a `running` record before starting the worker; the worker calls an injected runner, updates counts, stores individual failures, and always releases the lock in `finally`. Add `retry_failures(run_id, requested_by_user_id)` that validates each failed URL again and creates a separate run containing only those URLs. Add `mark_stale_crawls_failed()` and call it during application startup.

The production runner converts enabled `crawl_sources` to `SeedSource`, calls `LeadAgent.run()`, and persists pages seen, companies saved, skipped URLs, failure count, and failure messages.

- [ ] **Step 6: Add failing admin authorization and CSRF tests**

```python
def test_admin_can_add_source_and_sales_cannot(authenticated_admin_client, authenticated_sales_client):
    page = authenticated_admin_client.get("/admin/sources")
    csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
    response = authenticated_admin_client.post(
        "/admin/sources",
        data={"name": "公开企业官网", "url": "https://example.com/", "source_type": "company_url", "csrf_token": csrf},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert authenticated_sales_client.get("/admin/sources").status_code == 403


def test_admin_assigns_verifies_and_merges_duplicate(authenticated_admin_client, seeded_duplicate_ids, sales_user_id):
    kept_id, duplicate_id = seeded_duplicate_ids
    page = authenticated_admin_client.get(f"/companies/{kept_id}")
    csrf = page.text.split('name="csrf_token" value="')[1].split('"')[0]
    assert authenticated_admin_client.post(
        f"/admin/companies/{kept_id}/assign",
        data={"assigned_user_id": sales_user_id, "csrf_token": csrf},
    ).status_code == 200
    assert authenticated_admin_client.post(
        f"/admin/companies/{kept_id}/verify",
        data={"csrf_token": csrf},
    ).status_code == 200
    merged = authenticated_admin_client.post(
        f"/admin/companies/{duplicate_id}/merge",
        data={"keep_company_id": kept_id, "reason": "官网和地址一致", "csrf_token": csrf},
    )
    assert merged.status_code == 200
    assert "已合并" in merged.text
```

- [ ] **Step 7: Implement admin routes and templates**

All `/admin/*` routes require `require_admin`. Implement these exact actions:

```text
GET/POST /admin/sources
POST     /admin/sources/{source_id}/toggle
GET      /admin/crawls
POST     /admin/crawls
GET      /admin/crawls/{run_id}
POST     /admin/crawls/{run_id}/retry-failures
GET      /admin/users
POST     /admin/users
POST     /admin/users/{user_id}/toggle
POST     /admin/users/{user_id}/reset-password
POST     /admin/companies/{company_id}/assign
POST     /admin/companies/{company_id}/verify
POST     /admin/companies/{duplicate_id}/merge
```

Creating the sales account requires a unique username, display name, and a generated 16-character temporary password. Password reset follows the same temporary-password behavior: store only its hash, set `must_change_password=1`, and display the temporary password exactly once in the response page; never log it.

Add repository methods with these signatures (implement each method fully in `repository.py`):

```python
assign_company(company_id: int, user_id: int, db: sqlite3.Connection | None = None) -> None
verify_company(company_id: int, db: sqlite3.Connection | None = None) -> None
merge_company(duplicate_id: int, keep_id: int, admin_user_id: int, reason: str) -> None
```

`merge_company()` must run in one transaction: reject equal IDs and a blank reason; move tags with `INSERT OR IGNORE`; move evidence with conflict-safe inserts; reassign activities to the kept company; set the duplicate row's `duplicate_of_id` to the kept ID and `sales_stage='invalid'`; append an audit activity on the kept company containing the duplicate ID and reason. Do not delete either row. `assign_company()` requires an enabled sales or admin user. `verify_company()` sets `verification_status='verified'` and appends an audit activity.

The admin sources page also lists `open` duplicate candidates with “合并” and “不是同一企业” actions. Dismissing a candidate sets `status='dismissed'` and appends an audit activity; merging sets all candidates for that duplicate pair to `merged`.

- [ ] **Step 8: Run focused and full tests, then commit**

```bash
pytest tests/test_policy.py tests/test_crawl_manager.py tests/web/test_admin_routes.py -v
pytest -q
git add lead_agent/policy.py lead_agent/crawler.py lead_agent/crawl_manager.py lead_agent/repository.py lead_agent/web/routes/admin.py lead_agent/web/templates/admin lead_agent/web/app.py tests/test_policy.py tests/test_crawl_manager.py tests/web/test_admin_routes.py
git commit -m "feat: add administrator crawl and user controls"
```

---

### Task 8: Distinctive responsive interface and local assets

**Files:**
- Modify: `lead_agent/web/templates/base.html`
- Modify: `lead_agent/web/templates/login.html`
- Modify: `lead_agent/web/templates/dashboard.html`
- Modify: `lead_agent/web/templates/companies.html`
- Modify: `lead_agent/web/templates/company_detail.html`
- Modify: `lead_agent/web/templates/followups.html`
- Modify: `lead_agent/web/templates/admin/*.html`
- Create: `lead_agent/web/static/css/app.css`
- Create: `lead_agent/web/static/js/app.js`
- Create: `lead_agent/web/static/vendor/htmx.min.js`
- Create: `lead_agent/web/static/fonts/LICENSES.md`
- Add: `lead_agent/web/static/fonts/*.woff2`
- Modify: `lead_agent/web/app.py`
- Modify: `tests/web/test_app.py`

- [ ] **Step 1: Add failing asset and responsive-markup tests**

```python
def test_dashboard_uses_local_assets_and_mobile_navigation(authenticated_sales_client):
    response = authenticated_sales_client.get("/app")
    assert response.status_code == 200
    assert 'src="/static/vendor/htmx.min.js"' in response.text
    assert 'href="/static/css/app.css"' in response.text
    assert 'class="mobile-nav"' in response.text
    assert "https://cdn" not in response.text


def test_static_css_contains_design_tokens(web_client):
    css = web_client.get("/static/css/app.css")
    assert css.status_code == 200
    assert "--warehouse-ink: #172430" in css.text
    assert "--route-blue: #0b69a3" in css.text
    assert "--safety-yellow: #f2a72d" in css.text
    assert "@media (max-width: 48rem)" in css.text
    assert "prefers-reduced-motion" in css.text
```

- [ ] **Step 2: Run the focused tests and verify missing assets fail**

Run: `pytest tests/web/test_app.py -v`

Expected: FAIL because static assets and mobile navigation do not exist.

- [ ] **Step 3: Vendor HTMX and font assets with licenses**

Copy the minified HTMX 2.x distribution from the official `bigskysoftware/htmx` release into `static/vendor/htmx.min.js`, retain its MIT license in `static/vendor/LICENSE-htmx.txt`, and do not load any public CDN. Add a locally subsetted `MiSans` build for `display.woff2`, Google Fonts' `Noto Sans SC` for `body.woff2`, and IBM's `IBM Plex Mono` for `mono.woff2`; record the exact upstream repository or official download page, pinned release/commit, source file, subset command, and license for each in `static/fonts/LICENSES.md`. Before adding any font file, inspect its license and stop that asset step if local redistribution is not allowed; in that case keep the documented system fallback rather than substituting an unreviewed font. The CSS fallback chain must remain usable when a font fails:

```css
@font-face { font-family: "Lead Display"; src: url("../fonts/display.woff2") format("woff2"); font-display: swap; }
@font-face { font-family: "Lead Body"; src: url("../fonts/body.woff2") format("woff2"); font-display: swap; }
@font-face { font-family: "Lead Mono"; src: url("../fonts/mono.woff2") format("woff2"); font-display: swap; }
```

- [ ] **Step 4: Implement the design tokens and responsive layout**

Start `app.css` with the approved tokens:

```css
:root {
  --warehouse-ink: #172430;
  --route-blue: #0b69a3;
  --safety-yellow: #f2a72d;
  --steel-mist: #edf2f5;
  --rack-line: #cbd8e0;
  --success-green: #3b7657;
  --risk-red: #b64b43;
  --surface: #ffffff;
  --focus: #f2a72d;
}
```

Desktop uses a 196px dark sidebar, query-first main area, result table, and follow-up route panel. At `max-width: 48rem`, hide the sidebar, use a fixed four-item bottom navigation, transform rows into cards, keep all touch targets at least 44px, and add bottom padding for the navigation. Add visible `:focus-visible` outlines and disable nonessential transitions in `@media (prefers-reduced-motion: reduce)`.

Use safety yellow only for next actions, overdue indicators, and route markers. Do not add generic gradient statistic cards, decorative gears, or warning stripes.

- [ ] **Step 5: Add plain-language empty and failure states**

Every template must tell the user what to do next. Use exact phrases:

- No results: `没有找到符合全部条件的客户。可以降低评分或减少一个行业条件。`
- No public contact: `暂未发现企业公开联系方式，请先查看来源页面核验。`
- Query parse gap: `未识别内容不会参与筛选。`
- Export failure: `未生成文件，请重新筛选后再试。`
- Crawl partial failure: `成功数据已保存，可在失败详情中单独重试。`

- [ ] **Step 6: Run automated UI checks**

Run: `pytest tests/web -v`

Expected: all Web tests pass and all assets return HTTP 200.

- [ ] **Step 7: Perform browser viewport review**

Start: `uvicorn lead_agent.web.app:create_app --factory --host 127.0.0.1 --port 8000`

Inspect authenticated pages at 390×844, 768×1024, and 1440×900. Verify no unintended horizontal scrolling, keyboard focus is visible, blocked clients have no phone link, tables become cards on mobile, and the bottom navigation does not cover the last control. Capture one desktop and one mobile screenshot under `docs/qa/`.

- [ ] **Step 8: Commit the interface**

```bash
git add lead_agent/web/static lead_agent/web/templates lead_agent/web/app.py tests/web docs/qa
git commit -m "feat: add responsive industrial sales interface"
```

---

### Task 9: 香港单机部署、数据库备份/恢复、文档和最终验收

**Files:**
- Create: `scripts/backup_sqlite.py`
- Create: `scripts/restore_sqlite.py`
- Create: `tests/test_backup.py`
- Create: `Dockerfile`
- Create: `compose.yaml`
- Create: `.dockerignore`
- Create: `deploy/Caddyfile`
- Create: `deploy/crontab.example`
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `pyproject.toml`

- [ ] **Step 1: Write failing backup retention and restore tests**

```python
# tests/test_backup.py
import sqlite3

from scripts.backup_sqlite import create_backup
from scripts.restore_sqlite import restore_backup


def test_backup_is_consistent_retains_14_and_restores(tmp_path):
    source = tmp_path / "leads.sqlite3"
    backups = tmp_path / "backups"
    with sqlite3.connect(source) as db:
        db.execute("CREATE TABLE marker(value TEXT)")
        db.execute("INSERT INTO marker VALUES ('original')")
    created = create_backup(source, backups, retain=14, now_name="20260813T010000Z")
    for index in range(20):
        create_backup(source, backups, retain=14, now_name=f"20260814T{index:06d}Z")
    assert created.exists() is False
    assert len(list(backups.glob("*.sqlite3"))) == 14

    latest = sorted(backups.glob("*.sqlite3"))[-1]
    restored = tmp_path / "restored.sqlite3"
    restore_backup(latest, restored)
    with sqlite3.connect(restored) as db:
        assert db.execute("SELECT value FROM marker").fetchone()[0] == "original"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
```

- [ ] **Step 2: Run backup tests and verify imports fail**

Run: `pytest tests/test_backup.py -v`

Expected: FAIL because backup scripts are missing.

- [ ] **Step 3: Implement SQLite online backup and guarded restore**

`create_backup(source, destination_dir, retain, now_name=None)` must use `sqlite3.Connection.backup()`, run `PRAGMA integrity_check` on the created file, set file mode `0o600`, and retain the newest N files.

`restore_backup(backup, target)` must integrity-check the backup first, create `target.with_suffix('.pre-restore.sqlite3')` from the current target when it exists, restore through SQLite's backup API into a temporary file, then atomically replace the target.

Both scripts expose argparse CLIs and return nonzero on missing files or failed integrity checks.

- [ ] **Step 4: Add production environment keys without real secrets**

Replace `.env.example` with names and safe empty/example values only:

```dotenv
LEAD_AGENT_DB=/data/leads.sqlite3
LEAD_AGENT_SESSION_SECRET=
LEAD_AGENT_ADMIN_USER=admin
LEAD_AGENT_ADMIN_PASSWORD=
LEAD_AGENT_SECURE_COOKIES=1
LEAD_AGENT_DOMAIN=leads.example.com
```

Do not add `OPENAI_API_KEY`; the confirmed MVP has no model integration.

- [ ] **Step 5: Add single-instance Docker and Caddy configuration**

The `Dockerfile` must use a slim Python base, install the package, create a non-root `leadagent` user, copy the app, declare `/data` and `/backups`, and run:

```dockerfile
CMD ["uvicorn", "lead_agent.web.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
```

`compose.yaml` must define exactly one `app` replica, one `caddy` service, named persistent volumes for data/backups/Caddy state, an internal app port only, and host ports 80/443 only on Caddy. Add an app healthcheck against `/healthz`.

`deploy/Caddyfile` must be:

```caddyfile
{$LEAD_AGENT_DOMAIN} {
    encode zstd gzip
    reverse_proxy app:8000
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "strict-origin-when-cross-origin"
    }
}
```

`deploy/crontab.example` runs the backup CLI daily and writes only success/failure metadata to the log.

- [ ] **Step 6: Update the Chinese operator documentation**

Update `README.md` with:

- local virtual environment and first startup;
- required environment variables and secret generation command;
- administrator creation and forced password change;
- sales workflow and administrator workflow;
- source-collection legal/safety boundary;
- Docker deployment and DNS prerequisite;
- daily backup command, restore rehearsal, and rollback steps;
- explicit statement that the sales user does not need Codex.

- [ ] **Step 7: Run all automated verification**

```bash
pytest -q
python -m compileall -q lead_agent scripts
docker compose config --quiet
docker build -t integrator-lead-agent:test .
```

Expected: zero test failures, compile exit 0, valid Compose configuration, and successful image build.

- [ ] **Step 8: Run container smoke tests**

```bash
LEAD_AGENT_DOMAIN=:80 LEAD_AGENT_SECURE_COOKIES=0 docker compose up -d --build
curl --fail http://127.0.0.1/healthz
docker compose logs --no-color app
docker compose down
```

Expected: local Caddy runs in HTTP-only test mode, the health endpoint returns `{"status":"ok"}`, and app logs contain no traceback, password, session secret, or full export content. Production deployment uses the real Hong Kong server domain and restores `LEAD_AGENT_SECURE_COOKIES=1`.

- [ ] **Step 9: Complete the acceptance checklist**

Verify each item against `docs/superpowers/specs/2026-08-13-sales-web-mvp-design.md`:

1. Admin and sales login, logout, disabled account, password change, and session expiry.
2. Sales receives 403 for all admin pages and actions.
3. Nationwide/region/province/city, capability, industry, score, stage, exclusion, and quantity queries.
4. Recognized and unknown query content displayed separately.
5. Follow-up stage, notes, next date, history, overdue list, duplicate-contact reminder.
6. Contact-block hides dialing, blocks contact activities, defaults out of search/export, and requires admin reason to unblock.
7. Admin source validation, one active crawl, partial failure persistence, and stale-run recovery.
8. CSV and Excel open with source URLs and public-information disclaimer.
9. 390px, 768px, and 1440px browser review.
10. HTTPS routing configuration and a successful backup-to-restored-login rehearsal.

- [ ] **Step 10: Commit deployment and handoff**

```bash
git add scripts tests/test_backup.py Dockerfile compose.yaml .dockerignore deploy .env.example README.md pyproject.toml
git commit -m "feat: add production deployment and data recovery"
git status --short
```

Expected: clean working tree. Do not deploy to a paid server until the user supplies the chosen server and domain and explicitly asks for deployment.

---

## Final plan self-review map

| Design requirement | Implemented by |
|---|---|
| FastAPI single-instance architecture | Tasks 1, 9 |
| Legacy SQLite migration and do-not-contact protection | Task 2 |
| Password login, sessions, CSRF, rate limit, roles | Task 3 |
| Deterministic Chinese conversation and 查询历史 | Task 4 |
| Transactional follow-up and next-action reminders | Task 5 |
| Sales dashboard, detail, dialing, exports | Task 6 |
| Public-source policy and manual administrator crawl | Task 7 |
| Approved desktop/mobile visual design and accessibility | Task 8 |
| 香港服务器、HTTPS、Docker、备份、恢复、documentation | Task 9 |
| Regression, responsive, security, and recovery acceptance | Tasks 1–9 |

All production behavior is introduced after a failing test. Existing crawler tests run after every task. Paid infrastructure deployment remains outside implementation authority until the user supplies the target server/domain and requests that external change.
