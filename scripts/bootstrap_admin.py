from __future__ import annotations

import argparse
from pathlib import Path
import sys

from lead_agent.auth import AuthService
from lead_agent.repository import LeadRepository


def bootstrap_admin(
    database_path: str | Path,
    username: str,
    password_file: str | Path,
) -> int:
    repository = LeadRepository(database_path)
    repository.initialize()
    existing = repository.get_user_by_username(username)
    if existing is not None:
        if str(existing["role"]) != "admin":
            raise ValueError("configured administrator is not an admin")
        return int(existing["id"])
    try:
        password = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")
    except OSError as exc:
        raise ValueError("could not read bootstrap administrator password file") from exc
    if not password:
        raise ValueError("bootstrap administrator password file is empty")
    return AuthService(repository).bootstrap_admin(username, password)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create the one-time bootstrap administrator if absent."
    )
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--username", required=True)
    parser.add_argument("--password-file", required=True, type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        bootstrap_admin(args.db, args.username, args.password_file)
    except (OSError, ValueError) as exc:
        print(f"bootstrap failed: {exc}", file=sys.stderr)
        return 1
    print("bootstrap succeeded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
