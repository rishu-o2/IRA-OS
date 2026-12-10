from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Callable, Protocol, Sequence, runtime_checkable
from urllib.request import Request, urlopen


class LLMError(RuntimeError):
    """Provider failure or malformed provider response."""


@runtime_checkable
class LLMProvider(Protocol):
    async def generate(self, system: str, messages: Sequence[dict[str, str]], *, json_mode: bool = False) -> str: ...


Transport = Callable[[str, dict[str, str], bytes], Any]


def _urllib_transport(url: str, headers: dict[str, str], body: bytes) -> bytes:
    request = Request(url, data=body, headers=headers, method="POST")
    with urlopen(request, timeout=60) as response:
        return response.read()


class GeminiProvider:
    def __init__(self, api_key: str | None = None, model: str | None = None, transport: Transport | None = None) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
        self.transport = transport or _urllib_transport

    async def generate(self, system: str, messages: Sequence[dict[str, str]], *, json_mode: bool = False) -> str:
        if not self.api_key:
            raise LLMError("GEMINI_API_KEY is not configured.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if m.get("role") == "assistant" else "user", "parts": [{"text": m.get("content", "")}]} for m in messages],
        }
        if json_mode:
            payload["generationConfig"] = {"responseMimeType": "application/json"}
        try:
            raw = await asyncio.to_thread(self.transport, url, {"Content-Type": "application/json", "x-goog-api-key": self.api_key}, json.dumps(payload).encode())
            if hasattr(raw, "read"):
                raw = raw.read()
            data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as exc:
            if isinstance(exc, LLMError):
                raise
            raise LLMError("Gemini returned an invalid response or request failed.") from exc
