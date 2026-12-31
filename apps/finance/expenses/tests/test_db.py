import sqlite3

from expenses import db, service


def test_removed_defaults_stay_removed(tmp_path):
    path = str(tmp_path / "e.db")
    conn = db.connect(path)
    service.remove_category(conn, "tax")
    service.remove_asset_kind(conn, "car")
    conn.close()
    conn = db.connect(path)
    assert "tax" not in service.list_categories(conn)
    assert [k.name for k in service.list_asset_kinds(conn)] == ["house", "other"]
    conn.close()


def test_asset_kinds_from_before_they_had_icons_get_their_names(tmp_path):
    path = str(tmp_path / "e.db")
    conn = db.connect(path)
    for name in ("bank", "club"):
        service.add_asset_kind(conn, name)
    conn.execute("ALTER TABLE asset_kinds DROP COLUMN icon")
    conn.close()
    conn = db.connect(path)
    assert {k.name: k.icon for k in service.list_asset_kinds(conn)} == {
        "bank": "landmark", "car": "car", "club": "package", "house": "house", "other": "package"
    }
    conn.close()


def test_assets_from_before_the_kinds_were_a_list_are_kept(tmp_path):
    path = str(tmp_path / "e.db")
    conn = db.connect(path)
    service.add_asset(conn, "Boni", "house", notes="n", metadata={"a": "b"})
    luz = service.add_obligation(conn, "Luz", "utilities", asset_id="boni")
    service.add_bill(conn, 10, "2026-10-01", obligation_id=luz.id)
    service.add_bill(conn, 20, "2026-10-01", category="tax", asset_id="boni")
    before = service.list_assets(conn), service.list_obligations(conn), service.list_bills(conn)
    conn.close()

    # Back to the table as it was.
    old = sqlite3.connect(path)
    old.executescript("""
        CREATE TABLE was (id TEXT PRIMARY KEY, name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('house', 'car', 'other')), notes TEXT NOT NULL DEFAULT '',
            metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
        INSERT INTO was SELECT * FROM assets;
        DROP TABLE assets;
        ALTER TABLE was RENAME TO assets;
        DROP TABLE asset_kinds;
    """)
    old.close()

    conn = db.connect(path)
    assert (service.list_assets(conn), service.list_obligations(conn), service.list_bills(conn)) == before
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    service.add_asset_kind(conn, "bank")
    assert service.update_asset(conn, "boni", kind="bank").kind == "bank"
    conn.close()
