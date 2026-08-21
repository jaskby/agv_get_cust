from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import uuid

import pytest


PROJECT_ROOT = Path(__file__).parents[1]
PRODUCTION_ENV = PROJECT_ROOT / "deploy/production.env.example"
CADDY_IMAGE = "integrator-lead-agent-caddy:local"


def _run(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    environment = os.environ.copy()
    environment["LEAD_AGENT_DOMAIN"] = ":80"
    return subprocess.run(
        command,
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=check,
    )


def _compose(project: str, *arguments: str) -> list[str]:
    return [
        "docker",
        "compose",
        "-p",
        project,
        "--env-file",
        os.fspath(PRODUCTION_ENV),
        *arguments,
    ]


def _volume_check(project: str, command: str) -> subprocess.CompletedProcess[str]:
    return _run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{project}_caddy_data:/data",
            "-v",
            f"{project}_caddy_config:/config",
            CADDY_IMAGE,
            "sh",
            "-ec",
            command,
        ],
        check=False,
    )


@pytest.fixture(scope="module", autouse=True)
def built_caddy_image() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker CLI is unavailable")
    daemon = _run(["docker", "info"], check=False)
    if daemon.returncode != 0:
        pytest.skip("Docker daemon is unavailable")
    _run(_compose("task9-caddy-build-check", "build", "caddy"))


def test_caddy_migration_is_idempotent_for_fresh_named_volumes() -> None:
    project = f"task9-caddy-fresh-{uuid.uuid4().hex[:8]}"
    try:
        for _ in range(2):
            _run(
                _compose(
                    project,
                    "--profile",
                    "caddy-migrate",
                    "run",
                    "--rm",
                    "caddy-migrate",
                )
            )
        result = _volume_check(
            project,
            "test \"$(stat -c %u:%g /data)\" = 10001:10001; "
            "test \"$(stat -c %u:%g /config)\" = 10001:10001; "
            "touch /data/nonroot-write /config/nonroot-write",
        )
        assert result.returncode == 0, result.stderr
    finally:
        _run(
            _compose(
                project,
                "--profile",
                "caddy-migrate",
                "down",
                "-v",
                "--remove-orphans",
            ),
            check=False,
        )


def test_caddy_migration_repairs_existing_root_owned_named_volumes() -> None:
    project = f"task9-caddy-upgrade-{uuid.uuid4().hex[:8]}"
    try:
        _run(
            _compose(
                project,
                "--profile",
                "caddy-migrate",
                "create",
                "caddy-migrate",
            )
        )
        root_setup = _run(
            [
                "docker",
                "run",
                "--rm",
                "--user",
                "0:0",
                "-v",
                f"{project}_caddy_data:/data",
                "-v",
                f"{project}_caddy_config:/config",
                CADDY_IMAGE,
                "sh",
                "-ec",
                "touch /data/root-owned /config/root-owned; "
                "chown -R 0:0 /data /config; chmod 700 /data /config",
            ]
        )
        assert root_setup.returncode == 0
        before = _volume_check(
            project,
            "touch /data/pre-migration-write /config/pre-migration-write",
        )
        assert before.returncode != 0

        _run(
            _compose(
                project,
                "--profile",
                "caddy-migrate",
                "run",
                "--rm",
                "caddy-migrate",
            )
        )

        after = _volume_check(
            project,
            "test \"$(stat -c %u:%g /data)\" = 10001:10001; "
            "test \"$(stat -c %u:%g /config)\" = 10001:10001; "
            "touch /data/post-migration-write /config/post-migration-write",
        )
        assert after.returncode == 0, after.stderr
    finally:
        _run(
            _compose(
                project,
                "--profile",
                "caddy-migrate",
                "down",
                "-v",
                "--remove-orphans",
            ),
            check=False,
        )
