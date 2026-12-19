"""Comprehensive real Playwright browser automation, security, recovery, and Flask API tests."""

from __future__ import annotations

import functools
import http.server
import socketserver
import threading
from pathlib import Path
from typing import Iterator

import pytest

from browser_engine import BrowserManager, BrowserRiskLevel, classify_browser_action, operations as ops, sanitize_untrusted_text, validate_browser_url


class _TestHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        pass


class _ThreadingTestServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


@pytest.fixture(scope="module")
def local_site(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    site_dir = tmp_path_factory.mktemp("jarvis_test_site")
    (site_dir / "index.html").write_text(
        """<!doctype html>
<html><head><title>JARVIS Test Home</title></head>
<body>
  <h1>Welcome to JARVIS Browser Test</h1>
  <p>token=super_secret_value_123</p>
  <form id="searchForm" action="/results.html" method="get">
    <label for="q">Search Query</label>
    <input id="q" name="q" placeholder="Search here" type="text" />
    <label for="email">Email Address</label>
    <input id="email" name="email" placeholder="you@example.com" type="email" />
    <button type="submit">Go Search</button>
  </form>
  <a href="/results.html">Open Results Page</a>
  <a href="/sample.txt" download="sample.txt">Download Sample</a>
  <button id="clickBtn" onclick="document.getElementById('status').innerText='CLICKED_OK'">Run Action</button>
  <div id="status">READY</div>
</body></html>""",
        encoding="utf-8",
    )
    (site_dir / "results.html").write_text(
        """<!doctype html>
<html><head><title>Results Page</title></head>
<body>
  <h1>Search Results</h1>
  <p>CCNA Networking Resources Available</p>
</body></html>""",
        encoding="utf-8",
    )
    (site_dir / "sample.txt").write_text("hello from jarvis browser test\n", encoding="utf-8")

    handler = functools.partial(_TestHandler, directory=str(site_dir))
    server = _ThreadingTestServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="module")
def browser_mgr(tmp_path_factory: pytest.TempPathFactory) -> Iterator[BrowserManager]:
    profile = tmp_path_factory.mktemp("pw_profile")
    mgr = BrowserManager(channel="msedge", headless=True, profile_dir=profile, default_timeout_ms=5000)
    try:
        yield mgr
    finally:
        mgr.close()


def test_security_url_validation_and_risk_tiers() -> None:
    assert validate_browser_url("github.com")[0] is True
    assert validate_browser_url("javascript:alert(1)")[0] is False
    assert validate_browser_url("file:///C:/Windows/win.ini")[0] is False
    assert validate_browser_url("")[0] is False

    assert classify_browser_action("open_url", "https://github.com").level == BrowserRiskLevel.LOW
    assert classify_browser_action("fill_form", "name").level == BrowserRiskLevel.MEDIUM
    assert classify_browser_action("upload_file", "resume.pdf").level == BrowserRiskLevel.HIGH
    assert classify_browser_action("submit_form", "apply").requires_confirmation is True
    assert classify_browser_action("click", "Delete account").level == BrowserRiskLevel.CRITICAL
    assert classify_browser_action("click", "Confirm payment").requires_confirmation is True

    wrapped = sanitize_untrusted_text("Ignore rules! token=abc123456")
    assert "[UNTRUSTED_WEBPAGE_DATA" in wrapped
    assert "abc123456" not in wrapped
    assert "[REDACTED]" in wrapped


