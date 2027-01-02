"""PostgreSQL backend for LearnAI.

SQLite remains the default backend (LEARNAI_DB_BACKEND=sqlite). When
LEARNAI_DB_BACKEND=postgres, database.data.get_connection() returns a
PooledWrappedPGConnection from this module: placeholder translation,
RETURNING-id lastrowid emulation, INSERT OR IGNORE/COLLATE/BEGIN
translation, information_schema helpers, psycopg->sqlite3 error mapping,
and connection-pool checkout/checkin on close().

Configuration (never hardcode credentials):
    DATABASE_URL            — Neon pooled connection string (env or Streamlit secrets)
    LEARNAI_PG_POOL_MIN     — pool min size (default 1)
    LEARNAI_PG_POOL_MAX     — pool max size (default 5)
    LEARNAI_PG_CONNECT_TIMEOUT — seconds (default 10)
"""

from __future__ import annotations

import atexit
import os
import re
import threading
from datetime import date, datetime

from utils.config import get_config_value
from database.maintenance import (
    MaintenanceModeError,
    assert_sql_allowed,
    is_mutating_sql,
    maintenance_mode,
)


class PGNotConfigured(RuntimeError):
    """Raised when DATABASE_URL is missing."""


class PGUnavailable(RuntimeError):
    """Raised when psycopg / psycopg_pool is not installed."""


def database_url() -> str:
    """Return the configured PostgreSQL URL, or raise PGNotConfigured."""
    url = get_config_value("DATABASE_URL").strip()
    if not url:
        raise PGNotConfigured(
            "DATABASE_URL is not configured. Set it via environment variable "
            "or Streamlit secrets (never commit it)."
        )
    return url


def _import_psycopg():
    try:
        import psycopg  # noqa: PLC0415

        return psycopg
    except ImportError as error:  # pragma: no cover - dependency guard
        raise PGUnavailable(
            "psycopg v3 is required for the PostgreSQL backend. "
            "Install with: pip install 'psycopg[binary]>=3.2,<3.3'"
        ) from error


def get_pg_connection():
    """Open a single psycopg v3 connection (autocommit OFF).

    Mirrors the contract of database.data.get_connection(): callers execute
    SQL and commit/rollback explicitly.
    """
    psycopg = _import_psycopg()
    timeout = int(get_config_value("LEARNAI_PG_CONNECT_TIMEOUT", "10") or "10")
    return psycopg.connect(
        database_url(),
        autocommit=False,
        connect_timeout=timeout,
        application_name="learnai",
    )


_pool = None
_pool_lock = threading.Lock()


def get_pg_pool():
    """Return a lazily-created psycopg_pool.ConnectionPool singleton."""
    global _pool
    if _pool is not None:
        return _pool
    with _pool_lock:
        if _pool is not None:
            return _pool
        try:
            from psycopg_pool import ConnectionPool  # noqa: PLC0415
        except ImportError as error:  # pragma: no cover
            raise PGUnavailable(
                "psycopg_pool is required for pooled PostgreSQL connections."
            ) from error
        min_size = int(get_config_value("LEARNAI_PG_POOL_MIN", "1") or "1")
        max_size = int(get_config_value("LEARNAI_PG_POOL_MAX", "5") or "5")
        timeout = int(get_config_value("LEARNAI_PG_CONNECT_TIMEOUT", "10") or "10")
        _pool = ConnectionPool(
            database_url(),
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            # Validate each pooled connection on checkout: Neon idle-kills
            # TCP connections server-side, and without this check a stale
            # (half-open) connection reaches the caller and fails on first
            # query with "the connection is lost". check_connection issues
            # a trivial roundtrip; dead conns are discarded and retried.
            check=ConnectionPool.check_connection,
            kwargs={
                "autocommit": False,
                "application_name": "learnai",
                # Bound dead-peer detection: Neon idle-kills TCP connections
                # server-side, and a half-open socket can hang
                # check_connection's roundtrip until kernel TCP timeout.
                # These libpq keepalive/user-timeout params make the OS
                # declare the peer dead in ~60s/~15s so the pool discards
                # and replaces the connection instead of stalling.
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
                "tcp_user_timeout": 15000,
            },
            open=True,
        )
        # Close workers before interpreter thread teardown so pool.__del__
        # doesn't emit PythonFinalizationError noise at shutdown.
        atexit.register(close_pg_pool)
        return _pool


