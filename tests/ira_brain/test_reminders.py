import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from ira_os.assistant import IraAssistant
from ira_os.reminders import MAX_LATE, Reminders, deliver_due, parse_local, pick_speaker
from .test_assistant import FakeLLM, manager

UTC = timezone.utc


def device(id, platform, caps=("announce",)):
    return SimpleNamespace(id=id, platform=platform, capabilities={c: None for c in caps})


class Dispatcher:
    def __init__(self, status="done"):
        self.sent, self.status = [], status

    async def __call__(self, action):
        self.sent.append(action)
        return {"status": self.status}


def test_local_times_are_read_in_the_owners_zone():
    now = datetime(2026, 12, 16, 9, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    due = parse_local("2026-12-16T18:00", now)
    assert due.astimezone(UTC) == datetime(2026, 12, 16, 12, 30, tzinfo=UTC)
    assert parse_local("tomorrow at six", now) is None and parse_local(None, now) is None


def test_the_laptop_is_preferred_for_speaking():
    phone, laptop, other = device("phone", "android"), device("laptop", "windows"), device("tv", "x", caps=())
    assert pick_speaker([phone, other, laptop]) is laptop
    assert pick_speaker([other]) is None


@pytest.mark.anyio
async def test_add_list_cancel():
    reminders = Reminders(manager())
    now = datetime.now(UTC)
    late = await reminders.add("owner", "call mum", now + timedelta(hours=2))
    soon = await reminders.add("owner", "drink water", now + timedelta(minutes=5))
    assert [r.content for r in await reminders.upcoming("owner")] == ["drink water", "call mum"]
    assert await reminders.cancel("owner", late.id) and not await reminders.cancel("owner", late.id)
    assert [r.id for r in await reminders.upcoming("owner")] == [soon.id]
    assert await reminders.due(now) == []


@pytest.mark.anyio
async def test_a_due_reminder_is_said_once_on_the_laptop():
    reminders = Reminders(manager())
    now = datetime.now(UTC)
    await reminders.add("owner", "call mum", now - timedelta(seconds=10))
    send = Dispatcher()
    devices = lambda: [device("phone", "android"), device("windows-laptop", "windows")]
    assert await deliver_due(reminders, devices, send, now) == 1
    assert send.sent == [{"device": "windows-laptop", "capability": "announce", "args": {"text": "Reminder: call mum"}}]
    assert await deliver_due(reminders, devices, send, now) == 0 and len(send.sent) == 1
    assert await reminders.upcoming("owner") == []


@pytest.mark.anyio
async def test_reminders_wait_for_a_device_and_say_they_were_missed():
    reminders = Reminders(manager())
    now = datetime.now(UTC)
    await reminders.add("owner", "call mum", now - timedelta(hours=1))
    send = Dispatcher()
    assert await deliver_due(reminders, lambda: [], send, now) == 0 and send.sent == []
    assert len(await reminders.upcoming("owner")) == 1  # still waiting
    assert await deliver_due(reminders, lambda: [device("laptop", "windows")], send, now) == 1
    assert send.sent[0]["args"]["text"].startswith("You missed a reminder at ")


@pytest.mark.anyio
async def test_a_failed_delivery_is_retried_and_old_ones_are_dropped():
    reminders = Reminders(manager())
    now = datetime.now(UTC)
    await reminders.add("owner", "retry me", now - timedelta(seconds=5))
    await reminders.add("owner", "too old", now - MAX_LATE - timedelta(minutes=1))
    failing = Dispatcher(status="timeout")
    assert await deliver_due(reminders, lambda: [device("laptop", "windows")], failing, now) == 0
    assert [r.content for r in await reminders.upcoming("owner")] == ["retry me"]  # "too old" was dropped


@pytest.mark.anyio
async def test_the_model_sets_and_cancels_reminders():
    in_an_hour = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    memory = manager()
    llm = FakeLLM([json.dumps({"reply": "I'll remind you.", "reminders": [{"text": "call mum", "at": in_an_hour}]}),
                   "PLACEHOLDER"])
    assistant = IraAssistant(llm, memory)
    reply = await assistant.handle("remind me in an hour to call mum", "owner", "phone", [])
    assert reply.reply == "I'll remind you."
    [saved] = await Reminders(memory).upcoming("owner")
    assert saved.content == "call mum"
    assert "Reminders: when the owner asks" in llm.systems[0][0]

    llm.responses = iter([json.dumps({"reply": "Cancelled.", "cancel_reminders": [saved.id]})])
    await assistant.handle("cancel my reminder", "owner", "phone", [])
    assert saved.id in llm.systems[1][0] and "call mum" in llm.systems[1][0]  # it was shown the reminder
    assert await Reminders(memory).upcoming("owner") == []


@pytest.mark.anyio
async def test_a_reminder_in_the_past_is_refused():
    memory = manager()
    llm = FakeLLM([json.dumps({"reply": "Done.", "reminders": [{"text": "x", "at": "2000-01-01T10:00"}]})])
    reply = await IraAssistant(llm, memory).handle("remind me", "owner", "phone", [])
    assert "already passed" in reply.reply and await Reminders(memory).upcoming("owner") == []
