"""Unit tests for the Phase 2 PostgreSQL backend-selection layer.

All tests use mocks/synthetics — no live database is touched. The SQLite
path must remain the default and unchanged.
"""
import os
import sqlite3
import unittest
from unittest import mock

from database import data, pg


class _FakeCursor:
    """Minimal psycopg-cursor stand-in recording translated SQL."""

    def __init__(self):
        self.queries = []
        self.executed = []
        self._rows = [(1,)]

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        return self

    def executemany(self, sql, seq):
        self.executed.append((sql, list(seq)))
        return self

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def fetchmany(self, size=None):
        return self._rows[: size or len(self._rows)]

    rowcount = 3
    description = (("id",),)

    def __iter__(self):
        return iter(self._rows)


class _FakeConnection:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.info = mock.Mock()
        self.info.transaction_status.name = "INTRANS"
        self._cursor = _FakeCursor()

    def execute(self, sql, params=None):
        return self._cursor.execute(sql, params)

    def cursor(self):
        return self._cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class TestWrappedCursor(unittest.TestCase):
    def setUp(self):
        self.raw = _FakeCursor()
        self.cur = pg.WrappedPGCursor(self.raw)

    def test_execute_translates_placeholders(self):
        self.cur.execute("SELECT * FROM t WHERE a=? AND b=?", (1, 2))
        sql, params = self.raw.executed[-1]
        self.assertEqual(sql, "SELECT * FROM t WHERE a=%s AND b=%s")
        self.assertEqual(params, (1, 2))

    def test_literal_question_mark_preserved(self):
        self.cur.execute("SELECT 'really?' WHERE id=?", (5,))
        sql, _ = self.raw.executed[-1]
        self.assertIn("'really?'", sql)
        self.assertTrue(sql.endswith("id=%s"))

    def test_executemany_translates(self):
        self.cur.executemany("INSERT INTO t (a) VALUES (?)", [(1,), (2,)])
        sql, seq = self.raw.executed[-1]
        self.assertEqual(sql, "INSERT INTO t (a) VALUES (%s)")
        self.assertEqual(seq, [(1,), (2,)])

    def test_fetch_passthrough(self):
        self.assertEqual(self.cur.fetchone(), (1,))
        self.assertEqual(self.cur.fetchall(), [(1,)])
        self.assertEqual(self.cur.rowcount, 3)
        self.assertEqual(self.cur.description, (("id",),))
        self.assertEqual(list(self.cur), [(1,)])

    def test_lastrowid_raises_loudly(self):
        with self.assertRaises(pg._LastRowIdUnsupported):
            _ = self.cur.lastrowid


class TestWrappedConnection(unittest.TestCase):
    def setUp(self):
        self.raw = _FakeConnection()
        self.conn = pg.WrappedPGConnection(self.raw)

    def test_execute_translates(self):
        self.conn.execute("UPDATE t SET x=? WHERE id=?", (9, 1))
        sql, params = self.raw._cursor.executed[-1]
        self.assertEqual(sql, "UPDATE t SET x=%s WHERE id=%s")
        self.assertEqual(params, (9, 1))

    def test_cursor_returns_wrapper(self):
        cur = self.conn.cursor()
        self.assertIsInstance(cur, pg.WrappedPGCursor)
        cur.execute("SELECT ?", (1,))
        self.assertEqual(self.raw._cursor.executed[-1][0], "SELECT %s")

    def test_commit_rollback_close(self):
        self.conn.commit()
        self.conn.rollback()
        self.conn.close()
        self.assertEqual((self.raw.commits, self.raw.rollbacks, self.raw.closed),
                         (1, 1, True))

    def test_in_transaction(self):
        self.assertTrue(self.conn.in_transaction)
        self.raw.info.transaction_status.name = "IDLE"
        self.assertFalse(self.conn.in_transaction)

    def test_context_manager_commits_on_success(self):
        with self.conn as c:
            c.execute("SELECT 1")
        self.assertEqual(self.raw.commits, 1)
        self.assertTrue(self.raw.closed)

    def test_context_manager_rolls_back_on_error(self):
        with self.assertRaises(ValueError):
            with self.conn:
                raise ValueError("boom")
        self.assertEqual(self.raw.rollbacks, 1)


