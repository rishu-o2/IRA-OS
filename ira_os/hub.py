"""Live connections to device agents and routing of actions between them."""
from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from .devices import DeviceInfo

Send = Callable[[dict[str, Any]], Awaitable[None]]

ACTION_TIMEOUT = 15.0
CONFIRMATION_TTL = 120.0


@dataclass
class Connection:
    info: DeviceInfo
    send: Send
    pending: dict[str, asyncio.Future] = field(default_factory=dict)


@dataclass
class _Confirmation:
    action: dict[str, Any]
    asked_device: str
    expires: float


def _settle(future: asyncio.Future, value: Any) -> None:
    """Complete ``future`` safely even from another thread or event loop."""
    def finish() -> None:
        if not future.done():
            future.set_result(value)
    loop = future.get_loop()
    try:
        same_loop = asyncio.get_running_loop() is loop
    except RuntimeError:
        same_loop = False
    if same_loop:
        finish()
    else:
        loop.call_soon_threadsafe(finish)


class DeviceHub:
    """Tracks devices that hold an open connection and sends them actions."""

    def __init__(self, action_timeout: float = ACTION_TIMEOUT) -> None:
        self.action_timeout = action_timeout
        self._connections: dict[str, Connection] = {}
        self._confirmations: dict[str, _Confirmation] = {}

    def connect(self, info: DeviceInfo, send: Send) -> Connection:
        old = self._connections.get(info.id)
        if old is not None:
            self._fail_pending(old, "replaced by a newer connection")
        conn = Connection(info, send)
        self._connections[info.id] = conn
        return conn

    def disconnect(self, conn: Connection) -> None:
        if self._connections.get(conn.info.id) is conn:
            del self._connections[conn.info.id]
        self._fail_pending(conn, "device disconnected")

    @staticmethod
    def _fail_pending(conn: Connection, message: str) -> None:
        for future in conn.pending.values():
            _settle(future, {"ok": False, "message": message})
        conn.pending.clear()

    def online(self) -> list[DeviceInfo]:
        return [c.info for c in self._connections.values()]

    def is_online(self, device_id: str) -> bool:
        return device_id in self._connections

    async def dispatch(self, action: dict[str, Any], *, from_device: str, confirmed: bool = False) -> dict[str, Any]:
        """Send one action to its target device and wait for the result."""
        device_id = action["device"]
        result = {"device": device_id, "capability": action["capability"]}
        conn = self._connections.get(device_id)
        if conn is None:
            return {**result, "status": "offline", "message": f"{device_id} is not connected."}
        action_id = secrets.token_hex(8)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        conn.pending[action_id] = future
        frame = {"type": "action", "id": action_id, "capability": action["capability"], "args": action.get("args", {}),
                 "requires_confirmation": bool(action.get("requires_confirmation")) and not confirmed,
                 "confirmed": confirmed, "from_device": from_device}
        try:
            await conn.send(frame)
            outcome = await asyncio.wait_for(future, self.action_timeout)
        except asyncio.TimeoutError:
            return {**result, "status": "timeout", "message": f"{device_id} did not answer in time."}
        except Exception:
            return {**result, "status": "failed", "message": f"Could not send the action to {device_id}."}
        finally:
            conn.pending.pop(action_id, None)
        ok = outcome.get("ok") is True
        message = outcome.get("message") if isinstance(outcome.get("message"), str) else ""
        return {**result, "status": "done" if ok else "failed", "message": message[:500]}

    def resolve(self, conn: Connection, frame: dict[str, Any]) -> None:
        """Deliver an ``action_result`` frame from a device to the waiting dispatch."""
        future = conn.pending.get(frame.get("id")) if isinstance(frame.get("id"), str) else None
        if future is not None:
            _settle(future, frame)

    def ask_confirmation(self, action: dict[str, Any], asked_device: str) -> str:
        self._expire()
        confirmation_id = secrets.token_hex(8)
        self._confirmations[confirmation_id] = _Confirmation(action, asked_device, time.monotonic() + CONFIRMATION_TTL)
        return confirmation_id

    def take_confirmation(self, confirmation_id: Any, device_id: str) -> dict[str, Any] | None:
        """Return the action once, and only to the device that was asked."""
        self._expire()
        pending = self._confirmations.get(confirmation_id) if isinstance(confirmation_id, str) else None
        if pending is None or pending.asked_device != device_id:
            return None
        del self._confirmations[confirmation_id]
        return pending.action

    def _expire(self) -> None:
        now = time.monotonic()
        for key in [k for k, v in self._confirmations.items() if v.expires < now]:
            del self._confirmations[key]
