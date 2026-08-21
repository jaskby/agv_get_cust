from __future__ import annotations

import argparse
from datetime import UTC, datetime
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile

if __package__:
    from .backup_sqlite import (
        _atomic_replace,
        _fsync_directory,
        _online_copy,
        _prepare_private_file,
        _require_valid_database,
    )
else:
    from backup_sqlite import (  # type: ignore[no-redef]
        _atomic_replace,
        _fsync_directory,
        _online_copy,
        _prepare_private_file,
        _require_valid_database,
    )


_SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")


def _online_copy_recovering(source: Path, destination: Path) -> None:
    with sqlite3.connect(source) as source_database:
        checkpoint = source_database.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint is not None and int(checkpoint[0]) != 0:
            raise ValueError("SQLite WAL checkpoint could not acquire the required lock")
        with sqlite3.connect(destination) as destination_database:
            source_database.backup(destination_database)


def _stage_private_copy(
    source: Path,
    destination: Path,
    *,
    recover: bool = False,
) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        copier = _online_copy_recovering if recover else _online_copy
        copier(source, temporary_path)
        _require_valid_database(temporary_path)
        _prepare_private_file(temporary_path)
        return temporary_path
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def _install_private_copy(
    source: Path,
    destination: Path,
    *,
    recover: bool = False,
) -> None:
    temporary_path = _stage_private_copy(source, destination, recover=recover)
    try:
        _atomic_replace(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def _stage_raw_copy(source: Path, destination: Path) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        with source.open("rb") as source_file, temporary_path.open("wb") as target_file:
            shutil.copyfileobj(source_file, target_file)
            target_file.flush()
        _prepare_private_file(temporary_path)
        return temporary_path
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def _install_raw_quarantine(source: Path, destination: Path) -> None:
    temporary_path = _stage_raw_copy(source, destination)
    try:
        _atomic_replace(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def _artifact_path(target: Path, kind: str, timestamp: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", timestamp):
        raise ValueError("restore timestamp contains unsupported characters")
    suffix = target.suffix or ".sqlite3"
    stem = target.stem if target.suffix else target.name
    candidate = target.with_name(f"{stem}.{kind}-{timestamp}{suffix}")
    counter = 1
    while candidate.exists():
        candidate = target.with_name(f"{stem}.{kind}-{timestamp}-{counter}{suffix}")
        counter += 1
    return candidate


def _sidecar_paths(target: Path) -> list[Path]:
    return [Path(f"{target}{suffix}") for suffix in _SIDECAR_SUFFIXES]


def _sidecar_artifact_path(sidecar: Path, timestamp: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", timestamp):
        raise ValueError("restore timestamp contains unsupported characters")
    candidate = sidecar.with_name(f"{sidecar.name}.quarantine-{timestamp}")
    counter = 1
    while candidate.exists():
        candidate = sidecar.with_name(
            f"{sidecar.name}.quarantine-{timestamp}-{counter}"
        )
        counter += 1
    return candidate


def _quarantine_sidecars(target: Path, timestamp: str) -> list[Path]:
    quarantined: list[Path] = []
    for sidecar in _sidecar_paths(target):
        if sidecar.is_file():
            quarantine = _sidecar_artifact_path(sidecar, timestamp)
            _install_raw_quarantine(sidecar, quarantine)
            quarantined.append(quarantine)
    return quarantined


def _remove_active_sidecars(target: Path) -> None:
    removed = False
    for sidecar in _sidecar_paths(target):
        if sidecar.exists():
            sidecar.unlink()
            removed = True
    if removed:
        _fsync_directory(target.parent)


def restore_backup(
    backup: str | Path,
    target: str | Path,
    now_name: str | None = None,
) -> Path:
    backup_path = Path(backup)
    target_path = Path(target)
    if not backup_path.is_file():
        raise FileNotFoundError(backup_path)

    _require_valid_database(backup_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    restored_temporary = _stage_private_copy(backup_path, target_path)
    raw_target_temporary: Path | None = None
    try:
        active_sidecars = [path for path in _sidecar_paths(target_path) if path.exists()]
        timestamp = now_name or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        if target_path.exists() and active_sidecars:
            raw_target_temporary = _stage_raw_copy(target_path, target_path)
        _quarantine_sidecars(target_path, timestamp)
        if target_path.exists():
            rollback_path = _artifact_path(target_path, "pre-restore", timestamp)
            try:
                _install_private_copy(
                    target_path,
                    rollback_path,
                    recover=bool(active_sidecars),
                )
            except (sqlite3.Error, ValueError):
                quarantine_path = _artifact_path(target_path, "corrupt", timestamp)
                if raw_target_temporary is not None:
                    _atomic_replace(raw_target_temporary, quarantine_path)
                    raw_target_temporary = None
                else:
                    _install_raw_quarantine(target_path, quarantine_path)
        _remove_active_sidecars(target_path)
        _atomic_replace(restored_temporary, target_path)
    finally:
        if raw_target_temporary is not None:
            raw_target_temporary.unlink(missing_ok=True)
        restored_temporary.unlink(missing_ok=True)
    return target_path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Restore a verified SQLite backup.")
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--target", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        restored = restore_backup(args.backup, args.target)
    except (FileNotFoundError, OSError, sqlite3.Error, ValueError) as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    print(f"restore succeeded: {restored}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
