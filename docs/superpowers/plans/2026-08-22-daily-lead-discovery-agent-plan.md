# 每日公开获客 Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有客户库和公开网页抓取能力之上，增加一个可由每日任务触发的公开线索发现 Agent，同时识别系统集成商和终端企业，并把结果送入可审核、可分配的新增线索队列。

**Architecture:** 新增一个可替换的公开发现适配器，将“地区 + 客群 + 能力/需求 + 行业”关键词组合转换成候选 URL；发现结果经过现有 `PublicSiteCrawler` 的公开 URL 策略、限速和提取流程，再由独立的客群分类器、证据评分和去重逻辑入库。每日运行采用一次性 CLI/Docker 任务，由主机 cron 触发，避免把不可靠的长周期调度器放进单 worker Web 进程。

**Tech Stack:** Python 3.11+, SQLite migrations, `httpx`, FastAPI/Jinja2/HTMX, existing `PublicSiteCrawler`, Docker Compose profile, pytest.

---

## 文件边界

- `lead_agent/discovery.py`：关键词矩阵、发现查询、发现候选和可插拔 provider 协议；不写数据库。
- `lead_agent/discovery_manager.py`：一次发现任务的编排、预算、去重、抓取、分类、入库和运行统计。
- `lead_agent/classification.py`：集成商/终端企业/待审核分类，以及可解释的能力/需求证据。
- `lead_agent/models.py`：新增发现领域对象和客群枚举。
- `lead_agent/config.py`、`lead_agent/web/config.py`：发现任务配置和 provider 凭据读取。
- `lead_agent/migrations.py`、`lead_agent/repository.py`：新增字段、主题、批次和审核队列的持久化接口。
- `lead_agent/cli.py`：新增一次性 `discover` 命令，支持手动小规模验收和 cron 调用。
- `lead_agent/web/routes/admin.py`、`lead_agent/web/routes/sales.py`：管理员任务页和销售“今日新增”页。
- `lead_agent/web/templates/admin/discovery.html`、`lead_agent/web/templates/partials/new_leads.html`、`lead_agent/web/templates/dashboard.html`：中文界面。
- `lead_agent/web/static/css/app.css`：新增审核队列和客群徽标样式。
- `compose.yaml`、`deploy/production.env.example`、`deploy/crontab.example`：生产一次性发现任务、配置和每日调度。
- `README.md`：配置、首次运行、provider 凭据、合规边界和验收流程。
- `tests/test_discovery.py`、`tests/test_classification.py`、`tests/test_discovery_manager.py`：纯逻辑和编排测试。
- `tests/test_migrations.py`、`tests/test_repository.py`、`tests/test_deployment.py`：持久化和容器配置回归测试。
- `tests/web/test_admin_routes.py`、`tests/web/test_sales_routes.py`：页面权限、审核和销售可见性测试。

## Provider 约定

第一版不把某个搜索站点的 HTML 页面抓取硬编码进业务流程。实现一个 HTTP JSON provider 接口，读取 `LEAD_AGENT_DISCOVERY_ENDPOINT` 和 `LEAD_AGENT_DISCOVERY_API_KEY_FILE`，将 provider 返回的公开搜索结果标准化为 URL、标题和摘要；未配置 endpoint 时，CLI 明确报错并不启动空任务。这样可以接入用户合法授权的公开搜索服务，也不会把登录平台、验证码或私有数据带入系统。固定公开入口仍由现有 `/admin/sources` 流程提供补充。

### Task 1: Add domain types and database fields

**Files:**
- Modify: `lead_agent/models.py`
- Modify: `lead_agent/migrations.py`
- Modify: `lead_agent/repository.py`
- Test: `tests/test_migrations.py`
- Test: `tests/test_repository.py`

- [ ] **Step 1: Write failing migration and repository tests**

Add tests that initialize an old-style database and assert `companies` receives `lead_type`, `review_status`, `discovery_batch_id`, `discovery_query`, and `discovered_at`; assert repository methods can create a batch, insert a candidate, list pending candidates, and preserve two different evidence URLs for one company.

Use this shape in the new tests:

```python
batch_id = repo.create_discovery_batch(
    requested_by_user_id=admin_id,
    query_count=6,
    provider="test",
)
company_id = repo.upsert_company(Company(
    name="演示集成商",
    canonical_url="https://integrator.example/",
    lead_type="integrator",
    review_status="pending_review",
    discovery_batch_id=batch_id,
    discovery_query="江苏 AGV 系统集成商",
))
pending = repo.list_pending_leads(limit=10)
assert [row["id"] for row in pending] == [company_id]
```

