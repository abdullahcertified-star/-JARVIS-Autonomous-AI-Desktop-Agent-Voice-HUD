"""Jiwa-inspired Windows workspace, named window control, browser tabs, UIA element clicking, and context memory."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
import re
import subprocess
import time
from collections import deque
from pathlib import Path
from typing import Any

import psutil

from utils.helpers import fail, ok

_APP_EXE_MAP: dict[str, tuple[str, ...]] = {
    "chrome": ("chrome.exe",),
    "google chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "microsoft edge": ("msedge.exe",),
    "brave": ("brave.exe",),
    "firefox": ("firefox.exe",),
    "notepad": ("notepad.exe",),
    "calculator": ("calculatorapp.exe", "calc.exe"),
    "calc": ("calculatorapp.exe", "calc.exe"),
    "files": ("explorer.exe",),
    "explorer": ("explorer.exe",),
    "file explorer": ("explorer.exe",),
    "vscode": ("code.exe",),
    "vs code": ("code.exe",),
    "visual studio code": ("code.exe",),
    "word": ("winword.exe",),
    "excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
    "slack": ("slack.exe",),
    "spotify": ("spotify.exe",),
    "paint": ("mspaint.exe",),
    "terminal": ("windowsterminal.exe", "wt.exe"),
    "cmd": ("cmd.exe",),
    "powershell": ("powershell.exe", "pwsh.exe"),
    "whatsapp": ("whatsapp.exe",),
    "teams": ("ms-teams.exe", "teams.exe"),
}

_LAYOUT_HISTORY: deque[list[tuple[int, int, int, int, int]]] = deque(maxlen=8)

_SENSITIVE_EXCERPT_RE = re.compile(
    r"[@\\/:]|www\.|\b(?:password|passcode|pin|login|token|secret|otp|credential|bank|bearer|ssn|api[_-]?key)\b|[\w-]{24}|(?:\d[ -]?){6}",
    re.IGNORECASE,
)


class _ContextMemory:
    """In-memory ring buffer of up to 16 recent non-sensitive turns for follow-up & recall."""

    def __init__(self, maxlen: int = 16, ttl_sec: float = 1800.0) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._ttl_sec = ttl_sec

    def record(self, question: str, answer: str = "", app: str = "") -> None:
        q = (question or "").strip()
        if not q or len(q) > 420 or _SENSITIVE_EXCERPT_RE.search(q):
            return
        ans = (answer or "").strip()
        if ans and (len(ans) > 420 or _SENSITIVE_EXCERPT_RE.search(ans)):
            ans = ""
        self._entries.append(
            {
                "at": time.time(),
                "question": q,
                "answer": ans,
                "app": (app or "").strip(),
            }
        )

    def recent(self, limit: int = 6) -> list[dict[str, Any]]:
        cutoff = time.time() - self._ttl_sec
        valid = [e for e in self._entries if e["at"] >= cutoff]
        self._entries = deque(valid, maxlen=self._entries.maxlen)
        return valid[-limit:]


CONTEXT_MEMORY = _ContextMemory()


def _user32():
    return ctypes.windll.user32


def _get_work_area() -> tuple[int, int, int, int]:
    """Returns (left, top, width, height) of the primary monitor work area."""
    rect = wintypes.RECT()
    if _user32().SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    w = _user32().GetSystemMetrics(0)
    h = _user32().GetSystemMetrics(1)
    return 0, 0, w or 1920, h or 1080


def _get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    _user32().GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top


def list_open_windows(limit: int = 20) -> list[dict[str, Any]]:
    """Returns visible top-level windows in front-to-back z-order."""
    u32 = _user32()
    windows: list[dict[str, Any]] = []
    enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not u32.IsWindowVisible(hwnd):
            return True
        length = u32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        u32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title or title in ("Program Manager", "Windows Input Experience"):
            return True
        x, y, w, h = _get_window_rect(hwnd)
        if w < 120 or h < 80:
            return True
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = ""
        try:
            proc_name = psutil.Process(pid.value).name().lower()
        except Exception:
            pass
        windows.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "app": proc_name,
                "pid": int(pid.value),
                "rect": (x, y, w, h),
            }
        )
        return len(windows) < limit

    u32.EnumWindows(enum_proc_type(_callback), 0)
    return windows


def _find_window(target: str, windows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Matches an open window by 'active', known app name, or partial window title."""
    u32 = _user32()
    win_list = windows if windows is not None else list_open_windows(limit=40)
    t = (target or "").strip().lower()
    if not t:
        return None
    if t in ("active", "current", "foreground", "this window", "is window", "yeh window"):
        fg = u32.GetForegroundWindow()
        for w in win_list:
            if w["hwnd"] == fg:
                return w
        return win_list[0] if win_list else None

    exes = _APP_EXE_MAP.get(t)
    if exes:
        for w in win_list:
            if w["app"] in exes:
                return w
            if w["app"] == "applicationframehost.exe" and t in w["title"].lower():
                return w

    for w in win_list:
        if t == w["title"].lower() or t == w["app"].removesuffix(".exe"):
            return w
    for w in win_list:
        if t in w["title"].lower() or t in w["app"]:
            return w
    return None


