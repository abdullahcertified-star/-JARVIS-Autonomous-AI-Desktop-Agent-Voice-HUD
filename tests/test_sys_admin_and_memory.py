"""Tests for actions.sys_admin (drive/network tools) and persistent SQLite memory_store."""

from __future__ import annotations

from pathlib import Path

from actions import sys_admin
from memory_store import MemoryStore


def test_memory_store_persists_and_blocks_secrets(tmp_path: Path) -> None:
    db_file = tmp_path / "memory.db"
    store = MemoryStore(db_path=db_file)

    assert store.remember_fact("favorite_browser", "Microsoft Edge", category="prefs")["success"] is True
    assert store.remember_fact("my_password", "supersecret123")["success"] is False
    assert store.remember_fact("api_key", "AIzaSyFakeKeyValue1234567890")["success"] is False

    store.record_turn("What is my browser?", "Microsoft Edge")
    store.record_turn("my token is abcdef123456", "ok")

    # Reload from disk to verify persistence across restarts
    reloaded = MemoryStore(db_path=db_file)
    rec = reloaded.recall("browser")
    assert rec["success"] is True
    assert any(f["key"] == "favorite_browser" for f in rec["facts"])
    assert all("token" not in t["user_text"].lower() for t in rec["turns"])

    assert reloaded.forget_fact("favorite_browser")["success"] is True
    assert reloaded.forget_fact("favorite_browser")["success"] is False


def test_sys_admin_drive_overview_and_cleanup_preview() -> None:
    ov = sys_admin.sys_admin_action({"operation": "drive_overview"})
    assert ov["success"] is True
    assert isinstance(ov["drives"], list) and len(ov["drives"]) >= 1

    prev = sys_admin.sys_admin_action({"operation": "drive_cleanup_preview"})
    assert prev["success"] is True
    assert "total_mb" in prev


def test_sys_admin_unknown_operation() -> None:
    res = sys_admin.sys_admin_action({"operation": "nonexistent_op"})
    assert res["success"] is False
