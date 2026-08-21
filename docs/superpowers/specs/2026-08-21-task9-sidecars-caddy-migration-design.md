# Task 9 Sidecar Recovery and Caddy Upgrade Design

## Goal

Prevent stale SQLite sidecars from changing a newly restored database, and provide a narrowly privileged one-time migration for Caddy volumes created by the previous root-running container.

## SQLite recovery protocol

The restore command continues to verify and stage the selected backup before touching the target. When the target has `-journal`, `-wal`, or `-shm` sidecars, it first makes private, durable, uniquely named quarantine copies of every sidecar and a private pre-recovery snapshot of the main file. It then opens the target through a writable SQLite connection so SQLite can recover a hot journal or read committed WAL state, and creates the normal unique `pre-restore` rollback database from that logical state.

If logical recovery fails, the untouched pre-recovery snapshot becomes the `corrupt` quarantine artifact. Before the staged backup replaces the target, every active sidecar is removed and the target directory is fsynced. The staged backup then atomically replaces the target and the directory is fsynced again. A failed final swap leaves a usable logical rollback (or original corrupt snapshot), the verified backup, and durable sidecar quarantine evidence. The operational requirement to stop the application before restore remains unchanged.

## Caddy volume migration

Compose gains a `caddy-migrate` profile containing a one-shot service built from the Caddy image. It runs as UID 0 only for the migration, mounts only `caddy_data` and `caddy_config`, has no network, a read-only root filesystem, drops all capabilities, and adds only `CHOWN`. Its command recursively changes the two volume trees to UID/GID 10001.

Fresh installations may run the idempotent migration before first startup. Existing installations stop Caddy, build the new image, run the migration profile once, and then start the non-root Caddy service. The main Caddy service remains non-root and never performs ownership repair itself.

## Verification

An automated regression test kills a real SQLite writer during a DELETE-journal transaction, proves a hot journal exists, restores the database, opens it again, and verifies the restored value survives while rollback and sidecar quarantine artifacts remain valid. Additional tests cover WAL/SHM handling, fsync, and injected final-swap failure.

Deployment tests parse the migration profile and README procedure. Docker acceptance exercises both a fresh named-volume path and an upgrade path with deliberately root-owned `0700` volume roots, verifies UID/GID 10001 ownership and non-root writes, starts the Caddy/app smoke stack, and tears down all test resources.
