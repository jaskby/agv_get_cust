# Task 9 Production Hardening Design

## Goal

Close all recovery durability, container privilege, backup isolation, and bootstrap-secret lifecycle findings without changing the single-instance FastAPI + SQLite architecture.

## Recovery protocol

Every restore verifies and stages the selected backup before touching the live target. If a target exists, a valid target is copied with SQLite's online backup API to a unique timestamped `pre-restore` file; an invalid target is byte-copied to a unique timestamped `corrupt` quarantine file. The selected backup path is never reused as either destination. The staged backup replaces the target only after the rollback/quarantine file is durable.

Atomic file installation follows the same sequence everywhere: finish writing the temporary file, set mode `0600`, `fsync` the file, atomically replace the destination, then `fsync` the destination directory. A failed final swap leaves the original target, selected backup, and durable rollback/quarantine evidence intact.

## Secrets and bootstrap lifecycle

Settings accept either a direct environment value or a corresponding `_FILE` path, never both. The session secret is always required. The bootstrap administrator password is required only when the configured administrator does not yet exist; an existing database starts without it. Invalid/missing administrators fail closed.

Production Compose mounts the session secret into the app as a Docker secret and never injects its value into container environment/config. A dedicated `bootstrap` profile mounts the administrator password secret and data volume, creates the initial administrator, and exits. The normal app never mounts the administrator secret. After first login and password change, operators delete the bootstrap secret file; subsequent app restarts use the existing administrator record.

## Container boundaries

- `app`: one non-root worker, writable `/data`, no `/backups` mount, read-only root filesystem, all capabilities dropped.
- `backup` profile: read-only `/data`, writable `/backups`, no network, all capabilities dropped.
- `restore` profile: writable `/data`, read-only `/backups`, no network, all capabilities dropped.
- `bootstrap` profile: writable `/data`, administrator password secret only, no network, all capabilities dropped.
- `caddy`: non-root UID/GID, read-only root filesystem, all capabilities dropped, only `NET_BIND_SERVICE` added for ports 80/443, with writable named `/data` and `/config` volumes.

## Verification

Tests inject replacement failures, restore over a corrupt current database, observe file and directory `fsync` calls, verify secret-file precedence and bootstrap removal, and parse Compose mounts/profiles/security settings. Acceptance runs the full Python suite, Compose config, image build, bootstrap, local HTTP smoke, administrator-secret deletion, app restart, backup/restore profile commands, secret inspection, and unconditional Compose teardown.
