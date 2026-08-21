from __future__ import annotations

import argparse
from datetime import UTC, datetime
import os
from pathlib import Path
import sqlite3
import sys
import tempfile


def _readonly_connection(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _require_valid_database(path: Path) -> None:
    try:
        with _readonly_connection(path) as database:
            result = database.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"SQLite integrity check failed for {path}: {exc}") from exc
    if result is None or result[0] != "ok":
        detail = "no result" if result is None else str(result[0])
        raise ValueError(f"SQLite integrity check failed for {path}: {detail}")


def _online_copy(source: Path, destination: Path) -> None:
    with _readonly_connection(source) as source_database:
        with sqlite3.connect(destination) as destination_database:
            source_database.backup(destination_database)


def _fsync_file(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _prepare_private_file(path: Path) -> None:
    path.chmod(0o600)
    _fsync_file(path)


def _atomic_replace(source: Path, destination: Path) -> None:
    os.replace(source, destination)
    _fsync_directory(destination.parent)


def create_backup(
    source: str | Path,
    destination_dir: str | Path,
    retain: int = 14,
    now_name: str | None = None,
) -> Path:
    source_path = Path(source)
    destination_path = Path(destination_dir)
    if retain <= 0:
        raise ValueError("retain must be positive")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)

    destination_path.mkdir(parents=True, exist_ok=True)
    timestamp = now_name or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = destination_path / f"leads-{timestamp}.sqlite3"
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination_path,
        prefix=f".{backup_path.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        _online_copy(source_path, temporary_path)
        _require_valid_database(temporary_path)
        _prepare_private_file(temporary_path)
        _atomic_replace(temporary_path, backup_path)
    finally:
        temporary_path.unlink(missing_ok=True)

    backups = sorted(destination_path.glob("leads-*.sqlite3"))
    expired_backups = backups[:-retain]
    for expired in expired_backups:
        expired.unlink()
    if expired_backups:
        _fsync_directory(destination_path)
    return backup_path


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create a consistent SQLite online backup.")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--destination-dir", required=True, type=Path)
    parser.add_argument("--retain", type=int, default=14)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        backup = create_backup(args.source, args.destination_dir, args.retain)
    except (FileNotFoundError, OSError, sqlite3.Error, ValueError) as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"backup succeeded: {backup.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
