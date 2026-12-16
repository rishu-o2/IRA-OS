import sqlite3

import pytest
from fastapi.testclient import TestClient

from ira_os.app import create_app
from ira_os.assistant import IraAssistant
from ira_os.backup import backup_database, export_database, latest_backup, main, restore_database, verify_database
from ira_os.devices import DeviceRegistry
from ira_os.history import SQLiteHistory
from .test_hub import ScriptedLLM
from .test_assistant import manager


def brain_db(path, turns=3):
    """A database shaped like the real brain's, with some conversation in it."""
    history = SQLiteHistory(path)
    for i in range(turns):
        history.append("owner", "pc", "user", f"turn {i}")
    history.close()
    DeviceRegistry(path).close()
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY)")
    con.commit()
    con.close()
    return path


def turns(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT count(*) FROM conversation").fetchone()[0]
    finally:
        con.close()


def test_export_verify_and_restore_round_trip(tmp_path):
    live = brain_db(tmp_path / "live.db", turns=3)
    exported = export_database(live, tmp_path / "moved" / "export.db")
    assert verify_database(exported) == []
    with pytest.raises(FileExistsError):
        export_database(live, exported)

    target = brain_db(tmp_path / "server.db", turns=1)
    with pytest.raises(FileExistsError):
        restore_database(exported, target)
    kept = restore_database(exported, target, force=True)
    assert turns(target) == 3
    assert kept is not None and turns(kept) == 1

    fresh = tmp_path / "new" / "ira.db"
    assert restore_database(exported, fresh) is None and turns(fresh) == 3


def test_restore_refuses_bad_files(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database at all" * 100)
    assert verify_database(junk)
    assert verify_database(tmp_path / "missing.db") == [f"{tmp_path / 'missing.db'} does not exist"]
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    assert verify_database(empty) == ["missing tables: memories"]
    with pytest.raises(ValueError):
        restore_database(junk, tmp_path / "target.db")
    assert not (tmp_path / "target.db").exists()


def test_cli(tmp_path, monkeypatch, capsys):
    live = brain_db(tmp_path / "ira_memory.db")
    monkeypatch.setenv("IRA_DB", str(live))
    monkeypatch.setenv("IRA_BACKUP_DIR", str(tmp_path / "backups"))
    assert main(["latest"]) == 1
    assert main(["now"]) == 0
    assert main(["latest"]) == 0
    newest = capsys.readouterr().out.strip().splitlines()[-1]
    assert newest.endswith(".db") and verify_database(newest) == []
    assert main(["export", str(tmp_path / "copy.db")]) == 0
    assert main(["verify", str(tmp_path / "copy.db")]) == 0
    assert main(["restore", str(tmp_path / "copy.db")]) == 1  # exists, no --force
    assert main(["restore", str(tmp_path / "copy.db"), "--force"]) == 0
    assert main(["bogus"]) == 2


def test_admin_can_download_latest_backup(tmp_path):
    live = brain_db(tmp_path / "ira_memory.db")
    registry = DeviceRegistry(live)
    _, device_token = registry.pair("Phone")
    app = create_app(IraAssistant(ScriptedLLM(), manager()), token="0123456789abcdef", registry=registry,
                     db_path=str(live), backup_dir=str(tmp_path / "backups"))
    client = TestClient(app)
    assert client.get("/v1/backup/latest").status_code == 401
    assert client.get("/v1/backup/latest", headers={"Authorization": f"Bearer {device_token}"}).status_code == 403
    response = client.get("/v1/backup/latest", headers={"Authorization": "Bearer 0123456789abcdef"})
    assert response.status_code == 200
    downloaded = tmp_path / "downloaded.db"
    downloaded.write_bytes(response.content)
    assert verify_database(downloaded) == [] and turns(downloaded) == 3
    assert latest_backup(tmp_path / "backups", "ira_memory") is not None
    registry.close()


def test_backup_names_sort_by_time(tmp_path):
    db = brain_db(tmp_path / "ira_memory.db")
    first = backup_database(db, tmp_path / "b")
    second = backup_database(db, tmp_path / "b")
    assert latest_backup(tmp_path / "b") == second != first


def test_an_export_gets_its_own_sync_identity_when_imported(tmp_path):
    from ira_os.sync import ensure_sync_schema
    db = brain_db(tmp_path / "laptop.db")
    laptop_id = ensure_sync_schema(db)
    con = sqlite3.connect(db)
    con.execute("INSERT OR REPLACE INTO sync_state VALUES ('pulled:abc', '42')")
    con.commit(); con.close()
    export = export_database(db, tmp_path / "export.db")
    phone_db = tmp_path / "phone.db"
    restore_database(export, phone_db)
    phone_id = ensure_sync_schema(phone_db)
    assert phone_id != laptop_id                       # the two brains can sync with each other
    assert ensure_sync_schema(db) == laptop_id         # the laptop keeps its own
    con = sqlite3.connect(phone_db)
    assert con.execute("SELECT COUNT(*) FROM sync_state WHERE key LIKE 'pulled:%'").fetchone()[0] == 0
    con.close()
