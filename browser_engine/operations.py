"""Core Playwright browser operations with structured responses, explicit waits, retries, and risk gates."""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

from browser_engine.manager import BrowserManager, get_browser_manager, _DOWNLOAD_DIR
from browser_engine.security import (
    BrowserRiskLevel,
    classify_browser_action,
    request_browser_approval,
    sanitize_untrusted_text,
    validate_browser_url,
)

logger = logging.getLogger("jarvis.browser.ops")

_DEFAULT_SHOT_DIR = Path(__file__).resolve().parent.parent / "screenshots" / "browser"


def _result(
    success: bool,
    action: str,
    message: str,
    *,
    risk_level: str = BrowserRiskLevel.LOW.value,
    duration_ms: float = 0.0,
    error_code: str = "",
    screenshot_path: str = "",
    **extra: Any,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "success": success,
        "action": action,
        "message": message,
        "risk_level": risk_level,
        "duration_ms": round(duration_ms, 2),
    }
    if error_code:
        out["error_code"] = error_code
    if screenshot_path:
        out["screenshot_path"] = screenshot_path
    out.update(extra)
    return out


async def _resolve_locator(page: Any, target: str) -> Any:
    """Resolves a human-friendly target or selector into a Playwright Locator."""
    t = (target or "").strip()
    if not t:
        raise ValueError("Empty element target.")

    # Explicit selector prefixes
    if t.startswith(("css=", "xpath=", "id=", "text=", "role=")):
        return page.locator(t).first
    if t.startswith(("#", ".", "[")) or " > " in t or "=" in t and "[" in t:
        return page.locator(t).first

    # Smart semantic resolution: button/link name -> label -> placeholder -> text -> CSS tag
    for candidate in (
        page.get_by_role("button", name=t, exact=False),
        page.get_by_role("link", name=t, exact=False),
        page.get_by_label(t, exact=False),
        page.get_by_placeholder(t, exact=False),
        page.get_by_role("textbox", name=t, exact=False),
        page.get_by_text(t, exact=False),
    ):
        try:
            if await candidate.count() > 0:
                return candidate.first
        except Exception:
            continue

    return page.locator(t).first


