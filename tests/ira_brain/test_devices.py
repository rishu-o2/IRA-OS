import json

import pytest

from ira_os.assistant import IraAssistant, select_facts
from ira_os.devices import DeviceInfo, DeviceRegistry, parse_capabilities, parse_capability
from ira_os.history import SQLiteHistory
from core.memory.models import MemoryRecord
from .test_assistant import FakeLLM, manager


def test_capability_schemas_validate_arguments():
    spec = parse_capability({"name": "set_volume", "args": {"level": {"type": "int", "min": 0, "max": 100}}})
    assert spec.validate({"level": 40})
    assert not spec.validate({"level": 140})
    assert not spec.validate({"level": "40"})
    assert not spec.validate({"level": True})
    assert not spec.validate({"level": 4, "extra": 1})
    assert parse_capability({"name": "x", "args": {"a": "weird"}}) is None


def test_name_only_capabilities_use_known_platform_schemas():
    windows = parse_capabilities(["open_app"], "windows")["open_app"]
    android = parse_capabilities(["open_app"], "android")["open_app"]
    assert windows.validate({"app_name": "spotify"}) and not windows.validate({"package_name": "a.b"})
    assert android.validate({"package_name": "com.spotify.music"})
    assert parse_capabilities(["custom"])["custom"].args is None


def test_registry_pairs_authenticates_and_revokes(tmp_path):
    db = tmp_path / "ira.db"
    registry = DeviceRegistry(db)
    device_id, token = registry.pair("Rishu's Phone")
    assert device_id == "rishu-s-phone" and len(token) > 30
    with pytest.raises(ValueError):
        registry.pair("Rishu's Phone")
    registry.close()
    registry = DeviceRegistry(db)
    assert registry.authenticate(token).id == device_id
    assert registry.authenticate("wrong") is None
    assert token not in db.read_bytes().decode("latin-1")
    assert registry.revoke(device_id)
    assert registry.authenticate(token) is None
    registry.close()


def test_history_survives_restart(tmp_path):
    db = tmp_path / "ira.db"
    history = SQLiteHistory(db)
    for i in range(25):
        history.append("owner", "pc", "user", f"message {i}")
    history.close()
    history = SQLiteHistory(db)
    recent = history.recent("owner", 20)
    assert len(recent) == 20 and recent[-1]["content"] == "message 24" and recent[0]["content"] == "message 5"
    assert history.recent("someone-else") == []
    history.close()


def test_select_facts_keeps_important_and_relevant():
    facts = [MemoryRecord(id=f"f{i}", owner_id="u", namespace="facts", title=f"Filler {i}", content="nothing", importance=1)
             for i in range(60)]
    facts.append(MemoryRecord(id="name", owner_id="u", namespace="facts", title="Name", content="Rishu", importance=5))
    facts.append(MemoryRecord(id="car", owner_id="u", namespace="facts", title="Car", content="Blue Swift", importance=0))
    chosen = {f.id for f in select_facts(facts, "what colour is my car?", limit=12)}
    assert len(chosen) == 12 and {"name", "car"} <= chosen


@pytest.mark.anyio
async def test_prompt_lists_devices_and_actions_route_by_id_or_name():
    llm = FakeLLM([json.dumps({"reply": "ok", "remember": [], "actions": [
        {"device": "Laptop", "capability": "set_volume", "args": {"level": 30}},
        {"capability": "flashlight", "args": {"on": True}},
        {"device": "laptop", "capability": "set_volume", "args": {"level": 300}},
        {"device": "tv", "capability": "set_volume", "args": {"level": 3}},
        {"device": "laptop", "capability": "flashlight", "args": {"on": True}},
    ]})])
    laptop = DeviceInfo("laptop", "Laptop", "windows", parse_capabilities(["set_volume"], "windows"))
    assistant = IraAssistant(llm, manager())
    result = await assistant.handle("turn laptop volume to 30 and torch on", "u", "phone", ["flashlight"],
                                    devices=[laptop], platform="android")
    assert result.actions == [
        {"device": "laptop", "capability": "set_volume", "args": {"level": 30}},
        {"device": "phone", "capability": "flashlight", "args": {"on": True}},
    ]
    system = llm.systems[0][0]
    assert "'phone'" in system and '"laptop"' in system and '"level": "int 0..100"' in system


@pytest.mark.anyio
async def test_unparseable_json_is_not_spoken():
    assistant = IraAssistant(FakeLLM(['{"reply": "half']), manager())
    assert "confused" in (await assistant.handle("hi", "u", "pc", [])).reply
