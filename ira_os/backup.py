"""Daily copies of the memory database, using SQLite's online backup API."""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


def backup_database(db_path: str | Path, backup_dir: str | Path, keep: int = 14) -> Path:
    """Write a consistent copy of ``db_path`` and delete all but the newest ``keep`` copies."""
    target_dir = Path(backup_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = target_dir / f"{Path(db_path).stem}-{stamp}.db"
    source = sqlite3.connect(str(db_path))
    try:
        dest = sqlite3.connect(str(target))
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()
    copies = sorted(target_dir.glob(f"{Path(db_path).stem}-*.db"))
    for old in copies[:-keep] if keep > 0 else []:
        old.unlink(missing_ok=True)
    return target


async def backup_loop(db_path: str | Path, backup_dir: str | Path, keep: int, interval: float = 86400.0) -> None:
    """Back up at startup and then every ``interval`` seconds until cancelled."""
    while True:
        try:
            path = await asyncio.to_thread(backup_database, db_path, backup_dir, keep)
            logger.info("Memory backup written to %s", path)
        except Exception:
            logger.exception("Memory backup failed")
        await asyncio.sleep(interval)
