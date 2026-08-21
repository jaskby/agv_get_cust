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
        "LEAD_AGENT_SESSION_SECRET": "",
        "LEAD_AGENT_ADMIN_USER": "admin",
        "LEAD_AGENT_ADMIN_PASSWORD": "",
        "LEAD_AGENT_SECURE_COOKIES": "1",
        "LEAD_AGENT_DOMAIN": "leads.example.com",
    }
    assert "OPENAI" not in "\n".join(lines)


def test_compose_is_single_instance_and_only_caddy_publishes_ports() -> None:
    compose = yaml.safe_load((PROJECT_ROOT / "compose.yaml").read_text(encoding="utf-8"))

    assert set(compose["services"]) == {"app", "caddy"}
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
    assert {item.split(":", 1)[0] for item in app["volumes"]} == {
        "app_data",
        "app_backups",
    }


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
    assert 'VOLUME ["/data", "/backups"]' in dockerfile
    assert (
        'CMD ["uvicorn", "lead_agent.web.app:create_app", "--factory", "--host", '
        '"0.0.0.0", "--port", "8000", "--workers", "1"]'
    ) in dockerfile


def test_recovery_clis_are_installed_as_project_commands() -> None:
    with (PROJECT_ROOT / "pyproject.toml").open("rb") as pyproject_file:
        pyproject = tomllib.load(pyproject_file)

    scripts = pyproject["project"]["scripts"]
    assert scripts["lead-agent-backup"] == "scripts.backup_sqlite:main"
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
    ):
        assert required in readme


def test_crontab_records_only_backup_result_metadata() -> None:
    crontab = (PROJECT_ROOT / "deploy/crontab.example").read_text(encoding="utf-8")

    assert "lead-agent-backup" in crontab
    assert "result=success" in crontab
    assert "result=failure" in crontab
    assert "OPENAI" not in crontab
