import json
import pytest
from fastapi.testclient import TestClient
from ira_os.assistant import IraAssistant
from ira_os.app import create_app
from .test_assistant import manager


class FakeLLM:
    async def generate(self, system, messages, *, json_mode=False):
        return json.dumps({"reply":"hello", "remember":[], "actions":[]})


@pytest.fixture
def client():
    return TestClient(create_app(IraAssistant(FakeLLM(), manager()), token="0123456789abcdef"))


def test_http_auth_and_chat(client):
    payload = {"text":"hi", "device_id":"pc", "capabilities":[]}
    assert client.get("/health").status_code == 200
    assert client.post("/v1/chat", json=payload).status_code == 401
    assert client.post("/v1/chat", json=payload, headers={"Authorization":"Bearer wrong"}).status_code == 401
    response = client.post("/v1/chat", json=payload, headers={"Authorization":"Bearer 0123456789abcdef"})
    assert response.status_code == 200 and response.json()["reply"] == "hello"


def test_websocket_auth_and_round_trip(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/v1/device"):
            pass
    with client.websocket_connect("/v1/device", headers={"Authorization":"Bearer 0123456789abcdef"}) as websocket:
        websocket.send_json({"text":"hi", "device_id":"pc", "capabilities":[]})
        assert websocket.receive_json()["reply"] == "hello"


def test_too_many_capabilities_is_rejected(client):
    payload = {"text": "hi", "device_id": "pc", "capabilities": [f"c{i}" for i in range(101)]}
    response = client.post("/v1/chat", json=payload, headers={"Authorization": "Bearer 0123456789abcdef"})
    assert response.status_code == 422