def _focus_hwnd(hwnd: int) -> None:
    """Reliably brings hwnd to the Windows foreground even from a background thread."""
    u32 = _user32()
    k32 = ctypes.windll.kernel32
    if u32.IsIconic(hwnd):
        u32.ShowWindow(hwnd, 9)  # SW_RESTORE
    else:
        u32.ShowWindow(hwnd, 5)  # SW_SHOW

    fg = u32.GetForegroundWindow()
    if fg and fg != hwnd:
        fg_tid = u32.GetWindowThreadProcessId(fg, None)
        cur_tid = k32.GetCurrentThreadId()
        if fg_tid and cur_tid and fg_tid != cur_tid:
            u32.AttachThreadInput(fg_tid, cur_tid, True)
            try:
                u32.BringWindowToTop(hwnd)
                u32.SetForegroundWindow(hwnd)
            finally:
                u32.AttachThreadInput(fg_tid, cur_tid, False)
            return
    u32.BringWindowToTop(hwnd)
    u32.SetForegroundWindow(hwnd)


def _move_hwnd(hwnd: int, x: int, y: int, w: int, h: int) -> None:
    u32 = _user32()
    if u32.IsIconic(hwnd) or u32.IsZoomed(hwnd):
        u32.ShowWindow(hwnd, 9)
    u32.SetWindowPos(hwnd, 0, int(x), int(y), int(w), int(h), 0x0044)


