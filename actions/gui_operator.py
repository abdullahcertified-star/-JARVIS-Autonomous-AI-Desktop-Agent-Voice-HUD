"""Visual GUI Operator: sees the live screen via Gemini Vision, moves the real mouse, clicks, and types."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import io
import json
import re
import time
from typing import Any

from google import genai
from google.genai import types

import config
from actions.screenshot import capture_image
from utils.helpers import fail, ok

_OPERATOR_MODELS = (
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
)

_OPERATOR_PROMPT = (
    "You are a Windows GUI automation operator controlling the user's mouse and keyboard.\n"
    "Look at the screenshot and decide the SINGLE best next action to achieve the GOAL.\n"
    "Coordinates x and y MUST be normalized integers from 0 to 1000 (0,0 = top-left; 1000,1000 = bottom-right).\n"
    "Return ONLY valid JSON matching one of:\n"
    '1) {"action":"hotkey","keys":"ctrl+l","reason":"focus browser address bar"}\n'
    '2) {"action":"click_and_type","x":500,"y":60,"text":"youtube.com","press_enter":true,"reason":"..."}\n'
    '3) {"action":"click","x":350,"y":400,"reason":"..."}\n'
    '4) {"action":"double_click","x":350,"y":400,"reason":"..."}\n'
    '5) {"action":"type","text":"Alan Walker Faded","press_enter":true,"reason":"..."}\n'
    '6) {"action":"scroll","direction":"down","amount":5,"reason":"..."}\n'
    '7) {"action":"wait","seconds":1.0,"reason":"..."}\n'
    '8) {"action":"done","summary":"..."}\n'
    "Rules:\n"
    "- To go to a website URL (e.g. youtube.com, google.com, speedtest.net) in an open browser, FIRST use hotkey 'ctrl+l' (or click the address bar), then type the URL and press Enter.\n"
    "- NEVER repeat the exact same click_and_type text if the previous step already typed it and nothing changed.\n"
    "- NEVER close or navigate away from a website the user already has open unless explicitly asked.\n"
    "- STOP IMMEDIATELY and return done the instant the requested video opens, a watch?v= URL is visible, or the target button was clicked once — NEVER click another video or repeat clicks after opening one.\n"
    "- If the goal is already visibly achieved on screen, return done with the observed result.\n"
    "- Return ONLY the JSON object."
)


def _ensure_goal_app_focused(goal: str) -> None:
    """If goal names a browser/app (edge, chrome, notepad, etc.), focus it before acting."""
    from actions.window_workspace import _find_window, _focus_hwnd

    low = goal.lower()
    for app_key in ("edge", "chrome", "firefox", "brave", "notepad", "vscode"):
        if app_key in low:
            win = _find_window(app_key)
            if win:
                _focus_hwnd(win["hwnd"])
                time.sleep(0.15)
            return
    if any(site in low for site in ("youtube", "google", "speedtest", "website", "browser", "tab")):
        for br in ("edge", "chrome", "firefox", "brave"):
            win = _find_window(br)
            if win:
                _focus_hwnd(win["hwnd"])
                time.sleep(0.15)
                return


def _foreground_process_name() -> str:
    """Returns lowercase executable name of the current foreground window, or ''."""
    try:
        import psutil

        u32 = ctypes.windll.user32
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return psutil.Process(pid.value).name().lower()
    except Exception:
        return ""


def _encode_screen_jpeg(max_width: int = 960) -> tuple[bytes, int, int]:
    """Captures the primary screen, returns (jpeg_bytes, real_width, real_height)."""
    img = capture_image()
    real_w, real_h = img.size
    if real_w > max_width:
        scale = max_width / float(real_w)
        resized = img.resize((max_width, max(1, int(round(real_h * scale)))))
    else:
        resized = img
    buf = io.BytesIO()
    resized.convert("RGB").save(buf, format="JPEG", quality=60)
    return buf.getvalue(), real_w, real_h


def _norm_to_px(nx: Any, ny: Any, real_w: int, real_h: int) -> tuple[int, int]:
    x = max(0.0, min(1000.0, float(nx)))
    y = max(0.0, min(1000.0, float(ny)))
    return int(round((x / 1000.0) * real_w)), int(round((y / 1000.0) * real_h))


def _parse_json_action(raw: str) -> dict[str, Any]:
    txt = (raw or "").strip()
    m = re.search(r"\{.*\}", txt, re.DOTALL)
    if not m:
        raise ValueError(f"Model did not return JSON: {txt[:120]}")
    return json.loads(m.group(0))


def _background_click(px: int, py: int, double: bool = False) -> bool:
    """Clicks screen pixel (px, py) reliably and immediately restores the cursor without visible travel."""
    try:
        import mouse as ms

        sx, sy = ms.get_position()
        ms.move(int(px), int(py), absolute=True, duration=0)
        if double:
            ms.double_click("left")
        else:
            ms.click("left")
        ms.move(sx, sy, absolute=True, duration=0)
        return True
    except Exception:
        return False


def operate_screen(goal: str, max_steps: int = 6, move_cursor: bool = False) -> dict[str, Any]:
    """Visually operates the desktop (clicks pixels in background or moves mouse, types, scrolls) to complete a goal."""
    import keyboard as kb
    import mouse as ms

    clean_goal = (goal or "").strip()
    if not clean_goal:
        return fail("operate_screen requires a non-empty goal.")
    if not config.GEMINI_API_KEY:
        return fail("GEMINI_API_KEY is not configured.")

    client = genai.Client(
        api_key=config.GEMINI_API_KEY,
        http_options=types.HttpOptions(api_version="v1beta"),
    )
    steps_limit = max(1, min(12, int(max_steps)))
    history: list[str] = []
    last_typed_text: str = ""
    _ensure_goal_app_focused(clean_goal)

    for step_idx in range(1, steps_limit + 1):
        jpeg_bytes, real_w, real_h = _encode_screen_jpeg()
        prompt = (
            f"{_OPERATOR_PROMPT}\n\n"
            f"GOAL: {clean_goal}\n"
            f"STEP: {step_idx}/{steps_limit}\n"
            f"PREVIOUS STEPS: {history[-4:]}"
        )
        cmd = None
        last_exc: Exception | None = None
        for model_id in _OPERATOR_MODELS:
            try:
                cfg_kwargs: dict[str, Any] = {
                    "temperature": 0.0,
                    "response_mime_type": "application/json",
                    "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
                }
                if "2.5-flash" in model_id:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
                resp = client.models.generate_content(
                    model=model_id,
                    contents=[
                        types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                cmd = _parse_json_action(getattr(resp, "text", "") or "")
                break
            except Exception as exc:
                last_exc = exc
                continue
        if cmd is None:
            return fail(f"Visual step {step_idx} failed: {last_exc}")

        act = str(cmd.get("action") or "").strip().lower()
        reason = str(cmd.get("reason") or act)

        if act == "done":
            return ok(str(cmd.get("summary") or f"Completed: {clean_goal}"), steps=history)

        if act == "click":
            px, py = _norm_to_px(cmd.get("x", 500), cmd.get("y", 500), real_w, real_h)
            if move_cursor or not _background_click(px, py):
                ms.move(px, py, absolute=True, duration=0.08)
                ms.click("left")
            history.append(f"click({px},{py}): {reason}")
        elif act == "double_click":
            px, py = _norm_to_px(cmd.get("x", 500), cmd.get("y", 500), real_w, real_h)
            if move_cursor or not _background_click(px, py, double=True):
                ms.move(px, py, absolute=True, duration=0.08)
                ms.double_click("left")
            history.append(f"double_click({px},{py}): {reason}")
        elif act == "click_and_type":
            txt = str(cmd.get("text") or "")
            if txt and txt == last_typed_text:
                return fail(f"Stopped repeating '{txt}' because the target input did not change.")
            px, py = _norm_to_px(cmd.get("x", 500), cmd.get("y", 500), real_w, real_h)
            if move_cursor or not _background_click(px, py):
                ms.move(px, py, absolute=True, duration=0.08)
                ms.click("left")
            time.sleep(0.08)
            fg_proc = _foreground_process_name()
            if fg_proc and "antigravity" in fg_proc and "antigravity" not in clean_goal.lower():
                return fail("Aborted typing because the target browser/app was not focused (Antigravity was active).")
            kb.send("ctrl+a")
            time.sleep(0.03)
            if txt:
                kb.write(txt, delay=0.004)
                last_typed_text = txt
            if cmd.get("press_enter", True):
                time.sleep(0.04)
                kb.send("enter")
            history.append(f"click_and_type({px},{py}, {txt!r}): {reason}")
        elif act == "type":
            txt = str(cmd.get("text") or "")
            if txt and txt == last_typed_text:
                return fail(f"Stopped repeating '{txt}' because the target input did not change.")
            fg_proc = _foreground_process_name()
            if fg_proc and "antigravity" in fg_proc and "antigravity" not in clean_goal.lower():
                return fail("Aborted typing because the target browser/app was not focused (Antigravity was active).")
            if txt:
                kb.write(txt, delay=0.004)
                last_typed_text = txt
            if cmd.get("press_enter", False):
                time.sleep(0.04)
                kb.send("enter")
            history.append(f"type({txt!r}): {reason}")
        elif act == "hotkey":
            keys = str(cmd.get("keys") or "").strip().lower()
            if keys:
                kb.send(keys)
            history.append(f"hotkey({keys}): {reason}")
        elif act == "scroll":
            amt = abs(int(cmd.get("amount", 5)))
            direction = str(cmd.get("direction") or "down").lower()
            ms.wheel(float(amt if direction == "up" else -amt))
            history.append(f"scroll({direction},{amt}): {reason}")
        elif act == "wait":
            secs = max(0.3, min(3.0, float(cmd.get("seconds", 1.0))))
            time.sleep(secs)
            history.append(f"wait({secs}s): {reason}")
        else:
            return fail(f"Unknown GUI operator action '{act}'.")

        time.sleep(0.45 if act == "click_and_type" else 0.25)

    return ok(f"Executed {len(history)} visual step(s) for '{clean_goal}'.", steps=history)
