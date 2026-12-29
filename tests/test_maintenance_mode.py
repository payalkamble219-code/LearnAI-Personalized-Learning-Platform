"""Maintenance-mode write guard tests (disposable SQLite DB, synthetic data).

Covers: normal-mode writes, blocked mutations of every class, allowed reads,
bootstrap/idempotent DDL, transaction cleanliness, and the commit() second
line of defence. No live database, no real student data, no SMTP.
"""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from database.maintenance import (
    GuardedSQLiteConnection,
    MaintenanceModeError,
    assert_sql_allowed,
    maintenance_mode,
)

_FLAG = "LEARNAI_MAINTENANCE_MODE"


class MaintenanceModeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-maint-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop(_FLAG, None)
        self._demo = {n: getattr(db, n) for n in (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
        for n in self._demo:
            setattr(db, n, "")
        self.addCleanup(self._restore_demo)
        db.create_tables()
        conn = db.get_connection()
        try:
            self.sid = conn.execute(
                "INSERT INTO students (name,email,password) "
                "VALUES ('M','m@x.com','h')").lastrowid
            conn.commit()
        finally:
            conn.close()

    def _restore_demo(self):
        for n, v in self._demo.items():
            setattr(db, n, v)

    def _set_flag(self, value):
        if value is None:
            os.environ.pop(_FLAG, None)
        else:
            os.environ[_FLAG] = value

    # --- flag parsing -------------------------------------------------
    def test_flag_parsing(self):
        for v in ("true", "1", "yes", "on", "TRUE", " On "):
            self._set_flag(v)
            self.assertTrue(maintenance_mode(), v)
        for v in (None, "", "false", "0", "off", "no", "random"):
            self._set_flag(v)
            self.assertFalse(maintenance_mode(), v)

    # --- normal mode --------------------------------------------------
    def test_normal_mode_permits_writes(self):
        conn = db.get_connection()
        try:
            conn.execute(
                "INSERT INTO students (name,email,password) "
                "VALUES ('N','n@x.com','h')")
            conn.commit()
            n = conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
            self.assertEqual(n, 2)
        finally:
            conn.close()

    # --- blocked mutations ---------------------------------------------
    def test_maintenance_blocks_all_write_kinds(self):
        self._set_flag("true")
        conn = db.get_connection()
        try:
            for sql in (
                "INSERT INTO students (name,email,password) VALUES ('X','x@x.com','h')",
                "UPDATE students SET name='Y' WHERE id=?",
                "DELETE FROM students WHERE id=?",
                "REPLACE INTO students (name,email,password) VALUES ('R','r@x.com','h')",
                "DROP TABLE students",
                "ALTER TABLE students ADD COLUMN z TEXT",
                "CREATE TABLE evil (id INTEGER)",
                "VACUUM",
                "ATTACH DATABASE 'x.db' AS x",
                "PRAGMA foreign_keys = OFF",
                "PRAGMA journal_mode = DELETE",
                "PRAGMA writable_schema = ON",
            ):
                params = (self.sid,) if "?" in sql else ()
                with self.assertRaises(MaintenanceModeError, msg=sql):
                    conn.execute(sql, params)
            with self.assertRaises(MaintenanceModeError):
                conn.cursor().executemany(
                    "INSERT INTO students (name,email,password) VALUES (?,?,?)",
                    [("E1", "e1@x.com", "h"), ("E2", "e2@x.com", "h")])
            with self.assertRaises(MaintenanceModeError):
                conn.executescript(
                    "CREATE TABLE IF NOT EXISTS ok_t (id INTEGER);"
                    "INSERT INTO ok_t VALUES (1);")
        finally:
            conn.close()
        # nothing was written
        conn = db.get_connection()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM students").fetchone()[0], 1)
            self.assertIsNone(conn.execute(
                "SELECT name FROM sqlite_master WHERE name='evil'").fetchone())
        finally:
            conn.close()

    # --- allowed reads --------------------------------------------------
    def test_maintenance_allows_reads_and_safe_ddl(self):
        self._set_flag("true")
        conn = db.get_connection()
        try:
            # bootstrap pragmas issued by get_connection itself already ran
            cur = conn.cursor()
            cur.execute("SELECT id, name FROM students WHERE id = ?", (self.sid,))
            self.assertEqual(cur.fetchone()[1], "M")
            cur.execute("PRAGMA table_info(students)")
            self.assertTrue(cur.fetchall())
            cur.execute("PRAGMA quick_check")
            self.assertEqual(cur.fetchone()[0], "ok")
            # idempotent schema DDL used by create_tables() every call
            cur.execute("CREATE TABLE IF NOT EXISTS students (id INTEGER)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_x ON students(id)")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("ROLLBACK")
        finally:
            conn.close()
        # application-level read path works end-to-end
        student = db.get_student_by_id(self.sid)
        self.assertEqual(student["name"], "M")

    # --- transaction cleanliness ---------------------------------------
    def test_blocked_write_leaves_no_partial_state(self):
        self._set_flag("true")
        conn = db.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            with self.assertRaises(MaintenanceModeError):
                conn.execute(
                    "INSERT INTO students (name,email,password) "
                    "VALUES ('Z','z@x.com','h')")
            conn.rollback()
        finally:
            conn.close()
        conn = db.get_connection()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM students").fetchone()[0], 1)
        finally:
            conn.close()

    # --- commit() second line of defence --------------------------------
    def test_commit_guard_catches_pre_flag_write(self):
        conn = db.get_connection()
        try:
            conn.execute(
                "INSERT INTO students (name,email,password) "
                "VALUES ('Pre','pre@x.com','h')")
            self._set_flag("true")  # flag flips mid-transaction
            with self.assertRaises(MaintenanceModeError):
                conn.commit()
        finally:
            conn.close()
        conn = db.get_connection()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM students").fetchone()[0], 1)
        finally:
            conn.close()

    # --- executescript hard block (regression for confirmed bypass) ------
    def test_executescript_blocked_no_statement_runs(self):
        """executescript must raise before ANY statement executes."""
        self._set_flag("true")
        conn = db.get_connection()
        try:
            with self.assertRaises(MaintenanceModeError):
                conn.executescript(
                    "CREATE TABLE IF NOT EXISTS ok_t (id INTEGER);"
                    "INSERT INTO ok_t VALUES (1);")
        finally:
            conn.close()
        conn = db.get_connection()
        try:
            self.assertIsNone(conn.execute(
                "SELECT name FROM sqlite_master WHERE name='ok_t'").fetchone())
        finally:
            conn.close()

    def test_confirmed_executescript_exploit_blocked(self):
        """Regression: exact payload from security review must not write.

        SQLite parses 'a--b' as a string literal; the old regex stripper
        treated -- as a comment and hid the INSERT. The tokenizer fix plus
        the unconditional executescript block close this.
        """
        self._set_flag("true")
        conn = db.get_connection()
        try:
            payload = (
                "SELECT 'a--b'; "
                "INSERT INTO students (name,email,password) "
                "VALUES ('PWN','pwn@x.com','h'); --'"
            )
            with self.assertRaises(MaintenanceModeError):
                conn.executescript(payload)
        finally:
            conn.close()
        conn = db.get_connection()
        try:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM students").fetchone()[0], 1)
        finally:
            conn.close()

    def test_executescript_normal_mode_unchanged(self):
        conn = db.get_connection()
        try:
            conn.executescript(
                "CREATE TABLE IF NOT EXISTS ok_t (id INTEGER);"
                "INSERT INTO ok_t VALUES (1);")
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM ok_t").fetchone()[0], 1)
        finally:
            conn.close()

    # --- tokenizer: literals cannot hide writes ---------------------------
    def test_tokenizer_comment_marker_inside_literal(self):
        self._set_flag("true")
        with self.assertRaises(MaintenanceModeError):
            assert_sql_allowed(
                "SELECT 'a--b'; INSERT INTO students (name) VALUES ('x')")
        # semicolon inside a literal cannot split/hide anything
        assert_sql_allowed("SELECT 'a;b' FROM students")
        # block comment containing fake literal cannot hide a write
        with self.assertRaises(MaintenanceModeError):
            assert_sql_allowed(
                "/* ' */ INSERT INTO students (name) VALUES ('x')")
        # doubled-quote escape inside literal
        with self.assertRaises(MaintenanceModeError):
            assert_sql_allowed(
                "SELECT 'it''s -- trick'; DELETE FROM students")
        # line comment at end of a write statement still blocked
        with self.assertRaises(MaintenanceModeError):
            assert_sql_allowed(
                "UPDATE students SET name='x' -- trailing comment")
        # write keyword inside a real literal is NOT a write
        assert_sql_allowed("SELECT 'DELETE FROM students' AS note")

    # --- read-only pages must not run migrations/seeding ------------------
    def test_create_tables_and_reads_work_in_maintenance(self):
        """Regression: homepage path (create_tables -> read) must not hit
        migrate_academic_schema INSERT OR IGNORE or any write."""
        # Simulate a fresh process: per-process ready-set is empty.
        db._SCHEMA_READY_PATHS.discard(os.path.abspath(db.DB_PATH))
        self._set_flag("true")
        db.create_tables()  # must not raise
        self.assertEqual(
            db.get_featured_courses(limit=3).__class__, list)
        student = db.get_student_by_id(self.sid)
        self.assertEqual(student["name"], "M")

    def test_maintenance_skips_migrations_and_seeding(self):
        """No INSERT OR IGNORE / ALTER / seed writes occur in maintenance."""
        self._set_flag("true")
        conn = db.get_connection()
        try:
            before = conn.execute(
                "SELECT COUNT(*) FROM academic_programs").fetchone()[0]
        finally:
            conn.close()
        db.create_tables()
        conn = db.get_connection()
        try:
            after = conn.execute(
                "SELECT COUNT(*) FROM academic_programs").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(before, after)

    # --- maintenance_schema_present probe ---------------------------------
    def test_schema_probe_uninitialized_db(self):
        """Fresh DB reports not-ready; app renders maintenance-only page."""
        fresh = str(Path(self.temp_dir.name) / "empty.db")
        with patch.object(db, "DB_PATH", fresh):
            db._SCHEMA_READY_PATHS.discard(os.path.abspath(fresh))
            self._set_flag("true")
            self.assertFalse(db.maintenance_schema_present())
            with self.assertRaises(MaintenanceModeError):
                db.create_tables()

    def test_schema_probe_initialized_db(self):
        """Migrated DB reports ready; read paths keep working."""
        self._set_flag("true")
        self.assertTrue(db.maintenance_schema_present())
        db.create_tables()
        self.assertEqual(db.get_student_by_id(self.sid)["name"], "M")

    # --- fresh database fail-fast -----------------------------------------
    def test_fresh_db_schema_init_fails_clean_in_maintenance(self):
        """Uninitialized DB + maintenance -> error before any DDL runs."""
        fresh = str(Path(self.temp_dir.name) / "fresh.db")
        with patch.object(db, "DB_PATH", fresh):
            db._SCHEMA_READY_PATHS.discard(os.path.abspath(fresh))
            self._set_flag("true")
            with self.assertRaises(MaintenanceModeError):
                db.create_tables()
            # No partial schema: the file may exist (SQLite header pages)
            # but must contain zero user tables.
            if os.path.exists(fresh):
                probe = sqlite3.connect(f"file:{fresh}?mode=ro", uri=True)
                try:
                    n = probe.execute(
                        "SELECT COUNT(*) FROM sqlite_master "
                        "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchone()[0]
                finally:
                    probe.close()
                self.assertEqual(n, 0)

    # --- error type compatibility ----------------------------------------
    def test_error_is_sqlite3_operational_error(self):
        self.assertTrue(issubclass(MaintenanceModeError, sqlite3.OperationalError))
        self.assertTrue(issubclass(MaintenanceModeError, sqlite3.Error))
        self.assertIn("maintenance mode", str(MaintenanceModeError()))

    # --- factory wiring ---------------------------------------------------
    def test_get_connection_returns_guarded_connection(self):
        conn = db.get_connection()
        try:
            self.assertIsInstance(conn, GuardedSQLiteConnection)
            self.assertIsInstance(conn.cursor()._cursor, sqlite3.Cursor)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
