"""IRA's voice for devices that can't make it themselves (the phone).

The laptop speaks with a Microsoft Edge neural voice through the edge-tts package. The Android
app can't use that package, and the service's access token is a moving target, so the brain makes
the audio and the device just plays it: ``POST /v1/speak`` returns an MP3 of the text in IRA's
voice. The voice is the same on every device and is updated in one place.

Settings: ``IRA_VOICE`` (default ``en-IN-NeerjaExpressiveNeural``, the owner's pick) and
``IRA_HINDI_VOICE`` (used for text in Devanagari, default ``hi-IN-SwaraNeural``). The text goes to
Microsoft's speech service to be turned into audio, as it does on the laptop.

edge-tts is optional: without it (the IRA Brain Android app can't bundle it) ``available()`` is
False, the route answers 503, and the device falls back to its own voice.
"""
from __future__ import annotations

import asyncio
import os
import re

MAX_TEXT = 1000
_DEVANAGARI = re.compile("[ऀ-ॿ]")


class SpeechUnavailable(RuntimeError):
    pass


def available() -> bool:
    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return False
    return True


def voice_for(text: str) -> str:
    if _DEVANAGARI.search(text):
        return os.getenv("IRA_HINDI_VOICE", "hi-IN-SwaraNeural")
    return os.getenv("IRA_VOICE", "en-IN-NeerjaExpressiveNeural")


async def synthesize(text: str, timeout: float = 20.0) -> bytes:
    """``text`` in IRA's voice as MP3 bytes. Raises SpeechUnavailable when it can't."""
    text = " ".join(text.split())[:MAX_TEXT]
    if not text:
        raise SpeechUnavailable("Nothing to say")
    try:
        import edge_tts
    except ImportError as exc:
        raise SpeechUnavailable("The voice package isn't installed on this brain") from exc

    async def grab() -> bytes:
        audio = bytearray()
        async for chunk in edge_tts.Communicate(text, voice_for(text)).stream():
            if chunk["type"] == "audio":
                audio.extend(chunk["data"])
        return bytes(audio)

    try:
        audio = await asyncio.wait_for(grab(), timeout)
    except Exception as exc:  # no internet, the service refused, too slow
        raise SpeechUnavailable(f"The voice service failed ({type(exc).__name__})") from exc
    if not audio:
        raise SpeechUnavailable("The voice service returned no audio")
    return audio
