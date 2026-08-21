# Task 9 recovery workflow QA

Date: 2026-08-21

Automated evidence: `tests/test_recovery_workflow.py`

The test exercises the complete recovery boundary with temporary files and runtime-generated credentials:

1. Start the real FastAPI app to initialize a SQLite database and bootstrap an administrator.
2. Change the administrator password, create a sales account, and save a known customer.
3. Create a consistent backup with SQLite's online backup API.
4. Restore that backup into a new SQLite database file.
5. Start a second FastAPI app configured to use the restored file.
6. Log in through the HTTP form as both administrator and sales, including real CSRF handling.
7. Query the known customer and open its restored detail page.
8. Assert that runtime-generated session and password values do not appear in captured output or logs.

Run the focused evidence with:

```bash
pytest -q tests/test_recovery_workflow.py
```

No fixed password or session secret is stored in the test or this document. The temporary databases, backup, and generated credentials are discarded when the test finishes.

## Production hardening coverage

Task 9 hardening adds automated checks for unique rollback inputs, corrupt-current quarantine, injected final-swap failure, and file/directory `fsync`. Deployment tests verify that app has no backup mount; backup, restore, and bootstrap use narrow profile services; app receives only the session Docker secret; and Caddy runs non-root with a read-only root filesystem and only `NET_BIND_SERVICE`.

The Docker smoke sequence bootstraps through the one-time profile, starts the app through Caddy, removes the administrator bootstrap file, recreates the app successfully from the existing database, runs the isolated backup and restore services, checks container configuration for plaintext secrets, and tears the smoke project down.

## Sidecars and Caddy upgrades

`tests/test_backup.py` creates a real SQLite DELETE-journal transaction in a child process, forces dirty pages to disk, kills the writer, and verifies that restore quarantines the hot journal before a subsequent open can replay it over restored data. The same suite checks committed WAL/SHM handling, logical rollback contents, directory fsync, and injected final-swap failure safety.

`tests/test_deployment.py` locks the one-time `caddy-migrate` profile to the two Caddy volumes, no network, a read-only root filesystem, and only the `CHOWN` capability. `tests/test_caddy_migration_docker.py` automatically runs the idempotent fresh-volume path and an upgrade path whose volume roots are deliberately root-owned and mode `0700`; it verifies non-root writes before and after migration and always tears down its acceptance volumes. The release smoke additionally starts the non-root Caddy/app stack after migration.
