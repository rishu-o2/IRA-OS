"""Device identities, capability schemas and the paired-device registry.

Each paired device gets its own random token. Only a SHA-256 hash of the token
is stored, so a copy of the database cannot be used to impersonate a device.
The owner's admin token (``IRA_TOKEN``) keeps working for every endpoint so
existing device agents do not break.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import sys
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

_TYPES = {"string", "int", "number", "bool"}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@dataclass(frozen=True)
class ArgSpec:
    type: str
    min: float | None = None
    max: float | None = None

    def describe(self) -> str:
        text = self.type
        if self.min is not None or self.max is not None:
            text += f" {self.min if self.min is not None else ''}..{self.max if self.max is not None else ''}"
        return text


@dataclass(frozen=True)
class CapabilitySpec:
    """A capability and the exact arguments it accepts.

    ``args`` is ``None`` when the device did not describe its arguments (older
    agents send names only); such capabilities cannot be argument-checked here.
    """

    name: str
    args: Mapping[str, ArgSpec] | None = None
    description: str = ""

    def validate(self, args: Any) -> bool:
        if not isinstance(args, dict):
            return False
        if self.args is None:
            return True
        if set(args) != set(self.args):
            return False
        for key, spec in self.args.items():
            value = args[key]
            if spec.type == "string":
                if not isinstance(value, str) or not value.strip() or len(value) > 2048:
                    return False
            elif spec.type == "bool":
                if not isinstance(value, bool):
                    return False
            elif spec.type == "int":
                if isinstance(value, bool) or not isinstance(value, int):
                    return False
            elif spec.type == "number":
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    return False
            if spec.min is not None and value < spec.min:
                return False
            if spec.max is not None and value > spec.max:
                return False
        return True

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name}
        if self.args is not None:
            out["args"] = {k: v.describe() for k, v in self.args.items()}
        if self.description:
            out["description"] = self.description
        return out


def _arg(value: Any) -> ArgSpec | None:
    if isinstance(value, str) and value in _TYPES:
        return ArgSpec(value)
    if isinstance(value, Mapping) and value.get("type") in _TYPES:
        low, high = value.get("min"), value.get("max")
        num = (int, float)
        return ArgSpec(value["type"], low if isinstance(low, num) else None, high if isinstance(high, num) else None)
    return None


# Argument formats of the capabilities today's device agents implement. They are
# used when an agent reports only capability names, so the model still knows
# exactly which arguments to send.
_KNOWN: dict[str, dict[str, dict[str, Any]]] = {
    "windows": {
        "open_app": {"app_name": "string"},
        "open_url": {"url": "string"},
        "set_volume": {"level": {"type": "int", "min": 0, "max": 100}},
        "mute": {}, "lock_screen": {}, "media_play_pause": {}, "list_running_apps": {},
    },
    "android": {
        "open_app": {"package_name": "string"},
        "set_volume": {"level": {"type": "int", "min": 0, "max": 100}},
        "flashlight": {"on": "bool"},
        "get_battery": {},
    },
}


def parse_capability(value: Any, platform: str = "") -> CapabilitySpec | None:
    """Parse ``"name"`` or ``{"name", "args", "description"}`` into a spec."""
    if isinstance(value, str):
        name, raw_args, description = value, None, ""
    elif isinstance(value, Mapping) and isinstance(value.get("name"), str):
        name, raw_args = value["name"], value.get("args")
        description = value.get("description") if isinstance(value.get("description"), str) else ""
    else:
        return None
    name = name.strip()
    if not name or len(name) > 64:
        return None
    args: dict[str, ArgSpec] | None = None
    if isinstance(raw_args, Mapping):
        args = {}
        for key, spec in raw_args.items():
            parsed = _arg(spec)
            if not isinstance(key, str) or parsed is None:
                return None
            args[key] = parsed
    elif raw_args is None:
        known = _KNOWN.get(platform.lower(), {}).get(name)
        if known is not None:
            args = {k: _arg(v) for k, v in known.items()}  # type: ignore[misc]
    else:
        return None
    return CapabilitySpec(name, args, description[:200])


def parse_capabilities(values: Any, platform: str = "") -> dict[str, CapabilitySpec]:
    result: dict[str, CapabilitySpec] = {}
    for value in values if isinstance(values, (list, tuple)) else []:
        spec = parse_capability(value, platform)
        if spec is not None:
            result[spec.name] = spec
    return result


@dataclass
class DeviceInfo:
    """What the brain knows about one device for one request."""

    id: str
    name: str = ""
    platform: str = ""
    capabilities: dict[str, CapabilitySpec] = field(default_factory=dict)
    online: bool = True

    def describe(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name or self.id, "platform": self.platform or "unknown",
                "capabilities": [c.describe() for c in self.capabilities.values()]}


@dataclass(frozen=True)
class PairedDevice:
    id: str
    name: str
    created_at: str
    revoked: bool


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def valid_device_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


class DeviceRegistry:
    """SQLite table of paired devices and their token hashes."""

    def __init__(self, path: str | Path = "ira_memory.db") -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("""CREATE TABLE IF NOT EXISTS devices (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0)""")
        # Lets a revocation on one brain win over the older copy on another when they sync.
        if "updated_at" not in {r[1] for r in self._db.execute("PRAGMA table_info(devices)")}:
            self._db.execute("ALTER TABLE devices ADD COLUMN updated_at TEXT")
        self._db.commit()

    def pair(self, name: str, device_id: str | None = None) -> tuple[str, str]:
        """Create a device and return ``(device_id, token)``. The token is shown once."""
        name = name.strip()[:80]
        if not name:
            raise ValueError("Device name must not be empty.")
        device_id = device_id or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "device"
        if not valid_device_id(device_id):
            raise ValueError("Device id may contain only letters, digits, '.', '_' and '-'.")
        token = secrets.token_urlsafe(32)
        with self._lock:
            if self._db.execute("SELECT 1 FROM devices WHERE id=?", (device_id,)).fetchone():
                raise ValueError(f"A device with id '{device_id}' already exists.")
            now = datetime.now(timezone.utc).isoformat()
            self._db.execute("INSERT INTO devices (id, name, token_hash, created_at, revoked, updated_at) VALUES (?,?,?,?,0,?)",
                             (device_id, name, _hash(token), now, now))
            self._db.commit()
        return device_id, token

    def authenticate(self, token: str) -> PairedDevice | None:
        if not token:
            return None
        with self._lock:
            row = self._db.execute("SELECT id,name,created_at,revoked FROM devices WHERE token_hash=?",
                                   (_hash(token),)).fetchone()
        if row is None or row[3]:
            return None
        return PairedDevice(row[0], row[1], row[2], bool(row[3]))

    def list(self) -> list[PairedDevice]:
        with self._lock:
            rows = self._db.execute("SELECT id,name,created_at,revoked FROM devices ORDER BY created_at").fetchall()
        return [PairedDevice(r[0], r[1], r[2], bool(r[3])) for r in rows]

    def revoke(self, device_id: str) -> bool:
        with self._lock:
            changed = self._db.execute("UPDATE devices SET revoked=1, updated_at=? WHERE id=?",
                                       (datetime.now(timezone.utc).isoformat(), device_id)).rowcount
            self._db.commit()
        return bool(changed)

    def close(self) -> None:
        with self._lock:
            self._db.close()


def main(argv: list[str] | None = None) -> int:
    """``python -m ira_os.devices add|list|revoke`` — manage paired devices."""
    import os
    from .envfile import load_env_file
    load_env_file()
    args = list(sys.argv[1:] if argv is None else argv)
    registry = DeviceRegistry(os.getenv("IRA_DB", "ira_memory.db"))
    try:
        if len(args) >= 2 and args[0] == "add":
            device_id, token = registry.pair(args[1], args[2] if len(args) > 2 else None)
            print(f"Paired '{args[1]}' as device id: {device_id}")
            print(f"Device token (shown only once, enter it in the device app): {token}")
        elif args[:1] == ["list"]:
            for d in registry.list():
                print(f"{d.id}\t{d.name}\t{'revoked' if d.revoked else 'active'}\t{d.created_at}")
        elif len(args) == 2 and args[0] == "revoke":
            print("Revoked." if registry.revoke(args[1]) else "No such device.")
        else:
            print('Usage: python -m ira_os.devices add "<name>" [device-id] | list | revoke <device-id>')
            return 2
        return 0
    except ValueError as exc:
        print(exc)
        return 1
    finally:
        registry.close()


if __name__ == "__main__":
    raise SystemExit(main())
