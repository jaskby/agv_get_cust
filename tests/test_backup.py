from __future__ import annotations

import os
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

import scripts.backup_sqlite as backup_module
import scripts.restore_sqlite as restore_module
from scripts.backup_sqlite import create_backup
from scripts.restore_sqlite import restore_backup


def _create_marker_database(path: Path, value: str) -> None:
    with sqlite3.connect(path) as database:
        database.execute("CREATE TABLE marker(value TEXT)")
        database.execute("INSERT INTO marker VALUES (?)", (value,))


def _read_marker(path: Path) -> str:
    with sqlite3.connect(path) as database:
        return str(database.execute("SELECT value FROM marker").fetchone()[0])


def _leave_interrupted_transaction(
    database_path: Path,
    ready_path: Path,
    *,
    journal_mode: str,
) -> None:
    script = """
import os
from pathlib import Path
import sqlite3
import sys
import time

database_path = sys.argv[1]
ready_path = Path(sys.argv[2])
journal_mode = sys.argv[3]
database = sqlite3.connect(database_path)
database.execute(f"PRAGMA journal_mode={journal_mode}")
database.execute("PRAGMA synchronous=FULL")
database.execute("PRAGMA cache_size=1")
database.execute("BEGIN IMMEDIATE")
database.execute("UPDATE marker SET value = ?", (f"{journal_mode}-transaction",))
for row_id in range(1, 121):
    database.execute(
        "UPDATE payload SET value = ? WHERE rowid = ?",
        (os.urandom(3000), row_id),
    )
if journal_mode == "WAL":
    database.commit()
ready_path.touch()
while True:
    time.sleep(1)
"""
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            script,
            os.fspath(database_path),
            os.fspath(ready_path),
            journal_mode,
        ]
    )
    try:
        deadline = time.monotonic() + 10
        while not ready_path.exists() and time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("SQLite writer exited before creating its sidecar")
            time.sleep(0.02)
        if not ready_path.exists():
            raise RuntimeError("timed out waiting for SQLite sidecar")
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)


def _create_large_marker_database(path: Path, value: str) -> None:
    with sqlite3.connect(path) as database:
        database.execute("PRAGMA journal_mode=DELETE")
        database.execute("CREATE TABLE marker(value TEXT)")
        database.execute("INSERT INTO marker VALUES (?)", (value,))
        database.execute("CREATE TABLE payload(value BLOB)")
        database.executemany(
            "INSERT INTO payload VALUES (?)",
            [(os.urandom(3000),) for _ in range(120)],
        )


def test_backup_is_consistent_private_and_retains_newest_14(tmp_path: Path) -> None:
    source = tmp_path / "leads.sqlite3"
    backups = tmp_path / "backups"
    _create_marker_database(source, "original")

    created = create_backup(
        source,
        backups,
        retain=14,
        now_name="20260813T010000Z",
    )
    for index in range(20):
        create_backup(
            source,
            backups,
            retain=14,
            now_name=f"20260814T{index:06d}Z",
        )

    retained = sorted(backups.glob("*.sqlite3"))
    assert created.exists() is False
    assert len(retained) == 14
    assert retained[0].name == "leads-20260814T000006Z.sqlite3"
    assert retained[-1].stat().st_mode & 0o777 == 0o600
    with sqlite3.connect(retained[-1]) as database:
        assert database.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert _read_marker(retained[-1]) == "original"


def test_backup_rejects_invalid_retention_and_missing_source(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="retain must be positive"):
        create_backup(tmp_path / "missing.sqlite3", tmp_path / "backups", retain=0)

    with pytest.raises(FileNotFoundError):
        create_backup(tmp_path / "missing.sqlite3", tmp_path / "backups", retain=14)


