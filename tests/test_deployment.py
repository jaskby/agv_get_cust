from __future__ import annotations

from pathlib import Path
import re
import tomllib

import yaml


PROJECT_ROOT = Path(__file__).parents[1]


def test_production_env_example_has_exact_approved_keys() -> None:
    lines = (PROJECT_ROOT / "deploy/production.env.example").read_text(
        encoding="utf-8"
    ).splitlines()
    values = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))

    assert values == {
        "LEAD_AGENT_DB": "/data/leads.sqlite3",
        "LEAD_AGENT_SESSION_SECRET_FILE": "deploy/secrets/session_secret",
        "LEAD_AGENT_ADMIN_USER": "admin",
        "LEAD_AGENT_ADMIN_PASSWORD_FILE": "deploy/secrets/admin_password",
        "LEAD_AGENT_SECURE_COOKIES": "1",
        "LEAD_AGENT_DOMAIN": "leads.example.com",
    }
    assert "OPENAI" not in "\n".join(lines)


def test_compose_is_single_instance_and_only_caddy_publishes_ports() -> None:
    compose = yaml.safe_load((PROJECT_ROOT / "compose.yaml").read_text(encoding="utf-8"))

    assert set(compose["services"]) == {
        "app",
        "backup",
        "bootstrap",
        "caddy",
        "caddy-migrate",
        "restore",
    }
    app = compose["services"]["app"]
    caddy = compose["services"]["caddy"]
    assert app["deploy"]["replicas"] == 1
    assert app.get("ports") is None
    assert app["expose"] == ["8000"]
    assert "healthcheck" in app
    assert caddy["ports"] == ["80:80", "443:443"]
    assert set(compose["volumes"]) == {
        "app_data",
        "app_backups",
        "caddy_data",
        "caddy_config",
    }
    assert app["volumes"] == ["app_data:/data"]