def _run_op(
    mgr: BrowserManager,
    action: str,
    coro_fn: Callable[[BrowserManager], Any],
    *,
    timeout: float = 35.0,
    risk_detail: str = "",
    approver: Optional[Callable[[str, str, str], bool]] = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    decision = classify_browser_action(action, risk_detail)

    if decision.requires_confirmation:
        summary = f"{action}: {risk_detail}".strip(": ")
        mgr.update_status(approval_pending=summary, progress="Awaiting approval")
        approved = request_browser_approval(decision, summary, approver=approver)
        mgr.update_status(approval_pending="")
        if not approved:
            return _result(
                False,
                action,
                f"Action blocked: explicit user approval required ({decision.level.value}). {decision.reason}",
                risk_level=decision.level.value,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                error_code="APPROVAL_DENIED",
            )

    async def _wrapped() -> dict[str, Any]:
        try:
            res = await coro_fn(mgr)
            res["risk_level"] = decision.level.value
            res["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
            await mgr._refresh_status_async(
                current_task="",
                progress="Idle" if res["success"] else "Failed",
                last_action=action,
                last_success=bool(res["success"]),
                last_error="" if res["success"] else res.get("message", ""),
            )
            return res
        except asyncio.CancelledError:
            mgr.update_status(current_task="", progress="Cancelled", last_action=action, last_success=False)
            return _result(
                False,
                action,
                "Browser operation was cancelled.",
                risk_level=decision.level.value,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                error_code="CANCELLED",
            )
        except Exception as exc:
            shot = await mgr.capture_failure_screenshot(prefix=action)
            err_msg = str(exc)
            if "has been closed" in err_msg.lower():
                await mgr._close_handles()
            code = "TIMEOUT" if "timeout" in err_msg.lower() else "BROWSER_ERROR"
            mgr.update_status(
                current_task="",
                progress="Failed",
                last_action=action,
                last_success=False,
                last_error=err_msg[:300],
            )
            logger.warning("Browser op '%s' failed: %s", action, err_msg)
            return _result(
                False,
                action,
                f"Browser '{action}' failed: {err_msg}",
                risk_level=decision.level.value,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                error_code=code,
                screenshot_path=shot,
            )

    try:
        return mgr.run_sync(_wrapped(), timeout=timeout, task_name=f"{action} {risk_detail}".strip())
    except TimeoutError as exc:
        mgr.update_status(current_task="", progress="Timeout", last_action=action, last_success=False, last_error=str(exc))
        return _result(
            False,
            action,
            str(exc),
            risk_level=decision.level.value,
            duration_ms=(time.perf_counter() - started) * 1000.0,
            error_code="TIMEOUT",
        )
    except Exception as exc:
        return _result(
            False,
            action,
            str(exc),
            risk_level=decision.level.value,
            duration_ms=(time.perf_counter() - started) * 1000.0,
            error_code="BROWSER_ERROR",
        )


def open_url(url: str, *, new_tab: bool = False, timeout_ms: int = 20000, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    ok_url, norm_url = validate_browser_url(url)
    if not ok_url:
        return _result(False, "open_url", norm_url, error_code="INVALID_URL")

    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        await bm.ensure_connected()
        if new_tab:
            page = await bm._context.new_page()
            bm._sync_pages()
            bm._active_index = len(bm._pages) - 1
        else:
            page = await bm.ensure_page()
        resp = await page.goto(norm_url, wait_until="domcontentloaded", timeout=timeout_ms)
        status = resp.status if resp is not None else None
        title = await page.title()
        return _result(
            True,
            "open_url",
            f"Opened '{title or norm_url}' ({norm_url}).",
            url=page.url,
            title=title,
            http_status=status,
        )

    return _run_op(m, "open_url", _impl, timeout=max(25.0, timeout_ms / 1000.0 + 10.0), risk_detail=norm_url)


def search_web(
    query: str,
    engine: str = "google",
    *,
    new_tab: bool = False,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return _result(False, "search_web", "Search query cannot be empty.", error_code="INVALID_INPUT")
    eng = (engine or "google").strip().lower()
    if eng == "bing":
        url = f"https://www.bing.com/search?q={urllib.parse.quote(q)}"
    else:
        url = f"https://www.google.com/search?q={urllib.parse.quote(q)}"
    res = open_url(url, new_tab=new_tab, mgr=mgr)
    res["action"] = "search_web"
    res["engine"] = eng
    res["query"] = q
    return res


def youtube_search(
    query: str,
    *,
    new_tab: bool = False,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return _result(False, "youtube_search", "YouTube search query cannot be empty.", error_code="INVALID_INPUT")
    m = mgr or get_browser_manager()
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.new_tab(url) if new_tab else await bm.ensure_page()
        if not new_tab:
            await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        try:
            await page.locator("ytd-video-renderer a#video-title").first.wait_for(state="visible", timeout=6000)
        except Exception:
            pass
        return _result(
            True,
            "youtube_search",
            f"Searched YouTube for '{q}'.",
            url=page.url,
            title=await page.title(),
            query=q,
        )

    return _run_op(m, "youtube_search", _impl, timeout=28.0, risk_detail=url)


def youtube_play(
    index: int = 1,
    query: str = "",
    *,
    new_tab: bool = False,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    m = mgr or get_browser_manager()
    idx = max(1, int(index or 1))
    q = (query or "").strip()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        if q:
            url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
            page = await bm.new_tab(url) if new_tab else await bm.ensure_page()
            if not new_tab:
                await page.goto(url, wait_until="domcontentloaded", timeout=20000)
        else:
            page = await bm.ensure_page()
            if "youtube.com" not in (page.url or "").lower():
                return _result(
                    False,
                    "youtube_play",
                    "YouTube is not open in the built-in browser. Call youtube_search first or pass query.",
                    error_code="NOT_ON_YOUTUBE",
                )

        loc = page.locator("ytd-video-renderer a#video-title")
        try:
            await loc.first.wait_for(state="visible", timeout=7000)
        except Exception:
            return _result(False, "youtube_play", "No YouTube video results found on the page.", error_code="NO_RESULTS")

        count = await loc.count()
        if count == 0:
            return _result(False, "youtube_play", "No YouTube video results found on the page.", error_code="NO_RESULTS")
        pick = min(idx - 1, count - 1)
        target_loc = loc.nth(pick)
        vid_title = (await target_loc.inner_text() or "").strip()
        await target_loc.scroll_into_view_if_needed(timeout=5000)
        await target_loc.click(timeout=8000)
        try:
            await page.wait_for_url("**/watch?v=*", timeout=6000)
        except Exception:
            pass
        return _result(
            True,
            "youtube_play",
            f"Playing YouTube video #{pick + 1}: {vid_title or 'selected video'}.",
            url=page.url,
            title=await page.title(),
            video_title=vid_title,
            index=pick + 1,
        )

    return _run_op(m, "youtube_play", _impl, timeout=30.0)


def click_element(
    target: str,
    *,
    timeout_ms: int = 8000,
    approver: Optional[Callable[[str, str, str], bool]] = None,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        if (page.url or "").startswith("about:blank"):
            return _result(
                False,
                "click",
                "Playwright browser is on about:blank. Call open_url/search_web first, or use click_ui_element to click on the user's already-open browser.",
                error_code="BLANK_PAGE",
            )
        loc = await _resolve_locator(page, target)
        await loc.wait_for(state="visible", timeout=timeout_ms)
        if not await loc.is_enabled():
            return _result(False, "click", f"Element '{target}' is disabled.", error_code="ELEMENT_DISABLED")
        await loc.scroll_into_view_if_needed(timeout=timeout_ms)
        await loc.click(timeout=timeout_ms)
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=3500)
        except Exception:
            pass
        return _result(True, "click", f"Clicked '{target}'.", url=page.url, title=await page.title())

    return _run_op(m, "click", _impl, timeout=max(15.0, timeout_ms / 1000.0 + 10.0), risk_detail=target, approver=approver)


def type_text(
    target: str,
    text: str,
    *,
    press_enter: bool = False,
    clear: bool = True,
    timeout_ms: int = 8000,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        if (page.url or "").startswith("about:blank"):
            return _result(
                False,
                "type_text",
                "Playwright browser is on about:blank. Call open_url/search_web first.",
                error_code="BLANK_PAGE",
            )
        loc = await _resolve_locator(page, target)
        await loc.wait_for(state="visible", timeout=timeout_ms)
        if clear:
            await loc.fill(text, timeout=timeout_ms)
        else:
            await loc.type(text, timeout=timeout_ms)
        if press_enter:
            await loc.press("Enter", timeout=timeout_ms)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
        return _result(True, "type_text", f"Typed into '{target}'.", url=page.url, title=await page.title())

    return _run_op(m, "type_text", _impl, timeout=max(15.0, timeout_ms / 1000.0 + 10.0), risk_detail=target)


def fill_form(
    fields: dict[str, str],
    *,
    submit_selector: str = "",
    timeout_ms: int = 8000,
    approver: Optional[Callable[[str, str, str], bool]] = None,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    if not fields:
        return _result(False, "fill_form", "No form fields provided.", error_code="INVALID_INPUT")
    m = mgr or get_browser_manager()
    action_name = "submit_form" if submit_selector else "fill_form"

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        filled: list[str] = []
        for field_target, value in fields.items():
            loc = await _resolve_locator(page, field_target)
            await loc.wait_for(state="visible", timeout=timeout_ms)
            await loc.fill(str(value), timeout=timeout_ms)
            filled.append(field_target)
        if submit_selector:
            sub = await _resolve_locator(page, submit_selector)
            await sub.wait_for(state="visible", timeout=timeout_ms)
            await sub.click(timeout=timeout_ms)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
        return _result(
            True,
            action_name,
            f"Filled {len(filled)} field(s)" + (" and submitted form." if submit_selector else " (not submitted)."),
            filled=filled,
            submitted=bool(submit_selector),
            url=page.url,
            title=await page.title(),
        )

    detail = f"{list(fields.keys())}" + (f" submit={submit_selector}" if submit_selector else "")
    return _run_op(m, action_name, _impl, timeout=25.0, risk_detail=detail, approver=approver)


def read_page(max_chars: int = 6000, *, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        title = await page.title()
        raw_text = await page.evaluate("() => (document.body ? document.body.innerText : '')")
        safe_text = sanitize_untrusted_text(str(raw_text or ""), max_chars=max_chars)
        return _result(
            True,
            "read_page",
            f"Read content from '{title or page.url}'.",
            url=page.url,
            title=title,
            content=safe_text,
        )

    return _run_op(m, "read_page", _impl, timeout=15.0)


def extract_structured(max_items: int = 25, *, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        data = await page.evaluate(
            """(limit) => {
                const headings = Array.from(document.querySelectorAll('h1,h2,h3'))
                    .slice(0, limit).map(el => ({tag: el.tagName, text: (el.innerText || '').trim()}))
                    .filter(x => x.text);
                const links = Array.from(document.querySelectorAll('a[href]'))
                    .slice(0, limit).map(el => ({text: (el.innerText || '').trim().slice(0, 120), href: el.href}))
                    .filter(x => x.text && /^https?:\\/\\//i.test(x.href));
                const buttons = Array.from(document.querySelectorAll('button, input[type="submit"], input[type="button"]'))
                    .slice(0, limit).map(el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim())
                    .filter(Boolean);
                const inputs = Array.from(document.querySelectorAll('input, textarea, select'))
                    .slice(0, limit).map(el => ({
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute('type') || '',
                        name: el.getAttribute('name') || '',
                        id: el.id || '',
                        placeholder: el.getAttribute('placeholder') || ''
                    }));
                return {headings, links, buttons, inputs};
            }""",
            max(1, min(100, int(max_items))),
        )
        return _result(
            True,
            "extract_structured",
            f"Extracted structured DOM info from '{await page.title()}'.",
            url=page.url,
            title=await page.title(),
            data=data,
        )

    return _run_op(m, "extract_structured", _impl, timeout=15.0)


def inspect_accessibility(*, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        snapshot = await page.accessibility.snapshot() if hasattr(page, "accessibility") else None
        if snapshot is None:
            snapshot = await page.locator("body").aria_snapshot()
        return _result(
            True,
            "inspect_accessibility",
            f"Captured accessibility tree for '{await page.title()}'.",
            url=page.url,
            title=await page.title(),
            tree=sanitize_untrusted_text(str(snapshot), max_chars=6000),
        )

    return _run_op(m, "inspect_accessibility", _impl, timeout=15.0)


def scroll_page(direction: str = "down", amount: int = 600, *, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()
    d = (direction or "down").strip().lower()
    dy = -abs(int(amount)) if d == "up" else abs(int(amount))

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        await page.mouse.wheel(0, dy)
        return _result(True, "scroll_page", f"Scrolled {d} by {abs(dy)}px.", url=page.url)

    return _run_op(m, "scroll_page", _impl, timeout=10.0)


def list_tabs(*, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        st = await bm._refresh_status_async()
        return _result(True, "list_tabs", f"{st['tab_count']} tab(s) open.", tabs=st["tabs"], active_tab=st["active_tab"])

    return _run_op(m, "list_tabs", _impl, timeout=10.0)


def open_tab(url: str = "about:blank", *, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    return open_url(url, new_tab=True, mgr=mgr)


def switch_tab(index: int, *, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        pages = bm._sync_pages()
        if not pages:
            return _result(False, "switch_tab", "No open tabs.", error_code="NO_TABS")
        if index < 0 or index >= len(pages):
            return _result(False, "switch_tab", f"Tab index {index} out of range (0..{len(pages) - 1}).", error_code="INVALID_INDEX")
        bm._active_index = index
        await pages[index].bring_to_front()
        return _result(True, "switch_tab", f"Switched to tab {index} ('{await pages[index].title()}').", url=pages[index].url, active_tab=index)

    return _run_op(m, "switch_tab", _impl, timeout=10.0)


def close_tab(index: Optional[int] = None, *, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        pages = bm._sync_pages()
        if not pages:
            return _result(False, "close_tab", "No open tabs to close.", error_code="NO_TABS")
        idx = bm._active_index if index is None else int(index)
        if idx < 0 or idx >= len(pages):
            return _result(False, "close_tab", f"Tab index {idx} out of range.", error_code="INVALID_INDEX")
        await pages[idx].close()
        bm._sync_pages()
        return _result(True, "close_tab", f"Closed tab {idx}.", tab_count=len(bm._pages), active_tab=bm._active_index)

    return _run_op(m, "close_tab", _impl, timeout=10.0)


def go_back(*, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        await page.go_back(wait_until="domcontentloaded", timeout=10000)
        return _result(True, "go_back", f"Navigated back to '{await page.title()}'.", url=page.url, title=await page.title())

    return _run_op(m, "go_back", _impl, timeout=15.0)


def go_forward(*, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        await page.go_forward(wait_until="domcontentloaded", timeout=10000)
        return _result(True, "go_forward", f"Navigated forward to '{await page.title()}'.", url=page.url, title=await page.title())

    return _run_op(m, "go_forward", _impl, timeout=15.0)


def refresh_page(*, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        await page.reload(wait_until="domcontentloaded", timeout=15000)
        return _result(True, "refresh_page", f"Refreshed '{await page.title()}'.", url=page.url, title=await page.title())

    return _run_op(m, "refresh_page", _impl, timeout=20.0)


def take_screenshot(filename: str = "", *, full_page: bool = False, mgr: Optional[BrowserManager] = None) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        _DEFAULT_SHOT_DIR.mkdir(parents=True, exist_ok=True)
        fname = (filename or f"page_{time.strftime('%Y%m%d_%H%M%S')}.png").strip()
        if not fname.lower().endswith(".png"):
            fname += ".png"
        out_path = _DEFAULT_SHOT_DIR / Path(fname).name
        await page.screenshot(path=str(out_path), full_page=full_page, timeout=10000)
        return _result(True, "take_screenshot", f"Saved screenshot to {out_path}.", path=str(out_path), url=page.url)

    return _run_op(m, "take_screenshot", _impl, timeout=15.0)


def download_file(
    trigger_selector: str = "",
    url: str = "",
    *,
    timeout_ms: int = 20000,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        _DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        if url:
            ok_u, norm_u = validate_browser_url(url)
            if not ok_u:
                return _result(False, "download_file", norm_u, error_code="INVALID_URL")
            async with page.expect_download(timeout=timeout_ms) as dl_info:
                await page.evaluate("(u) => { const a = document.createElement('a'); a.href = u; a.download = ''; document.body.appendChild(a); a.click(); a.remove(); }", norm_u)
            dl = await dl_info.value
        elif trigger_selector:
            loc = await _resolve_locator(page, trigger_selector)
            await loc.wait_for(state="visible", timeout=8000)
            async with page.expect_download(timeout=timeout_ms) as dl_info:
                await loc.click()
            dl = await dl_info.value
        else:
            return _result(False, "download_file", "Provide either trigger_selector or url.", error_code="INVALID_INPUT")

        safe_name = Path(dl.suggested_filename or f"download_{int(time.time())}").name
        dest = _DOWNLOAD_DIR / safe_name
        await dl.save_as(str(dest))
        return _result(True, "download_file", f"Downloaded '{safe_name}' to {dest}.", path=str(dest), filename=safe_name)

    return _run_op(m, "download_file", _impl, timeout=max(25.0, timeout_ms / 1000.0 + 10.0), risk_detail=url or trigger_selector)


def upload_file(
    selector: str,
    file_path: str,
    *,
    approver: Optional[Callable[[str, str, str], bool]] = None,
    mgr: Optional[BrowserManager] = None,
) -> dict[str, Any]:
    p = Path((file_path or "").strip()).expanduser()
    if not p.is_file() or p.is_symlink():
        return _result(False, "upload_file", f"Invalid upload file: '{file_path}'.", error_code="INVALID_FILE")
    m = mgr or get_browser_manager()

    async def _impl(bm: BrowserManager) -> dict[str, Any]:
        page = await bm.ensure_page()
        loc = await _resolve_locator(page, selector)
        await loc.set_input_files(str(p.resolve()))
        return _result(True, "upload_file", f"Uploaded '{p.name}' to '{selector}'.", filename=p.name, url=page.url)

    return _run_op(m, "upload_file", _impl, timeout=20.0, risk_detail=f"{p.name} -> {selector}", approver=approver)
