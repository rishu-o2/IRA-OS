import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.logging import LoggerFactory, NullSink
from core.memory.indexes import MemoryIndex
from core.memory.models import MemoryRecord
from core.memory.retention import NeverForget, RetentionManager
from core.memory.search import SearchEngine
from ira_os.app import create_app
from ira_os.assistant import IraAssistant
from ira_os.devices import DeviceRegistry
from ira_os.history import SQLiteHistory
from ira_os.persistence import PersistentMemoryManager, SQLiteMemoryStore
from ira_os.sync import SyncEngine

ADMIN = "0123456789abcdef"


class EchoLLM:
    def __init__(self):
        self.systems = []

    async def generate(self, system, messages, *, json_mode=False):
        self.systems.append(system)
        return json.dumps({"reply": "ok", "remember": [], "actions": []})


def brain(tmp_path, name, before_sync=None):
    db = tmp_path / f"{name}.db"
    index = MemoryIndex()
    store = SQLiteMemoryStore(index, db)
    manager = PersistentMemoryManager(store, SearchEngine(index), RetentionManager(NeverForget()),
                                      LoggerFactory(sinks=[NullSink()]).get(name))
    history = SQLiteHistory(db)
    registry = DeviceRegistry(db)
    if before_sync:
        before_sync(history, registry)
    sync = SyncEngine(db, store)
    llm = EchoLLM()
    assistant = IraAssistant(llm, manager, history=history)
    app = create_app(assistant, token=ADMIN, registry=registry, sync=sync)
    return SimpleNamespace(db=db, store=store, manager=manager, history=history, registry=registry, sync=sync,
                           llm=llm, assistant=assistant, client=TestClient(app))


def transport(peer):
    headers = {"Authorization": f"Bearer {ADMIN}"}

    def call(path, body=None):
        response = peer.client.post(path, json=body, headers=headers) if body is not None else peer.client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()
    return call


def sync(standby, main):
    return standby.sync.sync_with("http://main", ADMIN, transport=transport(main))


def fact(title, content, when, importance=3):
    return MemoryRecord(id=f"fact-{title.lower()}", owner_id="owner", namespace="facts", title=title, content=content,
                        importance=importance, created_at=when, updated_at=when, last_accessed=when)


NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


@pytest.mark.anyio
async def test_memory_flows_both_ways_and_reaches_the_assistant(tmp_path):
    main, standby = brain(tmp_path, "main"), brain(tmp_path, "standby")
    await main.manager.remember(fact("Name", "Rishu", NOW))
    main.history.append("owner", "phone", "user", "said on the main brain")
    _, phone_token = main.registry.pair("Phone")
    standby.history.append("owner", "laptop", "user", "said while main was down")
    await standby.manager.remember(fact("Car", "Blue Swift", NOW))

    totals = sync(standby, main)
    assert totals["pulled"] == 3 and totals["pushed"] >= 2

    assert {f.title for f in await standby.manager.list(namespace="facts")} == {"Name", "Car"}
    assert {f.title for f in await main.manager.list(namespace="facts")} == {"Name", "Car"}
    assert [t["content"] for t in main.history.recent("owner")] == ["said on the main brain", "said while main was down"]
    assert standby.registry.authenticate(phone_token).id == "phone"

    # The standby's assistant now sees the fact told to the main brain.
    await standby.assistant.handle("what is my name?", "owner", "laptop", [])
    assert "Rishu" in standby.llm.systems[-1]


@pytest.mark.anyio
async def test_second_sync_changes_nothing(tmp_path):
    main, standby = brain(tmp_path, "main"), brain(tmp_path, "standby")
    await main.manager.remember(fact("Name", "Rishu", NOW))
    standby.history.append("owner", "laptop", "user", "hello")
    sync(standby, main)
    assert sync(standby, main) == {"pulled": 0, "pushed": 0}
    assert sync(standby, main) == {"pulled": 0, "pushed": 0}


@pytest.mark.anyio
async def test_newer_fact_wins_in_both_directions(tmp_path):
    main, standby = brain(tmp_path, "main"), brain(tmp_path, "standby")
    await main.manager.remember(fact("City", "Patna", NOW))
    sync(standby, main)
    later = NOW + timedelta(hours=1)
    await standby.manager.update("fact-city", content="Bengaluru", updated_at=later)
    sync(standby, main)
    assert (await main.manager.recall("fact-city")).content == "Bengaluru"

    # An older copy never overwrites a newer one.
    stale = standby.sync.changes(0)
    for item in stale["facts"]:
        item["content"], item["updated_at"] = "Old", NOW.isoformat()
    assert main.sync.apply(stale)["facts"] == 0
    assert (await main.manager.recall("fact-city")).content == "Bengaluru"


def test_revoking_on_one_brain_revokes_on_both(tmp_path):
    main, standby = brain(tmp_path, "main"), brain(tmp_path, "standby")
    _, token = main.registry.pair("Phone")
    sync(standby, main)
    assert standby.registry.authenticate(token) is not None
    standby.registry.revoke("phone")
    sync(standby, main)
    assert main.registry.authenticate(token) is None


def test_rows_from_before_sync_existed_are_synced(tmp_path):
    def old_data(history, registry):
        history.append("owner", "pc", "user", "an old conversation")
        registry.pair("Old laptop", "old-laptop")

    main = brain(tmp_path, "main", before_sync=old_data)
    standby = brain(tmp_path, "standby")
    sync(standby, main)
    assert standby.history.recent("owner")[0]["content"] == "an old conversation"
    assert [d.id for d in standby.registry.list()] == ["old-laptop"]


def test_large_histories_sync_in_pages(tmp_path):
    main, standby = brain(tmp_path, "main"), brain(tmp_path, "standby")
    for i in range(1200):
        main.history.append("owner", "phone", "user", f"turn {i}")
    assert sync(standby, main)["pulled"] == 1200
    assert standby.history.recent("owner", 1)[0]["content"] == "turn 1199"
    assert main.sync.changes(0, limit=500)["more"] is True


def test_sync_endpoints_need_the_admin_token(tmp_path):
    main = brain(tmp_path, "main")
    _, device_token = main.registry.pair("Phone")
    assert main.client.get("/v1/sync/changes").status_code == 401
    assert main.client.get("/v1/sync/changes", headers={"Authorization": f"Bearer {device_token}"}).status_code == 403
    assert main.client.post("/v1/sync/apply", json={}, headers={"Authorization": f"Bearer {device_token}"}).status_code == 403


def test_refuses_to_sync_with_itself(tmp_path):
    main = brain(tmp_path, "main")
    with pytest.raises(ValueError):
        main.sync.sync_with("http://self", ADMIN, transport=transport(main))


def test_fact_written_straight_into_the_file_still_merges(tmp_path):
    import sqlite3
    main, standby = brain(tmp_path, "main"), brain(tmp_path, "standby")
    con = sqlite3.connect(main.db)
    now = NOW.isoformat()
    con.execute("INSERT INTO memories (id,owner_id,namespace,title,content,metadata,tags,importance,created_at,"
                "updated_at,last_accessed,access_count) VALUES ('fact-x','owner','facts','X','\"1\"','{}','[]',3,?,?,?,0)",
                (now, now, now))
    con.commit()
    con.close()
    sync(standby, main)
    assert sync(standby, main) == {"pulled": 0, "pushed": 0}
    assert main.store.get("fact-x").content == "1"
