"""Thread-safe AsyncIO Playwright BrowserManager with persistent profiles, recovery, cancellation, and HUD status."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Coroutine, Optional, TypeVar

logger = logging.getLogger("jarvis.browser")

T = TypeVar("T")

_DEFAULT_PROFILE_DIR = Path.home() / ".jarvis" / "browser_profile"
_FAILURE_SHOT_DIR = Path(__file__).resolve().parent.parent / "screenshots" / "browser_failures"
_DOWNLOAD_DIR = Path.home() / "Downloads" / "JARVIS"


class BrowserManager:
    """Manages a single persistent Playwright AsyncIO browser session on a dedicated event-loop thread."""

    def __init__(
        self,
        *,
        channel: str = "msedge",
        headless: Optional[bool] = None,
        profile_dir: Optional[Path] = None,
        default_timeout_ms: int = 15000,
    ) -> None:
        self.preferred_channel = os.getenv("JARVIS_BROWSER_CHANNEL", channel).strip().lower() or "msedge"
        if headless is None:
            env_hl = os.getenv("JARVIS_BROWSER_HEADLESS", "false").lower()
            self.headless = env_hl in ("true", "1", "yes")
        else:
            self.headless = bool(headless)
        self.profile_dir = Path(profile_dir) if profile_dir else _DEFAULT_PROFILE_DIR
        self.default_timeout_ms = int(default_timeout_ms)

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._thread_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._active_future: Optional[concurrent.futures.Future[Any]] = None
        self._status_lock = threading.Lock()

        # Owned exclusively by self._loop thread
        self._pw: Any = None
        self._context: Any = None
        self._pages: list[Any] = []
        self._active_index: int = 0
        self._active_browser_name: str = ""

        # Live telemetry snapshot for Flask / HUD
        self._status: dict[str, Any] = {
            "connected": False,
            "browser": "",
            "url": "",
            "title": "",
            "active_tab": 0,
            "tab_count": 0,
            "tabs": [],
            "current_task": "",
            "progress": "",
            "last_action": "",
            "last_success": None,
            "last_error": "",
            "approval_pending": "",
            "updated_at": time.time(),
        }

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._thread_lock:
            if self._loop is not None and self._thread is not None and self._thread.is_alive():
                return self._loop
            ready = threading.Event()

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                ready.set()
                loop.run_forever()

            self._thread = threading.Thread(target=_runner, name="jarvis-playwright", daemon=True)
            self._thread.start()
            ready.wait(timeout=5.0)
            if self._loop is None:
                raise RuntimeError("Failed to start Playwright event loop thread.")
            return self._loop

    def update_status(self, **kwargs: Any) -> None:
        with self._status_lock:
            self._status.update(kwargs)
            self._status["updated_at"] = time.time()

    def get_status(self) -> dict[str, Any]:
        with self._status_lock:
            return dict(self._status)

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def cancel_current_task(self) -> dict[str, Any]:
        """Requests cancellation of the currently running browser operation."""
        self._cancel_event.set()
        fut = self._active_future
        if fut is not None and not fut.done():
            fut.cancel()
        self.update_status(
            current_task="",
            progress="Cancelled",
            last_action="cancel_task",
            last_success=False,
            last_error="Task cancelled by user.",
        )
        return {"success": True, "message": "Browser task cancellation requested."}

    def run_sync(self, coro: Coroutine[Any, Any, T], *, timeout: float = 45.0, task_name: str = "") -> T:
        """Executes a coroutine on the Playwright thread safely from any sync caller."""
        loop = self._ensure_loop()
        self._cancel_event.clear()
        if task_name:
            self.update_status(current_task=task_name, progress="Running", last_error="")
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        self._active_future = fut
        try:
            return fut.result(timeout=timeout)
        except concurrent.futures.CancelledError:
            raise RuntimeError("Browser task was cancelled by user.")
        except concurrent.futures.TimeoutError:
            fut.cancel()
            raise TimeoutError(f"Browser task '{task_name or 'operation'}' timed out after {timeout:.0f}s.")
        finally:
            if self._active_future is fut:
                self._active_future = None

    def _is_context_alive(self) -> bool:
        if self._context is None:
            return False
        try:
            browser = self._context.browser
            if browser is not None and hasattr(browser, "is_connected") and not browser.is_connected():
                return False
            # Accessing .pages verifies the persistent context hasn't been closed.
            _ = self._context.pages
            return True
        except Exception:
            return False

    async def ensure_connected(self) -> Any:
        """Starts or safely reconnects the persistent Playwright browser context."""
        if self._is_context_alive():
            self._sync_pages()
            return self.get_active_page()

        # Clean up stale handle before reconnecting
        await self._close_handles()

        from playwright.async_api import async_playwright

        self._pw = await async_playwright().start()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        _DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

        candidates = [self.preferred_channel, "msedge", "chrome", "chromium"]
        tried: set[str] = set()
        last_exc: Optional[Exception] = None

        for ch in candidates:
            if ch in tried:
                continue
            tried.add(ch)
            try:
                launch_kwargs: dict[str, Any] = {
                    "user_data_dir": str(self.profile_dir),
                    "headless": self.headless,
                    "accept_downloads": True,
                    "downloads_path": str(_DOWNLOAD_DIR),
                    "viewport": {"width": 1280, "height": 760},
                    "args": ["--disable-blink-features=AutomationControlled"],
                }
                if ch in ("msedge", "chrome"):
                    launch_kwargs["channel"] = ch
                self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)
                self._context.set_default_timeout(self.default_timeout_ms)
                self._active_browser_name = ch
                self._sync_pages()
                page = self.get_active_page()
                await self._refresh_status_async()
                logger.info("Playwright connected using %s (headless=%s)", ch, self.headless)
                return page
            except Exception as exc:
                last_exc = exc
                logger.warning("Playwright launch with channel=%s failed: %s", ch, exc)
                continue

        await self._close_handles()
        self.update_status(connected=False, last_error=f"Failed to launch browser: {last_exc}")
        raise RuntimeError(f"Could not launch any Playwright browser: {last_exc}")

    def _sync_pages(self) -> list[Any]:
        if self._context is None:
            self._pages = []
            self._active_index = 0
            return self._pages
        alive = [p for p in list(self._context.pages) if not p.is_closed()]
        self._pages = alive
        if not self._pages:
            self._active_index = 0
        else:
            self._active_index = max(0, min(self._active_index, len(self._pages) - 1))
        return self._pages

    def get_active_page(self) -> Any:
        pages = self._sync_pages()
        if not pages:
            raise RuntimeError("No open browser tab available.")
        return pages[self._active_index]

    async def ensure_page(self) -> Any:
        await self.ensure_connected()
        pages = self._sync_pages()
        if not pages:
            page = await self._context.new_page()
            self._pages = [page]
            self._active_index = 0
            return page
        return pages[self._active_index]

    async def capture_failure_screenshot(self, prefix: str = "error") -> str:
        """Captures a diagnostic screenshot when an action fails; returns path or ''."""
        try:
            if not self._is_context_alive():
                return ""
            page = self.get_active_page()
            _FAILURE_SHOT_DIR.mkdir(parents=True, exist_ok=True)
            fname = f"{prefix}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            out = _FAILURE_SHOT_DIR / fname
            await page.screenshot(path=str(out), timeout=5000)
            return str(out)
        except Exception:
            return ""

    async def _refresh_status_async(self, **extra: Any) -> dict[str, Any]:
        pages = self._sync_pages()
        tabs_info: list[dict[str, Any]] = []
        active_url = ""
        active_title = ""
        for idx, p in enumerate(pages):
            try:
                u = p.url or ""
            except Exception:
                u = ""
            try:
                t = await p.title()
            except Exception:
                t = ""
            tabs_info.append({"index": idx, "url": u, "title": t, "active": idx == self._active_index})
            if idx == self._active_index:
                active_url = u
                active_title = t

        self.update_status(
            connected=self._is_context_alive(),
            browser=self._active_browser_name,
            url=active_url,
            title=active_title,
            active_tab=self._active_index,
            tab_count=len(tabs_info),
            tabs=tabs_info,
            **extra,
        )
        return self.get_status()

    async def _close_handles(self) -> None:
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._pages = []
        self._active_index = 0
        self._active_browser_name = ""
        self.update_status(connected=False, browser="", url="", title="", active_tab=0, tab_count=0, tabs=[])

    def close(self) -> dict[str, Any]:
        """Cleanly closes the Playwright browser context and resets state."""
        if self._loop is None or self._thread is None or not self._thread.is_alive():
            self.update_status(connected=False, current_task="", progress="Closed")
            return {"success": True, "message": "Browser already closed."}
        try:
            self.run_sync(self._close_handles(), timeout=10.0, task_name="close_browser")
        except Exception:
            pass
        self.update_status(current_task="", progress="Closed", last_action="close_browser", last_success=True)
        return {"success": True, "message": "Browser session closed cleanly."}


_manager_instance: Optional[BrowserManager] = None
_manager_lock = threading.Lock()


def get_browser_manager() -> BrowserManager:
    global _manager_instance
    if _manager_instance is None:
        with _manager_lock:
            if _manager_instance is None:
                _manager_instance = BrowserManager()
    return _manager_instance
