from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.logging import LoggerFactory, LogLevel
from core.memory.indexes import MemoryIndex
from core.memory.retention import NeverForget, RetentionManager
from core.memory.search import SearchEngine
from .assistant import IraAssistant
from .devices import DeviceRegistry
from .history import SQLiteHistory
from .llm import GeminiProvider
from .persistence import PersistentMemoryManager, SQLiteMemoryStore
from .sync import SyncEngine


@dataclass
class Runtime:
    assistant: IraAssistant
    registry: DeviceRegistry
    db_path: str
    backup_dir: str
    backup_keep: int
    closers: list[Callable[[], None]] = field(default_factory=list)
    sync: SyncEngine | None = None
    # Set only on the standby brain: the main brain's http(s) address to stay in sync with.
    sync_peer: str = ""
    sync_interval: float = 60.0


def create_runtime() -> Runtime:
    """Build the brain from environment settings; everything lives in one SQLite file."""
    db_path = os.getenv("IRA_DB", "ira_memory.db")
    index = MemoryIndex()
    store = SQLiteMemoryStore(index, db_path)
    manager = PersistentMemoryManager(store, SearchEngine(index), RetentionManager(NeverForget()),
                                      LoggerFactory(level=LogLevel.WARNING).get("ira.memory"))
    history = SQLiteHistory(db_path)
    registry = DeviceRegistry(db_path)
    backup_dir = os.getenv("IRA_BACKUP_DIR", str(Path(db_path).resolve().parent / "backups"))
    keep = int(os.getenv("IRA_BACKUP_KEEP", "14"))
    sync = SyncEngine(db_path, store)
    from .lookups import fetch, where
    llm = GeminiProvider()
    if os.getenv("IRA_FALLBACK_MODEL", "").strip().lower() not in {"off", "0", "none"}:
        from .llm import FallbackProvider, OllamaProvider
        llm = FallbackProvider(llm, OllamaProvider())  # answers offline when Gemini can't
    assistant = IraAssistant(llm, manager, owner_id="owner", history=history, lookup=fetch, locate=where)
    return Runtime(assistant, registry, db_path, backup_dir if keep > 0 else "", keep,
                   [store.close, history.close, registry.close, sync.close], sync,
                   os.getenv("IRA_SYNC_PEER", "").strip(), float(os.getenv("IRA_SYNC_INTERVAL", "60")))


def create_assistant() -> IraAssistant:
    return create_runtime().assistant
