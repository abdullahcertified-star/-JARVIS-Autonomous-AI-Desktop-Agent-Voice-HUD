"""open_app / refresh_apps: launches applications discovered by the scanner."""

from __future__ import annotations

import os
import re
import subprocess
from typing import Any

from dispatcher import register
from scanner.models import AppEntry
from search.app_search import get_index, refresh_index
from utils.helpers import fail, first_present, ok
from utils.paths import resolve_path


def _launch(app: AppEntry) -> None:
    if app.kind == "uwp":
        subprocess.Popen(["explorer.exe", f"shell:appsFolder\\{app.path}"])
    elif app.kind in ("lnk", "file", "folder"):
        os.startfile(app.path)  # noqa: S606 - resolves shortcuts/opens folders natively
    elif app.kind == "exe":
        subprocess.Popen([app.path])
    else:
        raise ValueError(f"Unknown app kind: {app.kind}")


def _find_live_shortcut_or_exe(query: str) -> tuple[str, str] | None:
    """Fast fallback scan of Start Menu shortcuts and LocalAppData\\Programs for newly installed apps."""
    import pathlib

    q = query.strip().lower()
    if not q or len(q) < 2:
        return None
    roots = [
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs"),
    ]
    exact: tuple[str, str] | None = None
    partial: tuple[str, str] | None = None
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            depth = dirpath[len(root) :].count(os.sep)
            if depth > 2:
                continue
            for fname in filenames:
                low = fname.lower()
                if not low.endswith((".lnk", ".exe")) or "uninstall" in low:
                    continue
                stem = pathlib.Path(fname).stem.lower()
                full = os.path.join(dirpath, fname)
                if stem == q:
                    exact = (pathlib.Path(fname).stem, full)
                    return exact
                if q in stem and partial is None:
                    partial = (pathlib.Path(fname).stem, full)
    return exact or partial


@register("open_app")
def open_app(data: dict[str, Any]) -> dict[str, Any]:
    query = first_present(data, "target", "app", "app_name", default="").strip()
    if not query:
        return fail("No application specified")

    _EXE_ALIASES = {
        "msedge": "Microsoft Edge",
        "msedge.exe": "Microsoft Edge",
        "edge": "Microsoft Edge",
        "chrome": "Google Chrome",
        "chrome.exe": "Google Chrome",
        "vscode": "Visual Studio Code",
        "vs code": "Visual Studio Code",
        "code": "Visual Studio Code",
        "code.exe": "Visual Studio Code",
        "calc": "Calculator",
        "calc.exe": "Calculator",
    }
    query = _EXE_ALIASES.get(query.lower(), query)

    # Handle phonetic mishearings (e.g. "open the drive app" -> Drive F or File Explorer)
    if re.search(r"^(?:the\s+)?drive\s+app$", query, re.IGNORECASE):
        if os.path.exists("F:\\"):
            try:
                os.startfile("F:\\")  # noqa: S606
                return ok("Opened Drive F:\\ in File Explorer", matched="F:\\")
            except OSError as exc:
                return fail(f"Failed to open Drive F:\\: {exc}")
        subprocess.Popen(["explorer.exe"])
        return ok("Opened File Explorer", matched="File Explorer")

    if re.search(r"^(?:drives|this\s+pc|my\s+computer)$", query, re.IGNORECASE):
        subprocess.Popen(["explorer.exe", "shell:MyComputerFolder"])
        return ok("Opened This PC in File Explorer", matched="This PC")

    # "Open Application" also covers opening a specific file/folder by path
    # (e.g. a document on the Desktop or a drive like 'drive F') -- try that directly before falling
    # back to fuzzy-matching against installed applications, so a caller
    # doesn't need to know to use a different tool for files vs. programs.
    resolved_path = resolve_path(query)
    if os.path.exists(resolved_path):
        try:
            os.startfile(resolved_path)  # noqa: S606
        except OSError as exc:
            return fail(f"Failed to open {resolved_path}: {exc}")
        return ok(f"Opened {resolved_path}", matched=resolved_path)

    app = get_index().find(query)
    if app is None:
        live = _find_live_shortcut_or_exe(query)
        if live is not None:
            name, full_path = live
            try:
                os.startfile(full_path)  # noqa: S606
            except OSError as exc:
                return fail(f"Failed to launch {name}: {exc}")
            return ok(f"Opened {name}", matched=name)
        return fail(f"'{query}' is not installed or could not be found")

    try:
        _launch(app)
    except Exception as exc:  # noqa: BLE001 - surfaced to the caller as JSON
        return fail(f"Failed to launch {app.name}: {exc}")

    return ok(f"Opened {app.name}", matched=app.name)


@register("refresh_apps")
def refresh_apps(_data: dict[str, Any]) -> dict[str, Any]:
    count = refresh_index()
    return ok(f"Application database refreshed: {count} applications found", count=count)
