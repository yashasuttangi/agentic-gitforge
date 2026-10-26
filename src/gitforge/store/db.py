"""SQLite connection and migrations. One database file per project."""

import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from gitforge.config import STATE_DIR
from gitforge.store.models import MIGRATIONS

DB_FILENAME = "gitforge.db"


def default_db_path(repo: Path) -> Path:
    return repo / STATE_DIR / DB_FILENAME


class Database:
    """A thread-safe SQLite connection with schema migrations applied on open."""

    def __init__(self, path: Path | str, readonly: bool = False) -> None:
        """Open (and migrate) the database; ``readonly`` opens an existing file for readers
        such as the dashboard, without migrating or writing."""
        if readonly:
            uri = f"file:{Path(path).resolve()}?mode=ro"
            self._conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
        else:
            if isinstance(path, Path):
                path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        if readonly:
            return
        self.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    @property
    def schema_version(self) -> int:
        return int(self.query("PRAGMA user_version")[0][0])

    def execute(self, sql: str, params: Iterable[Any] = ()) -> None:
        with self._lock:
            self._conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _migrate(self) -> None:
        current = self.schema_version
        for number, script in enumerate(MIGRATIONS[current:], start=current + 1):
            transaction = f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;"
            with self._lock:
                self._conn.executescript(transaction)