- [ ] **Step 2: Run the focused tests and verify they fail**

Run: `pytest tests/test_migrations.py tests/test_repository.py -q`

Expected: failures for the missing columns and repository methods, while the existing unrelated tests continue to run.

- [ ] **Step 3: Implement the migration and typed values**

Add `LeadType` (`integrator`, `end_customer`, `pending_review`) and `ReviewStatus` (`pending_review`, `verified`, `assigned`, `contacted`, `invalid`) in `models.py`. In migration version one, add non-null `lead_type` defaulting to `pending_review`, `review_status` defaulting to `pending_review`, nullable `discovery_batch_id`, `discovery_query` defaulting to empty text, and nullable `discovered_at`; add indexes on `(review_status, discovered_at)` and `(lead_type, score)`.

Add repository methods with these exact responsibilities: `create_discovery_batch`, `finish_discovery_batch`, `get_discovery_batch`, `list_discovery_batches`, `list_pending_leads`, `update_lead_review`, and `attach_discovery_evidence`. `list_pending_leads` must filter blocked contacts and order by score descending then discovery time descending. `update_lead_review` must accept only the enum values and update `assigned_user_id` only when an enabled admin or sales user is supplied.

- [ ] **Step 4: Run focused tests and the migration suite**

Run: `pytest tests/test_migrations.py tests/test_repository.py -q`

Expected: all focused tests pass and pre-existing migration versions still apply to a fresh database and an existing database.

- [ ] **Step 5: Commit the persistence boundary**

```bash
git add lead_agent/models.py lead_agent/migrations.py lead_agent/repository.py tests/test_migrations.py tests/test_repository.py
git commit -m "feat: persist discovered lead review state"
```

### Task 2: Build keyword generation and the discovery provider boundary

**Files:**
- Create: `lead_agent/discovery.py`
- Modify: `lead_agent/config.py`
- Test: `tests/test_discovery.py`

- [ ] **Step 1: Write failing keyword and provider tests**

Cover deterministic rotation, duplicate query removal, both lead types, and provider normalization:

```python
def test_keyword_matrix_contains_both_customer_types_and_rotates_regions():
    matrix = KeywordMatrix(regions=("华东", "华南"), industries=("汽车",), capabilities=("AGV",))
    queries = matrix.for_day(date(2026, 8, 22), limit=4)
    assert {query.lead_type for query in queries} == {"integrator", "end_customer"}
    assert len({query.text for query in queries}) == 4

def test_provider_drops_invalid_and_duplicate_results():
    provider = JsonDiscoveryProvider(endpoint="https://search.example/api", api_key="key")
    results = provider.normalize({"results": [
        {"url": "https://example.com/a", "title": "A", "snippet": "公开页面"},
        {"url": "https://example.com/a#top", "title": "A2", "snippet": "重复"},
        {"url": "javascript:alert(1)", "title": "坏链接", "snippet": ""},
    ])
    assert [result.url for result in results] == ["https://example.com/a"]
```

- [ ] **Step 2: Run the focused tests and verify they fail**

Run: `pytest tests/test_discovery.py -q`

Expected: import and behavior failures because the discovery objects do not exist.

- [ ] **Step 3: Implement deterministic discovery objects**

Define frozen dataclasses `DiscoveryQuery` and `DiscoveryCandidate`, a `DiscoveryProvider` protocol with `search(query, limit)`, and `KeywordMatrix`. Generate finite combinations of region, lead type, capability/need, and industry; rotate the region and lead-type starting indexes using the supplied date; deduplicate by normalized text; never generate more than the requested limit.

Implement `JsonDiscoveryProvider` with an injected `httpx.Client` factory. Send only query text, page/limit and API key to the configured endpoint; accept a JSON object with a `results` list; normalize only absolute HTTP(S) URLs, strip fragments, reject unsupported schemes, and deduplicate URLs. Do not log the API key, full response body, or query results containing private data.

Extend `CrawlConfig`/web settings with `discovery_daily_query_limit`, `discovery_candidates_per_query`, `discovery_max_pages`, `discovery_endpoint`, and a secret-file path. Reject a configured daily task without an endpoint and API key at startup of the CLI command, not at import time.

- [ ] **Step 4: Run the focused tests**

Run: `pytest tests/test_discovery.py -q`

Expected: all keyword, normalization, limit, and missing-config tests pass.

- [ ] **Step 5: Commit the provider boundary**

```bash
git add lead_agent/discovery.py lead_agent/config.py tests/test_discovery.py
git commit -m "feat: add public lead discovery provider"
```

