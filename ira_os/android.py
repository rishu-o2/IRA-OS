"""Entry points for the IRA Brain Android app, which runs this package through Chaquopy.

The app passes its settings as a JSON string:
``{"files_dir", "token", "gemini_key", "host", "port", "backup_keep", "sync_peer"}``.
Memory, backups and the log live in the app's private ``files_dir``.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import threading
from pathlib import Path
from typing import Any

_server: Any = None
_logging_ready = False
_lock = threading.Lock()


def _configure(settings_json: str) -> dict[str, Any]:
    global _logging_ready
    settings = json.loads(settings_json)
    files = Path(settings["files_dir"])
    files.mkdir(parents=True, exist_ok=True)
    os.environ["IRA_TOKEN"] = settings.get("token", "")
    os.environ["GEMINI_API_KEY"] = settings.get("gemini_key", "")
    os.environ["IRA_DB"] = str(files / "ira_memory.db")
    os.environ["IRA_BACKUP_DIR"] = str(files / "backups")
    os.environ["IRA_BACKUP_KEEP"] = str(settings.get("backup_keep", 14))
    os.environ["IRA_SYNC_PEER"] = settings.get("sync_peer", "")
    with _lock:
        if not _logging_ready:
            handler = logging.handlers.RotatingFileHandler(files / "brain.log", maxBytes=512_000, backupCount=1,
                                                           encoding="utf-8")
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S"))
            root = logging.getLogger()
            root.addHandler(handler)
            root.setLevel(logging.INFO)
            _logging_ready = True
    return settings


def run(settings_json: str) -> None:
    """Run the brain until :func:`stop` is called. Blocks; call it from a background thread."""
    global _server
    settings = _configure(settings_json)
    import importlib.util
    import uvicorn
    from .app import create_app

    # wsproto is pure Python, so it is what the Android app bundles; elsewhere use whatever is installed.
    ws = "wsproto" if importlib.util.find_spec("wsproto") else "auto"
    config = uvicorn.Config(create_app(), host=settings["host"], port=int(settings.get("port", 8765)),
                            ws=ws, lifespan="on", log_config=None, access_log=False)
    server = uvicorn.Server(config)
    with _lock:
        _server = server
    logging.getLogger("ira_os.android").info("Starting the brain on %s:%s", config.host, config.port)
    try:
        server.run()
    except SystemExit:
        pass  # uvicorn exits when it cannot bind; report that below instead of ending the app
    finally:
        with _lock:
            _server = None
    if not server.started:
        raise RuntimeError(f"The brain could not listen on {config.host}:{config.port}. "
                           "Is Tailscale on, and is the port free?")


def stop() -> None:
    with _lock:
        server = _server
    if server is not None:
        server.should_exit = True


def is_running() -> bool:
    with _lock:
        return _server is not None and bool(_server.started)


def _ensure_database() -> None:
    """Create every table the brain uses, so the file is complete even before the brain first runs."""
    from core.memory.indexes import MemoryIndex
    from .history import SQLiteHistory
    from .persistence import SQLiteMemoryStore
    from .devices import DeviceRegistry
    for opened in (SQLiteMemoryStore(MemoryIndex(), os.environ["IRA_DB"]), SQLiteHistory(os.environ["IRA_DB"]),
                   DeviceRegistry(os.environ["IRA_DB"])):
        opened.close()


def pair(settings_json: str, name: str, device_id: str = "") -> str:
    """Pair a device; returns JSON ``[device_id, token]``. The token is shown once."""
    _configure(settings_json)
    _ensure_database()
    from .devices import DeviceRegistry
    registry = DeviceRegistry(os.environ["IRA_DB"])
    try:
        return json.dumps(registry.pair(name, device_id or None))
    finally:
        registry.close()


def devices(settings_json: str) -> str:
    """JSON list of paired devices: ``[{"id", "name", "revoked"}]``."""
    _configure(settings_json)
    _ensure_database()
    from .devices import DeviceRegistry
    registry = DeviceRegistry(os.environ["IRA_DB"])
    try:
        return json.dumps([{"id": d.id, "name": d.name, "revoked": d.revoked} for d in registry.list()])
    finally:
        registry.close()


def revoke(settings_json: str, device_id: str) -> bool:
    _configure(settings_json)
    from .devices import DeviceRegistry
    registry = DeviceRegistry(os.environ["IRA_DB"])
    try:
        return registry.revoke(device_id)
    finally:
        registry.close()


def restore(settings_json: str, source: str) -> str:
    """Replace the memory with ``source`` (stop the brain first). Returns a message for the owner."""
    _configure(settings_json)
    from .backup import restore_database
    kept = restore_database(source, os.environ["IRA_DB"], force=True)
    return "Memory restored." + (f" The previous memory was kept as {Path(kept).name}." if kept else "")


def export(settings_json: str, target: str) -> str:
    """Write a consistent copy of the memory to ``target`` (safe while running)."""
    _configure(settings_json)
    from .backup import export_database
    _ensure_database()
    if Path(target).exists():
        Path(target).unlink()
    return str(export_database(os.environ["IRA_DB"], target))


def log_tail(settings_json: str, lines: int = 200) -> str:
    settings = json.loads(settings_json)
    path = Path(settings["files_dir"]) / "brain.log"
    if not path.is_file():
        return ""
    return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
