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


# Older databases have only "memories"; the brain adds the other tables on start.
REQUIRED_TABLES = {"memories"}


def verify_database(path: str | Path) -> list[str]:
    """Return problems with an IRA memory database file; an empty list means it is usable."""
    path = Path(path)
    if not path.is_file():
        return [f"{path} does not exist"]
    try:
        con = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return ["integrity check failed"]
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        return [f"not a readable SQLite database ({exc})"]
    missing = sorted(REQUIRED_TABLES - tables)
    return [f"missing tables: {', '.join(missing)}"] if missing else []


def _copy(source: str | Path, target: str | Path) -> None:
    src = sqlite3.connect(str(source))
    try:
        dest = sqlite3.connect(str(target))
        try:
            src.backup(dest)
        finally:
            dest.close()
    finally:
        src.close()


def export_database(db_path: str | Path, target: str | Path) -> Path:
    """Write one self-contained copy of the live database (safe while the brain runs)."""
    target = Path(target)
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)
    _copy(db_path, target)
    _forget_sync_identity(target)
    return target


def _forget_sync_identity(path: str | Path) -> None:
    """An export is for moving the memory to another brain: that brain must get its own sync id.

    With the same node id the two brains took each other for themselves and refused to sync
    ("IRA_SYNC_PEER points at this brain itself"); the sync positions belong to the old brain too.
    """
    con = sqlite3.connect(str(path))
    try:
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_state'").fetchone():
            con.execute("DELETE FROM sync_state WHERE key = 'node_id' OR key LIKE 'pulled:%' OR key LIKE 'pushed:%'")
            con.commit()
    finally:
        con.close()


def restore_database(source: str | Path, db_path: str | Path, force: bool = False) -> Path | None:
    """Replace the database at ``db_path`` with ``source``. Stop the brain first.

    The current database, if any, is kept next to it as ``<name>.before-restore-<time>.db``
    and that path is returned.
    """
    problems = verify_database(source)
    if problems:
        raise ValueError("Refusing to restore: " + "; ".join(problems))
    db_path = Path(db_path)
    kept = None
    if db_path.exists():
        if not force:
            raise FileExistsError(f"{db_path} exists; pass --force to replace it (a copy is kept)")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        kept = db_path.with_name(f"{db_path.stem}.before-restore-{stamp}.db")
        _copy(db_path, kept)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    _copy(source, db_path)
    return kept


def latest_backup(backup_dir: str | Path, stem: str = "ira_memory") -> Path | None:
    copies = sorted(Path(backup_dir).glob(f"{stem}-*.db"))
    return copies[-1] if copies else None


def main(argv: list[str] | None = None) -> int:
    """``python -m ira_os.backup export|restore|verify|now|latest`` for the database at IRA_DB."""
    import os
    import sys
    from .envfile import load_env_file
    load_env_file()
    args = list(sys.argv[1:] if argv is None else argv)
    db_path = os.getenv("IRA_DB", "ira_memory.db")
    backup_dir = os.getenv("IRA_BACKUP_DIR", str(Path(db_path).resolve().parent / "backups"))
    try:
        if len(args) == 2 and args[0] == "export":
            print(f"Exported to {export_database(db_path, args[1])}")
        elif len(args) in (2, 3) and args[0] == "restore" and args[2:] in ([], ["--force"]):
            kept = restore_database(args[1], db_path, force=args[2:] == ["--force"])
            print(f"Restored {args[1]} into {db_path}." + (f" The previous database was kept as {kept}." if kept else ""))
        elif len(args) == 2 and args[0] == "verify":
            problems = verify_database(args[1])
            print("OK" if not problems else "\n".join(problems))
            return 0 if not problems else 1
        elif args == ["now"]:
            print(backup_database(db_path, backup_dir, int(os.getenv("IRA_BACKUP_KEEP", "14"))))
        elif args == ["latest"]:
            latest = latest_backup(backup_dir, Path(db_path).stem)
            if latest is None:
                print("No backups yet.", file=sys.stderr)
                return 1
            print(latest)
        else:
            print("Usage: python -m ira_os.backup export <file> | restore <file> [--force] | verify <file> | now | latest")
            return 2
        return 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