### Task 3: Classify, score, and orchestrate discovered candidates

**Files:**
- Create: `lead_agent/classification.py`
- Create: `lead_agent/discovery_manager.py`
- Modify: `lead_agent/scoring.py`
- Modify: `lead_agent/service.py`
- Test: `tests/test_classification.py`
- Test: `tests/test_discovery_manager.py`

- [ ] **Step 1: Write failing classification and orchestration tests**

Test that integrator phrases and end-customer demand phrases classify correctly, ambiguous pages remain pending review, every result keeps evidence, duplicate domains are fetched once, and one provider failure does not prevent other queries from finishing. Use injected provider, fetcher, repository, and clock; no real network calls.

```python
def test_classifies_integrator_from_capability_evidence():
    result = classify_lead("苏州 AGV、WMS/WCS 系统集成服务商", "公开页面摘要")
    assert result.lead_type == "integrator"
    assert {"AGV", "WMS", "WCS"} <= set(result.matched_terms)

def test_ambiguous_candidate_stays_pending_review():
    result = classify_lead("智能制造企业", "公司介绍")
    assert result.lead_type == "pending_review"

def test_manager_continues_after_one_query_fails(tmp_path):
    report = manager.run(date(2026, 8, 22))
    assert report.failed_queries == 1
    assert report.saved_candidates >= 1
    assert repo.get_discovery_batch(report.batch_id)["status"] == "partial"
```

- [ ] **Step 2: Run the focused tests and verify they fail**

Run: `pytest tests/test_classification.py tests/test_discovery_manager.py -q`

Expected: missing classifier/manager failures.

- [ ] **Step 3: Implement explainable classification**

Create `ClassificationResult` with `lead_type`, `matched_terms`, `industry_terms`, `demand_terms`, and `confidence`. Use explicit term sets rather than an opaque model. Integrator rules require at least one capability term plus one integration/service term; end-customer rules require at least one industry term plus one demand/project term. If both match, retain both evidence groups and select the higher-confidence type; if confidence is below the configured threshold, use `pending_review`.

Update scoring to accept the classification result and add points for type-specific evidence, public business contact completeness, location, and source freshness. Keep the score bounded to 0–100 and serialize the breakdown so the UI can explain it.

- [ ] **Step 4: Implement `DiscoveryManager.run`**

The manager must: create one batch; generate bounded queries; call the provider; normalize and deduplicate candidates; validate every URL with `validate_public_seed_url`; use `PublicSiteCrawler`/`extract_page` with the existing policy and injected fetcher; classify extracted text; upsert the company with batch/query metadata; attach tags and evidence; skip blocked/invalid pages; persist per-query failures; and finish the batch as `completed`, `partial`, or `failed`. It must not enqueue a candidate directly as sales-contactable unless its review status is `pending_review` or `verified` according to the configured policy.

- [ ] **Step 5: Run focused tests and the existing crawl suite**

Run: `pytest tests/test_classification.py tests/test_discovery_manager.py tests/test_crawler.py tests/test_crawl_manager.py tests/test_scoring.py -q`

Expected: all new tests pass and the existing crawler safety, redirect, retry, scoring, and run-state tests remain green.

- [ ] **Step 6: Commit discovery orchestration**

```bash
git add lead_agent/classification.py lead_agent/discovery_manager.py lead_agent/scoring.py lead_agent/service.py tests/test_classification.py tests/test_discovery_manager.py
git commit -m "feat: classify and persist discovered leads"
```

### Task 4: Add the daily CLI task and production scheduling

**Files:**
- Modify: `lead_agent/cli.py`
- Modify: `compose.yaml`
- Modify: `deploy/production.env.example`
- Modify: `deploy/crontab.example`
- Modify: `Dockerfile`
- Test: `tests/test_cli.py`
- Test: `tests/test_deployment.py`

- [ ] **Step 1: Write failing CLI and deployment tests**

Assert `lead-agent discover --db ... --date ... --limit ...` invokes the manager, returns non-zero with a concise message when provider configuration is missing, prints only run counts, and does not expose API key text. Assert the compose discovery service mounts only the app data volume, receives the provider secret, has network access for its own task, runs non-root with dropped capabilities, and the cron example invokes the one-shot profile once per day.

- [ ] **Step 2: Run focused tests and verify they fail**

Run: `pytest tests/test_cli.py tests/test_deployment.py -q`

Expected: failures for the missing `discover` command and compose service.

- [ ] **Step 3: Implement the one-shot command**

