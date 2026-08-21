from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.backup_sqlite import create_backup
from scripts.restore_sqlite import restore_backup


def _create_marker_database(path: Path, value: str) -> None:
    with sqlite3.connect(path) as database:
        database.execute("CREATE TABLE marker(value TEXT)")
        database.execute("INSERT INTO marker VALUES (?)", (value,))


def _read_marker(path: Path) -> str:
    with sqlite3.connect(path) as database:
        return str(database.execute("SELECT value FROM marker").fetchone()[0])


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

    restored = restore_backup(backup, target)

    rollback = target.with_suffix(".pre-restore.sqlite3")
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
    restore_backup(backup, target)

    restore_backup(target.with_suffix(".pre-restore.sqlite3"), target)

    assert _read_marker(target) == "original"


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
