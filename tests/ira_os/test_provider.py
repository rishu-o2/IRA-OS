import json
import pytest
from ira_os.llm import GeminiProvider, LLMError


@pytest.mark.anyio
async def test_gemini_request_shape_and_json_mode():
    captured = {}
    def fake(url, headers, body):
        captured.update(url=url, headers=headers, body=json.loads(body))
        return json.dumps({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}).encode()
    result = await GeminiProvider(api_key="secret", transport=fake).generate("system", [{"role": "user", "content": "hi"}], json_mode=True)
    assert result == "ok"
    assert captured["url"].endswith("gemini-3.1-flash-lite:generateContent")
    assert captured["headers"]["x-goog-api-key"] == "secret"
    assert "secret" not in captured["url"]
    assert captured["body"]["system_instruction"]["parts"][0]["text"] == "system"
    assert captured["body"]["generationConfig"]["responseMimeType"] == "application/json"


@pytest.mark.anyio
async def test_gemini_bad_response_raises():
    with pytest.raises(LLMError):
        await GeminiProvider(api_key="secret", transport=lambda *_: b"{}").generate("s", [])