Add a `discover` subcommand with `--db`, optional `--date`, optional `--query-limit`, and `--candidate-limit`. Load settings, create the provider and `DiscoveryManager`, run once, print `批次、查询、候选、保存、跳过、失败` counts, and return exit code 1 only when the batch has no usable result due to configuration or total failure. Keep API key values out of `argparse` help and logs.

- [ ] **Step 4: Add the Compose profile and cron entry**

Add a `discover` service using the existing app image and `/data` volume, with a `discover` profile, `network_mode` suitable for outbound public web requests, no root user, `cap_drop: [ALL]`, `no-new-privileges`, read-only root filesystem and a small tmpfs. Mount the provider API key as a Docker secret and expose only the required `LEAD_AGENT_*` configuration. Add a daily cron line after backup that runs `docker compose --profile discover run --rm discover` and writes only success/failure metadata to syslog.

- [ ] **Step 5: Run CLI and Compose verification**

Run: `pytest tests/test_cli.py tests/test_deployment.py -q` and `docker compose --env-file deploy/production.env config --quiet` with explicit temporary secret files.

Expected: focused tests pass and Compose exits with status 0 without showing secrets.

- [ ] **Step 6: Commit the daily task**

```bash
git add lead_agent/cli.py Dockerfile compose.yaml deploy/production.env.example deploy/crontab.example tests/test_cli.py tests/test_deployment.py
git commit -m "feat: schedule daily public lead discovery"
```

### Task 5: Add the admin discovery and review queue

**Files:**
- Modify: `lead_agent/web/routes/admin.py`
- Create: `lead_agent/web/templates/admin/discovery.html`
- Create: `lead_agent/web/templates/partials/pending_leads.html`
- Modify: `lead_agent/web/templates/base.html`
- Modify: `lead_agent/web/static/css/app.css`
- Test: `tests/web/test_admin_routes.py`

- [ ] **Step 1: Write failing route tests**

Test admin-only access to `/admin/discovery`, the batch summary, pending lead list, evidence display, verify/invalid actions, assignment to enabled sales, rejection of invalid user IDs, and CSRF protection. Test that a sales user receives 403 and that low-confidence candidates remain visible only in the admin review queue.

- [ ] **Step 2: Run focused route tests and verify they fail**

Run: `pytest tests/web/test_admin_routes.py -q`

Expected: 404s for the new page/actions and missing repository calls.

- [ ] **Step 3: Implement admin routes**

Add GET `/admin/discovery`, POST `/admin/discovery/{company_id}/review`, POST `/admin/discovery/{company_id}/assign`, and POST `/admin/discovery/run`. All POST handlers must validate the existing CSRF token, call the repository/manager boundary, return 400 for invalid status or user, and redirect back to the queue. The run button must only start a bounded manual task and must surface `CrawlAlreadyRunning` without creating a second batch.

- [ ] **Step 4: Implement Chinese review UI**

Show batch status/counts, lead type, score, region, industry/tags, discovery query, public contact channel, source title/URL, evidence excerpt, and explicit “虚构演示/真实来源” distinction based on stored evidence. Add buttons for核验、标记无效、分配销售 and a compact mobile layout. Do not render private or non-public contact fields because the data model rejects them.

- [ ] **Step 5: Run focused web tests and commit**

Run: `pytest tests/web/test_admin_routes.py -q`

Expected: all admin permission, CSRF, review and assignment tests pass.

```bash
git add lead_agent/web/routes/admin.py lead_agent/web/templates/admin/discovery.html lead_agent/web/templates/partials/pending_leads.html lead_agent/web/templates/base.html lead_agent/web/static/css/app.css tests/web/test_admin_routes.py
git commit -m "feat: add admin lead discovery review queue"
```

### Task 6: Add the sales “today’s new leads” view

**Files:**
- Modify: `lead_agent/web/routes/sales.py`
- Modify: `lead_agent/web/templates/dashboard.html`
- Modify: `lead_agent/web/templates/partials/company_results.html`
- Modify: `lead_agent/web/static/css/app.css`
- Test: `tests/web/test_sales_routes.py`

- [ ] **Step 1: Write failing sales visibility tests**

Create one verified lead assigned to sales, one pending lead assigned to sales, and one verified lead assigned to another sales user. Assert the assigned user sees only the first two in the new-leads block, with pending leads clearly marked as待审核; assert another user cannot see the first lead; assert the existing natural-language search still filters both lead types.

- [ ] **Step 2: Run focused tests and verify they fail**

Run: `pytest tests/web/test_sales_routes.py -q`

Expected: missing new-leads context and missing assignment filter failures.

