"""Stateful Playwright Speedtest.net automation engine with DOM parsing, verification, and cancellation."""

from __future__ import annotations

import enum
import logging
import re
import threading
import time
from typing import Any, Optional

from browser_engine.manager import BrowserManager, get_browser_manager

logger = logging.getLogger("jarvis.browser.speedtest")


class SpeedtestState(str, enum.Enum):
    IDLE = "IDLE"
    BROWSER_OPENING = "BROWSER_OPENING"
    PAGE_LOADING = "PAGE_LOADING"
    READY = "READY"
    TASK_RUNNING = "TASK_RUNNING"
    WAITING_FOR_PERMISSION = "WAITING_FOR_PERMISSION"
    TEST_RUNNING = "TEST_RUNNING"
    RESULT_AVAILABLE = "RESULT_AVAILABLE"
    TASK_FAILED = "TASK_FAILED"
    CANCELLED = "CANCELLED"


_ACTIVE_STATES = {
    SpeedtestState.BROWSER_OPENING,
    SpeedtestState.PAGE_LOADING,
    SpeedtestState.TASK_RUNNING,
    SpeedtestState.TEST_RUNNING,
}

_SPEEDTEST_URL = "https://www.speedtest.net/"


def parse_speedtest_text(body_text: str) -> dict[str, Any]:
    """Extracts verified Speedtest metrics from rendered DOM innerText without inventing missing values."""
    text = body_text or ""
    out: dict[str, Any] = {
        "download_mbps": None,
        "upload_mbps": None,
        "ping_ms": None,
        "jitter_ms": None,
        "packet_loss": None,
        "server": None,
        "has_result_url": False,
        "running_hint": False,
    }

    # New React/MUI Speedtest.net and classic labels both show "DOWNLOAD Mbps <num>" / "UPLOAD Mbps <num>"
    dl_m = re.search(r"DOWNLOAD\s*(?:Mbps)?\s*[:\n\s]{0,12}(\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if dl_m:
        val = float(dl_m.group(1))
        if val >= 0:
            out["download_mbps"] = val

    ul_m = re.search(r"UPLOAD\s*(?:Mbps)?\s*[:\n\s]{0,12}(\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if ul_m:
        val = float(ul_m.group(1))
        if val >= 0:
            out["upload_mbps"] = val

    ping_m = re.search(r"Ping\s*(?:ms)?\s*[:\n\s]{0,12}(\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if ping_m:
        out["ping_ms"] = float(ping_m.group(1))

    jitter_m = re.search(r"Jitter\s*(?:ms)?\s*[:\n\s]{0,12}(\d+(?:\.\d+)?)", text, re.IGNORECASE)
    if jitter_m:
        out["jitter_ms"] = float(jitter_m.group(1))

    loss_m = re.search(r"Packet\s+Loss\s*[:\n\s]{0,12}(\d+(?:\.\d+)?\s*%)", text, re.IGNORECASE)
    if loss_m:
        out["packet_loss"] = loss_m.group(1).strip()

    if re.search(r"\b(?:connecting|finding\s+optimal\s+server|testing\s+download|testing\s+upload)\b", text, re.IGNORECASE):
        out["running_hint"] = True

    return out


class SpeedtestRunner:
    """Single-instance background Speedtest task controller."""

    def __init__(self, mgr: Optional[BrowserManager] = None) -> None:
        self._mgr = mgr
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self.state: SpeedtestState = SpeedtestState.IDLE
        self.message: str = "No speed test has been run yet."
        self.started_at: float = 0.0
        self.finished_at: float = 0.0
        self.permission_prompt: str = ""
        self.last_result: Optional[dict[str, Any]] = None
        self.last_error: str = ""

    def _bm(self) -> BrowserManager:
        return self._mgr if self._mgr is not None else get_browser_manager()

    def _set_state(self, state: SpeedtestState, message: str, **extra: Any) -> None:
        with self._lock:
            self.state = state
            self.message = message
            if state == SpeedtestState.TASK_FAILED:
                self.last_error = message
            elif state == SpeedtestState.RESULT_AVAILABLE:
                self.last_error = ""
        self._bm().update_status(
            current_task="" if state not in _ACTIVE_STATES else "Speedtest",
            progress=state.value,
            last_action="speedtest",
            last_success=(state == SpeedtestState.RESULT_AVAILABLE) if state in (SpeedtestState.RESULT_AVAILABLE, SpeedtestState.TASK_FAILED, SpeedtestState.CANCELLED) else None,
            last_error=self.last_error if state == SpeedtestState.TASK_FAILED else "",
            approval_pending=self.permission_prompt if state == SpeedtestState.WAITING_FOR_PERMISSION else "",
            **extra,
        )

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            elapsed = 0.0
            if self.started_at > 0:
                end = self.finished_at if self.finished_at > self.started_at else time.time()
                elapsed = round(end - self.started_at, 1)
            return {
                "success": True,
                "state": self.state.value,
                "message": self.message,
                "elapsed_sec": elapsed,
                "permission_prompt": self.permission_prompt,
                "result": dict(self.last_result) if self.last_result else None,
                "error": self.last_error,
            }

    def get_result(self) -> dict[str, Any]:
        with self._lock:
            if self.last_result and self.state == SpeedtestState.RESULT_AVAILABLE:
                return {"success": True, "state": self.state.value, "result": dict(self.last_result), "message": self.message}
            if self.state in _ACTIVE_STATES:
                return {"success": False, "state": self.state.value, "message": f"Speed test is still running ({self.state.value}). {self.message}"}
            if self.last_result:
                return {"success": True, "state": self.state.value, "result": dict(self.last_result), "message": self.message}
            return {"success": False, "state": self.state.value, "message": self.message}

    def cancel(self) -> dict[str, Any]:
        with self._lock:
            if self.state not in _ACTIVE_STATES and self.state != SpeedtestState.WAITING_FOR_PERMISSION:
                return {"success": True, "state": self.state.value, "message": "No active speed test to cancel."}
            self._cancel_event.set()
            self.finished_at = time.time()
        self._set_state(SpeedtestState.CANCELLED, "Speed test cancelled by user.")
        return {"success": True, "state": SpeedtestState.CANCELLED.value, "message": "Speed test cancelled."}

    def start(self, *, wait: bool = False, timeout_sec: float = 95.0) -> dict[str, Any]:
        """Starts a single Speedtest run if not already running."""
        with self._lock:
            if self.state in _ACTIVE_STATES and self._thread is not None and self._thread.is_alive():
                return {
                    "success": True,
                    "already_running": True,
                    "state": self.state.value,
                    "message": f"A speed test is already running ({self.state.value}).",
                }
            self._cancel_event.clear()
            self.started_at = time.time()
            self.finished_at = 0.0
            self.last_error = ""
            self.permission_prompt = ""

        self._set_state(SpeedtestState.BROWSER_OPENING, "Opening Microsoft Edge via Playwright...")

        if wait:
            self._run_worker(timeout_sec=timeout_sec)
            return self.get_status()

        t = threading.Thread(target=self._run_worker, kwargs={"timeout_sec": timeout_sec}, name="jarvis-speedtest", daemon=True)
        self._thread = t
        t.start()
        return {
            "success": True,
            "already_running": False,
            "state": self.state.value,
            "message": "Speed test started. Ask 'how is the speed test going?' for progress.",
        }

    def _run_worker(self, *, timeout_sec: float = 95.0) -> None:
        bm = self._bm()
        try:
            res = bm.run_sync(self._execute_async(bm, timeout_sec=timeout_sec), timeout=timeout_sec + 25.0, task_name="Speedtest")
            if self._cancel_event.is_set():
                return
            self.finished_at = time.time()
            if res.get("success"):
                with self._lock:
                    self.last_result = res["result"]
                r = res["result"]
                parts = []
                if r.get("download_mbps") is not None:
                    parts.append(f"Download: {r['download_mbps']} Mbps")
                if r.get("upload_mbps") is not None:
                    parts.append(f"Upload: {r['upload_mbps']} Mbps")
                if r.get("ping_ms") is not None:
                    parts.append(f"Ping: {r['ping_ms']} ms")
                if r.get("jitter_ms") is not None:
                    parts.append(f"Jitter: {r['jitter_ms']} ms")
                if r.get("packet_loss") is not None:
                    parts.append(f"Packet Loss: {r['packet_loss']}")
                if r.get("server"):
                    parts.append(f"Server: {r['server']}")
                summary = "Speed test complete — " + ", ".join(parts) + "."
                self._set_state(SpeedtestState.RESULT_AVAILABLE, summary)
            else:
                self._set_state(SpeedtestState.TASK_FAILED, res.get("message", "Speed test failed."))
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.finished_at = time.time()
                self._set_state(SpeedtestState.TASK_FAILED, f"Speed test failed: {exc}")

    async def _find_go_button(self, page: Any) -> Any:
        """Locates the Speedtest GO/Start button using current React/MUI and legacy selectors."""
        selectors = [
            "button[aria-label*='start speed test' i]",
            ".js-start-test",
            "a.start-button",
        ]
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if await loc.count() > 0 and await loc.is_visible():
                    return loc
            except Exception:
                continue

        role_loc = page.get_by_role("button", name=re.compile(r"^\s*go\s*$", re.IGNORECASE)).first
        try:
            if await role_loc.count() > 0 and await role_loc.is_visible():
                return role_loc
        except Exception:
            pass
        return None

    async def _read_dom_metrics(self, page: Any) -> dict[str, Any]:
        """Reads Speedtest metrics from both new React DOM and legacy CSS selectors."""
        structured = await page.evaluate(
            """() => {
                const grab = (s) => {
                    const el = document.querySelector(s);
                    return el ? (el.innerText || '').trim() : '';
                };
                const legacyDl = grab('.download-speed');
                const legacyUl = grab('.upload-speed');
                const legacyPing = grab('.ping-speed');
                const server = grab('.result-data .hostUrl, .js-data-sponsor, [data-testid="server-name"]');
                const bodyText = document.body ? document.body.innerText : '';
                const hasLocationModal = /share\\s+your\\s+location|allow\\s+location/i.test(bodyText);
                return {
                    url: location.href,
                    legacyDl,
                    legacyUl,
                    legacyPing,
                    server,
                    bodyText,
                    hasLocationModal,
                };
            }"""
        )
        metrics = parse_speedtest_text(structured.get("bodyText") or "")
        for key, raw_val in (
            ("download_mbps", structured.get("legacyDl")),
            ("upload_mbps", structured.get("legacyUl")),
            ("ping_ms", structured.get("legacyPing")),
        ):
            if metrics.get(key) is None and raw_val:
                m = re.search(r"(\d+(?:\.\d+)?)", str(raw_val))
                if m:
                    metrics[key] = float(m.group(1))
        if structured.get("server"):
            metrics["server"] = str(structured["server"]).strip()[:100]
        metrics["has_result_url"] = "/result/" in str(structured.get("url") or "")
        metrics["has_location_modal"] = bool(structured.get("hasLocationModal"))
        metrics["url"] = str(structured.get("url") or "")
        return metrics

    async def _execute_async(self, bm: BrowserManager, *, timeout_sec: float = 95.0) -> dict[str, Any]:
        if self._cancel_event.is_set():
            return {"success": False, "message": "Cancelled."}

        page = await bm.ensure_page()
        self._set_state(SpeedtestState.PAGE_LOADING, "Loading https://www.speedtest.net/...")

        if "speedtest.net" not in (page.url or "").lower():
            await page.goto(_SPEEDTEST_URL, wait_until="domcontentloaded", timeout=30000)

        # Wait explicitly for the GO button (up to 15s)
        go_btn = None
        wait_deadline = time.monotonic() + 15.0
        while time.monotonic() < wait_deadline:
            if self._cancel_event.is_set():
                return {"success": False, "message": "Cancelled."}
            go_btn = await self._find_go_button(page)
            if go_btn is not None:
                break
            # Also check if a test is already running or finished
            cur = await self._read_dom_metrics(page)
            if cur.get("download_mbps") is not None and cur.get("upload_mbps") is not None and cur.get("has_result_url"):
                return {"success": True, "result": self._clean_result(cur)}
            await page.wait_for_timeout(500)

        if go_btn is None:
            shot = await bm.capture_failure_screenshot("speedtest_no_go")
            return {"success": False, "message": f"Could not find the Speedtest GO button. Screenshot: {shot}"}

        if not await go_btn.is_enabled():
            return {"success": False, "message": "Speedtest GO button is currently disabled."}

        # Check for non-blocking location prompt notice (never auto-grant)
        pre = await self._read_dom_metrics(page)
        if pre.get("has_location_modal"):
            self.permission_prompt = "Speedtest requested location access (not required; kept denied)."
            self._set_state(SpeedtestState.WAITING_FOR_PERMISSION, self.permission_prompt)

        self._set_state(SpeedtestState.READY, "GO button detected and enabled. Starting speed test...")
        await go_btn.click(timeout=10000)
        self._set_state(SpeedtestState.TEST_RUNNING, "Speed test is running (measuring ping, download, and upload)...")

        deadline = time.monotonic() + timeout_sec
        last_dl = None
        last_ul = None
        stable_ticks = 0

        while time.monotonic() < deadline:
            if self._cancel_event.is_set():
                return {"success": False, "message": "Cancelled."}
            await page.wait_for_timeout(1500)
            m = await self._read_dom_metrics(page)
            dl = m.get("download_mbps")
            ul = m.get("upload_mbps")
            ping = m.get("ping_ms")

            prog_parts = []
            if ping is not None:
                prog_parts.append(f"Ping {ping} ms")
            if dl is not None:
                prog_parts.append(f"DL {dl} Mbps")
            if ul is not None:
                prog_parts.append(f"UL {ul} Mbps")
            if prog_parts:
                self._set_state(SpeedtestState.TEST_RUNNING, "Running: " + " | ".join(prog_parts))

            # Completed when navigated to /result/... with both download & upload numbers
            if m.get("has_result_url") and dl is not None and ul is not None and dl > 0 and ul > 0:
                return {"success": True, "result": self._clean_result(m)}

            # Secondary completion signal: both DL & UL > 0, no running hint, and unchanged for 3 consecutive checks
            if dl is not None and ul is not None and dl > 0 and ul > 0 and not m.get("running_hint"):
                if dl == last_dl and ul == last_ul:
                    stable_ticks += 1
                    if stable_ticks >= 3:
                        return {"success": True, "result": self._clean_result(m)}
                else:
                    stable_ticks = 0
                last_dl, last_ul = dl, ul

        shot = await bm.capture_failure_screenshot("speedtest_timeout")
        return {"success": False, "message": f"Speed test timed out after {int(timeout_sec)}s before both download and upload completed. Screenshot: {shot}"}

    @staticmethod
    def _clean_result(m: dict[str, Any]) -> dict[str, Any]:
        return {
            "download_mbps": m.get("download_mbps"),
            "upload_mbps": m.get("upload_mbps"),
            "ping_ms": m.get("ping_ms"),
            "jitter_ms": m.get("jitter_ms"),
            "packet_loss": m.get("packet_loss"),
            "server": m.get("server"),
            "url": m.get("url"),
        }


_runner_instance: Optional[SpeedtestRunner] = None
_runner_lock = threading.Lock()


def get_speedtest_runner() -> SpeedtestRunner:
    global _runner_instance
    if _runner_instance is None:
        with _runner_lock:
            if _runner_instance is None:
                _runner_instance = SpeedtestRunner()
    return _runner_instance
