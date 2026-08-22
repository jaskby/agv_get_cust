# Task 9 Sidecar Recovery and Caddy Upgrade Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make restore safe in the presence of SQLite sidecars and make non-root Caddy upgrades operable with existing root-owned volumes.

**Architecture:** Restore durably snapshots sidecars and the main file, creates a logical rollback through SQLite recovery, removes active sidecars with a directory fsync, and only then atomically installs the verified backup. A dedicated one-shot Compose profile grants only the privileges and mounts needed to chown Caddy's named volumes.

**Tech Stack:** Python 3.11+, SQLite, pytest, Docker Compose, Alpine/Caddy.

---

### Task 1: Sidecar-safe SQLite restore

**Files:**
- Modify: `scripts/restore_sqlite.py`
- Modify: `tests/test_backup.py`

- [ ] Add a real child-process hot-journal test that fails because the old journal rewrites the restored database on first open.
- [ ] Add focused tests for WAL/SHM quarantine, sidecar directory fsync, rollback contents, and final-swap failure safety.
- [ ] Run `pytest tests/test_backup.py -v` and record the expected failures.
- [ ] Add durable raw staging, sidecar quarantine, recovery-capable online backup, and active-sidecar removal before target replacement.
- [ ] Run `pytest tests/test_backup.py -v` until all recovery tests pass.

### Task 2: One-time Caddy ownership migration

**Files:**
- Modify: `compose.yaml`
- Modify: `tests/test_deployment.py`
- Modify: `README.md`
- Modify: `docs/qa/task9-recovery-workflow.md`

- [ ] Add failing tests requiring the `caddy-migrate` profile, root override, isolated mounts/network, read-only root, `cap_drop: ALL`, `cap_add: CHOWN`, and the exact fresh/upgrade README sequence.
- [ ] Run `pytest tests/test_deployment.py -v` and record the expected failures.
- [ ] Add the narrowly mounted idempotent migration service and Chinese operator documentation.
- [ ] Run deployment tests and Compose config for the normal and all-profile models.

### Task 3: Acceptance and delivery

**Files:**
- Verify all modified files and generated artifacts.

- [ ] Run focused recovery/deployment tests, full `pytest -q`, compileall, Compose config, and diff checks.
- [ ] Build images and run Docker migration tests for fresh volumes and root-owned upgrade volumes.
- [ ] Run app/Caddy health smoke after migration, inspect ownership/security, then run Compose down and remove all acceptance resources.
- [ ] Confirm root `.env.example` is untouched and unstaged, stage only Task 9 files, and commit `fix: secure restore sidecars and caddy upgrades`.