- [ ] **Step 3: Implement repository-backed sales context**

Add `list_assigned_new_leads(user_id, limit)` using `review_status IN ('verified', 'assigned', 'pending_review')`, `assigned_user_id = ?`, and a discovery time window/order. Exclude blocked and invalid leads. Pass this context to `/app` and render the existing company result partial for search so the new queue does not fork search behavior.

- [ ] **Step 4: Implement responsive cards and filter labels**

Add a “今日新增” section showing total, integrator/end-customer badges, score, region, public business contact, source evidence link, and the next action. Add a link from the card to the existing company detail page and retain the current query search form for all stored leads.

- [ ] **Step 5: Run focused route tests and commit**

Run: `pytest tests/web/test_sales_routes.py -q`

Expected: all sales isolation, search, and responsive-content assertions pass.

```bash
git add lead_agent/web/routes/sales.py lead_agent/web/templates/dashboard.html lead_agent/web/templates/partials/company_results.html lead_agent/web/static/css/app.css tests/web/test_sales_routes.py
git commit -m "feat: show assigned daily leads to sales"
```

### Task 7: Document configuration, operator workflow, and safety

**Files:**
- Modify: `README.md`
- Modify: `deploy/production.env.example`
- Modify: `deploy/crontab.example`
- Test: `tests/test_packaging.py`

- [ ] **Step 1: Write documentation/packaging assertions**

Assert the packaged image includes the discovery module/templates, the production example names the provider endpoint and secret-file settings without a real secret, and the documented command names exist in the CLI parser.

- [ ] **Step 2: Update the operator documentation**

Document: configuring the authorized public discovery endpoint; creating the provider secret file; setting daily query/page budgets; manually running a bounded discovery; reviewing evidence; assigning leads; understanding integrator versus end-customer classification; pausing or disabling a topic; backup/restore; and the no-login/no-CAPTCHA/no-private-contact boundary.

- [ ] **Step 3: Run packaging and documentation checks**

Run: `pytest tests/test_packaging.py -q` and `python -m compileall -q lead_agent scripts`.

Expected: packaging and compilation pass.

- [ ] **Step 4: Commit documentation and configuration**

```bash
git add README.md deploy/production.env.example deploy/crontab.example tests/test_packaging.py
git commit -m "docs: document daily lead discovery operations"
```

### Task 8: Full verification and visual acceptance

**Files:**
- Modify only files needed to correct failing tests; do not stage `.env.example`.

- [ ] **Step 1: Run the complete test suite**

Run: `pytest -q`

Expected: all existing and new tests pass; only the already-known third-party deprecation warning may remain.

- [ ] **Step 2: Run static and Compose checks**

Run: `python -m compileall -q lead_agent scripts`, `git diff --check`, and `docker compose --env-file deploy/production.env config --quiet` with temporary explicit secret files.

Expected: all commands exit 0; the diff check must not modify third-party license files.

- [ ] **Step 3: Execute a local provider-backed smoke run**

Start a local test HTTP server that returns two public candidate URLs and one duplicate; run `lead-agent discover --date 2026-08-22 --query-limit 2 --candidate-limit 5`; verify the database has one batch, one deduplicated company, source evidence, a pending review status, and a readable failure record for an invalid candidate.

- [ ] **Step 4: Verify the browser workflow**

Open the local app, log in as admin, inspect `/admin/discovery`, verify one candidate and assign it to sales; log in as sales and confirm it appears in “今日新增”. Test the mobile viewport at 390×844 and desktop at 1440×900. Do not submit any external message or contact form.

- [ ] **Step 5: Commit only corrections and report evidence**

Use `git status --short` to confirm the only pre-existing untracked file is `.env.example`, run the verification commands again after any correction, and report exact counts and the local smoke URL.

## Plan self-review

- The design’s two customer types are covered by `LeadType`, keyword generation, classification tests, review UI, and sales badges.
- Public-only access, no login/CAPTCHA/private contact collection, URL validation, rate budgets, retry records, and pause controls are covered by Tasks 2–4 and Task 7.
- Daily automation is covered by the one-shot CLI, Docker profile, secret wiring, and cron entry; the web process remains single-worker and does not own a long-running scheduler.
- Evidence, deduplication, scoring, review, assignment, permissions, and failure continuation are covered by Tasks 1, 3, 5, and 6.
- The plan deliberately requires a configured authorized discovery endpoint; it does not pretend that an unlicensed search-page scraper is a stable production provider.
- No placeholder steps remain; every implementation boundary names files, tests, commands, and expected results.