def close_pg_pool() -> None:
    """Close the shared pool if it exists (used by tests/shutdown hooks)."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def translate_placeholders(sql: str) -> str:
    """Translate sqlite-style '?' placeholders to psycopg '%s'.

    Prototype-grade translator: skips '?' inside single-quoted string
    literals, double-quoted identifiers and SQL comments so literal question
    marks are preserved. Does NOT handle %-escapes or other dialect rules —
    full query porting happens in Phase 3.
    """
    out = []
    i = 0
    n = len(sql)
    state = "normal"  # normal | sq | dq | line_comment | block_comment
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if state == "normal":
            if ch == "'":
                state = "sq"
                out.append(ch)
            elif ch == '"':
                state = "dq"
                out.append(ch)
            elif ch == "-" and nxt == "-":
                state = "line_comment"
                out.append(ch)
            elif ch == "/" and nxt == "*":
                state = "block_comment"
                out.append(ch)
            elif ch == "?":
                out.append("%s")
            else:
                out.append(ch)
        elif state == "sq":
            out.append(ch)
            if ch == "'":
                if nxt == "'":  # escaped quote ''
                    out.append(nxt)
                    i += 1
                else:
                    state = "normal"
        elif state == "dq":
            out.append(ch)
            if ch == '"':
                if nxt == '"':
                    out.append(nxt)
                    i += 1
                else:
                    state = "normal"
        elif state == "line_comment":
            out.append(ch)
            if ch == "\n":
                state = "normal"
        elif state == "block_comment":
            out.append(ch)
            if ch == "*" and nxt == "/":
                out.append(nxt)
                i += 1
                state = "normal"
        i += 1
    return "".join(out)


_BEGIN_IMMEDIATE_RE = re.compile(r"\bBEGIN\s+(?:IMMEDIATE|EXCLUSIVE)\b", re.I)
_INSERT_OR_IGNORE_RE = re.compile(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", re.I)
_COLLATE_NOCASSE_RE = re.compile(
    r"\b([A-Za-z_][\w]*\.[A-Za-z_]\w*|[A-Za-z_]\w*)\s+COLLATE\s+NOCASE\b",
    re.I,
)
_INSERT_INTO_RE = re.compile(
    r'^\s*INSERT\s+INTO\s+"?([A-Za-z_][A-Za-z0-9_]*)"?', re.I
)
_RETURNING_RE = re.compile(r"\bRETURNING\b", re.I)


def translate_sql(sql: str) -> str:
    """Translate SQLite-dialect SQL to PostgreSQL.

    Phase 4 coverage:
      - '?' placeholders -> '%s' (literal-safe)
      - BEGIN IMMEDIATE/EXCLUSIVE -> BEGIN
      - INSERT OR IGNORE INTO -> INSERT INTO ... ON CONFLICT DO NOTHING
      - '<expr> COLLATE NOCASE' -> 'LOWER(<expr>)'

    NOT handled here (needs schema knowledge or per-site rewrites):
      - INSERT OR REPLACE (rewritten explicitly in data.py)
      - cursor.lastrowid (handled by WrappedPGCursor via RETURNING id)
      - PRAGMA / sqlite_master (backend-aware helpers in data.py)
    """
    sql = translate_placeholders(sql)
    sql = _BEGIN_IMMEDIATE_RE.sub("BEGIN", sql)
    if _INSERT_OR_IGNORE_RE.search(sql):
        sql = _INSERT_OR_IGNORE_RE.sub("INSERT INTO", sql)
        stripped = sql.rstrip()
        suffix = ""
        if stripped.endswith(";"):
            stripped = stripped[:-1]
            suffix = ";"
        sql = stripped + " ON CONFLICT DO NOTHING" + suffix
    sql = _COLLATE_NOCASSE_RE.sub(r"LOWER(\1)", sql)
    return sql


class PGBackendUnavailable(RuntimeError):
    """Raised when the PostgreSQL backend is selected but unusable."""


class _LastRowIdUnsupported(AttributeError):
    pass


# ---------------------------------------------------------------------------
# Error mapping: psycopg errors -> sqlite3 exceptions so existing
# `except sqlite3.Error / IntegrityError / OperationalError` handlers in the
# views keep working unchanged on the postgres backend.
# ---------------------------------------------------------------------------

def _map_pg_error(error):
    """Convert a psycopg.Error into the closest sqlite3 exception."""
    import sqlite3  # local import keeps module import-light

    try:
        from psycopg import errors as pg_errors  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        return sqlite3.OperationalError(str(error))

    integrity_types = (
        pg_errors.UniqueViolation,
        pg_errors.ForeignKeyViolation,
        pg_errors.NotNullViolation,
        pg_errors.CheckViolation,
    )
    if isinstance(error, integrity_types):
        return sqlite3.IntegrityError(str(error))
    return sqlite3.OperationalError(str(error))


def _raise_mapped(error):
    mapped = _map_pg_error(error)
    raise mapped from error


# ---------------------------------------------------------------------------
# Value conversion: make psycopg rows look like sqlite3 rows.
#   - bytea (memoryview) -> bytes          (sqlite BLOB -> bytes)
#   - timestamp        -> 'YYYY-MM-DD HH:MM:SS[.ffffff]' str (sqlite TEXT)
#   - date             -> 'YYYY-MM-DD' str
# ---------------------------------------------------------------------------

def _convert_value(value):
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, datetime):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _convert_row(row):
    if row is None:
        return None
    if isinstance(row, (tuple, list)):
        return tuple(_convert_value(v) for v in row)
    return _convert_value(row)


# ---------------------------------------------------------------------------
# Schema cache: which tables have an `id` column (needed for RETURNING id).
# ---------------------------------------------------------------------------

_ID_TABLE_CACHE: set | None = None
_ID_TABLE_CACHE_LOCK = threading.Lock()


def _tables_with_id_column(raw_connection) -> set:
    """Return the set of public tables that have an `id` column."""
    global _ID_TABLE_CACHE
    if _ID_TABLE_CACHE is not None:
        return _ID_TABLE_CACHE
    with _ID_TABLE_CACHE_LOCK:
        if _ID_TABLE_CACHE is None:
            try:
                cur = raw_connection.execute(
                    "SELECT table_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND column_name = 'id'"
                )
                _ID_TABLE_CACHE = {r[0] for r in cur.fetchall()}
            except Exception:
                _ID_TABLE_CACHE = set()
    return _ID_TABLE_CACHE


def _table_has_id_column(raw_connection, table_name: str) -> bool:
    """Check one table directly when a stale/global cache may not include it."""
    if table_name in _tables_with_id_column(raw_connection):
        return True
    try:
        cur = raw_connection.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = 'public' "
            "AND table_name = %s AND column_name = 'id'",
            (table_name,),
        )
        found = cur.fetchone() is not None
        if found:
            global _ID_TABLE_CACHE
            with _ID_TABLE_CACHE_LOCK:
                if _ID_TABLE_CACHE is None:
                    _ID_TABLE_CACHE = set()
                _ID_TABLE_CACHE.add(table_name)
        return found
    except Exception:
        return False


class WrappedPGCursor:
    """Cursor wrapper translating '?'->'%s' and emulating sqlite3 semantics.

    - execute/executemany return ``self`` (like sqlite3 cursors)
    - INSERT statements on tables with an ``id`` column get
      ``RETURNING id`` appended transparently; the returned id is exposed via
      ``lastrowid`` and consumed so fetch* still behaves like SQLite
    - fetched values are converted to sqlite-like Python types
    - psycopg errors are re-raised as sqlite3 exceptions
    """

    def __init__(self, cursor, raw_connection=None, owner=None):
        self._cursor = cursor
        self._raw_connection = raw_connection or getattr(cursor, "connection", None)
        self._owner = owner
        self._lastrowid = None

    def _mark_txn_write(self, sql):
        """Record that this connection's open transaction executed a write.

        Called only after a statement succeeds, so failed statements do not
        mark the transaction. The flag is checked at commit() time against
        the maintenance flag, closing the gap where maintenance mode is
        enabled after a write started but before it commits.
        """
        if self._owner is not None and is_mutating_sql(sql):
            self._owner._txn_writes = True

    # -- internal ---------------------------------------------------------

    def _run(self, fn, sql, params):
        try:
            return fn(sql, params)
        except Exception as error:  # noqa: BLE001 - re-raised mapped below
            try:
                import psycopg  # noqa: PLC0415,F401
            except ImportError:
                raise
            if _is_psycopg_error(error):
                _raise_mapped(error)
            raise

    def _maybe_append_returning(self, sql: str):
        """Append RETURNING id for INSERTs on id-PK tables. Returns bool."""
        match = _INSERT_INTO_RE.match(sql)
        if not match or _RETURNING_RE.search(sql):
            return False
        table = match.group(1)
        if self._raw_connection is None:
            return False
        if not _table_has_id_column(self._raw_connection, table):
            return False
        return True

    # -- sqlite3-like API --------------------------------------------------

    def execute(self, sql, params=None):
        assert_sql_allowed(sql)
        translated = translate_sql(sql)
        wants_id = self._maybe_append_returning(translated)
        if wants_id:
            translated = translated.rstrip().rstrip(";") + " RETURNING id"
        self._run(self._cursor.execute, translated, params)
        if wants_id:
            rows = self._cursor.fetchall()
            self._lastrowid = _convert_value(rows[-1][0]) if rows else None
        self._mark_txn_write(sql)
        return self

    def executemany(self, sql, params_seq):
        assert_sql_allowed(sql)
        translated = translate_sql(sql)
        self._run_many(self._cursor.executemany, translated, params_seq)
        self._mark_txn_write(sql)
        return self

    def _run_many(self, fn, sql, params_seq):
        try:
            return fn(sql, params_seq)
        except Exception as error:  # noqa: BLE001
            if _is_psycopg_error(error):
                _raise_mapped(error)
            raise

    def fetchone(self):
        return _convert_row(self._cursor.fetchone())

    def fetchall(self):
        return [_convert_row(r) for r in self._cursor.fetchall()]

    def fetchmany(self, size=None):
        rows = self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)
        return [_convert_row(r) for r in rows]

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def description(self):
        return self._cursor.description

    @property
    def lastrowid(self):
        if self._lastrowid is None:
            raise _LastRowIdUnsupported(
                "cursor.lastrowid is only available after an INSERT on a "
                "table with an id column (RETURNING id)."
            )
        return self._lastrowid

    def __iter__(self):
        return (_convert_row(r) for r in self._cursor)

    def close(self):
        return self._cursor.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._cursor.close()
        return False


def _is_psycopg_error(error) -> bool:
    try:
        import psycopg  # noqa: PLC0415

        return isinstance(error, psycopg.Error)
    except ImportError:  # pragma: no cover
        return False


class WrappedPGConnection:
    """Connection wrapper exposing the sqlite3-style API used by data.py.

    Supports: execute, cursor, commit, rollback, close, in_transaction,
    context-manager protocol. All SQL passes through translate_sql().
    """

    def __init__(self, connection):
        self._conn = connection
        # True while the open transaction has executed at least one write.
        # Set by WrappedPGCursor after successful mutating statements;
        # cleared on commit/rollback. Used by commit() to refuse persisting
        # writes that started before maintenance mode was enabled.
        self._txn_writes = False

    def execute(self, sql, params=None):
        assert_sql_allowed(sql)
        try:
            cursor = self._conn.execute(translate_sql(sql), params)
        except Exception as error:  # noqa: BLE001 - mapped below
            if _is_psycopg_error(error):
                _raise_mapped(error)
            raise
        if is_mutating_sql(sql):
            self._txn_writes = True
        return WrappedPGCursor(cursor, self._conn, owner=self)

    def cursor(self):
        return WrappedPGCursor(self._conn.cursor(), self._conn, owner=self)

    def executemany(self, sql, params_seq):
        assert_sql_allowed(sql)
        return self.cursor().executemany(sql, params_seq)

    def commit(self):
        if self._txn_writes and maintenance_mode():
            # A write executed while maintenance was off is pending in this
            # transaction and maintenance has since been enabled: roll back
            # rather than persist it.
            self._conn.rollback()
            self._txn_writes = False
            raise MaintenanceModeError()
        result = self._conn.commit()
        self._txn_writes = False
        return result

    def rollback(self):
        self._txn_writes = False
        return self._conn.rollback()

    def close(self):
        return self._conn.close()

    @property
    def in_transaction(self):
        # psycopg3 TransactionStatus: IDLE means no transaction is open.
        return self._conn.info.transaction_status.name != "IDLE"

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()
        return False


def get_wrapped_pg_connection():
    """Return a WrappedPGConnection for the configured DATABASE_URL."""
    return WrappedPGConnection(get_pg_connection())


def get_wrapped_pg_pool_connection():
    """Return a context-managed pooled connection wrapper.

    Usage: with get_wrapped_pg_pool_connection() as conn: ...
    """
    pool = get_pg_pool()
    return _PooledConnectionContext(pool)


class PooledWrappedPGConnection(WrappedPGConnection):
    """WrappedPGConnection checked out from the shared ConnectionPool.

    Preserves the sqlite3-style contract used by data.py: callers invoke
    commit()/rollback() explicitly and always call close(). close()
    rolls back any still-open transaction (matching sqlite3 close
    semantics) and returns the raw connection to the pool instead of
    closing the socket. Idempotent: a second close() is a no-op.
    """

    def __init__(self, pool, raw_connection):
        super().__init__(raw_connection)
        self._pool = pool
        self._returned = False

    def close(self):
        if self._returned:
            return
        self._returned = True
        try:
            if self._conn.info.transaction_status.name != "IDLE":
                self._conn.rollback()
        finally:
            try:
                self._pool.putconn(self._conn)
            except Exception:  # noqa: BLE001 - never leak a broken conn
                try:
                    self._conn.close()
                except Exception:  # noqa: BLE001
                    pass

    def __del__(self):
        # Best-effort safety net: if a caller forgets close(), return the
        # connection to the pool on GC instead of permanently losing the
        # pool slot. Interpreter shutdown may already have torn down the
        # pool — swallow everything.
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def get_pooled_wrapped_pg_connection():
    """Checkout a pooled WrappedPGConnection for the postgres backend.

    This is what data.get_connection() returns when
    LEARNAI_DB_BACKEND=postgres: every get_connection()/close() pair maps
    to pool getconn/putconn, giving connection reuse under concurrency.
    """
    pool = get_pg_pool()
    return PooledWrappedPGConnection(pool, pool.getconn())


class _PooledConnectionContext:
    """Context manager yielding a WrappedPGConnection from the pool."""

    def __init__(self, pool):
        self._pool = pool
        self._cm = None
        self._wrapped = None

    def __enter__(self):
        self._cm = self._pool.connection()
        raw = self._cm.__enter__()
        self._wrapped = WrappedPGConnection(raw)
        return self._wrapped

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is None:
                self._wrapped.commit()
            else:
                self._wrapped.rollback()
        finally:
            self._cm.__exit__(exc_type, exc, tb)
        return False
