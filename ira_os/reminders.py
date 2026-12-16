"""Reminders: "remind me at 6 to call mum", said out loud by a device when it's due.

Like OpenUltron's reminders (Apache 2.0, https://github.com/codeWithNitish01/OpenUltron), but kept
in IRA's shared memory (namespace ``reminders``), so the main and standby brains sync them like
facts. When one is due, the brain sends an ``announce`` action to a connected device that can
speak (the Windows laptop first). If none is online it keeps trying for ``MAX_LATE`` and says the
reminder was missed; after that it is dropped.
"""
from __future__ import annotations

import asyncio
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from core.memory.models import MemoryRecord

logger = logging.getLogger(__name__)

NAMESPACE = "reminders"
CHECK_EVERY = 5.0             # seconds between checks for due reminders (an in-memory read)
MAX_LATE = timedelta(hours=24)  # deliver late (a device was offline) for at most this long
LATE_NOTE = timedelta(minutes=2)
MAX_UPCOMING = 20


def parse_local(value: Any, now: datetime) -> datetime | None:
    """"2026-12-16T18:00" (the owner's local time) -> an aware datetime, or None."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    return parsed.replace(tzinfo=now.tzinfo) if parsed.tzinfo is None else parsed


class Reminders:
    def __init__(self, memory: Any) -> None:
        self.memory = memory

    async def add(self, owner_id: str, text: str, due: datetime) -> MemoryRecord:
        record = MemoryRecord(id=f"reminder-{secrets.token_hex(6)}", owner_id=owner_id, namespace=NAMESPACE,
                              title=text[:200], content=text[:500],
                              metadata={"due": due.astimezone(timezone.utc).isoformat(), "done": False})
        await self.memory.remember(record)
        return record

    async def _all(self, owner_id: str | None = None) -> list[MemoryRecord]:
        return await self.memory.list(namespace=NAMESPACE, owner_id=owner_id)

    @staticmethod
    def due_at(record: MemoryRecord) -> datetime:
        return datetime.fromisoformat(record.metadata["due"])

    async def upcoming(self, owner_id: str) -> list[MemoryRecord]:
        pending = [r for r in await self._all(owner_id) if not r.metadata.get("done")]
        return sorted(pending, key=self.due_at)[:MAX_UPCOMING]

    async def cancel(self, owner_id: str, reminder_id: str) -> bool:
        for record in await self._all(owner_id):
            if record.id == reminder_id and not record.metadata.get("done"):
                await self.finish(record, "cancelled")
                return True
        return False

    async def finish(self, record: MemoryRecord, how: str) -> None:
        await self.memory.update(record.id, metadata={**record.metadata, "done": True, "outcome": how})

    async def due(self, now: datetime) -> list[MemoryRecord]:
        return sorted((r for r in await self._all() if not r.metadata.get("done") and self.due_at(r) <= now),
                      key=self.due_at)


Dispatch = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


def pick_speaker(devices: list[Any]) -> Any | None:
    """A connected device that can say something out loud; the Windows laptop first."""
    able = [d for d in devices if "announce" in d.capabilities]
    able.sort(key=lambda d: d.platform != "windows")
    return able[0] if able else None


async def deliver_due(reminders: Reminders, devices: Callable[[], list[Any]], dispatch: Dispatch,
                      now: datetime | None = None) -> int:
    """Announce every due reminder on a connected device. Returns how many were said."""
    now = now or datetime.now(timezone.utc)
    said = 0
    for record in await reminders.due(now):
        late = now - reminders.due_at(record)
        if late > MAX_LATE:
            await reminders.finish(record, "missed")
            continue
        speaker = pick_speaker(devices())
        if speaker is None:
            return said  # nobody can speak now; try again at the next check
        local_due = reminders.due_at(record).astimezone().strftime("%I:%M %p").lstrip("0")
        text = (f"Reminder: {record.content}" if late < LATE_NOTE
                else f"You missed a reminder at {local_due}: {record.content}")
        outcome = await dispatch({"device": speaker.id, "capability": "announce", "args": {"text": text}})
        if outcome.get("status") == "done":
            await reminders.finish(record, f"said on {speaker.id}")
            said += 1
        else:
            logger.info("Reminder not delivered to %s: %s", speaker.id, outcome.get("status"))
    return said


async def reminder_loop(reminders: Reminders, devices: Callable[[], list[Any]], dispatch: Dispatch,
                        interval: float = CHECK_EVERY) -> None:
    while True:
        try:
            await deliver_due(reminders, devices, dispatch)
        except Exception:
            logger.exception("Reminder check failed")
        await asyncio.sleep(interval)
