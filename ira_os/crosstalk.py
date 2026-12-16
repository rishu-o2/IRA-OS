"""Keeps IRA's devices from answering each other.

The laptop and the phone both listen for "IRA". When one of them speaks a reply, the other can
hear it (during its follow-up window no wake word is needed) and send IRA's own words back as a
request; and one "IRA, ..." heard by both devices arrives twice. Both make IRA talk to itself.

``Crosstalk.check`` says why a request should be dropped silently, or None to answer it.
"""
from __future__ import annotations

import re
import time
from collections import deque
from difflib import SequenceMatcher

ECHO_SECONDS = 30.0       # IRA's replies this recent can come back as "requests"
DUPLICATE_SECONDS = 5.0   # the same request from two devices within this window is one request


_CONTRACTIONS = {"'s": " is", "'re": " are", "'m": " am", "n't": " not", "'ll": " will", "'ve": " have", "'d": " would"}


def _words(text: str) -> list[str]:
    """Lower-case words with contractions spelled out, so "what's" and "what is" match."""
    text = text.lower().replace("\u2019", "'")
    for short, long in _CONTRACTIONS.items():
        text = text.replace(short, long)
    return re.findall(r"[a-z0-9]+", text)


def _similar(a: list[str], b: list[str]) -> float:
    return SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


class Crosstalk:
    def __init__(self, clock=time.monotonic) -> None:
        self.clock = clock
        self.replies: deque[tuple[float, list[str]]] = deque(maxlen=20)
        self.requests: deque[tuple[float, str, list[str]]] = deque(maxlen=20)

    def check(self, text: str, device_id: str) -> str | None:
        now = self.clock()
        words = _words(text)
        reason = None
        if len(words) >= 3:
            for at, reply in self.replies:
                if now - at > ECHO_SECONDS:
                    continue
                joined = " ".join(reply)
                # IRA's own words: the whole request is (part of) a recent reply
                if " ".join(words) in joined or _similar(words, reply[:len(words) + 4]) > 0.75 \
                        or any(_similar(words, reply[i:i + len(words)]) > 0.8 for i in range(0, max(1, len(reply) - len(words) + 1))):
                    reason = "IRA's own reply heard by a device"
                    break
        if reason is None:
            for at, other, earlier in self.requests:
                if other != device_id and now - at <= DUPLICATE_SECONDS and _similar(words, earlier) > 0.8:
                    reason = "the same request from another device"
                    break
        if reason is None:
            self.requests.append((now, device_id, words))
        return reason

    def replied(self, reply: str) -> None:
        if reply.strip():
            self.replies.append((self.clock(), _words(reply)))