def test_restore_creates_rollback_copy_then_atomically_replaces_target(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    backups = tmp_path / "backups"
    _create_marker_database(source, "from-backup")
    _create_marker_database(target, "before-restore")
    backup = create_backup(source, backups, retain=14, now_name="20260813T010000Z")

    restored = restore_backup(backup, target, now_name="20260821T130000Z")

    rollback = tmp_path / "live.pre-restore-20260821T130000Z.sqlite3"
    assert restored == target
    assert _read_marker(target) == "from-backup"
    assert _read_marker(rollback) == "before-restore"
    assert target.stat().st_mode & 0o777 == 0o600
    assert rollback.stat().st_mode & 0o777 == 0o600


def test_restore_rejects_corrupt_backup_without_changing_target(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.sqlite3"
    target = tmp_path / "live.sqlite3"
    corrupt.write_bytes(b"not a sqlite database")
    _create_marker_database(target, "still-live")

    with pytest.raises(ValueError, match="integrity check failed"):
        restore_backup(corrupt, target)

    assert _read_marker(target) == "still-live"
    assert not target.with_suffix(".pre-restore.sqlite3").exists()


def test_restore_can_roll_back_from_the_pre_restore_file(tmp_path: Path) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    backups = tmp_path / "backups"
    _create_marker_database(source, "replacement")
    _create_marker_database(target, "original")
    backup = create_backup(source, backups, now_name="20260813T010000Z")
    restore_backup(backup, target, now_name="20260821T130000Z")

    rollback = tmp_path / "live.pre-restore-20260821T130000Z.sqlite3"
    restore_backup(rollback, target, now_name="20260821T140000Z")

    assert _read_marker(target) == "original"
    assert _read_marker(rollback) == "original"
    assert _read_marker(
        tmp_path / "live.pre-restore-20260821T140000Z.sqlite3"
    ) == "replacement"


def test_restore_quarantines_corrupt_current_database_and_uses_verified_backup(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    corrupt_bytes = b"corrupt-current-database\x00\x01"
    _create_marker_database(source, "verified-backup")
    backup = create_backup(source, tmp_path / "backups", now_name="20260821T120000Z")
    target.write_bytes(corrupt_bytes)

    restore_backup(backup, target, now_name="20260821T130000Z")

    quarantine = tmp_path / "live.corrupt-20260821T130000Z.sqlite3"
    assert quarantine.read_bytes() == corrupt_bytes
    assert quarantine.stat().st_mode & 0o777 == 0o600
    assert _read_marker(target) == "verified-backup"


def test_restore_quarantines_real_hot_journal_before_installing_backup(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    _create_large_marker_database(source, "restored-good")
    _create_large_marker_database(target, "live-before")
    backup = create_backup(source, tmp_path / "backups", now_name="20260821T120000Z")
    ready = tmp_path / "writer-ready"
    _leave_interrupted_transaction(target, ready, journal_mode="DELETE")
    journal = Path(f"{target}-journal")
    journal_bytes = journal.read_bytes()
    assert len(journal_bytes) > 512

    restore_backup(backup, target, now_name="20260821T130000Z")

    rollback = tmp_path / "live.pre-restore-20260821T130000Z.sqlite3"
    quarantine = tmp_path / (
        "live.sqlite3-journal.quarantine-20260821T130000Z"
    )
    assert not journal.exists()
    assert quarantine.read_bytes() == journal_bytes
    assert _read_marker(rollback) == "live-before"
    assert _read_marker(target) == "restored-good"


def test_restore_checkpoints_wal_and_quarantines_wal_and_shm(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    _create_large_marker_database(source, "restored-good")
    _create_large_marker_database(target, "live-before")
    backup = create_backup(source, tmp_path / "backups", now_name="20260821T120000Z")
    _leave_interrupted_transaction(
        target,
        tmp_path / "wal-writer-ready",
        journal_mode="WAL",
    )
    wal = Path(f"{target}-wal")
    shm = Path(f"{target}-shm")
    sidecar_bytes = {wal.name: wal.read_bytes(), shm.name: shm.read_bytes()}

    restore_backup(backup, target, now_name="20260821T130000Z")

    rollback = tmp_path / "live.pre-restore-20260821T130000Z.sqlite3"
    assert _read_marker(rollback) == "WAL-transaction"
    assert _read_marker(target) == "restored-good"
    for sidecar in (wal, shm):
        quarantine = tmp_path / (
            f"{sidecar.name}.quarantine-20260821T130000Z"
        )
        assert not sidecar.exists()
        assert quarantine.read_bytes() == sidecar_bytes[sidecar.name]


def test_removing_active_sidecars_fsyncs_target_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "live.sqlite3"
    sidecars = [Path(f"{target}{suffix}") for suffix in ("-journal", "-wal", "-shm")]
    for sidecar in sidecars:
        sidecar.write_bytes(b"sidecar")
    fsynced: list[Path] = []
    monkeypatch.setattr(restore_module, "_fsync_directory", fsynced.append)

    restore_module._remove_active_sidecars(target)

    assert all(not sidecar.exists() for sidecar in sidecars)
    assert fsynced == [tmp_path]


def test_failed_swap_after_hot_journal_recovery_preserves_logical_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    _create_large_marker_database(source, "restored-good")
    _create_large_marker_database(target, "live-before")
    backup = create_backup(source, tmp_path / "backups", now_name="20260821T120000Z")
    backup_bytes = backup.read_bytes()
    _leave_interrupted_transaction(
        target,
        tmp_path / "writer-ready",
        journal_mode="DELETE",
    )
    real_replace = restore_module.os.replace

    def fail_target_swap(source_path, destination_path):
        if Path(destination_path) == target:
            raise OSError("injected target swap failure")
        return real_replace(source_path, destination_path)

    monkeypatch.setattr(restore_module.os, "replace", fail_target_swap)

    with pytest.raises(OSError, match="injected target swap failure"):
        restore_backup(backup, target, now_name="20260821T130000Z")

    rollback = tmp_path / "live.pre-restore-20260821T130000Z.sqlite3"
    journal_quarantine = tmp_path / (
        "live.sqlite3-journal.quarantine-20260821T130000Z"
    )
    assert _read_marker(target) == "live-before"
    assert _read_marker(rollback) == "live-before"
    assert backup.read_bytes() == backup_bytes
    assert journal_quarantine.is_file()
    assert not Path(f"{target}-journal").exists()


def test_failed_final_swap_preserves_target_backup_and_distinct_rollback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    _create_marker_database(source, "verified-backup")
    _create_marker_database(target, "current-live")
    backup = create_backup(source, tmp_path / "backups", now_name="20260821T120000Z")
    backup_bytes = backup.read_bytes()
    real_replace = restore_module.os.replace

    def fail_target_swap(source_path, destination_path):
        if Path(destination_path) == target:
            raise OSError("injected target swap failure")
        return real_replace(source_path, destination_path)

    monkeypatch.setattr(restore_module.os, "replace", fail_target_swap)

    with pytest.raises(OSError, match="injected target swap failure"):
        restore_backup(backup, target, now_name="20260821T130000Z")

    rollback = tmp_path / "live.pre-restore-20260821T130000Z.sqlite3"
    assert _read_marker(target) == "current-live"
    assert backup.read_bytes() == backup_bytes
    assert _read_marker(rollback) == "current-live"
    assert not list(tmp_path.glob(".live.sqlite3.*.tmp"))


def test_backup_and_restore_fsync_files_and_parent_directories(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "live.sqlite3"
    _create_marker_database(source, "durable")
    _create_marker_database(target, "current")
    fsynced_modes: list[int] = []
    real_fsync = backup_module.os.fsync

    def record_fsync(file_descriptor: int) -> None:
        fsynced_modes.append(os.fstat(file_descriptor).st_mode)
        real_fsync(file_descriptor)

    monkeypatch.setattr(backup_module.os, "fsync", record_fsync)

    backup = create_backup(source, tmp_path / "backups", now_name="20260821T120000Z")
    restore_backup(backup, target, now_name="20260821T130000Z")

    assert any(stat.S_ISREG(mode) for mode in fsynced_modes)
    assert any(stat.S_ISDIR(mode) for mode in fsynced_modes)


def test_backup_and_restore_cli_round_trip(tmp_path: Path) -> None:
    project_root = Path(__file__).parents[1]
    source = tmp_path / "source.sqlite3"
    target = tmp_path / "restored.sqlite3"
    backups = tmp_path / "backups"
    _create_marker_database(source, "cli-round-trip")

    backup_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.backup_sqlite",
            "--source",
            os.fspath(source),
            "--destination-dir",
            os.fspath(backups),
            "--retain",
            "14",
        ],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert backup_result.returncode == 0, backup_result.stderr
    backup = next(backups.glob("*.sqlite3"))

    restore_result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.restore_sqlite",
            "--backup",
            os.fspath(backup),
            "--target",
            os.fspath(target),
        ],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )

    assert restore_result.returncode == 0, restore_result.stderr
    assert _read_marker(target) == "cli-round-trip"


def test_backup_cli_returns_nonzero_for_missing_source(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.backup_sqlite",
            "--source",
            os.fspath(tmp_path / "missing.sqlite3"),
            "--destination-dir",
            os.fspath(tmp_path / "backups"),
        ],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode != 0
    assert "missing.sqlite3" in result.stderr


def test_restore_script_supports_direct_cli_invocation() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/restore_sqlite.py", "--help"],
        cwd=Path(__file__).parents[1],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "--backup" in result.stdout
    assert "--target" in result.stdout
