from html import unescape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil
import struct
import subprocess
from threading import Thread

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


def _run_chrome_dump(chrome: str, url: str, *extra_args: str) -> str:
    result = subprocess.run(
        [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--allow-file-access-from-files",
            "--window-size=390,844",
            *extra_args,
            "--dump-dom",
            url,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0
    return result.stdout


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
    <nav class="breadcrumb"><a href="#">客户路线</a></nav>
    <section class="followup-route"><ol class="followup-route__list"><li><a href="#">今日跟进客户</a></li></ol></section>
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
    const selectors = [".mobile-brand", ".site-main a"];
    document.querySelector("#surface-width").textContent = document.body.getBoundingClientRect().width;
    document.querySelector("#metrics").textContent = selectors.flatMap((selector) =>
      [...document.querySelectorAll(selector)].map((element) => {{
        const rect = element.getBoundingClientRect();
        return `${{element.className || element.textContent.trim()}}=${{rect.width}}x${{rect.height}}`;
      }})
    ).join(";");
  </script>
</body>
</html>""",
        encoding="utf-8",
    )

    rendered = _run_chrome_dump(chrome, fixture.as_uri())
    surface_match = re.search(
        r'<output id="surface-width">([^<]+)</output>', rendered
    )
    assert surface_match
    assert float(surface_match.group(1)) == 390
    match = re.search(r'<output id="metrics">([^<]+)</output>', rendered)
    assert match, rendered
    measurements = unescape(match.group(1)).split(";")
    for measurement in measurements:
        selector, dimensions = measurement.split("=")
        width, height = (float(value) for value in dimensions.split("x"))
        assert width >= 44, f"{selector} rendered only {width}px wide at 390px"
        assert height >= 44, f"{selector} rendered only {height}px high at 390px"


def test_repeated_htmx_search_keeps_one_results_region(tmp_path):
    chrome = _chrome_binary()
    if chrome is None:
        pytest.skip("Chrome or Chromium is required for HTMX DOM coverage")

    companies_template = (
        PROJECT_ROOT / "lead_agent/web/templates/companies.html"
    ).read_text(encoding="utf-8")
    form = re.search(r'<form class="company-search"[^>]+>', companies_template)
    assert form
    htmx = (
        PROJECT_ROOT / "lead_agent/web/static/vendor/htmx.min.js"
    ).read_bytes()

    index = f"""<!doctype html><html><body>
{form.group(0)}<input name="q" value="AGV"><button>搜索</button></form>
<section id="company-results">初始结果</section>
<output id="dom-result">pending</output>
<script src="/htmx.js"></script>
<script>
let swaps = 0;
document.body.addEventListener("htmx:afterSwap", () => {{
  swaps += 1;
  if (swaps < 2) {{
    setTimeout(() => document.querySelector("form").requestSubmit(), 25);
  }} else {{
    const regions = document.querySelectorAll("#company-results");
    const nested = document.querySelectorAll("#company-results #company-results");
    document.querySelector("#dom-result").textContent = `regions=${{regions.length}};nested=${{nested.length}}`;
  }}
}});
document.addEventListener("DOMContentLoaded", () => document.querySelector("form").requestSubmit());
</script></body></html>"""

    class SearchHandler(BaseHTTPRequestHandler):
        request_count = 0

        def do_GET(self):
            if self.path == "/":
                body, content_type = index.encode(), "text/html; charset=utf-8"
            elif self.path == "/htmx.js":
                body, content_type = htmx, "text/javascript"
            elif self.path.startswith("/companies/search"):
                type(self).request_count += 1
                body = (
                    f'<section id="company-results">搜索 {self.request_count}</section>'
                ).encode()
                content_type = "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), SearchHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        rendered = _run_chrome_dump(
            chrome,
            f"http://127.0.0.1:{server.server_port}/",
            "--virtual-time-budget=3000",
        )
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert SearchHandler.request_count == 2
    assert '<output id="dom-result">regions=1;nested=0</output>' in rendered


def test_long_dynamic_company_values_do_not_overflow_390_pixels(tmp_path):
    chrome = _chrome_binary()
    if chrome is None:
        pytest.skip("Chrome or Chromium is required for overflow coverage")

    css_uri = (PROJECT_ROOT / "lead_agent/web/static/css/app.css").as_uri()
    long_value = "https://public.example/" + "very-long-unbroken-evidence-path-" * 15
    fixture = tmp_path / "long-values.html"
    fixture.write_text(
        f"""<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="{css_uri}">
<style>html, body {{ inline-size: 390px; max-inline-size: 390px; }}</style>
</head><body><main class="site-main"><article class="company-detail">
<section class="company-detail__summary"><p>企业页面：<span class="breakable-content">{long_value}</span></p></section>
<section class="company-contact"><p>联系表单：<span class="breakable-content">{long_value}</span></p></section>
<section class="company-evidence"><ol><li><p>来源：<span class="breakable-content">{long_value}</span></p></li></ol></section>
</article></main><output id="overflow"></output><output id="computed"></output>
<script>
const main = document.querySelector(".site-main");
document.querySelector("#overflow").textContent = main.scrollWidth - main.clientWidth;
const sectionStyle = getComputedStyle(document.querySelector(".company-detail > section"));
const valueStyle = getComputedStyle(document.querySelector(".breakable-content"));
document.querySelector("#computed").textContent = `min-width=${{sectionStyle.minWidth}};overflow-wrap=${{valueStyle.overflowWrap}}`;
</script></body></html>""",
        encoding="utf-8",
    )

    rendered = _run_chrome_dump(chrome, fixture.as_uri())
    assert '<output id="overflow">0</output>' in rendered
    assert '<output id="computed">min-width=0px;overflow-wrap=anywhere</output>' in rendered


def _render_overflow_fixture(tmp_path, chrome, name, content):
    css_uri = (PROJECT_ROOT / "lead_agent/web/static/css/app.css").as_uri()
    fixture = tmp_path / f"{name}.html"
    fixture.write_text(
        f"""<!doctype html><html><head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="{css_uri}">
<style>html, body {{ inline-size: 390px; max-inline-size: 390px; }}</style>
</head><body><main class="site-main">{content}</main>
<output id="overflow"></output><output id="computed"></output><script>
const main = document.querySelector(".site-main");
const probe = document.querySelector("[data-overflow-probe]");
document.querySelector("#overflow").textContent = main.scrollWidth - main.clientWidth;
document.querySelector("#computed").textContent = `main-wrap=${{getComputedStyle(main).overflowWrap}};probe-wrap=${{getComputedStyle(probe).overflowWrap}};probe-min=${{getComputedStyle(probe).minWidth}}`;
</script></body></html>""",
        encoding="utf-8",
    )
    return _run_chrome_dump(chrome, fixture.as_uri())


def test_long_admin_source_url_does_not_overflow_390_pixels(tmp_path):
    chrome = _chrome_binary()
    if chrome is None:
        pytest.skip("Chrome or Chromium is required for admin overflow coverage")

    long_url = "https://public.example/" + "a" * 500
    rendered = _render_overflow_fixture(
        tmp_path,
        chrome,
        "admin-source-overflow",
        f"""<section aria-labelledby="source-list-title"><h2 id="source-list-title">已配置入口</h2>
<ul><li data-overflow-probe>#1 · 工业企业名录 · {long_url} · 已启用
<form><button type="button">停用</button></form></li></ul></section>""",
    )

    assert '<output id="overflow">0</output>' in rendered
    assert (
        '<output id="computed">main-wrap=anywhere;probe-wrap=anywhere;probe-min=0px</output>'
        in rendered
    )


def test_long_company_result_description_does_not_overflow_390_pixels(tmp_path):
    chrome = _chrome_binary()
    if chrome is None:
        pytest.skip("Chrome or Chromium is required for results overflow coverage")

    long_description = "超长客户能力说明" + "WMSAGVROBOTICS" * 40
    rendered = _render_overflow_fixture(
        tmp_path,
        chrome,
        "company-results-overflow",
        f"""<section class="company-results"><div class="result-table-wrap"><table class="result-table">
<tbody><tr class="company-row"><td data-label="客户">
<a class="company-name" href="#">测试客户</a><br><span class="tag-list" data-overflow-probe>{long_description}</span>
</td><td data-label="下一步"><a class="company-card-action" href="#">查看客户</a></td></tr></tbody>
</table></div></section>""",
    )

    assert '<output id="overflow">0</output>' in rendered
    assert (
        '<output id="computed">main-wrap=anywhere;probe-wrap=anywhere;probe-min=0px</output>'
        in rendered
    )


def _relative_luminance(rgb: tuple[int, int, int]) -> float:
    channels = []
    for value in rgb:
        channel = value / 255
        channels.append(
            channel / 12.92
            if channel <= 0.04045
            else ((channel + 0.055) / 1.055) ** 2.4
        )
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(first: tuple[int, int, int], second: tuple[int, int, int]) -> float:
    lighter, darker = sorted(
        (_relative_luminance(first), _relative_luminance(second)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def test_focus_indicator_computed_rings_contrast_on_light_and_dark(tmp_path):
    chrome = _chrome_binary()
    if chrome is None:
        pytest.skip("Chrome or Chromium is required for focus contrast coverage")

    css_uri = (PROJECT_ROOT / "lead_agent/web/static/css/app.css").as_uri()
    fixture = tmp_path / "focus.html"
    fixture.write_text(
        f"""<!doctype html><html><head><link rel="stylesheet" href="{css_uri}"></head>
<body><div style="background:#fff;padding:20px"><a id="focus-target" href="#">客户路线</a></div>
<output id="focus-style"></output><script>
const target = document.querySelector("#focus-target");
target.focus();
const style = getComputedStyle(target);
document.querySelector("#focus-style").textContent = `${{style.outlineColor}}|${{style.boxShadow}}`;
</script></body></html>""",
        encoding="utf-8",
    )

    rendered = _run_chrome_dump(chrome, fixture.as_uri())
    match = re.search(r'<output id="focus-style">([^<]+)</output>', rendered)
    assert match, rendered
    colors = {
        tuple(int(channel) for channel in color)
        for color in re.findall(r"rgb\((\d+), (\d+), (\d+)\)", match.group(1))
    }
    assert colors == {(255, 255, 255), (23, 36, 48)}, match.group(1)
    for background in ((255, 255, 255), (23, 36, 48)):
        assert max(_contrast(color, background) for color in colors) >= 3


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