def control_named_window(target: str, operation: str) -> dict[str, Any]:
    """Controls a specific named window: focus, close, minimize, maximize, restore, snap_left, snap_right."""
    op = (operation or "").strip().lower().replace(" ", "_")
    win = _find_window(target)
    if not win:
        return fail(f"No open window found matching '{target}'.")

    hwnd = win["hwnd"]
    u32 = _user32()
    wx, wy, ww, wh = _get_work_area()

    if op == "focus":
        _focus_hwnd(hwnd)
        return ok(f"Focused '{win['title']}'.", title=win["title"])
    if op == "minimize":
        u32.ShowWindow(hwnd, 6)
        return ok(f"Minimized '{win['title']}'.", title=win["title"])
    if op == "maximize":
        _focus_hwnd(hwnd)
        u32.ShowWindow(hwnd, 3)
        return ok(f"Maximized '{win['title']}'.", title=win["title"])
    if op == "restore":
        u32.ShowWindow(hwnd, 9)
        _focus_hwnd(hwnd)
        return ok(f"Restored '{win['title']}'.", title=win["title"])
    if op == "close":
        u32.PostMessageW(hwnd, 0x0010, 0, 0)
        return ok(f"Requested close for '{win['title']}'.", title=win["title"])
    if op in ("snap_left", "left"):
        _LAYOUT_HISTORY.append([(hwnd, *win["rect"])])
        _move_hwnd(hwnd, wx, wy, ww // 2, wh)
        _focus_hwnd(hwnd)
        return ok(f"Snapped '{win['title']}' to the left half.", title=win["title"])
    if op in ("snap_right", "right"):
        _LAYOUT_HISTORY.append([(hwnd, *win["rect"])])
        _move_hwnd(hwnd, wx + ww // 2, wy, ww - ww // 2, wh)
        _focus_hwnd(hwnd)
        return ok(f"Snapped '{win['title']}' to the right half.", title=win["title"])

    return fail(f"Unknown window operation '{operation}'.")


def arrange_window_layout(layout: str, apps: list[str] | None = None) -> dict[str, Any]:
    """Arranges 2-4 windows in side_by_side, tile, swap_sides, or undo."""
    kind = (layout or "").strip().lower().replace(" ", "_")
    all_wins = list_open_windows(limit=30)

    if kind in ("undo", "undo_layout", "undo_last_layout"):
        if not _LAYOUT_HISTORY:
            return fail("No previous window layout to undo.")
        snapshot = _LAYOUT_HISTORY.pop()
        for hwnd, x, y, w, h in snapshot:
            if _user32().IsWindow(hwnd):
                _move_hwnd(hwnd, x, y, w, h)
        return ok(f"Restored previous layout for {len(snapshot)} window(s).")

    wx, wy, ww, wh = _get_work_area()

    if kind in ("swap", "swap_sides"):
        if len(all_wins) < 2:
            return fail("Need at least 2 open windows to swap sides.")
        mid = wx + ww // 2
        left_w = min(all_wins, key=lambda item: abs(item["rect"][0] - wx))
        right_w = min((w for w in all_wins if w["hwnd"] != left_w["hwnd"]), key=lambda item: abs(item["rect"][0] - mid))
        _LAYOUT_HISTORY.append([(left_w["hwnd"], *left_w["rect"]), (right_w["hwnd"], *right_w["rect"])])
        _move_hwnd(left_w["hwnd"], wx + ww // 2, wy, ww - ww // 2, wh)
        _move_hwnd(right_w["hwnd"], wx, wy, ww // 2, wh)
        return ok(f"Swapped '{left_w['title']}' and '{right_w['title']}'.")

    targets: list[dict[str, Any]] = []
    if apps:
        for name in apps[:4]:
            match = _find_window(name, all_wins)
            if match and all(t["hwnd"] != match["hwnd"] for t in targets):
                targets.append(match)
    if not targets:
        targets = all_wins[: (2 if kind == "side_by_side" else 4)]

    if len(targets) < 2:
        return fail("Need at least 2 open windows to arrange.")

    _LAYOUT_HISTORY.append([(w["hwnd"], *w["rect"]) for w in targets])

    if kind == "side_by_side" or len(targets) == 2:
        _move_hwnd(targets[0]["hwnd"], wx, wy, ww // 2, wh)
        _move_hwnd(targets[1]["hwnd"], wx + ww // 2, wy, ww - ww // 2, wh)
        return ok(f"Placed '{targets[0]['title']}' and '{targets[1]['title']}' side by side.")

    if kind == "tile":
        n = min(len(targets), 4)
        half_w = ww // 2
        half_h = wh // 2
        slots = [
            (wx, wy, half_w, half_h if n > 2 else wh),
            (wx + half_w, wy, ww - half_w, half_h if n > 3 else wh),
            (wx, wy + half_h, half_w, wh - half_h),
            (wx + half_w, wy + half_h, ww - half_w, wh - half_h),
        ]
        for w_info, (sx, sy, sw, sh) in zip(targets[:n], slots):
            _move_hwnd(w_info["hwnd"], sx, sy, sw, sh)
        return ok(f"Tiled {n} windows on screen.")

    return fail(f"Unknown layout '{layout}'. Options: side_by_side, tile, swap_sides, undo.")


def browser_tab_control(action: str, target: str = "current", browser: str = "") -> dict[str, Any]:
    """Controls browser tabs (close_tab, switch_tab, new_tab, reopen_tab, next_tab, prev_tab)."""
    import keyboard as kb

    if browser:
        win = _find_window(browser)
        if not win:
            return fail(f"Browser '{browser}' is not open.")
        _focus_hwnd(win["hwnd"])
        time.sleep(0.12)
    else:
        for bname in ("chrome", "edge", "brave", "firefox"):
            win = _find_window(bname)
            if win:
                _focus_hwnd(win["hwnd"])
                time.sleep(0.12)
                break

    act = (action or "").strip().lower().replace(" ", "_")
    tgt = (target or "current").strip().lower()

    if act == "new_tab":
        kb.send("ctrl+t")
        return ok("Opened a new browser tab.")
    if act == "reopen_tab":
        kb.send("ctrl+shift+t")
        return ok("Reopened the last closed browser tab.")
    if act == "next_tab":
        kb.send("ctrl+tab")
        return ok("Switched to next tab.")
    if act == "prev_tab":
        kb.send("ctrl+shift+tab")
        return ok("Switched to previous tab.")

    if act in ("switch_tab", "close_tab"):
        if tgt.startswith("index:"):
            try:
                idx = int(tgt.split(":", 1)[1])
            except ValueError:
                return fail(f"Invalid tab index '{tgt}'.")
            if idx < 1:
                return fail("Tab index must be >= 1.")
            kb.send(f"ctrl+{min(idx, 9)}")
            if act == "switch_tab":
                return ok(f"Switched to tab {idx}.")
            time.sleep(0.08)
            kb.send("ctrl+w")
            return ok(f"Closed tab {idx}.")
        if tgt == "last":
            kb.send("ctrl+9")
            if act == "switch_tab":
                return ok("Switched to the last tab.")
            time.sleep(0.08)
            kb.send("ctrl+w")
            return ok("Closed the last tab.")
        if act == "close_tab":
            if tgt in ("current", "this", "active"):
                kb.send("ctrl+w")
                return ok("Closed current tab.")
            if tgt == "all":
                kb.send("ctrl+shift+w")
                return ok("Closed browser window tabs.")
            return fail(f"Unsupported close_tab target '{target}'. Use current, last, all, or index:N.")

    return fail(f"Unknown browser tab action '{action}'.")


def click_ui_element(
    label: str,
    role: str = "",
    ordinal: int = 0,
    smart_mouse: bool = True,
) -> dict[str, Any]:
    """Finds a visible UI control on the active Windows app via UI Automation and clicks it."""
    import mouse as ms

    clean_label = (label or "").strip()
    if not clean_label:
        return fail("click_ui_element requires a non-empty label.")

    role_map = {
        "button": "Button",
        "tab": "TabItem",
        "link": "Hyperlink",
        "checkbox": "CheckBox",
        "field": "Edit",
        "input": "Edit",
        "menuitem": "MenuItem",
    }
    ctrl_type = role_map.get((role or "").strip().lower(), "")

    ps_script = r"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::FocusedElement
if ($null -eq $root) { exit 0 }
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
while ($true) {
    $parent = $walker.GetParent($root)
    if ($null -eq $parent -or $parent -eq [System.Windows.Automation.AutomationElement]::RootElement) { break }
    $root = $parent
}
$cond = [System.Windows.Automation.Condition]::TrueCondition
$all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
$want = $env:JARVIS_UIA_LABEL.ToLowerInvariant()
$wantRole = $env:JARVIS_UIA_ROLE
$matches = @()
foreach ($el in $all) {
    try {
        $name = [string]$el.Current.Name
        if ([string]::IsNullOrWhiteSpace($name)) { continue }
        if ($name.ToLowerInvariant().Contains($want)) {
            if ($wantRole -and $el.Current.ControlType.ProgrammaticName -ne ("ControlType." + $wantRole)) { continue }
            $rect = $el.Current.BoundingRectangle
            if ($rect.Width -gt 2 -and $rect.Height -gt 2 -and -not [double]::IsInfinity($rect.X)) {
                $matches += @{
                    name = $name
                    x = [int]($rect.X + $rect.Width / 2)
                    y = [int]($rect.Y + $rect.Height / 2)
                }
            }
        }
    } catch {}
}
$matches | ConvertTo-Json -Compress
"""
    env = os.environ.copy()
    env["JARVIS_UIA_LABEL"] = clean_label
    env["JARVIS_UIA_ROLE"] = ctrl_type
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            env=env,
        )
        raw = (proc.stdout or "").strip()
        if not raw:
            ocr_res = _ocr_click_label(clean_label, ordinal=ordinal, smart_mouse=smart_mouse)
            if ocr_res is not None:
                return ocr_res
            return fail(f"Could not find UI element matching '{clean_label}' in the active window.")
        parsed = json.loads(raw)
        items = parsed if isinstance(parsed, list) else [parsed]
        if not items:
            ocr_res = _ocr_click_label(clean_label, ordinal=ordinal, smart_mouse=smart_mouse)
            if ocr_res is not None:
                return ocr_res
            return fail(f"Could not find UI element matching '{clean_label}'.")
        idx = -1 if ordinal < 0 else min(ordinal, len(items) - 1)
        chosen = items[idx]
        start_pos = ms.get_position()
        ms.move(int(chosen["x"]), int(chosen["y"]), absolute=True, duration=0.06)
        ms.click("left")
        if smart_mouse:
            time.sleep(0.05)
            ms.move(start_pos[0], start_pos[1], absolute=True, duration=0.05)
        return ok(f"Clicked '{chosen['name']}'.", element=chosen["name"], x=chosen["x"], y=chosen["y"])
    except Exception as exc:
        ocr_res = _ocr_click_label(clean_label, ordinal=ordinal, smart_mouse=smart_mouse)
        if ocr_res is not None:
            return ocr_res
        return fail(f"UI element click failed: {exc}")


def _ocr_click_label(
    label: str,
    ordinal: int = 0,
    smart_mouse: bool = True,
) -> dict[str, Any] | None:
    """Zero-quota local Tesseract OCR fallback to find and click visible text like 'GO'."""
    import shutil

    if not shutil.which("tesseract"):
        return None
    try:
        import mouse as ms
        import pytesseract
        from actions.screenshot import capture_image

        img = capture_image()
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        target_low = label.strip().lower()
        target_tokens = [t for t in target_low.split() if t]
        n = len(data.get("text", []))
        hits: list[dict[str, Any]] = []

        for i in range(n):
            word = (data["text"][i] or "").strip()
            if not word:
                continue
            w_low = word.lower()
            if len(target_tokens) == 1:
                if w_low == target_low or (len(target_low) >= 3 and target_low in w_low):
                    cx = int(data["left"][i]) + int(data["width"][i]) // 2
                    cy = int(data["top"][i]) + int(data["height"][i]) // 2
                    hits.append({"name": word, "x": cx, "y": cy})
            else:
                if w_low == target_tokens[0]:
                    matched_words = [word]
                    x1 = int(data["left"][i])
                    y1 = int(data["top"][i])
                    x2 = x1 + int(data["width"][i])
                    y2 = y1 + int(data["height"][i])
                    ok_seq = True
                    j = i + 1
                    for tok in target_tokens[1:]:
                        while j < n and not (data["text"][j] or "").strip():
                            j += 1
                        if j >= n or (data["text"][j] or "").strip().lower() != tok:
                            ok_seq = False
                            break
                        matched_words.append((data["text"][j] or "").strip())
                        x2 = max(x2, int(data["left"][j]) + int(data["width"][j]))
                        y2 = max(y2, int(data["top"][j]) + int(data["height"][j]))
                        j += 1
                    if ok_seq:
                        hits.append({"name": " ".join(matched_words), "x": (x1 + x2) // 2, "y": (y1 + y2) // 2})

        if not hits:
            return None
        idx = -1 if ordinal < 0 else min(ordinal, len(hits) - 1)
        chosen = hits[idx]
        start_pos = ms.get_position()
        ms.move(int(chosen["x"]), int(chosen["y"]), absolute=True, duration=0.04)
        ms.click("left")
        if smart_mouse:
            time.sleep(0.05)
            ms.move(start_pos[0], start_pos[1], absolute=True, duration=0.04)
        return ok(
            f"Clicked '{chosen['name']}' via local OCR.",
            element=chosen["name"],
            x=chosen["x"],
            y=chosen["y"],
            method="ocr",
        )
    except Exception:
        return None


def save_screenshot_to(destination: str = "pictures", filename: str = "") -> dict[str, Any]:
    """Captures the screen and saves a PNG to Pictures/JARVIS or Desktop."""
    dest = (destination or "pictures").strip().lower()
    if dest == "desktop":
        folder = Path.home() / "Desktop"
    else:
        folder = Path.home() / "Pictures" / "JARVIS"
    folder.mkdir(parents=True, exist_ok=True)
    name = (filename or f"jarvis-{time.strftime('%Y%m%d-%H%M%S')}.png").strip()
    if not name.lower().endswith(".png"):
        name += ".png"
    out_path = folder / name
    from actions.screenshot import capture_image

    img = capture_image()
    img.save(out_path)
    global _SELECTED_TASK_FILE
    _SELECTED_TASK_FILE = str(out_path)
    return ok(f"Saved screenshot to {out_path}", path=str(out_path))


_SELECTED_TASK_FILE: str = ""
_LAST_SCROLL_AMOUNT: int = -5
_USER_FOLDERS = {"desktop", "downloads", "documents", "pictures", "videos"}


def select_file_for_task(file_path: str) -> dict[str, Any]:
    """Remembers a regular local file on disk so it can be attached to Gmail or forms."""
    global _SELECTED_TASK_FILE
    p = Path((file_path or "").strip()).expanduser()
    if not p.is_file() or p.is_symlink():
        return fail(f"File not found or not a regular file: '{file_path}'.")
    _SELECTED_TASK_FILE = str(p.resolve())
    return ok(f"Selected '{p.name}' for attachment.", path=_SELECTED_TASK_FILE)


def attach_selected_file() -> dict[str, Any]:
    """Pastes the remembered file path into the active Windows Open File dialog and presses Enter."""
    import keyboard as kb
    import pyperclip

    if not _SELECTED_TASK_FILE or not Path(_SELECTED_TASK_FILE).is_file():
        return fail("No file selected yet. Take a screenshot or call select_file_for_task first.")
    pyperclip.copy(_SELECTED_TASK_FILE)
    time.sleep(0.08)
    kb.send("ctrl+v")
    time.sleep(0.12)
    kb.send("enter")
    return ok(f"Attached '{Path(_SELECTED_TASK_FILE).name}'.", path=_SELECTED_TASK_FILE)


def compose_gmail(to: str, subject: str = "", body: str = "") -> dict[str, Any]:
    """Opens a pre-filled Gmail compose window in the default browser."""
    import urllib.parse
    import webbrowser

    recipient = (to or "").strip()
    if not re.match(r"^[a-z0-9][a-z0-9._%+-]*@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,63}$", recipient, re.IGNORECASE):
        return fail("Specify one valid recipient email address.")
    params = {"view": "cm", "fs": "1", "to": recipient}
    if subject:
        params["su"] = subject
    if body:
        params["body"] = body
    url = "https://mail.google.com/mail/?" + urllib.parse.urlencode(params)
    webbrowser.open(url)
    return ok(f"Opened Gmail compose for {recipient}.", url=url)


def _get_windows_folder(folder_name: str) -> Path:
    """Resolves the real Windows user folder (handling OneDrive Desktop/Documents redirection)."""
    name = (folder_name or "desktop").strip().lower()
    cap = name.capitalize()
    try:
        import winreg

        reg_names = {
            "desktop": "Desktop",
            "documents": "Personal",
            "pictures": "My Pictures",
            "videos": "My Video",
            "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
        }
        key_name = reg_names.get(name)
        if key_name:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                val, _ = winreg.QueryValueEx(key, key_name)
                expanded = Path(os.path.expandvars(str(val)))
                if expanded.exists():
                    return expanded
    except Exception:
        pass
    return Path.home() / cap


def open_user_folder(folder_name: str) -> dict[str, Any]:
    """Opens a standard Windows user folder (Desktop, Downloads, Documents, Pictures, Videos)."""
    name = (folder_name or "").strip().lower()
    if name not in _USER_FOLDERS:
        return fail(f"Unknown folder '{folder_name}'. Options: {', '.join(sorted(_USER_FOLDERS))}.")
    target = _get_windows_folder(name)
    if not target.exists():
        return fail(f"Folder does not exist: {target}")
    os.startfile(str(target))  # noqa: S606
    return ok(f"Opened {name.capitalize()} folder.", path=str(target))


def create_folder(name: str, location: str = "desktop") -> dict[str, Any]:
    """Creates a new folder on Desktop/Documents/Downloads/etc. and verifies it exists."""
    clean = re.sub(r'[<>:"/\\|?*]', "", (name or "").strip())
    if not clean:
        return fail("create_folder requires a valid folder name.")
    loc = (location or "desktop").strip().lower()
    base = _get_windows_folder(loc) if loc in _USER_FOLDERS else Path(loc).expanduser()
    target = base / clean
    target.mkdir(parents=True, exist_ok=True)
    if not target.is_dir():
        return fail(f"Failed to verify folder creation at {target}.")
    return ok(f"Created folder '{clean}' at {target}.", path=str(target))


def open_folder(name: str, location: str = "desktop") -> dict[str, Any]:
    """Opens an existing named folder (e.g. on Desktop) in File Explorer."""
    clean = (name or "").strip()
    if not clean:
        return fail("open_folder requires a folder name.")
    loc = (location or "desktop").strip().lower()
    base = _get_windows_folder(loc) if loc in _USER_FOLDERS else Path(loc).expanduser()
    candidate = base / clean
    if not candidate.is_dir() and base.is_dir():
        # Case-insensitive / fuzzy match on folder name
        low = clean.lower()
        for child in base.iterdir():
            if child.is_dir() and (child.name.lower() == low or low in child.name.lower()):
                candidate = child
                break
    if not candidate.is_dir():
        return fail(f"Folder '{clean}' does not exist in {base}.")
    os.startfile(str(candidate))  # noqa: S606
    return ok(f"Opened folder '{candidate.name}' from {base}.", path=str(candidate))


def scroll_with_memory(direction: str = "same", steps: int = 5) -> dict[str, Any]:
    """Scrolls up or down and remembers the last direction for follow-ups like 'thoda aur'."""
    import mouse as ms

    global _LAST_SCROLL_AMOUNT
    d = (direction or "same").strip().lower()
    mag = max(1, min(30, abs(int(steps)) if steps else 5))
    if d in ("up", "upar", "ऊपर"):
        _LAST_SCROLL_AMOUNT = mag
    elif d in ("down", "neeche", "niche", "नीचे"):
        _LAST_SCROLL_AMOUNT = -mag
    elif d == "same":
        if _LAST_SCROLL_AMOUNT == 0:
            _LAST_SCROLL_AMOUNT = -mag
    else:
        return fail(f"Unknown scroll direction '{direction}'. Use up, down, or same.")
    ms.wheel(float(_LAST_SCROLL_AMOUNT))
    label = "up" if _LAST_SCROLL_AMOUNT > 0 else "down"
    return ok(f"Scrolled {label} ({abs(_LAST_SCROLL_AMOUNT)} steps).")


def verify_foreground_app(app_name: str) -> dict[str, Any]:
    """Verifies whether the named app's window is currently visible/active on desktop."""
    win = _find_window(app_name)
    if not win:
        return fail(f"'{app_name}' does not appear to be open.")
    fg = _user32().GetForegroundWindow()
    is_fg = win["hwnd"] == fg
    return ok(
        f"'{win['title']}' is open" + (" and in the foreground." if is_fg else " (in background)."),
        title=win["title"],
        foreground=is_fg,
    )
