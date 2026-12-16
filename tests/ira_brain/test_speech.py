import pytest
from fastapi.testclient import TestClient

from ira_os import speech
from ira_os.app import create_app
from ira_os.assistant import IraAssistant
from ira_os.devices import DeviceRegistry
from .test_assistant import FakeLLM, manager

ADMIN = {"Authorization": "Bearer 0123456789abcdef"}


@pytest.fixture
def client(tmp_path):
    app = create_app(IraAssistant(FakeLLM([]), manager()), token="0123456789abcdef",
                     registry=DeviceRegistry(tmp_path / "ira.db"))
    return TestClient(app)


def test_speak_returns_ira_voice_as_mp3(client, monkeypatch):
    said = []

    async def fake(text, timeout=20.0):
        said.append(text)
        return b"ID3-mp3-bytes"

    monkeypatch.setattr(speech, "synthesize", fake)
    response = client.post("/v1/speak", json={"text": "Reminder: call mum"}, headers=ADMIN)
    assert response.status_code == 200 and response.headers["content-type"] == "audio/mpeg"
    assert response.content == b"ID3-mp3-bytes" and said == ["Reminder: call mum"]


def test_speak_needs_a_token(client):
    assert client.post("/v1/speak", json={"text": "hi"}).status_code == 401


def test_without_the_voice_the_device_is_told_to_use_its_own(client, monkeypatch):
    async def broken(text, timeout=20.0):
        raise speech.SpeechUnavailable("The voice service failed")

    monkeypatch.setattr(speech, "synthesize", broken)
    response = client.post("/v1/speak", json={"text": "hi"}, headers=ADMIN)
    assert response.status_code == 503


def test_too_long_text_is_refused(client):
    assert client.post("/v1/speak", json={"text": "x" * 1001}, headers=ADMIN).status_code == 422


def test_the_voice_follows_the_language(monkeypatch):
    monkeypatch.delenv("IRA_VOICE", raising=False)
    assert speech.voice_for("Hello") == "en-IN-NeerjaExpressiveNeural"
    assert speech.voice_for("नमस्ते") == "hi-IN-SwaraNeural"


def test_shared_locations_are_checked_and_rounded():
    from ira_os.app import parse_location
    assert parse_location({"lat": 31.224567, "lon": 75.771234}) == (31.22, 75.77)
    for bad in (None, "31,75", {"lat": 91, "lon": 0}, {"lat": True, "lon": 1}, {"lat": "31", "lon": 75}, {"lat": 1}):
        assert parse_location(bad) is None
