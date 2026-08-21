from pathlib import Path
import tomllib


def test_web_templates_are_declared_as_package_data():
    project_root = Path(__file__).parents[2]
    with (project_root / "pyproject.toml").open("rb") as pyproject_file:
        pyproject = tomllib.load(pyproject_file)

    package_data = pyproject.get("tool", {}).get("setuptools", {}).get("package-data", {})

    patterns = package_data.get("lead_agent.web", [])
    assert "templates/*.html" in patterns
    assert "templates/errors/*.html" in patterns
    assert "templates/partials/*.html" in patterns
    assert "templates/admin/*.html" in patterns
    assert "static/css/*.css" in patterns
    assert "static/js/*.js" in patterns
    assert "static/vendor/*" in patterns
    assert "static/fonts/*" in patterns
