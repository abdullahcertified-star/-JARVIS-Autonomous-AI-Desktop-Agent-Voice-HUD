"""Safe Windows Drive, Disk Cleanup, and Networking command suite for J.A.R.V.I.S."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any

import psutil

from commands.executor import CommandExecutor
from dispatcher import register
from utils.helpers import fail, ok


def _drive_overview() -> dict[str, Any]:
    drives: list[dict[str, Any]] = []
    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
            drives.append(
                {
                    "device": part.device,
                    "mount": part.mountpoint,
                    "fstype": part.fstype,
                    "total_gb": round(usage.total / (1024**3), 2),
                    "used_gb": round(usage.used / (1024**3), 2),
                    "free_gb": round(usage.free / (1024**3), 2),
                    "percent_used": usage.percent,
                }
            )
        except OSError:
            continue
    summary = "; ".join(
        f"{d['device']} {d['free_gb']}GB free / {d['total_gb']}GB ({d['percent_used']}% used)"
        for d in drives
    )
    return ok(summary or "No accessible drives found.", drives=drives)


def _drive_health() -> dict[str, Any]:
    res = CommandExecutor.execute(
        "Get-PhysicalDisk | Select-Object FriendlyName, MediaType, HealthStatus, OperationalStatus, @{N='SizeGB';E={[math]::Round($_.Size/1GB,1)}} | Format-Table -AutoSize",
        shell="powershell",
        timeout=15.0,
    )
    if res.get("success"):
        return ok(res.get("stdout", "").strip() or "No physical disk data returned.")
    return fail(res.get("message") or res.get("stderr") or "Failed to query drive health.")


def _dir_size_bytes(path: Path, max_files: int = 150000, time_budget_sec: float = 2.5) -> tuple[int, int, bool]:
    """Fast iterative os.scandir size calculator. Returns (bytes, files_counted, was_capped)."""
    total = 0
    count = 0
    capped = False
    deadline = time.monotonic() + time_budget_sec
    stack = [str(path)]
    while stack:
        cur = stack.pop()
        if time.monotonic() >= deadline or count >= max_files:
            capped = True
            break
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                            if count >= max_files:
                                capped = True
                                break
                    except OSError:
                        continue
        except OSError:
            continue
    return total, count, capped


def _drive_cleanup_preview() -> dict[str, Any]:
    targets = [
        ("User Temp", Path(os.environ.get("TEMP", ""))),
        ("Local Temp", Path.home() / "AppData" / "Local" / "Temp"),
    ]
    seen: set[str] = set()
    report: list[dict[str, Any]] = []
    total_mb = 0.0
    for label, p in targets:
        if not str(p) or not p.is_dir():
            continue
        canon = os.path.realpath(str(p)).lower()
        if canon in seen:
            continue
        seen.add(canon)
        size_b, cnt, _capped = _dir_size_bytes(p, max_files=20000, time_budget_sec=2.0)
        mb = round(size_b / (1024**2), 2)
        total_mb += mb
        report.append({"label": label, "path": str(p), "size_mb": mb, "files_scanned": cnt})
    return ok(
        f"Cleanable temp data found: ~{round(total_mb, 2)} MB across {len(report)} folder(s).",
        total_mb=round(total_mb, 2),
        folders=report,
    )


def _drive_cleanup_temp() -> dict[str, Any]:
    temp_dir = Path(os.environ.get("TEMP", ""))
    if not temp_dir.is_dir():
        return fail("User TEMP directory not found.")
    cutoff = time.time() - 3600  # skip files touched in the last hour
    deleted_files = 0
    freed_bytes = 0
    for entry in list(temp_dir.iterdir()):
        try:
            if entry.stat().st_mtime > cutoff:
                continue
            if entry.is_file() or entry.is_symlink():
                sz = entry.stat().st_size
                entry.unlink(missing_ok=True)
                deleted_files += 1
                freed_bytes += sz
            elif entry.is_dir():
                sz_b, _cnt, _cap = _dir_size_bytes(entry, max_files=500, time_budget_sec=0.5)
                shutil.rmtree(entry, ignore_errors=True)
                if not entry.exists():
                    deleted_files += 1
                    freed_bytes += sz_b
        except OSError:
            continue
    freed_mb = round(freed_bytes / (1024**2), 2)
    return ok(
        f"Cleaned {deleted_files} temp item(s), freeing ~{freed_mb} MB.",
        deleted=deleted_files,
        freed_mb=freed_mb,
    )


def _drive_top_items(drive: str = "C:\\", limit: int = 10) -> dict[str, Any]:
    raw_d = (drive or "C:\\").strip()
    if len(raw_d) == 1 and raw_d.isalpha():
        root = Path(f"{raw_d.upper()}:\\")
    elif len(raw_d) == 2 and raw_d[1] == ":":
        root = Path(f"{raw_d.upper()}\\")
    else:
        root = Path(raw_d)
    if not root.exists():
        return fail(f"Drive or path '{root}' does not exist.")
    items: list[dict[str, Any]] = []
    for entry in list(root.iterdir()):
        try:
            name_low = entry.name.lower()
            if name_low in ("system volume information", "$recycle.bin", "recovery"):
                continue
            if entry.is_file():
                mb = round(entry.stat().st_size / (1024**2), 2)
                items.append({"name": entry.name, "type": "file", "size_mb": mb, "size_gb": round(mb / 1024.0, 2)})
            elif entry.is_dir():
                sz_b, _cnt, capped = _dir_size_bytes(entry, max_files=150000, time_budget_sec=2.5)
                mb = round(sz_b / (1024**2), 2)
                items.append(
                    {
                        "name": entry.name,
                        "type": "folder",
                        "size_mb": mb,
                        "size_gb": round(mb / 1024.0, 2),
                        "capped": capped,
                    }
                )
        except OSError:
            continue
    items.sort(key=lambda x: -(x["size_mb"] or 0))
    top = items[: max(1, min(30, int(limit)))]

    def _fmt(item: dict[str, Any]) -> str:
        suffix = "+" if item.get("capped") else ""
        if item["size_mb"] >= 1024:
            return f"{item['name']} ({item['size_gb']} GB{suffix})"
        return f"{item['name']} ({item['size_mb']} MB{suffix})"

    msg = ", ".join(_fmt(i) for i in top) if top else "No readable items found."
    return ok(f"Largest items in {root}: {msg}", path=str(root), items=top)


def _run_ps_or_cmd(command: str, shell: str = "cmd", timeout: float = 15.0) -> dict[str, Any]:
    res = CommandExecutor.execute(command, shell=shell, timeout=timeout)
    if res.get("success"):
        out = (res.get("stdout") or "").strip()
        return ok(out[:3500] if out else "Command completed with no output.", output=out[:3500])
    return fail(res.get("message") or res.get("stderr") or "Command failed.")


@register("sys_admin")
def sys_admin_action(data: dict[str, Any]) -> dict[str, Any]:
    op = str(data.get("operation") or "").strip().lower()

    if op == "drive_overview":
        return _drive_overview()
    if op == "drive_health":
        return _drive_health()
    if op == "drive_cleanup_preview":
        return _drive_cleanup_preview()
    if op == "drive_cleanup_temp":
        return _drive_cleanup_temp()
    if op == "drive_top_items":
        return _drive_top_items(str(data.get("drive") or "C:\\"), int(data.get("limit", 10)))
    if op == "net_overview":
        return _run_ps_or_cmd("ipconfig /all", shell="cmd")
    if op == "net_adapters":
        return _run_ps_or_cmd("Get-NetAdapter | Select-Object Name, Status, LinkSpeed, MacAddress | Format-Table -AutoSize", shell="powershell")
    if op == "net_wifi_status":
        return _run_ps_or_cmd("netsh wlan show interfaces", shell="cmd")
    if op == "net_active_connections":
        return _run_ps_or_cmd("netstat -ano", shell="cmd")
    if op == "net_listening_ports":
        return _run_ps_or_cmd(
            "Get-NetTCPConnection -State Listen | Select-Object LocalAddress, LocalPort, OwningProcess | Format-Table -AutoSize",
            shell="powershell",
        )
    if op == "net_route_table":
        return _run_ps_or_cmd("route print", shell="cmd")
    if op == "net_arp_table":
        return _run_ps_or_cmd("arp -a", shell="cmd")
    if op == "net_dns_flush":
        return _run_ps_or_cmd("ipconfig /flushdns", shell="cmd")
    if op == "net_dns_cache":
        return _run_ps_or_cmd("ipconfig /displaydns", shell="cmd")
    if op == "net_ping":
        host = str(data.get("host") or "8.8.8.8").strip()
        return _run_ps_or_cmd(f"ping -n 4 {host}", shell="cmd", timeout=15.0)
    if op == "net_traceroute":
        host = str(data.get("host") or "8.8.8.8").strip()
        return _run_ps_or_cmd(f"tracert -d -h 12 {host}", shell="cmd", timeout=25.0)

    return fail(f"Unknown sys_admin operation '{op}'.")
