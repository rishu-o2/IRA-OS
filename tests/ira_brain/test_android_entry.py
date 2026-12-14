"""The entry points the IRA Brain Android app calls through Chaquopy."""
import asyncio
import json
import socket
import threading
import time
import urllib.request

import pytest

from ira_os import android

KEYS = ["IRA_TOKEN", "GEMINI_API_KEY", "IRA_DB", "IRA_BACKUP_DIR", "IRA_BACKUP_KEEP", "IRA_SYNC_PEER"]
TOKEN = "android-admin-token-123456"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for key in KEYS:  # android._configure writes these; let monkeypatch put them back afterwards
        monkeypatch.setenv(key, "")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    return json.dumps({"files_dir": str(tmp_path / "files"), "token": TOKEN, "gemini_key": "",
                       "host": "127.0.0.1", "port": port, "backup_keep": 3})


def wait_until(check, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_run_serves_http_and_websockets_until_stopped(settings):
    port = json.loads(settings)["port"]
    errors = []
    thread = threading.Thread(target=lambda: _run(settings, errors), daemon=True)
    thread.start()
    try:
        assert wait_until(android.is_running), errors
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as response:
            assert json.loads(response.read()) == {"status": "ok"}
        websockets = pytest.importorskip("websockets")

        async def session():
            async with websockets.connect(f"ws://127.0.0.1:{port}/v1/device",
                                          additional_headers={"Authorization": f"Bearer {TOKEN}"}) as ws:
                await ws.send(json.dumps({"type": "hello", "device_id": "laptop", "name": "Laptop",
                                          "platform": "windows", "capabilities": ["mute"]}))
                assert json.loads(await ws.recv())["type"] == "welcome"
                await ws.send(json.dumps({"type": "request", "id": "r1", "text": "hello"}))
                reply = json.loads(await asyncio.wait_for(ws.recv(), 20))
                assert reply["type"] == "reply" and reply["reply"]

        asyncio.run(session())
    finally:
        android.stop()
        thread.join(15)
    assert not thread.is_alive() and not android.is_running() and errors == []
    assert "Starting the brain" in android.log_tail(settings)


def _run(settings, errors):
    try:
        android.run(settings)
    except Exception as exc:  # surfaced through the errors list
        errors.append(exc)


def test_run_reports_an_address_it_cannot_use(settings):
    bad = json.loads(settings)
    bad["host"] = "203.0.113.7"  # not an address of this machine
    with pytest.raises(RuntimeError, match="could not listen"):
        android.run(json.dumps(bad))


def test_pair_list_revoke_export_restore(settings, tmp_path):
    device_id, token = json.loads(android.pair(settings, "Phone", "phone"))
    assert device_id == "phone" and len(token) > 30
    assert json.loads(android.devices(settings)) == [{"id": "phone", "name": "Phone", "revoked": False}]
    copy = tmp_path / "export.db"
    android.export(settings, str(copy))
    assert android.revoke(settings, "phone") is True
    assert json.loads(android.devices(settings))[0]["revoked"] is True
    message = android.restore(settings, str(copy))
    assert message.startswith("Memory restored.")
    assert json.loads(android.devices(settings))[0]["revoked"] is False
