"""Dispatcher action handler for Playwright browser automation (action='browser_auto')."""

from __future__ import annotations

from typing import Any

from browser_engine import get_browser_manager, operations as ops
from dispatcher import register
from utils.helpers import fail


@register("browser_auto")
def browser_auto_action(data: dict[str, Any]) -> dict[str, Any]:
    op = str(data.get("operation") or "").strip().lower()
    mgr = get_browser_manager()

    if op == "open_url":
        return ops.open_url(str(data.get("url") or ""), new_tab=bool(data.get("new_tab", False)), mgr=mgr)
    if op == "search_web":
        return ops.search_web(
            str(data.get("query") or ""),
            engine=str(data.get("engine") or "google"),
            new_tab=bool(data.get("new_tab", False)),
            mgr=mgr,
        )
    if op == "youtube_search":
        return ops.youtube_search(
            str(data.get("query") or ""),
            new_tab=bool(data.get("new_tab", False)),
            mgr=mgr,
        )
    if op == "youtube_play":
        raw_idx = data.get("index", 1)
        idx = 1 if raw_idx is None or int(raw_idx) < 1 else int(raw_idx)
        return ops.youtube_play(
            index=idx,
            query=str(data.get("query") or ""),
            new_tab=bool(data.get("new_tab", False)),
            mgr=mgr,
        )
    if op == "click":
        return ops.click_element(str(data.get("target") or ""), mgr=mgr)
    if op == "type_text":
        return ops.type_text(
            str(data.get("target") or ""),
            str(data.get("text") or ""),
            press_enter=bool(data.get("press_enter", False)),
            clear=bool(data.get("clear", True)),
            mgr=mgr,
        )
    if op == "fill_form":
        fields = data.get("fields")
        if not isinstance(fields, dict):
            return fail("browser_auto.fill_form requires 'fields' object.")
        return ops.fill_form(fields, submit_selector=str(data.get("submit_selector") or ""), mgr=mgr)
    if op == "read_page":
        return ops.read_page(max_chars=int(data.get("max_chars", 6000)), mgr=mgr)
    if op == "extract_structured":
        return ops.extract_structured(max_items=int(data.get("max_items", 25)), mgr=mgr)
    if op == "inspect_accessibility":
        return ops.inspect_accessibility(mgr=mgr)
    if op == "scroll_page":
        return ops.scroll_page(
            direction=str(data.get("direction") or "down"),
            amount=int(data.get("amount", 600)),
            mgr=mgr,
        )
    if op == "list_tabs":
        return ops.list_tabs(mgr=mgr)
    if op == "open_tab":
        return ops.open_tab(str(data.get("url") or "about:blank"), mgr=mgr)
    if op == "switch_tab":
        return ops.switch_tab(int(data.get("index", 0)), mgr=mgr)
    if op == "close_tab":
        idx = data.get("index")
        return ops.close_tab(None if idx is None else int(idx), mgr=mgr)
    if op == "go_back":
        return ops.go_back(mgr=mgr)
    if op == "go_forward":
        return ops.go_forward(mgr=mgr)
    if op == "refresh":
        return ops.refresh_page(mgr=mgr)
    if op == "screenshot":
        return ops.take_screenshot(str(data.get("filename") or ""), full_page=bool(data.get("full_page", False)), mgr=mgr)
    if op == "download_file":
        return ops.download_file(
            trigger_selector=str(data.get("target") or ""),
            url=str(data.get("url") or ""),
            mgr=mgr,
        )
    if op == "upload_file":
        return ops.upload_file(str(data.get("target") or ""), str(data.get("file_path") or ""), mgr=mgr)
    if op == "status":
        return {"success": True, **mgr.get_status()}
    if op == "cancel":
        return mgr.cancel_current_task()
    if op == "close":
        return mgr.close()
    if op == "speedtest_start":
        from browser_engine.speedtest import get_speedtest_runner

        return get_speedtest_runner().start(wait=bool(data.get("wait", False)))
    if op == "speedtest_status":
        from browser_engine.speedtest import get_speedtest_runner

        return get_speedtest_runner().get_status()
    if op == "speedtest_result":
        from browser_engine.speedtest import get_speedtest_runner

        return get_speedtest_runner().get_result()
    if op == "speedtest_cancel":
        from browser_engine.speedtest import get_speedtest_runner

        return get_speedtest_runner().cancel()

    return fail(f"Unknown browser_auto operation '{op}'.")