def test_compose_isolates_backup_restore_and_bootstrap_mounts() -> None:
    compose = yaml.safe_load((PROJECT_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    services = compose["services"]

    assert services["backup"]["profiles"] == ["backup"]
    assert services["backup"]["volumes"] == [
        "app_data:/data:ro",
        "app_backups:/backups",
    ]
    assert services["restore"]["profiles"] == ["restore"]
    assert services["restore"]["volumes"] == [
        "app_data:/data",
        "app_backups:/backups:ro",
    ]
    assert services["bootstrap"]["profiles"] == ["bootstrap"]
    assert services["bootstrap"]["volumes"] == ["app_data:/data"]
    for service_name in ("backup", "restore", "bootstrap"):
        service = services[service_name]
        assert service["network_mode"] == "none"
        assert service["read_only"] is True
        assert service["cap_drop"] == ["ALL"]
        assert service["security_opt"] == ["no-new-privileges:true"]


def test_compose_mounts_secrets_without_putting_values_in_app_environment() -> None:
    compose_text = (PROJECT_ROOT / "compose.yaml").read_text(encoding="utf-8")
    compose = yaml.safe_load(compose_text)
    app = compose["services"]["app"]
    bootstrap = compose["services"]["bootstrap"]

    assert compose["secrets"] == {
        "bootstrap_admin_password": {
            "file": "${LEAD_AGENT_ADMIN_PASSWORD_FILE:?set LEAD_AGENT_ADMIN_PASSWORD_FILE}"
        },
        "session_secret": {
            "file": "${LEAD_AGENT_SESSION_SECRET_FILE:?set LEAD_AGENT_SESSION_SECRET_FILE}"
        },
    }
    assert app["secrets"] == [
        {"source": "session_secret", "target": "session_secret"}
    ]
    assert app["environment"]["LEAD_AGENT_SESSION_SECRET_FILE"] == (
        "/run/secrets/session_secret"
    )
    assert "LEAD_AGENT_SESSION_SECRET" not in app["environment"]
    assert "LEAD_AGENT_ADMIN_PASSWORD" not in app["environment"]
    assert "LEAD_AGENT_ADMIN_PASSWORD_FILE" not in app["environment"]
    assert bootstrap["secrets"] == [
        {
            "source": "bootstrap_admin_password",
            "target": "bootstrap_admin_password",
        }
    ]
    assert "${LEAD_AGENT_DOMAIN:?set LEAD_AGENT_DOMAIN}" in compose_text


def test_caddyfile_matches_approved_tls_and_security_headers() -> None:
    caddyfile = (PROJECT_ROOT / "deploy/Caddyfile").read_text(encoding="utf-8")

    assert caddyfile == """{$LEAD_AGENT_DOMAIN} {
    encode zstd gzip
    reverse_proxy app:8000
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options "nosniff"
        X-Frame-Options "DENY"
        Referrer-Policy "strict-origin-when-cross-origin"
    }
}
"""


def test_dockerfile_runs_one_uvicorn_worker_as_non_root() -> None:
    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert re.search(r"^FROM python:.*slim", dockerfile, re.MULTILINE)
    assert "USER leadagent" in dockerfile
    assert 'VOLUME ["/data"]' in dockerfile
    assert 'VOLUME ["/data", "/backups"]' not in dockerfile
    assert (
        'CMD ["uvicorn", "lead_agent.web.app:create_app", "--factory", "--host", '
        '"0.0.0.0", "--port", "8000", "--workers", "1"]'
    ) in dockerfile


def test_caddy_container_is_non_root_read_only_and_minimally_capable() -> None:
    compose = yaml.safe_load((PROJECT_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    caddy = compose["services"]["caddy"]
    caddy_dockerfile = (PROJECT_ROOT / "deploy/Caddy.Dockerfile").read_text(
        encoding="utf-8"
    )

    assert caddy["user"] == "10001:10001"
    assert caddy["read_only"] is True
    assert caddy["cap_drop"] == ["ALL"]
    assert caddy["cap_add"] == ["NET_BIND_SERVICE"]
    assert caddy["security_opt"] == ["no-new-privileges:true"]
    assert caddy["volumes"] == [
        "./deploy/Caddyfile:/etc/caddy/Caddyfile:ro",
        "caddy_data:/data",
        "caddy_config:/config",
    ]
    assert "USER 10001:10001" in caddy_dockerfile


def test_caddy_migration_profile_has_only_required_privilege_and_mounts() -> None:
    compose = yaml.safe_load((PROJECT_ROOT / "compose.yaml").read_text(encoding="utf-8"))
    migration = compose["services"]["caddy-migrate"]

    assert migration["profiles"] == ["caddy-migrate"]
    assert migration["user"] == "0:0"
    assert migration["network_mode"] == "none"
    assert migration["read_only"] is True
    assert migration["security_opt"] == ["no-new-privileges:true"]
    assert migration["cap_drop"] == ["ALL"]
    assert migration["cap_add"] == ["CHOWN"]
    assert migration["volumes"] == [
        "caddy_data:/data",
        "caddy_config:/config",
    ]
    assert migration.get("secrets") is None
    assert migration.get("ports") is None
    assert migration["command"] == [
        "sh",
        "-ec",
        "chown -R 10001:10001 /data /config",
    ]


def test_recovery_clis_are_installed_as_project_commands() -> None:
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject_file:
        pyproject = tomllib.load(pyproject_file)

    scripts = pyproject["project"]["scripts"]
    assert scripts["lead-agent-backup"] == "scripts.backup_sqlite:main"
    assert scripts["lead-agent-bootstrap"] == "scripts.bootstrap_admin:main"
    assert scripts["lead-agent-restore"] == "scripts.restore_sqlite:main"


def test_chinese_readme_covers_operator_and_sales_handoff() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    for required in (
        "本地启动",
        "两个账号",
        "销售人员不需要 Codex",
        "法律与安全边界",
        "DNS",
        "deploy/production.env.example",
        "每日备份",
        "恢复演练",
        "回滚",
        "Docker secret",
        "--profile bootstrap",
        "--profile backup",
        "--profile restore",
        "--profile caddy-migrate",
        "删除一次性管理员引导密钥",
        "pre-restore",
        "corrupt",
        "-journal",
        "-wal",
        "-shm",
        "旧版本",
    ):
        assert required in readme

    assert "exec -T app lead-agent-backup" not in readme
    stop = readme.index("stop caddy")
    migrate = readme.index("--profile caddy-migrate run --rm caddy-migrate", stop)
    restart = readme.index("up -d app caddy", migrate)
    assert stop < migrate < restart


def test_crontab_records_only_backup_result_metadata() -> None:
    crontab = (PROJECT_ROOT / "deploy/crontab.example").read_text(encoding="utf-8")

    assert "lead-agent-backup" in crontab
    assert "--profile backup run --rm backup" in crontab
    assert " exec " not in crontab
    assert "result=success" in crontab
    assert "result=failure" in crontab
    assert "OPENAI" not in crontab
