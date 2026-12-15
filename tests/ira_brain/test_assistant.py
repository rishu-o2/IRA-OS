import json
import pytest
from core.memory.indexes import MemoryIndex
from core.memory.models import MemoryRecord
from core.memory.search import SearchEngine
from core.memory.retention import NeverForget, RetentionManager
from core.memory.manager import MemoryManager
from core.memory.store import MemoryStore
from core.logging import LoggerFactory, NullSink
from ira_os.assistant import IraAssistant


class FakeLLM:
    def __init__(self, responses): self.responses = iter(responses); self.systems = []
    async def generate(self, system, messages, *, json_mode=False):
        self.systems.append((system, messages))
        value = next(self.responses)
        if isinstance(value, Exception): raise value
        return value


def manager():
    index = MemoryIndex()
    return MemoryManager(MemoryStore(index), SearchEngine(index), RetentionManager(NeverForget()), LoggerFactory(sinks=[NullSink()]).get("test"))


@pytest.mark.anyio
async def test_remembers_reuses_updates_and_filters_actions():
    memory = manager()
    llm = FakeLLM([json.dumps({"reply":"Got it", "remember":[{"title":"Name", "content":"Rishu", "importance":4}], "actions":[
        {"device":"pc", "capability":"invented", "args":{}}, {"device":"pc", "capability":"send_sms", "args":{"to":"1"}}]}),
        json.dumps({"reply":"Your name is Rishu", "remember":[{"title":"name", "content":"Rishu K", "importance":6}], "actions":[]})])
    assistant = IraAssistant(llm, memory)
    first = await assistant.handle("remember my name", "u", "pc", ["send_sms"])
    second = await assistant.handle("what is my name?", "u", "pc", ["send_sms"])
    assert first.actions == [{"device":"pc", "capability":"send_sms", "args":{"to":"1"}, "requires_confirmation":True}]
    assert second.reply == "Your name is Rishu"
    records = await memory.list(namespace="facts", owner_id="u")
    assert len(records) == 1 and records[0].content == "Rishu K" and records[0].importance == 5  # importance is clamped to 0..5
    assert "STORED DATA" in llm.systems[1][0]


@pytest.mark.anyio
async def test_malformed_and_provider_error_fallbacks():
    assistant = IraAssistant(FakeLLM(["plain words", RuntimeError("offline")]), manager())
    assert (await assistant.handle("hi", "u", "pc", [])).reply == "plain words"
    assert "couldn't reach" in (await assistant.handle("hi", "u", "pc", [])).reply


def test_the_brain_is_told_the_owners_local_date_and_time():
    from datetime import datetime, timedelta, timezone

    from ira_os.assistant import IraAssistant

    now = datetime(2026, 12, 16, 9, 5, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    prompt = IraAssistant._system_prompt("phone", {}, [], now=now)
    assert "current local date and time is Wednesday, 16 December 2026, 09:05:00 (UTC+05:30)" in prompt
