"""Read-only SQLite access.

Three rules hold for every query in this project:

1. Connections are opened with ``mode=ro`` URIs, so SQLite itself refuses to
   write. ``PRAGMA query_only`` adds a second lock at the connection level.
2. Values are always bound as ``?`` parameters. ``IN (...)`` lists get their
   placeholder run built by :func:`in_clause` -- only the ``?`` count is
   dynamic, never the SQL text.
3. Table and column names come from the module constants in ``retrieval.py``.
   They are never assembled from request data.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import quote

from . import config


class QueryRejected(ValueError):
    """A statement was refused before reaching SQLite."""


def _assert_single_statement(sql: str) -> str:
    """Reject stacked statements and comments in SQL text.

    All SQL in this project is a module constant. This guard catches a future
    mistake where someone concatenates something into a statement.
    """
    if not isinstance(sql, str) or not sql.strip():
        raise QueryRejected("empty SQL")
    text = sql.strip().rstrip(";").strip()
    if ";" in text:
        raise QueryRejected("SQL must contain a single statement")
    if "--" in text or "/*" in text:
        raise QueryRejected("SQL comments are not allowed")
    return text


def in_clause(count: int) -> str:
    """Return ``?,?,?`` for an ``IN`` list -- placeholders only, never values."""
    if count < 1:
        raise QueryRejected("in_clause needs at least one item")
    if count > config.MAX_IN_LIST_ITEMS:
        raise QueryRejected(f"in_clause capped at {config.MAX_IN_LIST_ITEMS} items")
    return ",".join("?" * count)


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Open ``path`` read-only. Raises QueryRejected if it is not a database."""
    if not path.exists():
        raise QueryRejected(f"database not found: {path.name}")
    uri = "file:" + quote(str(path).replace("\\", "/"), safe="/:") + "?mode=ro"
    try:
        connection = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:  # pragma: no cover - environment dependent
        raise QueryRejected(f"cannot open {path.name} read-only: {type(exc).__name__}") from None
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


class ReadOnlyDatabase:
    """One read-only connection with a bounded, parameterized query helper."""

    def __init__(self, name: str, path: Path, *, max_rows: int = config.MAX_ROWS_PER_QUERY) -> None:
        self.name = name
        self.path = path
        self.max_rows = max_rows
        self.truncated_queries: list[str] = []
        self._connection = connect_readonly(path)

    # -- lifecycle ---------------------------------------------------------
    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None  # type: ignore[assignment]

    def __enter__(self) -> "ReadOnlyDatabase":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- queries -----------------------------------------------------------
    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        """Run one bound-parameter statement and return rows as dicts."""
        statement = _assert_single_statement(sql)
        if params and "?" not in statement:
            raise QueryRejected("parameters supplied but the statement has no placeholders")
        if not isinstance(params, (tuple, list)):
            raise QueryRejected("parameters must be a tuple or list")
        cursor = self._connection.execute(statement, tuple(params))
        rows = cursor.fetchmany(self.max_rows + 1)
        cursor.close()
        if len(rows) > self.max_rows:
            # Boundary: return the bounded slice and record that we truncated.
            self.truncated_queries.append(statement.split()[0:4].__str__())
            rows = rows[: self.max_rows]
        return [dict(row) for row in rows]

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        rows = self.query(sql, params)
        if not rows:
            return None
        first = rows[0]
        return next(iter(first.values())) if first else None


class DatabaseSet:
    """Lazily opened, deterministic bundle of every dataset database."""

    def __init__(self, files: dict[str, Path] | None = None) -> None:
        self._files = dict(files or config.DB_FILES)
        self._handles: dict[str, ReadOnlyDatabase] = {}

    def get(self, name: str) -> ReadOnlyDatabase:
        if name not in self._files:
            # Name comes from our own constants; an unknown key is a bug.
            raise QueryRejected(f"unknown database key: {name}")
        if name not in self._handles:
            self._handles[name] = ReadOnlyDatabase(name, self._files[name])
        return self._handles[name]

    def close(self) -> None:
        for handle in self._handles.values():
            handle.close()
        self._handles.clear()

    def __enter__(self) -> "DatabaseSet":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @property
    def truncated(self) -> dict[str, int]:
        return {name: len(db.truncated_queries) for name, db in self._handles.items() if db.truncated_queries}


def chunked(items: Iterable[Any], size: int = config.MAX_IN_LIST_ITEMS) -> Iterable[list[Any]]:
    """Split values into bounded batches for ``IN (...)`` queries."""
    batch: list[Any] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