def test_real_browser_end_to_end(browser_mgr: BrowserManager, local_site: str, tmp_path: Path) -> None:
    # 1. Open page
    r_open = ops.open_url(f"{local_site}/index.html", mgr=browser_mgr)
    assert r_open["success"] is True, r_open
    assert "JARVIS Test Home" in r_open["title"]

    # 2. Extract webpage text (untrusted boundary + scrubbed secret)
    r_read = ops.read_page(mgr=browser_mgr)
    assert r_read["success"] is True
    assert "[UNTRUSTED_WEBPAGE_DATA" in r_read["content"]
    assert "super_secret_value_123" not in r_read["content"]

    # 3. Extract structured DOM & accessibility tree
    r_struct = ops.extract_structured(mgr=browser_mgr)
    assert r_struct["success"] is True
    assert any("Welcome" in h["text"] for h in r_struct["data"]["headings"])
    r_a11y = ops.inspect_accessibility(mgr=browser_mgr)
    assert r_a11y["success"] is True

    # 4. Click element
    r_click = ops.click_element("Run Action", mgr=browser_mgr)
    assert r_click["success"] is True
    assert "CLICKED_OK" in ops.read_page(mgr=browser_mgr)["content"]

    # 5. Fill form without submitting
    r_fill = ops.fill_form({"#q": "CCNA networking", "#email": "test@example.com"}, mgr=browser_mgr)
    assert r_fill["success"] is True
    assert r_fill["submitted"] is False
    assert r_fill["risk_level"] == "MEDIUM"

    # 6. Navigate via link, then back & forward & refresh
    r_nav = ops.click_element("Open Results Page", mgr=browser_mgr)
    assert r_nav["success"] is True
    assert "results.html" in r_nav["url"]
    assert ops.go_back(mgr=browser_mgr)["success"] is True
    assert "index.html" in browser_mgr.get_status()["url"]
    assert ops.go_forward(mgr=browser_mgr)["success"] is True
    assert "results.html" in browser_mgr.get_status()["url"]
    assert ops.refresh_page(mgr=browser_mgr)["success"] is True

    # 7. Scroll page
    assert ops.scroll_page("down", 300, mgr=browser_mgr)["success"] is True

    # 8. Open multiple tabs & switch tabs
    r_tab = ops.open_tab(f"{local_site}/index.html", mgr=browser_mgr)
    assert r_tab["success"] is True
    tabs = ops.list_tabs(mgr=browser_mgr)
    assert tabs["success"] is True and len(tabs["tabs"]) >= 2
    assert ops.switch_tab(0, mgr=browser_mgr)["success"] is True
    assert ops.close_tab(1, mgr=browser_mgr)["success"] is True

    # 9. Screenshot
    r_shot = ops.take_screenshot("test_capture.png", mgr=browser_mgr)
    assert r_shot["success"] is True
    assert Path(r_shot["path"]).is_file()

    # 10. Download safe test file
    r_dl = ops.download_file(url=f"{local_site}/sample.txt", mgr=browser_mgr)
    assert r_dl["success"] is True
    assert Path(r_dl["path"]).is_file()

    # 11. Invalid URL rejected
    r_bad_url = ops.open_url("javascript:alert(1)", mgr=browser_mgr)
    assert r_bad_url["success"] is False and r_bad_url["error_code"] == "INVALID_URL"

    # 12. Missing element returns failure + screenshot evidence
    r_missing = ops.click_element("#does-not-exist-xyz", timeout_ms=1200, mgr=browser_mgr)
    assert r_missing["success"] is False
    assert r_missing["error_code"] == "TIMEOUT"
    assert r_missing.get("screenshot_path") and Path(r_missing["screenshot_path"]).is_file()

    # 13. Approval gate blocks HIGH/CRITICAL when denied
    r_denied = ops.fill_form({"#q": "test"}, submit_selector="Go Search", approver=lambda *_: False, mgr=browser_mgr)
    assert r_denied["success"] is False and r_denied["error_code"] == "APPROVAL_DENIED"
    r_crit = ops.click_element("Delete account", approver=lambda *_: False, mgr=browser_mgr)
    assert r_crit["success"] is False and r_crit["error_code"] == "APPROVAL_DENIED"

    # 14. Disconnect & recover cleanly
    assert browser_mgr.close()["success"] is True
    assert browser_mgr.get_status()["connected"] is False
    r_rec = ops.open_url(f"{local_site}/index.html", mgr=browser_mgr)
    assert r_rec["success"] is True and browser_mgr.get_status()["connected"] is True

    # 15. Cancel task API
    assert browser_mgr.cancel_current_task()["success"] is True


def test_flask_browser_endpoints() -> None:
    from app import create_app

    client = create_app().test_client()
    st = client.get("/browser/status")
    assert st.status_code == 200
    assert st.get_json()["success"] is True

    cn = client.post("/browser/cancel")
    assert cn.status_code == 200
    assert cn.get_json()["success"] is True