class TestBackendSelection(unittest.TestCase):
    def _backend_env(self, value):
        return mock.patch.dict(
            os.environ, {"LEARNAI_DB_BACKEND": value}, clear=False
        )

    def test_default_is_sqlite(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LEARNAI_DB_BACKEND", None)
            conn = data.get_connection()
            try:
                self.assertIsInstance(conn, sqlite3.Connection)
                # sqlite PRAGMAs still applied
                fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
                self.assertEqual(fk, 1)
            finally:
                conn.close()

    def test_explicit_sqlite_unchanged(self):
        with self._backend_env("sqlite"):
            conn = data.get_connection()
            try:
                self.assertIsInstance(conn, sqlite3.Connection)
            finally:
                conn.close()

    def test_invalid_backend_falls_back_to_sqlite(self):
        with self._backend_env("oracle"):
            conn = data.get_connection()
            try:
                self.assertIsInstance(conn, sqlite3.Connection)
            finally:
                conn.close()

    def test_postgres_returns_wrapper(self):
        fake_raw = _FakeConnection()
        fake_pool = mock.Mock()
        fake_pool.getconn.return_value = fake_raw
        with self._backend_env("postgres"), mock.patch.object(
            pg, "get_pg_pool", return_value=fake_pool
        ):
            conn = data.get_connection()
            self.assertIsInstance(conn, pg.WrappedPGConnection)
            conn.execute("SELECT * FROM t WHERE id=?", (7,))
            sql, params = fake_raw._cursor.executed[-1]
            self.assertEqual(sql, "SELECT * FROM t WHERE id=%s")
            self.assertEqual(params, (7,))
            conn.close()
            fake_pool.putconn.assert_called_once_with(fake_raw)

    def test_postgres_missing_url_raises_clear_error(self):
        with self._backend_env("postgres"), mock.patch.dict(
            os.environ, {"DATABASE_URL": ""}, clear=False
        ), mock.patch.object(
            pg, "get_pg_pool", side_effect=pg.PGNotConfigured("x")
        ):
            with self.assertRaises(pg.PGNotConfigured):
                data.get_connection()


class TestPooledWrappedPGConnection(unittest.TestCase):
    """Pooled checkout/checkin semantics (mock pool, no live DB)."""

    def _make(self):
        from database.pg import PooledWrappedPGConnection

        raw = _FakeConnection()
        pool = mock.Mock()
        pool.getconn.return_value = raw
        return PooledWrappedPGConnection(pool, raw), raw, pool

    def test_close_returns_conn_to_pool(self):
        conn, raw, pool = self._make()
        conn.execute("SELECT 1")
        conn.close()
        pool.putconn.assert_called_once_with(raw)
        # raw socket NOT closed — it goes back to the pool
        self.assertFalse(raw.closed)

    def test_close_rolls_back_open_transaction(self):
        conn, raw, pool = self._make()
        conn.execute("INSERT INTO t VALUES (1)")  # fake raw reports INTRANS
        conn.close()
        self.assertGreaterEqual(raw.rollbacks, 1)
        pool.putconn.assert_called_once_with(raw)

    def test_close_is_idempotent(self):
        conn, raw, pool = self._make()
        conn.close()
        conn.close()
        self.assertEqual(pool.putconn.call_count, 1)

    def test_putconn_failure_closes_raw(self):
        conn, raw, pool = self._make()
        pool.putconn.side_effect = RuntimeError("pool closed")
        conn.close()  # must not raise; raw conn closed instead
        self.assertTrue(raw.closed)

    def test_context_manager_returns_to_pool(self):
        conn, raw, pool = self._make()
        with conn as c:
            c.execute("SELECT 1")
        pool.putconn.assert_called_once_with(raw)


class _RecordingCursor:
    def __init__(self, rows):
        self._rows = rows
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        return self

    def fetchall(self):
        return self._rows


class TestPhase4Translation(unittest.TestCase):
    def test_begin_immediate_becomes_begin(self):
        self.assertEqual(
            pg.translate_sql("BEGIN IMMEDIATE"), "BEGIN"
        )
        self.assertEqual(pg.translate_sql("begin exclusive"), "BEGIN")

    def test_insert_or_ignore_gets_on_conflict(self):
        sql = "INSERT OR IGNORE INTO t (a, b) VALUES (?, ?)"
        out = pg.translate_sql(sql)
        self.assertTrue(out.startswith("INSERT INTO t"))
        self.assertTrue(out.endswith("ON CONFLICT DO NOTHING"))
        self.assertIn("%s", out)

    def test_insert_or_ignore_trailing_semicolon(self):
        out = pg.translate_sql("INSERT OR IGNORE INTO t (a) VALUES (?);")
        self.assertTrue(out.endswith("ON CONFLICT DO NOTHING;"))

    def test_collate_nocase_becomes_lower(self):
        sql = "SELECT * FROM t ORDER BY s.name COLLATE NOCASE, s.id"
        out = pg.translate_sql(sql)
        self.assertIn("ORDER BY LOWER(s.name), s.id", out)
        self.assertNotIn("COLLATE", out)

    def test_plain_insert_untouched(self):
        sql = "INSERT INTO t (a) VALUES (?)"
        self.assertEqual(pg.translate_sql(sql), "INSERT INTO t (a) VALUES (%s)")


class _ReturningCursor(_FakeCursor):
    """Fake cursor that returns an id row when SQL has RETURNING id."""

    def __init__(self, return_id=42):
        super().__init__()
        self._return_id = return_id
        self._pending = []
        self._rows = []  # INSERT...RETURNING yields no further rows

    def execute(self, sql, params=None):
        super().execute(sql, params)
        if "RETURNING id" in sql:
            self._pending = [(self._return_id,)]
        return self

    def fetchall(self):
        rows, self._pending = self._pending, []
        return rows

    def fetchone(self):
        if self._pending:
            return self._pending.pop(0)
        return super().fetchone()


class _IdSchemaConnection(_FakeConnection):
    def execute(self, sql, params=None):
        # information_schema probe -> pretend 'students' has id
        cur = _FakeCursor()
        cur._rows = [("students",), ("courses",)]
        return cur


class TestLastRowIdEmulation(unittest.TestCase):
    def test_insert_gets_returning_and_lastrowid(self):
        raw_cur = _ReturningCursor(return_id=77)
        raw_conn = _IdSchemaConnection()
        conn = pg.WrappedPGConnection(raw_conn)
        # patch cursor() to return our returning cursor bound to raw conn
        conn._conn.cursor = lambda: raw_cur
        cur = conn.cursor()
        cur.execute("INSERT INTO students (name) VALUES (?)", ("A",))
        self.assertEqual(cur.lastrowid, 77)
        sent = raw_cur.executed[-1][0]
        self.assertIn("RETURNING id", sent)
        # fetch after insert returns nothing (sqlite parity)
        self.assertIsNone(cur.fetchone())

    def test_insert_on_conflict_do_nothing_still_returns_id(self):
        raw_cur = _ReturningCursor(return_id=88)
        raw_conn = _IdSchemaConnection()
        conn = pg.WrappedPGConnection(raw_conn)
        conn._conn.cursor = lambda: raw_cur
        cur = conn.cursor()
        cur.execute(
            "INSERT OR IGNORE INTO students (name) VALUES (?)", ("B",)
        )
        sent = raw_cur.executed[-1][0]
        self.assertIn("ON CONFLICT DO NOTHING", sent)
        self.assertIn("RETURNING id", sent)
        self.assertEqual(cur.lastrowid, 88)

    def test_select_does_not_get_returning(self):
        raw_cur = _ReturningCursor()
        raw_conn = _IdSchemaConnection()
        conn = pg.WrappedPGConnection(raw_conn)
        conn._conn.cursor = lambda: raw_cur
        cur = conn.cursor()
        cur.execute("SELECT * FROM students WHERE id = ?", (1,))
        self.assertNotIn("RETURNING", raw_cur.executed[-1][0])

    def test_lastrowid_raises_before_insert(self):
        conn = pg.WrappedPGConnection(_FakeConnection())
        cur = conn.cursor()
        with self.assertRaises(pg._LastRowIdUnsupported):
            _ = cur.lastrowid


class TestValueConversion(unittest.TestCase):
    def test_memoryview_and_datetime_converted(self):
        import datetime as _dt

        cur = pg.WrappedPGCursor(_FakeCursor())
        cur._cursor._rows = [
            (memoryview(b"pdf-bytes"), _dt.datetime(2026, 1, 2, 3, 4, 5), "x")
        ]
        row = cur.fetchone()
        self.assertEqual(row[0], b"pdf-bytes")
        self.assertEqual(row[1], "2026-01-02 03:04:05")
        self.assertEqual(row[2], "x")


class TestErrorMapping(unittest.TestCase):
    def test_unique_violation_maps_to_integrity_error(self):
        import sqlite3

        class _Boom:
            def execute(self, *a, **k):
                import psycopg

                raise psycopg.errors.UniqueViolation("dup key")

            connection = None

        cur = pg.WrappedPGCursor(_Boom())
        with self.assertRaises(sqlite3.IntegrityError):
            cur.execute("INSERT INTO t VALUES (?)", (1,))

    def test_undefined_table_maps_to_operational_error(self):
        import sqlite3

        class _Boom:
            def execute(self, *a, **k):
                import psycopg

                raise psycopg.errors.UndefinedTable("no such table")

            connection = None

        cur = pg.WrappedPGCursor(_Boom())
        with self.assertRaises(sqlite3.OperationalError):
            cur.execute("SELECT * FROM nope")


class TestTableColumnNames(unittest.TestCase):
    def test_sqlite_uses_pragma(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LEARNAI_DB_BACKEND", None)
            cur = _RecordingCursor([(0, "id", "INTEGER", 0, None, 1),
                                    (1, "name", "TEXT", 0, None, 0)])
            cols = data._table_column_names(cur, "students")
            self.assertEqual(cols, ["id", "name"])
            self.assertIn("PRAGMA table_info(students)", cur.calls[0][0])

    def test_postgres_uses_information_schema(self):
        with mock.patch.dict(
            os.environ, {"LEARNAI_DB_BACKEND": "postgres"}
        ):
            cur = _RecordingCursor([("id",), ("email",)])
            cols = data._table_column_names(cur, "students")
            self.assertEqual(cols, ["id", "email"])
            sql, params = cur.calls[0]
            self.assertIn("information_schema.columns", sql)
            self.assertEqual(params, ("students",))


if __name__ == "__main__":
    unittest.main()
