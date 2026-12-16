"""Hide secrets before they reach Gemini, the conversation history or memory.

Ported from OpenUltron's data-leak guard (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron).
Hides API keys and tokens, private keys, card numbers (Luhn-checked), one-time and verification
codes, "password: ..." style values, and the exact values of this machine's own secret
environment variables (GEMINI_API_KEY, IRA_TOKEN, ...). It is pattern-based, so an unusual
secret format can slip through.
"""
from __future__ import annotations

import os
import re

HIDDEN = "[hidden]"

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
    re.compile(r"\b(?:sk|rk|pk)-[A-Za-z0-9_-]{16,}"),         # OpenAI / OpenRouter / Stripe style
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                       # AWS
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),                  # Google, Gemini
    re.compile(r"\bxox[abpr]-[A-Za-z0-9-]{10,}"),              # Slack
    re.compile(r"\b\d{8,10}:AA[A-Za-z0-9_-]{30,}"),            # Telegram bot token
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWT
]
# "password: hunter2", "PIN is 4821", "api key = abc..."
_LABELLED = re.compile(
    r"(?i)\b(password|passcode|passwd|pwd|pin|cvv|cvc|secret|api[ _-]?key|access[ _-]?token|auth[ _-]?token)"
    r"(\s*(?:is|:|=|-)\s*)(\S+)")
# "Your OTP is 482913", "verification code: 5521"
_OTP = re.compile(
    r"(?i)\b(otp|one[- ]time|verification|security|login|sign[- ]?in|auth\w*|confirmation)\b"
    r"([^.\n\d]{0,40}?)\b(\d{4,8})\b")
_CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
_SECRET_ENV = ("KEY", "TOKEN", "PASSWORD", "SECRET")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total, alt = total + d, not alt
    return total % 10 == 0


def _env_secrets() -> list[str]:
    values = {v for k, v in os.environ.items() if any(w in k.upper() for w in _SECRET_ENV) and len(v.strip()) >= 8}
    return sorted(values, key=len, reverse=True)


def redact(text: str) -> str:
    if not text:
        return text
    for value in _env_secrets():
        text = text.replace(value, HIDDEN)
    for pattern in _PATTERNS:
        text = pattern.sub(HIDDEN, text)
    text = _LABELLED.sub(lambda m: f"{m.group(1)}{m.group(2)}{HIDDEN}", text)
    text = _OTP.sub(lambda m: f"{m.group(1)}{m.group(2)}{HIDDEN}", text)

    def card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return HIDDEN if 13 <= len(digits) <= 19 and _luhn(digits) else match.group(0)

    return _CARD.sub(card, text)


def looks_secret(text: str) -> bool:
    return redact(text) != text
