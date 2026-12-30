from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from amte.cli import main
from amte.seed import QUICKSORT_ID, seed_demo_items
from amte.store import LATEST_SCHEMA_VERSION, Store


def test_schema_migrations_are_versioned_and_idempotent(tmp_path: Path):
    db = tmp_path / "migrate.db"
    store = Store(db)
    assert store.schema_version() == LATEST_SCHEMA_VERSION
    # Re-opening an existing database must not re-run migrations or lose data.
    seed_demo_items(store)
    reopened = Store(db)
    assert reopened.schema_version() == LATEST_SCHEMA_VERSION
    assert reopened.get_item(QUICKSORT_ID) is not None
    with reopened._conn() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"items", "item_versions", "runs", "cases", "findings"} <= tables
        assert "regressions" not in tables


def test_legacy_database_without_user_version_is_upgraded(tmp_path: Path):
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE items (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE item_versions (
            item_id TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
            version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            spec_json TEXT NOT NULL,
            PRIMARY KEY (item_id, version)
        );
        CREATE TABLE regressions (id TEXT PRIMARY KEY, item_id TEXT NOT NULL, created_at TEXT NOT NULL, data_json TEXT NOT NULL);
        """
    )
    conn.execute("INSERT INTO items VALUES ('legacy', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')")
    conn.commit()
    conn.close()

    store = Store(db)
    assert store.schema_version() == LATEST_SCHEMA_VERSION
    with store._conn() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "regressions" not in tables
        assert "runs" in tables and "findings" in tables
    assert store.item_exists("legacy")


def test_backup_produces_an_independent_consistent_database(tmp_path: Path):
    db = tmp_path / "live.db"
    store = Store(db)
    seed_demo_items(store)
    dest = tmp_path / "backups" / "copy.db"
    written = store.backup(dest)
    assert written == dest and dest.is_file()

    restored = Store(dest)
    assert restored.schema_version() == LATEST_SCHEMA_VERSION
    ids = {item.id for item in restored.list_items()}
    assert QUICKSORT_ID in ids

    # Mutating the live database must not affect the backup.
    from amte.seed import SORT_WEAK_ID

    restored2 = Store(db)
    with restored2._conn() as conn:
        conn.execute("DELETE FROM items WHERE id = ?", (SORT_WEAK_ID,))
    backup_ids = {item.id for item in Store(dest).list_items()}
    assert SORT_WEAK_ID in backup_ids

    with pytest.raises(ValueError):
        store.backup(db)


def test_cli_backup_command(tmp_path: Path, monkeypatch, capsys):
    db = tmp_path / "cli.db"
    monkeypatch.setenv("AMTE_DB_PATH", str(db))
    Store(db)
    dest = tmp_path / "cli-backup.db"
    assert main(["backup", str(dest)]) == 0
    assert dest.is_file()
    assert "backup written" in capsys.readouterr().out
    assert main(["backup", str(db)]) == 2
    assert "must differ" in capsys.readouterr().err
