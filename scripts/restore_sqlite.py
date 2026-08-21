from __future__ import annotations

import argparse
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

if __package__:
    from .backup_sqlite import _online_copy, _require_valid_database
else:
    from backup_sqlite import _online_copy, _require_valid_database


def _stage_private_copy(source: Path, destination: Path) -> Path:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)
    try:
        _online_copy(source, temporary_path)
        _require_valid_database(temporary_path)
        temporary_path.chmod(0o600)
        return temporary_path
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def _copy_to_private_file(source: Path, destination: Path) -> None:
    temporary_path = _stage_private_copy(source, destination)
    try:
        os.replace(temporary_path, destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def restore_backup(backup: str | Path, target: str | Path) -> Path:
    backup_path = Path(backup)
    target_path = Path(target)
    if not backup_path.is_file():
        raise FileNotFoundError(backup_path)

    _require_valid_database(backup_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    restored_temporary = _stage_private_copy(backup_path, target_path)
    try:
        if target_path.exists():
            _require_valid_database(target_path)
            rollback_path = target_path.with_suffix(".pre-restore.sqlite3")
            _copy_to_private_file(target_path, rollback_path)
        os.replace(restored_temporary, target_path)
    finally:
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
