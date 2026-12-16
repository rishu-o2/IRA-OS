import json

import pytest

from ira_os.assistant import IraAssistant
from ira_os.llm import FallbackProvider, LLMError, OllamaProvider
from .test_assistant import FakeLLM, manager


class Broken:
    def __init__(self):
        self.calls = 0

    async def generate(self, system, messages, *, json_mode=False):
        self.calls += 1
        raise LLMError("quota exceeded")


@pytest.mark.anyio
async def test_gemini_answers_when_it_can():
    main, local = FakeLLM(['{"reply": "from gemini"}']), FakeLLM(['{"reply": "from ollama"}'])
    llm = FallbackProvider(main, local)
    assert await llm.generate("s", [], json_mode=True) == '{"reply": "from gemini"}'
    assert not llm.used_fallback and local.systems == []


@pytest.mark.anyio
async def test_the_local_model_answers_when_gemini_fails():
    llm = FallbackProvider(Broken(), FakeLLM(['{"reply": "from ollama"}']))
    assert await llm.generate("s", [], json_mode=True) == '{"reply": "from ollama"}'
    assert llm.used_fallback


@pytest.mark.anyio
async def test_when_both_fail_the_gemini_error_is_reported():
    with pytest.raises(LLMError, match="quota exceeded"):
        await FallbackProvider(Broken(), Broken()).generate("s", [])


@pytest.mark.anyio
async def test_ollama_request_and_answer():
    seen = {}

    def transport(url, headers, body):
        seen.update(url=url, body=json.loads(body))
        return json.dumps({"message": {"content": '{"reply": "Tokyo."}'}}).encode()

    provider = OllamaProvider(model="tiny", host="http://127.0.0.1:11434", transport=transport)
    answer = await provider.generate("be IRA", [{"role": "user", "content": "capital of Japan?"},
                                                {"role": "assistant", "content": "Tokyo"}], json_mode=True)
    assert answer == '{"reply": "Tokyo."}'
    assert seen["url"] == "http://127.0.0.1:11434/api/chat" and seen["body"]["format"] == "json"
    assert [m["role"] for m in seen["body"]["messages"]] == ["system", "user", "assistant"]


@pytest.mark.anyio
async def test_a_remote_ollama_is_refused():
    with pytest.raises(LLMError, match="only uses a model on this machine"):
        await OllamaProvider(host="http://203.0.113.9:11434", transport=lambda *a: b"{}").generate("s", [])


@pytest.mark.anyio
async def test_ollama_being_off_is_an_llm_error():
    def refused(*args):
        raise ConnectionRefusedError()
    with pytest.raises(LLMError, match="not available"):
        await OllamaProvider(transport=refused).generate("s", [])


@pytest.mark.anyio
async def test_offline_answers_do_not_change_memory():
    memory = manager()
    answer = json.dumps({"reply": "Okay.", "remember": [{"title": "Open Notepad", "content": "junk", "importance": 5}]})
    assistant = IraAssistant(FallbackProvider(Broken(), FakeLLM([answer])), memory)
    reply = await assistant.handle("open notepad", "owner", "windows-laptop", [])
    assert reply.reply == "Okay." and reply.remembered == []
    assert await memory.list(namespace="facts", owner_id="owner") == []
