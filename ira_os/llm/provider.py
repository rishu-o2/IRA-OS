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
    with urlopen(request, timeout=25) as response:
        return response.read()


class GeminiProvider:
    def __init__(self, api_key: str | None = None, model: str | None = None, transport: Transport | None = None) -> None:
        self.api_key = api_key if api_key is not None else os.getenv("GEMINI_API_KEY", "")
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
        self.transport = transport or _urllib_transport
        # Gemini usually answers in 1-3 s but sometimes takes 15 s or more. If it hasn't answered
        # after this many seconds, the same request goes out again and the first answer wins.
        self.hedge_after = float(os.getenv("IRA_GEMINI_HEDGE_SECONDS", "3"))

    async def generate(self, system: str, messages: Sequence[dict[str, str]], *, json_mode: bool = False) -> str:
        """One answer, hedged: a slow or failed first try is joined by a second one (first wins)."""
        if not self.api_key:
            raise LLMError("GEMINI_API_KEY is not configured.")
        first = asyncio.ensure_future(self._once(system, messages, json_mode))
        done, _ = await asyncio.wait({first}, timeout=self.hedge_after)
        if first in done and first.exception() is None:
            return first.result()
        pending = set() if first in done else {first}
        pending.add(asyncio.ensure_future(self._once(system, messages, json_mode)))
        error: BaseException | None = first.exception() if first in done else None
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.exception() is None:
                    for other in pending:
                        other.cancel()
                    return task.result()
                error = task.exception()
        assert error is not None
        raise error

    async def _once(self, system: str, messages: Sequence[dict[str, str]], json_mode: bool) -> str:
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


class OllamaProvider:
    """A model in Ollama on this machine: IRA's offline fallback when Gemini can't answer.

    Like OpenUltron's local fallback (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron).
    ``IRA_FALLBACK_MODEL`` picks the model (default ``qwen3-vl:2b-instruct``, the screen-reading
    model, so nothing extra is downloaded); ``OLLAMA_HOST`` must point at this machine.
    """

    LOCAL = ("http://127.0.0.1", "http://localhost", "http://[::1]")

    def __init__(self, model: str | None = None, host: str | None = None, transport: Transport | None = None) -> None:
        self.model = model or os.getenv("IRA_FALLBACK_MODEL", "qwen3-vl:2b-instruct")
        self.host = (host or os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434")).rstrip("/")
        self.transport = transport or _local_transport

    async def generate(self, system: str, messages: Sequence[dict[str, str]], *, json_mode: bool = False) -> str:
        if not self.host.startswith(self.LOCAL):
            raise LLMError("The offline fallback only uses a model on this machine.")
        payload: dict[str, Any] = {
            "model": self.model, "stream": False, "keep_alive": "30m",
            "messages": [{"role": "system", "content": system},
                         *({"role": "assistant" if m.get("role") == "assistant" else "user", "content": m.get("content", "")}
                           for m in messages)],
            "options": {"num_predict": 400, "temperature": 0.3},
        }
        if json_mode:
            payload["format"] = "json"
        try:
            raw = await asyncio.to_thread(self.transport, f"{self.host}/api/chat", {"Content-Type": "application/json"},
                                          json.dumps(payload).encode())
            data = json.loads(raw.decode() if isinstance(raw, bytes) else raw)
            return data["message"]["content"]
        except Exception as exc:
            raise LLMError("The offline model is not available.") from exc


def _local_transport(url: str, headers: dict[str, str], body: bytes) -> bytes:
    # A 2B model on a laptop CPU needs ~5 s, more the first time it loads.
    request = Request(url, data=body, headers=headers, method="POST")
    with urlopen(request, timeout=120) as response:
        return response.read()


class FallbackProvider:
    """Try ``primary`` (Gemini); if it fails (offline, quota, outage), answer with ``fallback``.

    ``used_fallback`` says whether the last answer came from the fallback, so the brain can
    avoid letting the weaker model change long-term memory.
    """

    def __init__(self, primary: LLMProvider, fallback: LLMProvider) -> None:
        self.primary, self.fallback = primary, fallback
        self.used_fallback = False

    async def generate(self, system: str, messages: Sequence[dict[str, str]], *, json_mode: bool = False) -> str:
        try:
            answer = await self.primary.generate(system, messages, json_mode=json_mode)
            self.used_fallback = False
            return answer
        except Exception as primary_error:
            try:
                answer = await self.fallback.generate(system, messages, json_mode=json_mode)
            except Exception:
                raise primary_error from None  # neither works: report the main model's failure
            self.used_fallback = True
            return answer
