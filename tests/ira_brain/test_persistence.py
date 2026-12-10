from datetime import datetime, timezone

import pytest
from core.memory.exceptions import DuplicateMemory
from core.memory.indexes import MemoryIndex
from core.memory.models import MemoryRecord
from core.memory.retention import NeverForget, RetentionManager
from core.memory.search import SearchEngine
from core.logging import LoggerFactory, NullSink
from ira_os.persistence import PersistentMemoryManager
from ira_os.persistence import SQLiteMemoryStore


def record(record_id="a"):
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    return MemoryRecord(id=record_id, owner_id="u", namespace="facts", title="Fact", content={"x": [1]},
                        metadata={"source": "test"}, tags=("one",), importance=5,
                        created_at=now, updated_at=now, last_accessed=now, access_count=3)


def test_round_trip_and_duplicate(tmp_path):
    db = tmp_path / "memory.db"
    store = SQLiteMemoryStore(MemoryIndex(), db)
    expected = record()
    store.add(expected)
    with pytest.raises(DuplicateMemory):
        store.add(expected)
    store.close()
    reopened = SQLiteMemoryStore(MemoryIndex(), db)
    actual = reopened.get("a")
    assert actual == expected
    assert dict(actual.metadata) == dict(expected.metadata)
    reopened.close()


def test_update_delete_clear_persist(tmp_path):
    db = tmp_path / "memory.db"
    store = SQLiteMemoryStore(MemoryIndex(), db)
    store.add(record())
    updated = store.update("a", title="Changed", importance=9)
    store.close()
    store = SQLiteMemoryStore(MemoryIndex(), db)
    assert store.get("a").title == "Changed"
    assert store.get("a").importance == 9
    store.delete("a")
    store.add(record("b"))
    store.clear()
    store.close()
    store = SQLiteMemoryStore(MemoryIndex(), db)
    assert store.list() == []
    store.close()


@pytest.mark.anyio
async def test_persistent_manager_shutdown_keeps_records(tmp_path):
    db = tmp_path / "managed.db"
    index = MemoryIndex()
    store = SQLiteMemoryStore(index, db)
    manager = PersistentMemoryManager(store, SearchEngine(index), RetentionManager(NeverForget()),
                                      LoggerFactory(sinks=[NullSink()]).get("test"))
    await manager.remember(record())
    await manager.shutdown()
    reopened = SQLiteMemoryStore(MemoryIndex(), db)
    assert reopened.get("a").content == {"x": [1]}
    reopened.close()
