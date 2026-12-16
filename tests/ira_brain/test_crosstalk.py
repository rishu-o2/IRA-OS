import asyncio
import time

import pytest

from ira_os.crosstalk import Crosstalk
from ira_os.llm.provider import GeminiProvider


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_iras_own_reply_heard_by_a_device_is_ignored():
    clock = Clock()
    c = Crosstalk(clock)
    c.replied("I've opened WhatsApp with the message 'ping' for Sonia, Rishu. You can tap send when you're ready.")
    clock.now += 10
    assert c.check("you can tap send when you're ready", "rishu-phone")
    assert c.check("mission to perform the final stop to send you just need to press", "rishu-phone") is None
    clock.now += 60
    assert c.check("you can tap send when you're ready", "rishu-phone") is None  # long ago: a real request


def test_the_same_question_from_two_devices_is_answered_once():
    clock = Clock()
    c = Crosstalk(clock)
    assert c.check("what's the time", "windows-laptop") is None
    clock.now += 1.5
    assert c.check("what is the time", "rishu-phone")
    assert c.check("what's the time", "windows-laptop") is None  # the same device asking again is fine
    clock.now += 10
    assert c.check("what is the time", "rishu-phone") is None


def test_short_or_new_requests_pass():
    c = Crosstalk(Clock())
    c.replied("Yes?")
    assert c.check("yes", "rishu-phone") is None
    assert c.check("open youtube", "rishu-phone") is None


def _transport(delays):
    calls = []

    def send(url, headers, body):
        calls.append(time.monotonic())
        delay, text = delays[len(calls) - 1]
        time.sleep(delay)
        if text is None:
            raise OSError("boom")
        return ('{"candidates":[{"content":{"parts":[{"text":"%s"}]}}]}' % text).encode()
    return send, calls


def test_a_slow_gemini_answer_is_raced_by_a_second_try():
    send, calls = _transport([(1.0, "slow"), (0.01, "fast")])
    gemini = GeminiProvider(api_key="k", transport=send)
    gemini.hedge_after = 0.05

    async def timed():
        started = time.monotonic()
        answer = await gemini.generate("s", [{"role": "user", "content": "hi"}])
        return answer, time.monotonic() - started  # the slow try finishes in the background, unwaited

    answer, took = asyncio.run(timed())
    assert answer == "fast" and took < 0.8 and len(calls) == 2


def test_a_failed_gemini_answer_is_retried_once_before_giving_up():
    send, calls = _transport([(0.0, None), (0.0, "second")])
    gemini = GeminiProvider(api_key="k", transport=send)
    assert asyncio.run(gemini.generate("s", [{"role": "user", "content": "hi"}])) == "second"
    send, calls = _transport([(0.0, None), (0.0, None)])
    with pytest.raises(Exception):
        asyncio.run(GeminiProvider(api_key="k", transport=send).generate("s", [{"role": "user", "content": "hi"}]))
    assert len(calls) == 2


def test_a_fast_answer_needs_one_call():
    send, calls = _transport([(0.0, "quick")])
    assert asyncio.run(GeminiProvider(api_key="k", transport=send).generate("s", [])) == "quick"
    assert len(calls) == 1


def test_sending_a_whatsapp_message_always_needs_the_owners_yes():
    from ira_os.assistant import SENSITIVE
    assert {"send_whatsapp", "send_sms", "send_email"} <= SENSITIVE
