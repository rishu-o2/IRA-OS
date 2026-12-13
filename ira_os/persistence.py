"""SQLite-backed persistence adapters for the frozen memory API."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from core.memory.exceptions import DuplicateMemory
from core.memory.indexes import MemoryIndex
from core.memory.manager import MemoryManager
from core.memory.models import MemoryRecord
from core.memory.store import MemoryStore


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


class SQLiteMemoryStore(MemoryStore):
    """A write-through store which hydrates the supplied in-memory index."""

    def __init__(self, index: MemoryIndex, path: str | Path = "ira_memory.db") -> None:
        super().__init__(index)
        self.path = str(path)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("""CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, namespace TEXT NOT NULL,
            title TEXT NOT NULL, content TEXT, metadata TEXT NOT NULL, tags TEXT NOT NULL,
            importance INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            last_accessed TEXT NOT NULL, access_count INTEGER NOT NULL)""")
        self._db.commit()
        for row in self._db.execute("SELECT id,owner_id,namespace,title,content,metadata,tags,importance,created_at,updated_at,last_accessed,access_count FROM memories"):
            record = MemoryRecord(id=row[0], owner_id=row[1], namespace=row[2], title=row[3],
                content=json.loads(row[4]) if row[4] is not None else None,
                metadata=json.loads(row[5]), tags=tuple(json.loads(row[6])), importance=row[7],
                created_at=_dt(row[8]), updated_at=_dt(row[9]), last_accessed=_dt(row[10]), access_count=row[11])
            self._index.add(record)

    @staticmethod
    def _values(r: MemoryRecord) -> tuple[Any, ...]:
        return (r.id, r.owner_id, r.namespace, r.title, json.dumps(r.content),
                json.dumps(dict(r.metadata)), json.dumps(list(r.tags)), r.importance,
                r.created_at.isoformat(), r.updated_at.isoformat(), r.last_accessed.isoformat(), r.access_count)

    def add(self, record: MemoryRecord) -> None:
        with self._lock:
            if record.id in self._index.all_ids():
                raise DuplicateMemory(f"Memory record with id '{record.id}' already exists.")
            self._db.execute("INSERT INTO memories (id,owner_id,namespace,title,content,metadata,tags,importance,"
                             "created_at,updated_at,last_accessed,access_count) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                             self._values(record))
            self._db.commit()
            self._index.add(record)

    def update(self, record_id: str, **fields: Any) -> MemoryRecord:
        with self._lock:
            updated = self.get(record_id).with_update(**fields)
            self.replace(updated)
            return updated

    def replace(self, record: MemoryRecord) -> None:
        with self._lock:
            old = self.get(record.id)
            self._db.execute("UPDATE memories SET owner_id=?,namespace=?,title=?,content=?,metadata=?,tags=?,importance=?,created_at=?,updated_at=?,last_accessed=?,access_count=? WHERE id=?",
                self._values(record)[1:] + (record.id,))
            self._db.commit()
            self._index.update(old, record)

    def delete(self, record_id: str) -> None:
        with self._lock:
            self.get(record_id)
            self._db.execute("DELETE FROM memories WHERE id=?", (record_id,))
            self._db.commit()
            self._index.remove(record_id)

    def clear(self) -> None:
        with self._lock:
            self._db.execute("DELETE FROM memories")
            self._db.commit()
            super().clear()

    def close(self) -> None:
        with self._lock:
            self._db.close()


class PersistentMemoryManager(MemoryManager):
    async def shutdown(self) -> None:
        self._logger.info("PersistentMemoryManager shutting down.")
        self._store.close()  # type: ignore[attr-defined]
