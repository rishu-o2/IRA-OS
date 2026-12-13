"""Conversation history shared by all of the owner's devices."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol


class History(Protocol):
    def recent(self, owner_id: str, limit: int = 20) -> list[dict[str, str]]: ...
    def append(self, owner_id: str, device_id: str, role: str, content: str) -> None: ...


class InMemoryHistory:
    def __init__(self) -> None:
        self._turns: dict[str, list[dict[str, str]]] = {}

    def recent(self, owner_id: str, limit: int = 20) -> list[dict[str, str]]:
        return [dict(t) for t in self._turns.get(owner_id, [])[-limit:]]

    def append(self, owner_id: str, device_id: str, role: str, content: str) -> None:
        turns = self._turns.setdefault(owner_id, [])
        turns.append({"role": role, "content": content})
        del turns[:-200]


class SQLiteHistory:
    """Keeps every turn in SQLite so a restart forgets nothing."""

    def __init__(self, path: str | Path = "ira_memory.db") -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("""CREATE TABLE IF NOT EXISTS conversation (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL, device_id TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL)""")
        self._db.execute("CREATE INDEX IF NOT EXISTS conversation_owner ON conversation(owner_id, seq)")
        self._db.commit()

    def recent(self, owner_id: str, limit: int = 20) -> list[dict[str, str]]:
        with self._lock:
            rows = self._db.execute("SELECT role, content FROM conversation WHERE owner_id=? ORDER BY created_at DESC, seq DESC LIMIT ?",
                                    (owner_id, limit)).fetchall()
        return [{"role": r[0], "content": r[1]} for r in reversed(rows)]

    def append(self, owner_id: str, device_id: str, role: str, content: str) -> None:
        with self._lock:
            self._db.execute("INSERT INTO conversation (owner_id, device_id, role, content, created_at) VALUES (?,?,?,?,?)",
                             (owner_id, device_id, role, content, datetime.now(timezone.utc).isoformat()))
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()
