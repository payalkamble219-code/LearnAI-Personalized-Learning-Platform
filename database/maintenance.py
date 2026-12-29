"""Maintenance-mode write guard.

``LEARNAI_MAINTENANCE_MODE`` (env var or Streamlit secret) enables a
read-only window for planned operations such as the PostgreSQL cutover.
When enabled, every SQL statement passing through the database connection
wrappers is screened: read statements pass, mutating statements raise
``MaintenanceModeError`` (a ``sqlite3.OperationalError`` so existing
``except sqlite3.Error`` handlers surface a clean message).

Enforcement is at the connection/cursor layer, so it covers every write
path in ``database.data`` — direct executes, ``executemany``,
``executescript``, PRAGMA writes, ATTACH/DETACH and helper functions —
on both the SQLite and PostgreSQL backends.

Known bypasses (documented, not hidden):
- The ETL/migration scripts connect directly and are admin tools run
  deliberately; they do not go through ``get_connection()``.
- ``except Exception: pass`` blocks that swallow errors could in theory
  hide a blocked write; core write paths re-raise or return explicit
  error dicts. Commit-time ``total_changes`` guard on SQLite is a second
  line of defence.
"""
from __future__ import annotations

import re
import sqlite3

from utils.config import get_config_value

_FLAG = "LEARNAI_MAINTENANCE_MODE"
_TRUE_VALUES = {"1", "true", "yes", "on"}


def maintenance_mode() -> bool:
    """Return True when LEARNAI_MAINTENANCE_MODE is enabled."""
    return get_config_value(_FLAG, "").strip().lower() in _TRUE_VALUES


class MaintenanceModeError(sqlite3.OperationalError):
    """Raised when a write is attempted while maintenance mode is active."""

    def __init__(self):
        super().__init__(
            "LearnAI is temporarily in maintenance mode. Read-only access "
            "is available; changes are disabled until maintenance ends."
        )


# Bootstrap pragmas issued by get_connection() on every SQLite checkout.
# They are connection-scoped settings (foreign-key enforcement, WAL mode —
# already the live mode) and do not mutate table data, so they are allowed.
_SAFE_PRAGMA_RE = re.compile(
    r"^\s*PRAGMA\s+(?:foreign_keys\s*=\s*ON|journal_mode\s*=\s*WAL)\s*;?\s*$",
    re.IGNORECASE,
)
_PRAGMA_ASSIGN_RE = re.compile(r"^\s*PRAGMA\s+\w+\s*=", re.IGNORECASE)

# Idempotent schema DDL issued by create_tables() on every call. These are
# no-ops once the schema exists and cannot modify table data, so reads keep
# working during maintenance. They could still create a missing empty
# table/index — accepted: the production schema is already applied.
_IDEMPOTENT_DDL_RE = re.compile(
    r"^\s*CREATE\s+(?:UNIQUE\s+)?(?:TABLE|INDEX)\s+IF\s+NOT\s+EXISTS\b",
    re.IGNORECASE,
)

_WRITE_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER|TRUNCATE|VACUUM|"
    r"REINDEX|ATTACH|DETACH)\b",
    re.IGNORECASE,
)

def _code_only(sql: str) -> str:
    """Return ``sql`` with literals, quoted identifiers and comments blanked.

    Character-level tokenizer matching SQLite/PostgreSQL lexical rules:
    ``'...'`` strings (``''`` escape), ``"..."`` quoted identifiers (``""``
    escape), ``--`` line comments and ``/* ... */`` block comments. String
    literals are recognized before comment markers, so ``'a--b'`` is a
    literal — never a comment — exactly as the database parses it. This
    prevents comment markers inside literals from hiding write keywords.
    """
    out = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'" or ch == '"':
            quote = ch
            j = i + 1
            while j < n:
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:
                        j += 2
                        continue
                    j += 1
                    break
                j += 1
            out.append(quote * 2)
            i = j
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i = min(i + 2, n)
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def is_mutating_sql(sql: str) -> bool:
    """Return True if ``sql`` performs a write (for commit-time tracking)."""
    if not sql:
        return False
    code = _code_only(sql)
    if _SAFE_PRAGMA_RE.match(code) or _IDEMPOTENT_DDL_RE.match(code):
        return False
    if _PRAGMA_ASSIGN_RE.match(code):
        return True
    return bool(_WRITE_RE.search(code))


def assert_sql_allowed(sql: str) -> None:
    """Raise MaintenanceModeError if ``sql`` mutates data in maintenance mode.

    No-op when maintenance mode is off. Read statements (SELECT/WITH/EXPLAIN/
    VALUES), transaction control (BEGIN/COMMIT/ROLLBACK/SAVEPOINT), read
    PRAGMAs and the two bootstrap pragmas always pass.
    """
    if not maintenance_mode() or not sql:
        return
    code = _code_only(sql)
    if _SAFE_PRAGMA_RE.match(code) or _IDEMPOTENT_DDL_RE.match(code):
        return
    if _PRAGMA_ASSIGN_RE.match(code):
        raise MaintenanceModeError()
    if _WRITE_RE.search(code):
        raise MaintenanceModeError()


def assert_sql_script_allowed(script: str) -> None:
    """Screen every statement in a multi-statement script (executescript).

    Literals/comments are tokenized before splitting on ';' so semicolons
    inside strings cannot hide a second statement.
    """
    if not maintenance_mode() or not script:
        return
    cleaned = _code_only(script)
    for stmt in cleaned.split(";"):
        if stmt.strip():
            assert_sql_allowed(stmt)


class _GuardedCursor:
    """Delegating cursor wrapper that screens every statement."""

    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, parameters=()):
        assert_sql_allowed(sql)
        self._cursor.execute(sql, parameters)
        return self

    def executemany(self, sql, parameters):
        assert_sql_allowed(sql)
        self._cursor.executemany(sql, parameters)
        return self

    def executescript(self, sql_script):
        # executescript() implicitly commits and runs each statement with
        # sqlite3's own tokenizer; there is no safe way to pre-screen it, so
        # it is unconditionally blocked while maintenance mode is active.
        if maintenance_mode():
            raise MaintenanceModeError()
        return self._cursor.executescript(sql_script)

    def __getattr__(self, name):
        return getattr(self._cursor, name)

    def __iter__(self):
        return iter(self._cursor)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._cursor.close()
        return False


class GuardedSQLiteConnection(sqlite3.Connection):
    """sqlite3.Connection factory enforcing the maintenance write guard.

    Every execute/executemany/executescript is screened; commit() refuses to
    persist any accumulated changes while maintenance mode is active.
    """

    def execute(self, sql, parameters=(), /):
        assert_sql_allowed(sql)
        return _GuardedCursor(super().execute(sql, parameters))

    def cursor(self, factory=None):
        if factory is None:
            return _GuardedCursor(super().cursor())
        return _GuardedCursor(super().cursor(factory))

    def executemany(self, sql, parameters, /):
        assert_sql_allowed(sql)
        return super().executemany(sql, parameters)

    def executescript(self, sql_script):
        # See _GuardedCursor.executescript: unconditionally blocked while
        # maintenance mode is active.
        if maintenance_mode():
            raise MaintenanceModeError()
        return super().executescript(sql_script)

    def commit(self):
        if maintenance_mode() and self.total_changes:
            self.rollback()
            raise MaintenanceModeError()
        return super().commit()
