"""Keep two brains' memory in sync: a main brain and a standby.

Every row in ``memories``, ``conversation`` and ``devices`` gets a ``sync_seq``
from one database-wide counter, set by triggers on each insert or update. A
peer asks for "changes after N" and applies them:

* facts: the newer ``updated_at`` wins (fact ids are stable hashes of the title);
* conversation turns: added once, by a random ``uid``;
* paired devices: the newer ``updated_at`` wins, so revocations carry over.

Applying a change that is not newer does nothing and bumps no counter, so
changes echoed back to where they came from stop there. Only the standby runs
:func:`SyncEngine.sync_with`; the main brain just answers.
"""
from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import threading
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from core.memory.exceptions import MemoryNotFound
from core.memory.models import MemoryRecord

logger = logging.getLogger(__name__)

TABLES = {"memories": "id", "conversation": "seq", "devices": "id"}
FACT_COLUMNS = ["id", "owner_id", "namespace", "title", "content", "metadata", "tags", "importance",
                "created_at", "updated_at", "last_accessed", "access_count"]
TURN_COLUMNS = ["uid", "owner_id", "device_id", "role", "content", "created_at"]
DEVICE_COLUMNS = ["id", "name", "token_hash", "created_at", "revoked", "updated_at"]


def ensure_sync_schema(db_path: str | Path) -> str:
    """Add sync columns, the counter and the triggers; returns this brain's node id.

    Call after the memory store, history and device registry have created their tables.
    Rows that existed before get sequence numbers, so they sync too.
    """
    con = sqlite3.connect(str(db_path))
    try:
        con.execute("CREATE TABLE IF NOT EXISTS sync_clock (id INTEGER PRIMARY KEY CHECK (id = 1), value INTEGER NOT NULL)")
        con.execute("INSERT OR IGNORE INTO sync_clock VALUES (1, 0)")
        con.execute("CREATE TABLE IF NOT EXISTS sync_state (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("INSERT OR IGNORE INTO sync_state VALUES ('node_id', ?)", (secrets.token_hex(8),))
        for table in TABLES:
            columns = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            if "sync_seq" not in columns:
                con.execute(f"ALTER TABLE {table} ADD COLUMN sync_seq INTEGER")
            if table == "conversation" and "uid" not in columns:
                con.execute("ALTER TABLE conversation ADD COLUMN uid TEXT")
        con.execute("UPDATE conversation SET uid = lower(hex(randomblob(16))) WHERE uid IS NULL")
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS conversation_uid ON conversation(uid)")
        for table, key in TABLES.items():
            for (row_key,) in con.execute(f"SELECT {key} FROM {table} WHERE sync_seq IS NULL ORDER BY rowid").fetchall():
                con.execute("UPDATE sync_clock SET value = value + 1 WHERE id = 1")
                con.execute(f"UPDATE {table} SET sync_seq = (SELECT value FROM sync_clock WHERE id = 1) WHERE {key} = ?", (row_key,))
            con.execute(f"CREATE INDEX IF NOT EXISTS {table}_sync_seq ON {table}(sync_seq)")
            stamp = "UPDATE sync_clock SET value = value + 1 WHERE id = 1;"
            seq = "(SELECT value FROM sync_clock WHERE id = 1)"
            extra = ", uid = COALESCE(NEW.uid, lower(hex(randomblob(16))))" if table == "conversation" else ""
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_sync_insert AFTER INSERT ON {table} BEGIN
                {stamp} UPDATE {table} SET sync_seq = {seq}{extra} WHERE {key} = NEW.{key}; END""")
            con.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_sync_update AFTER UPDATE ON {table}
                WHEN NEW.sync_seq IS OLD.sync_seq BEGIN
                {stamp} UPDATE {table} SET sync_seq = {seq} WHERE {key} = NEW.{key}; END""")
        con.commit()
        return con.execute("SELECT value FROM sync_state WHERE key = 'node_id'").fetchone()[0]
    finally:
        con.close()


