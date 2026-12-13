import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from ira_os.app import create_app
from ira_os.assistant import IraAssistant
from ira_os.backup import backup_database
from ira_os.devices import DeviceRegistry
from ira_os.hub import DeviceHub
from .test_assistant import manager

ADMIN = {"Authorization": "Bearer 0123456789abcdef"}


class ScriptedLLM:
    def __init__(self, *actions_per_call):
        self.calls = iter(actions_per_call)
        self.systems = []

    async def generate(self, system, messages, *, json_mode=False):
        self.systems.append(system)
        return json.dumps({"reply": "On it.", "remember": [], "actions": next(self.calls)})


def make_client(llm, tmp_path, timeout=5.0):
    registry = DeviceRegistry(tmp_path / "ira.db")
    app = create_app(IraAssistant(llm, manager()), token="0123456789abcdef", registry=registry,
                     hub=DeviceHub(action_timeout=timeout))
    return TestClient(app), registry


def hello(ws, device_id, platform, capabilities, name=None):
    ws.send_json({"type": "hello", "device_id": device_id, "name": name or device_id, "platform": platform,
                  "capabilities": capabilities})
    frame = ws.receive_json()
    assert frame["type"] == "welcome"
    return frame


def test_phone_controls_laptop(tmp_path):
    llm = ScriptedLLM([{"device": "laptop", "capability": "set_volume", "args": {"level": 20}}])
    client, _ = make_client(llm, tmp_path)
    with client.websocket_connect("/v1/device", headers=ADMIN) as laptop, \
            client.websocket_connect("/v1/device", headers=ADMIN) as phone:
        hello(laptop, "laptop", "windows", ["set_volume"], "Laptop")
        welcome = hello(phone, "phone", "android", ["flashlight"])
        assert {d["id"] for d in welcome["devices"]} == {"laptop", "phone"}
        phone.send_json({"type": "request", "id": "r1", "text": "set laptop volume to 20"})
        action = laptop.receive_json()
        assert action["type"] == "action" and action["capability"] == "set_volume" and action["args"] == {"level": 20}
        assert action["from_device"] == "phone"
        laptop.send_json({"type": "action_result", "id": action["id"], "ok": True, "message": "Volume set."})
        reply = phone.receive_json()
        assert reply["type"] == "reply" and reply["id"] == "r1" and reply["actions"] == []
        assert reply["dispatched"] == [{"device": "laptop", "capability": "set_volume", "status": "done", "message": "Volume set."}]
    assert '"laptop"' in llm.systems[0] and "set_volume" in llm.systems[0]


def test_offline_target_is_reported(tmp_path):
    llm = ScriptedLLM([{"device": "laptop", "capability": "set_volume", "args": {"level": 20}}])
    client, _ = make_client(llm, tmp_path)
    with client.websocket_connect("/v1/device", headers=ADMIN) as phone:
        hello(phone, "phone", "android", ["flashlight"])
        phone.send_json({"type": "request", "id": "r1", "text": "set laptop volume"})
        reply = phone.receive_json()
    # The laptop is not connected, so the model was never told about it and the action is dropped.
    assert reply["dispatched"] == [] and reply["actions"] == []
    assert '"laptop"' not in llm.systems[0]


def test_sensitive_remote_action_needs_confirmation_from_asking_device(tmp_path):
    llm = ScriptedLLM([{"device": "laptop", "capability": "shutdown", "args": {}}])
    client, _ = make_client(llm, tmp_path)
    caps = [{"name": "shutdown", "args": {}}]
    with client.websocket_connect("/v1/device", headers=ADMIN) as laptop, \
            client.websocket_connect("/v1/device", headers=ADMIN) as phone:
        hello(laptop, "laptop", "windows", caps)
        hello(phone, "phone", "android", [])
        phone.send_json({"type": "request", "id": "r1", "text": "shut down my laptop"})
        reply = phone.receive_json()
        assert reply["dispatched"] == [] and len(reply["confirmations"]) == 1
        confirmation = reply["confirmations"][0]
        assert confirmation["device"] == "laptop" and confirmation["capability"] == "shutdown"
        laptop.send_json({"type": "confirm", "id": confirmation["id"], "approve": True})
        assert laptop.receive_json()["status"] == "expired"  # only the asking device may confirm
        phone.send_json({"type": "confirm", "id": confirmation["id"], "approve": True})
        action = laptop.receive_json()
        assert action["capability"] == "shutdown" and action["confirmed"] is True
        laptop.send_json({"type": "action_result", "id": action["id"], "ok": True, "message": "Shutting down."})
        result = phone.receive_json()
        assert result["type"] == "confirm_result" and result["status"] == "done"
        phone.send_json({"type": "confirm", "id": confirmation["id"], "approve": True})
        assert phone.receive_json()["status"] == "expired"


def test_target_that_never_answers_times_out(tmp_path):
    llm = ScriptedLLM([{"device": "laptop", "capability": "mute", "args": {}}])
    client, _ = make_client(llm, tmp_path, timeout=0.2)
    with client.websocket_connect("/v1/device", headers=ADMIN) as laptop, \
            client.websocket_connect("/v1/device", headers=ADMIN) as phone:
        hello(laptop, "laptop", "windows", ["mute"])
        hello(phone, "phone", "android", [])
        phone.send_json({"type": "request", "id": "r1", "text": "mute laptop"})
        assert laptop.receive_json()["type"] == "action"
        reply = phone.receive_json()
    assert reply["dispatched"][0]["status"] == "timeout"
    assert "did not answer" in reply["reply"]


def test_paired_token_fixes_device_id_and_revocation(tmp_path):
    llm = ScriptedLLM([{"capability": "flashlight", "args": {"on": True}}], [])
    client, registry = make_client(llm, tmp_path)
    device_id, token = registry.pair("Phone")
    headers = {"Authorization": f"Bearer {token}"}
    body = {"text": "torch on", "device_id": "android-1234", "capabilities": ["flashlight"], "platform": "android"}
    reply = client.post("/v1/chat", json=body, headers=headers).json()
    # Internally the brain uses the paired id; the old agent gets back the id it sent.
    assert reply["actions"] == [{"device": "android-1234", "capability": "flashlight", "args": {"on": True}}]
    assert "'phone'" in llm.systems[0]
    with client.websocket_connect("/v1/device", headers=headers) as ws:
        assert hello(ws, "pretend-laptop", "android", [])["device_id"] == "phone"
    listed = client.get("/v1/devices", headers=headers).json()
    assert listed["paired"] == [{"id": "phone", "name": "Phone", "online": False}]
    registry.revoke(device_id)
    assert client.post("/v1/chat", json=body, headers=headers).status_code == 401


def test_bad_frames_do_not_drop_the_connection(tmp_path):
    client, _ = make_client(ScriptedLLM([]), tmp_path)
    with client.websocket_connect("/v1/device", headers=ADMIN) as ws:
        ws.send_text("not json")
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "request", "id": "x", "text": "hi"})
        assert ws.receive_json()["error"] == "Send hello first"
        ws.send_json({"text": "hi", "device_id": "pc", "capabilities": []})
        assert ws.receive_json()["reply"] == "On it."


def test_backup_copies_and_prunes(tmp_path):
    db = tmp_path / "ira.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    for _ in range(4):
        last = backup_database(db, tmp_path / "backups", keep=2)
    copies = list((tmp_path / "backups").glob("ira-*.db"))
    assert len(copies) == 2 and last in copies
    assert sqlite3.connect(last).execute("SELECT x FROM t").fetchone() == (1,)
