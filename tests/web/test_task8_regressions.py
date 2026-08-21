from html import unescape
from pathlib import Path
import re
import shutil
import struct
import subprocess

import pytest


PROJECT_ROOT = Path(__file__).parents[2]
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chrome_binary() -> str | None:
    for candidate in (
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def test_mobile_interaction_targets_render_at_least_44_pixels(tmp_path):
    chrome = _chrome_binary()
    if chrome is None:
        pytest.skip("Chrome or Chromium is required for rendered-dimension coverage")

    css_uri = (PROJECT_ROOT / "lead_agent/web/static/css/app.css").as_uri()
    fixture = tmp_path / "mobile-targets.html"
    fixture.write_text(
        f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <link rel="stylesheet" href="{css_uri}">
  <style>html, body {{ inline-size: 390px; max-inline-size: 390px; }}</style>
</head>
<body>
  <header class="mobile-topbar">
    <a class="mobile-brand" href="#"><strong>工业线索站</strong><span>SALES ROUTE</span></a>
    <button class="icon-button" type="button">账户</button>
  </header>
  <main class="site-main">
    <div class="result-table-wrap">
      <table class="result-table"><tbody><tr>
        <td data-label="公司"><a class="company-name" href="#">宁波精密机械有限公司</a></td>
        <td data-label="操作"><a class="company-card-action" href="#">查看客户</a></td>
      </tr></tbody></table>
    </div>
  </main>
  <output id="surface-width"></output>
  <output id="metrics"></output>
  <script>
    const selectors = [".mobile-brand", ".company-name", ".company-card-action"];
    document.querySelector("#surface-width").textContent = document.body.getBoundingClientRect().width;
    document.querySelector("#metrics").textContent = selectors.map((selector) => {{
      const rect = document.querySelector(selector).getBoundingClientRect();
      return `${{selector}}=${{rect.width}}x${{rect.height}}`;
    }}).join(";");
  </script>
</body>
</html>""",
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--allow-file-access-from-files",
            "--window-size=390,844",
            "--dump-dom",
            fixture.as_uri(),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    surface_match = re.search(
        r'<output id="surface-width">([^<]+)</output>', result.stdout
    )
    assert surface_match
    assert float(surface_match.group(1)) == 390
    match = re.search(r'<output id="metrics">([^<]+)</output>', result.stdout)
    assert match, result.stdout
    measurements = unescape(match.group(1)).split(";")
    for measurement in measurements:
        selector, dimensions = measurement.split("=")
        width, height = (float(value) for value in dimensions.split("x"))
        assert width >= 44, f"{selector} rendered only {width}px wide at 390px"
        assert height >= 44, f"{selector} rendered only {height}px high at 390px"


@pytest.mark.parametrize(
    ("filename", "expected_dimensions"),
    (
        ("task8-desktop-1440x900.png", (1440, 900)),
        ("task8-mobile-390x844.png", (390, 844)),
    ),
)
def test_qa_screenshots_are_real_png_files(filename, expected_dimensions):
    screenshot = PROJECT_ROOT / "docs/qa" / filename
    contents = screenshot.read_bytes()

    assert contents.startswith(PNG_SIGNATURE)
    assert contents[12:16] == b"IHDR"
    assert struct.unpack(">II", contents[16:24]) == expected_dimensions
