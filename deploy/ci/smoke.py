"""Smoke test against a running brain container: health, a device session, and the backup download."""
import asyncio
import json
import os
import sys
import urllib.request

import websockets

BASE = os.environ.get("IRA_URL", "http://127.0.0.1:8765")
TOKEN = os.environ["IRA_TOKEN"]


def get(path: str, auth: bool = True) -> bytes:
    request = urllib.request.Request(BASE + path, headers={"Authorization": f"Bearer {TOKEN}"} if auth else {})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.read()


async def device_session() -> None:
    url = BASE.replace("http", "ws", 1) + "/v1/device"
    async with websockets.connect(url, additional_headers={"Authorization": f"Bearer {TOKEN}"}) as ws:
        await ws.send(json.dumps({"type": "hello", "device_id": "ci-laptop", "name": "CI laptop", "platform": "windows",
                                  "capabilities": ["mute"]}))
        welcome = json.loads(await ws.recv())
        assert welcome["type"] == "welcome", welcome
        await ws.send(json.dumps({"type": "request", "id": "r1", "text": "hello"}))
        reply = json.loads(await asyncio.wait_for(ws.recv(), 30))
        # No Gemini key in CI, so the brain answers with its "couldn't reach" message.
        assert reply["type"] == "reply" and reply["id"] == "r1" and reply["reply"], reply


def main() -> int:
    assert json.loads(get("/health", auth=False)) == {"status": "ok"}
    asyncio.run(device_session())
    backup = get("/v1/backup/latest")
    assert backup.startswith(b"SQLite format 3"), backup[:32]
    with open(sys.argv[1] if len(sys.argv) > 1 else "downloaded.db", "wb") as handle:
        handle.write(backup)
    print("smoke test passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
