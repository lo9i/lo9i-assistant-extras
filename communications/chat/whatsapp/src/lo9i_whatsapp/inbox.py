"""The user's messages on their way to lo9i, kept in `$WHATSAPP_DATA/inbox.db` until lo9i took each.

whatsmeow tells WhatsApp a message arrived as soon as it hands it over, so WhatsApp doesn't deliver it again: a
message lost here would be lost for good. Each one is kept from the moment it comes until lo9i took it, so lo9i
being away (restarting) or the process stopping in between delays it instead. And WhatsApp delivers a message
again when its connection dropped before it heard that one arrived: the ids of the messages handled are kept too,
so a message delivered again is left alone instead of answered twice."""

import sqlite3
import time
from pathlib import Path

DB = "inbox.db"
# How many handled ids are kept: WhatsApp delivers again only what came shortly before a drop.
HANDLED_KEPT = 5000


class Inbox:
    def __init__(self, folder: Path) -> None:
        self._db = sqlite3.connect(folder / DB, isolation_level=None)
        self._db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS pending (id TEXT PRIMARY KEY, event BLOB NOT NULL, at REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS handled (id TEXT PRIMARY KEY, at REAL NOT NULL);
            """
        )

    def add(self, message_id: str, event: bytes) -> bool:
        """Keeps a message to hand on. False when it came before (pending or handled): WhatsApp delivered it
        again."""
        if self._db.execute("SELECT 1 FROM handled WHERE id = ?", (message_id,)).fetchone():
            return False
        cursor = self._db.execute(
            "INSERT OR IGNORE INTO pending (id, event, at) VALUES (?, ?, ?)", (message_id, event, time.time())
        )
        return cursor.rowcount == 1

    def pending(self) -> list[tuple[str, bytes]]:
        """The messages lo9i hasn't taken yet, oldest first."""
        return [(str(i), bytes(e)) for i, e in self._db.execute("SELECT id, event FROM pending ORDER BY at, rowid")]

    def done(self, message_id: str) -> None:
        """Handled: lo9i took it, or it was given up on."""
        self._db.execute("BEGIN")
        try:
            self._db.execute("DELETE FROM pending WHERE id = ?", (message_id,))
            self._db.execute("INSERT OR REPLACE INTO handled (id, at) VALUES (?, ?)", (message_id, time.time()))
            self._db.execute(
                "DELETE FROM handled WHERE id NOT IN (SELECT id FROM handled ORDER BY at DESC LIMIT ?)",
                (HANDLED_KEPT,),
            )
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    def close(self) -> None:
        self._db.close()
