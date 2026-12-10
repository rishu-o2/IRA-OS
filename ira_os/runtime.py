from __future__ import annotations

import os
from core.logging import LoggerFactory, LogLevel
from core.memory.indexes import MemoryIndex
from core.memory.retention import NeverForget, RetentionManager
from core.memory.search import SearchEngine
from .assistant import IraAssistant
from .llm import GeminiProvider
from .persistence import PersistentMemoryManager, SQLiteMemoryStore


def create_assistant() -> IraAssistant:
    index = MemoryIndex()
    store = SQLiteMemoryStore(index, os.getenv("IRA_DB", "ira_memory.db"))
    manager = PersistentMemoryManager(store, SearchEngine(index), RetentionManager(NeverForget()), LoggerFactory(level=LogLevel.WARNING).get("ira.memory"))
    return IraAssistant(GeminiProvider(), manager, owner_id="owner")
