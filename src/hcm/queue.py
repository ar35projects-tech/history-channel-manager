"""Topic backlog in SQLite (projects/queue.db)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from .config import PROJECTS_DIR

STATUSES = ("queued", "in_progress", "rendered", "approved", "published", "failed", "skipped")


def _db() -> sqlite3.Connection:
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(PROJECTS_DIR / "queue.db")
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT NOT NULL UNIQUE,
        priority INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'queued',
        note TEXT NOT NULL DEFAULT '',
        added TEXT NOT NULL,
        updated TEXT NOT NULL)""")
    return con


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def add(topic: str, priority: int = 0) -> bool:
    """Returns False if the topic is already queued."""
    with closing(_db()) as con, con:
        try:
            con.execute("INSERT INTO topics (topic, priority, added, updated) VALUES (?, ?, ?, ?)",
                        (topic.strip(), priority, _now(), _now()))
            return True
        except sqlite3.IntegrityError:
            return False


def items(status: str | None = None) -> list[sqlite3.Row]:
    with closing(_db()) as con:
        q = "SELECT * FROM topics"
        args: tuple = ()
        if status:
            q += " WHERE status = ?"
            args = (status,)
        return con.execute(q + " ORDER BY priority DESC, id ASC", args).fetchall()


def next_queued() -> sqlite3.Row | None:
    rows = items("queued")
    return rows[0] if rows else None


def set_status(topic: str, status: str, note: str = "") -> None:
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    with closing(_db()) as con, con:
        con.execute("UPDATE topics SET status = ?, note = ?, updated = ? WHERE topic = ?",
                    (status, note[:500], _now(), topic))


def remove(topic_id: int) -> bool:
    with closing(_db()) as con, con:
        return con.execute("DELETE FROM topics WHERE id = ?", (topic_id,)).rowcount > 0
