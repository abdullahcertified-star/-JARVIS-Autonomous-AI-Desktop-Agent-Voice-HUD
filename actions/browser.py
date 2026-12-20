"""open_url / search_google / search_youtube: browser-driven actions.

All three accept an optional "browser" field (e.g. "edge", "chrome",
"firefox") to target a specific installed browser instead of the OS
default -- resolved via the same fuzzy app search used by open_app, so no
separate browser registry is needed.
"""

from __future__ import annotations

import os
import re
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

from dispatcher import register
from search.app_search import get_index
from utils.helpers import fail, ok

# Kinds the app index can actually launch with a URL argument via
# os.startfile(path, arguments=...). UWP/folder/file entries can't take an
# extra argument this way, so those fall back to the OS default browser.
_ARGV_LAUNCHABLE_KINDS = {"exe", "lnk"}


def _navigate_in_existing_browser(url: str, browser: str | None, new_tab: bool = False) -> str | None:
    """If the requested (or any) browser is already open, navigates its active tab (or opens a new tab when new_tab=True)."""
    try:
        import time
        import keyboard as kb
        import pyperclip
        from actions.window_workspace import _find_window, _focus_hwnd

        candidates = [browser.lower().strip()] if browser else ["edge", "chrome", "brave", "firefox"]
        for name in candidates:
            win = _find_window(name)
            if win:
                _focus_hwnd(win["hwnd"])
                time.sleep(0.12)
                if new_tab:
                    kb.send("ctrl+t")
                    time.sleep(0.12)
                else:
                    kb.send("ctrl+l")
                    time.sleep(0.06)
                pyperclip.copy(url)
                kb.send("ctrl+v")
                time.sleep(0.05)
                kb.send("enter")
                tab_note = "new tab of" if new_tab else "existing"
                return f" in {tab_note} {win['title']}"
    except Exception:
        return None
    return None


def _open_in_browser(url: str, browser: str | None, reuse_tab: bool = True, new_tab: bool = False) -> str:
    """Opens url, reusing the active tab or opening a new tab in an already-open browser."""
    if reuse_tab or new_tab:
        reused = _navigate_in_existing_browser(url, browser, new_tab=new_tab)
        if reused:
            return reused

    if browser:
        app = get_index().find(browser)
        if app and app.kind in _ARGV_LAUNCHABLE_KINDS:
            os.startfile(app.path, arguments=url)  # noqa: S606
            return f" in {app.name}"
        webbrowser.open(url)
        if app:
            return f" (couldn't target {app.name} directly, used your default browser)"
        return f" (browser '{browser}' not found, used your default browser)"

    webbrowser.open(url)
    return ""


@register("open_url")
def open_url(data: dict[str, Any]) -> dict[str, Any]:
    url = (data.get("url") or "").strip()
    if not url:
        return fail("No URL provided")

    if "://" not in url:
        url = f"https://{url}"

    note = _open_in_browser(url, data.get("browser"), new_tab=bool(data.get("new_tab", False)))
    return ok(f"Opened {url}{note}")


@register("search_google")
def search_google(data: dict[str, Any]) -> dict[str, Any]:
    query = (data.get("query") or "").strip()
    if not query:
        return fail("No search query provided")

    search_url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
    note = _open_in_browser(search_url, data.get("browser"))
    return ok(f"Searching Google for {query}{note}")


@register("search_youtube")
def search_youtube(data: dict[str, Any]) -> dict[str, Any]:
    query = (data.get("query") or "").strip()
    if not query:
        return fail("No search query provided")

    if query.lower().strip("/") in ("youtube", "youtube.com", "www.youtube.com", "yt"):
        note = _open_in_browser("https://www.youtube.com/", data.get("browser"))
        return ok(f"Opened YouTube{note}")

    search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    note = _open_in_browser(search_url, data.get("browser"))
    return ok(f"Searching YouTube for {query}{note}")


def _find_first_youtube_video_id(query: str) -> str:
    """Fetches YouTube search HTML and returns the first 11-char videoId, or '' on failure."""
    search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(
        search_url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            html = resp.read(350_000).decode("utf-8", errors="ignore")
        m = re.search(r'"videoId"\s*:\s*"([a-zA-Z0-9_-]{11})"', html)
        return m.group(1) if m else ""
    except Exception:
        return ""


@register("play_youtube")
def play_youtube(data: dict[str, Any]) -> dict[str, Any]:
    query = (data.get("query") or "").strip()
    if not query:
        return fail("No video or song query provided")

    vid = _find_first_youtube_video_id(query)
    if vid:
        watch_url = f"https://www.youtube.com/watch?v={vid}&autoplay=1"
        note = _open_in_browser(watch_url, data.get("browser"))
        return ok(f"Playing '{query}' on YouTube{note}", url=watch_url, video_id=vid)

    search_url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    note = _open_in_browser(search_url, data.get("browser"))
    return ok(f"Opened YouTube search for '{query}'{note}", url=search_url)