class SyncEngine:
    def __init__(self, db_path: str | Path, store: Any) -> None:
        """``store`` is the live SQLiteMemoryStore, so applied facts reach its in-memory index."""
        self.db_path = str(db_path)
        self.store = store
        self.node_id = ensure_sync_schema(db_path)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(self.db_path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ----- answering a peer -------------------------------------------------
    def changes(self, since: int, limit: int = 500) -> dict[str, Any]:
        """Rows changed after ``since``, at most about ``limit`` of them, oldest first."""
        limit = max(1, min(limit, 2000))
        with self._lock:
            union = " UNION ALL ".join(f"SELECT sync_seq FROM {t} WHERE sync_seq > ?" for t in TABLES)
            row = self._db.execute(f"SELECT sync_seq FROM ({union}) ORDER BY sync_seq LIMIT 1 OFFSET ?",
                                   (since, since, since, limit - 1)).fetchone()
            upto = row[0] if row else self._db.execute("SELECT value FROM sync_clock WHERE id = 1").fetchone()[0]
            window = (since, upto)
            facts = [dict(zip(FACT_COLUMNS, r)) for r in self._db.execute(
                f"SELECT {','.join(FACT_COLUMNS)} FROM memories WHERE sync_seq > ? AND sync_seq <= ? ORDER BY sync_seq", window)]
            turns = [dict(zip(TURN_COLUMNS, r)) for r in self._db.execute(
                f"SELECT {','.join(TURN_COLUMNS)} FROM conversation WHERE sync_seq > ? AND sync_seq <= ? ORDER BY sync_seq", window)]
            devices = [dict(zip(DEVICE_COLUMNS, r)) for r in self._db.execute(
                f"SELECT {','.join(DEVICE_COLUMNS)} FROM devices WHERE sync_seq > ? AND sync_seq <= ? ORDER BY sync_seq", window)]
            more = self._db.execute(f"SELECT 1 FROM ({union}) WHERE sync_seq > ? LIMIT 1",
                                    (upto, upto, upto, upto)).fetchone() is not None
        for fact in facts:
            fact["content"] = json.loads(fact["content"]) if fact["content"] is not None else None
            fact["metadata"] = json.loads(fact["metadata"])
            fact["tags"] = json.loads(fact["tags"])
        return {"node": self.node_id, "cursor": max(upto, since), "more": more,
                "facts": facts, "conversation": turns, "devices": devices}

    def apply(self, changes: dict[str, Any]) -> dict[str, int]:
        """Merge a peer's changes; returns how many rows actually changed here."""
        applied = {"facts": 0, "conversation": 0, "devices": 0}
        for fact in changes.get("facts") or []:
            try:
                record = MemoryRecord(
                    id=fact["id"], owner_id=fact["owner_id"], namespace=fact["namespace"], title=fact["title"],
                    content=fact.get("content"), metadata=fact.get("metadata") or {}, tags=tuple(fact.get("tags") or ()),
                    importance=int(fact["importance"]), created_at=datetime.fromisoformat(fact["created_at"]),
                    updated_at=datetime.fromisoformat(fact["updated_at"]),
                    last_accessed=datetime.fromisoformat(fact["last_accessed"]), access_count=int(fact["access_count"]))
            except (KeyError, TypeError, ValueError):
                logger.warning("Skipping a malformed fact from the peer")
                continue
            existing = self._existing_fact(record.id)
            if existing is None:
                self.store.add(record)
            elif record.updated_at > existing.updated_at:
                self.store.replace(record)
            else:
                continue
            applied["facts"] += 1
        with self._lock:
            for turn in changes.get("conversation") or []:
                try:
                    cursor = self._db.execute(
                        "INSERT OR IGNORE INTO conversation (uid, owner_id, device_id, role, content, created_at) VALUES (?,?,?,?,?,?)",
                        tuple(turn[c] for c in TURN_COLUMNS))
                    applied["conversation"] += cursor.rowcount
                except (KeyError, sqlite3.Error):
                    logger.warning("Skipping a malformed conversation turn from the peer")
            for device in changes.get("devices") or []:
                try:
                    cursor = self._db.execute(
                        """INSERT INTO devices (id, name, token_hash, created_at, revoked, updated_at) VALUES (?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET name = excluded.name, token_hash = excluded.token_hash,
                               revoked = excluded.revoked, updated_at = excluded.updated_at
                           WHERE COALESCE(excluded.updated_at, excluded.created_at) > COALESCE(devices.updated_at, devices.created_at)""",
                        tuple(device.get(c) for c in DEVICE_COLUMNS))
                    applied["devices"] += cursor.rowcount
                except sqlite3.Error:
                    logger.warning("Skipping a paired device from the peer that conflicts with one here")
            self._db.commit()
        return applied

    def _existing_fact(self, fact_id: str) -> MemoryRecord | None:
        """The fact as stored here. Falls back to the database file if something wrote it directly."""
        try:
            return self.store.get(fact_id)
        except MemoryNotFound:
            pass
        with self._lock:
            row = self._db.execute(f"SELECT {','.join(FACT_COLUMNS)} FROM memories WHERE id = ?", (fact_id,)).fetchone()
        if row is None:
            return None
        values = dict(zip(FACT_COLUMNS, row))
        record = MemoryRecord(
            id=values["id"], owner_id=values["owner_id"], namespace=values["namespace"], title=values["title"],
            content=json.loads(values["content"]) if values["content"] is not None else None,
            metadata=json.loads(values["metadata"]), tags=tuple(json.loads(values["tags"])),
            importance=values["importance"], created_at=datetime.fromisoformat(values["created_at"]),
            updated_at=datetime.fromisoformat(values["updated_at"]),
            last_accessed=datetime.fromisoformat(values["last_accessed"]), access_count=values["access_count"])
        self.store._index.add(record)  # bring the in-memory index back in line with the file
        return record

    # ----- running on the standby ------------------------------------------
    def _state(self, key: str) -> int:
        with self._lock:
            row = self._db.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
        return int(row[0]) if row else 0

    def _save_state(self, key: str, value: int) -> None:
        with self._lock:
            self._db.execute("INSERT INTO sync_state VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                             (key, str(value)))
            self._db.commit()

    def sync_with(self, peer_url: str, token: str, timeout: float = 30.0,
                  transport: Callable[[str, dict[str, Any] | None], dict[str, Any]] | None = None) -> dict[str, int]:
        """Pull the peer's changes, then push ours. Returns counts applied on each side."""
        base = peer_url.rstrip("/")
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

        def http(path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
            data = json.dumps(body).encode() if body is not None else None
            request = urllib.request.Request(base + path, data=data, headers=headers, method="POST" if data else "GET")
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode())

        call = transport or http

        totals = {"pulled": 0, "pushed": 0}
        peer = call("/v1/sync/changes?since=0&limit=1")["node"]
        if peer == self.node_id:
            raise ValueError("IRA_SYNC_PEER points at this brain itself")
        while True:
            since = self._state(f"pulled:{peer}")
            batch = call(f"/v1/sync/changes?since={since}&limit=500")
            totals["pulled"] += sum(self.apply(batch).values())
            self._save_state(f"pulled:{peer}", int(batch["cursor"]))
            if not batch.get("more"):
                break
        while True:
            since = self._state(f"pushed:{peer}")
            batch = self.changes(since)
            if batch["cursor"] <= since:
                break
            result = call("/v1/sync/apply", batch)
            totals["pushed"] += sum(int(v) for v in result.get("applied", {}).values())
            self._save_state(f"pushed:{peer}", batch["cursor"])
            if not batch["more"]:
                break
        return totals


async def sync_loop(engine: SyncEngine, peer_url: str, token: str, interval: float) -> None:
    import asyncio
    while True:
        try:
            totals = await asyncio.to_thread(engine.sync_with, peer_url, token)
            if totals["pulled"] or totals["pushed"]:
                logger.info("Synced with %s: %d in, %d out", peer_url, totals["pulled"], totals["pushed"])
        except Exception as exc:
            logger.info("Sync with %s failed (%s); will retry", peer_url, type(exc).__name__)
        await asyncio.sleep(interval)
