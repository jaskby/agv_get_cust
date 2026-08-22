# Task 9 Production Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make SQLite recovery durable and non-destructive while isolating production secrets, backup access, restore access, bootstrap privileges, and Caddy privileges.

**Architecture:** Recovery uses verified staging plus unique durable rollback/quarantine artifacts before atomic target replacement. Runtime secrets use direct-or-file resolution, while Compose separates normal app, bootstrap, backup, and restore mounts through profiles.

**Tech Stack:** Python 3.11+, SQLite online backup API, FastAPI, pytest, Docker Compose, Caddy.

---

### Task 1: Durable guarded restore

**Files:**
- Modify: `scripts/backup_sqlite.py`
- Modify: `scripts/restore_sqlite.py`
- Modify: `tests/test_backup.py`

- [ ] Add failing tests proving rollback input is not overwritten, corrupt current bytes are quarantined, failed target replacement preserves all inputs, and file/directory fsync calls occur.
- [ ] Run `pytest tests/test_backup.py -v` and confirm failures match current overwrite, integrity rejection, and missing fsync behavior.
- [ ] Add shared durable temporary-file and atomic-install helpers, unique rollback/quarantine naming, raw corrupt quarantine, and staged replacement ordering.
- [ ] Run `pytest tests/test_backup.py -v` until all recovery tests pass.

### Task 2: Secret files and one-time bootstrap

**Files:**
- Modify: `lead_agent/web/config.py`
- Modify: `lead_agent/web/app.py`
- Create: `scripts/bootstrap_admin.py`
- Modify: `pyproject.toml`
- Modify: `tests/web/test_app.py`
- Create: `tests/web/test_config.py`
- Create: `tests/test_bootstrap_admin.py`

- [ ] Add failing tests for direct/file secret resolution, conflicts, missing session secret, first-run password requirement, existing-database startup without bootstrap secret, and bootstrap CLI idempotence without plaintext output.
- [ ] Run focused config/bootstrap tests and confirm expected failures.
- [ ] Implement direct-or-file secret resolution, optional bootstrap password settings, guarded app startup, and the bootstrap command.
- [ ] Run focused tests until green.

### Task 3: Least-privilege Compose and Caddy

**Files:**
- Modify: `compose.yaml`
- Modify: `Dockerfile`
- Modify: `deploy/production.env.example`
- Modify: `deploy/crontab.example`
- Modify: `tests/test_deployment.py`

- [ ] Add failing tests for app mount isolation, backup/restore/bootstrap profiles, read-only mounts, Docker secrets, Caddy non-root/read-only/capabilities, and required production interpolation.
- [ ] Run `pytest tests/test_deployment.py -v` and confirm current Compose fails those contracts.
- [ ] Implement the four service boundaries, Docker secrets, and Caddy hardening.
- [ ] Run deployment tests and `docker compose config --quiet` until green.

### Task 4: Operator documentation and acceptance

**Files:**
- Modify: `README.md`
- Modify: `docs/qa/task9-recovery-workflow.md`

- [ ] Document secret-file creation, bootstrap profile, first-login password change, bootstrap-secret deletion, isolated backup/restore commands, quarantine behavior, and rollback selection.
- [ ] Run focused recovery/config/deployment tests, full `pytest -q`, and compile checks.
- [ ] Build the image, run bootstrap/local HTTP smoke, remove the admin secret, restart successfully, exercise backup/restore profile commands, inspect container config for plaintext secrets, and always run `docker compose down -v` for smoke-only volumes.
- [ ] Audit generated files and staging, excluding root `.env.example`, then commit `fix: harden production recovery and deployment`.
