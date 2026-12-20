"""Persistent local SQLite memory store for J.A.R.V.I.S. (zero latency, secret-filtered)."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

_DEFAULT_DB_PATH = Path.home() / ".jarvis" / "memory.db"
_SECRET_RE = re.compile(
    r"(?:password|passwd|passcode|api[_-]?key|secret|token|private\s+key|bearer)|\b(?:otp|cvv|credit\s+card)\b|AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{16,}|ghp_[0-9A-Za-z]{20,}",
    re.IGNORECASE,
)


def _is_sensitive(text: str) -> bool:
    return bool(_SECRET_RE.search(text or ""))


class MemoryStore:
    """Thread-safe local SQLite store for user facts, preferences, and searchable turn history."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        self.db_path = Path(db_path) if db_path else _DEFAULT_DB_PATH
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS facts (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_text TEXT NOT NULL,
                    assistant_text TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def remember_fact(self, key: str, value: str, category: str = "general") -> dict[str, Any]:
        k = (key or "").strip()
        v = (value or "").strip()
        if not k or not v:
            return {"success": False, "message": "Both memory key and value are required."}
        if _is_sensitive(k) or _is_sensitive(v):
            return {"success": False, "message": "Refused to store sensitive credential/secret data in memory."}
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO facts (key, value, category, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    category = excluded.category,
                    updated_at = excluded.updated_at
                """,
                (k.lower(), v[:1000], (category or "general").strip().lower(), now),
            )
            conn.commit()
        return {"success": True, "key": k.lower(), "value": v[:1000], "message": f"Remembered '{k}': {v[:120]}"}

    def record_turn(self, user_text: str, assistant_text: str) -> None:
        u = (user_text or "").strip()
        a = (assistant_text or "").strip()
        if not u or len(u) > 500 or _is_sensitive(u):
            return
        if len(a) > 800 or _is_sensitive(a):
            a = ""
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO turns (user_text, assistant_text, created_at) VALUES (?, ?, ?)",
                (u, a, time.time()),
            )
            # Keep last 500 turns bounded
            conn.execute(
                "DELETE FROM turns WHERE id NOT IN (SELECT id FROM turns ORDER BY id DESC LIMIT 500)"
            )
            conn.commit()

    def recall(self, query: str = "", limit: int = 8) -> dict[str, Any]:
        q = (query or "").strip().lower()
        lim = max(1, min(30, int(limit)))
        like = f"%{q}%"
        with self._lock, self._connect() as conn:
            if q:
                fact_rows = conn.execute(
                    "SELECT key, value, category FROM facts WHERE key LIKE ? OR value LIKE ? OR category LIKE ? ORDER BY updated_at DESC LIMIT ?",
                    (like, like, like, lim),
                ).fetchall()
                turn_rows = conn.execute(
                    "SELECT user_text, assistant_text FROM turns WHERE user_text LIKE ? OR assistant_text LIKE ? ORDER BY id DESC LIMIT ?",
                    (like, like, lim),
                ).fetchall()
            else:
                fact_rows = conn.execute(
                    "SELECT key, value, category FROM facts ORDER BY updated_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                turn_rows = conn.execute(
                    "SELECT user_text, assistant_text FROM turns ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()

        facts = [dict(r) for r in fact_rows]
        turns = [dict(r) for r in turn_rows]
        parts = [f"{f['key']}: {f['value']}" for f in facts]
        if not parts and turns:
            parts = [f"Q: {t['user_text']} -> A: {t['assistant_text']}" for t in turns[:4]]
        return {
            "success": True,
            "facts": facts,
            "turns": turns,
            "message": "; ".join(parts) if parts else "No matching memories found.",
        }

    def forget_fact(self, key: str) -> dict[str, Any]:
        k = (key or "").strip().lower()
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM facts WHERE key = ?", (k,))
            conn.commit()
        if cur.rowcount > 0:
            return {"success": True, "message": f"Forgot memory '{k}'."}
        return {"success": False, "message": f"No memory found with key '{k}'."}


_store_instance: Optional[MemoryStore] = None
_store_lock = threading.Lock()


def get_memory_store() -> MemoryStore:
    global _store_instance
    if _store_instance is None:
        with _store_lock:
            if _store_instance is None:
                _store_instance = MemoryStore()
    return _store_instance
