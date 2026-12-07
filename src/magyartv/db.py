"""SQLite storage for the EPG and recordings. Schema changes go in ``MIGRATIONS`` (append only)."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE programs (
        channel_id  TEXT NOT NULL,
        start       TEXT NOT NULL,      -- ISO 8601, UTC
        stop        TEXT NOT NULL,
        title       TEXT NOT NULL,
        description TEXT,
        category    TEXT,
        PRIMARY KEY (channel_id, start)
    );
    CREATE INDEX programs_stop ON programs (stop);

    CREATE TABLE schedules (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        channel_id  TEXT NOT NULL,
        title       TEXT NOT NULL DEFAULT '',
        start_time  TEXT NOT NULL,      -- one-off: ISO datetime; repeating: HH:MM (local)
        duration_s  INTEGER NOT NULL,
        weekdays    INTEGER NOT NULL DEFAULT 0,  -- bitmask Mon=1 .. Sun=64; 0 = one-off
        enabled     INTEGER NOT NULL DEFAULT 1,
        last_run    TEXT                -- ISO datetime of the slot last started
    );

    CREATE TABLE recordings (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        schedule_id INTEGER REFERENCES schedules(id) ON DELETE SET NULL,
        channel_id  TEXT NOT NULL,
        title       TEXT NOT NULL DEFAULT '',
        started_at  TEXT NOT NULL,
        ended_at    TEXT,
        path        TEXT NOT NULL,
        status      TEXT NOT NULL,      -- recording | done | failed | cancelled
        error       TEXT
    );
    """,
]


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._lock = threading.RLock()
        self._migrate()

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[version:], start=version + 1):
            # executescript() manages its own transaction, so wrap it explicitly.
            self._conn.executescript(f"BEGIN; {sql}; PRAGMA user_version={i}; COMMIT;")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            return cur.lastrowid or cur.rowcount

    def close(self) -> None:
        self._conn.close()
