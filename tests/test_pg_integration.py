"""Live PostgreSQL integration tests — disposable data only.

Requires LEARNAI_PG_TEST_URL pointing at the ISOLATED learnai_p3_test
database (never neondb/production). Creates prefixed throwaway rows and
deletes them afterwards. Skipped entirely when the env var is absent.
"""
import os
import unittest
import uuid

try:
    from tests.postgres_test_config import disposable_pg_url
except ModuleNotFoundError:
    from postgres_test_config import disposable_pg_url

PG_URL = disposable_pg_url(os.environ, "LEARNAI_PG_TEST_URL")


@unittest.skipUnless(PG_URL, "LEARNAI_PG_TEST_URL not set — skipping PG integration")
class TestPgLiveFlows(unittest.TestCase):
    """Exercise real data.py functions through the postgres backend."""

    @classmethod
    def setUpClass(cls):
        cls._original_backend = os.environ.get("LEARNAI_DB_BACKEND")
        os.environ["LEARNAI_DB_BACKEND"] = "postgres"
        os.environ["DATABASE_URL"] = PG_URL
        from database import data

        cls.db = data
        # sanity: schema present, backend is postgres
        conn = data.get_connection()
        try:
            assert data._db_backend() == "postgres"
            assert data._table_exists(conn.cursor(), "students")
        finally:
            conn.close()
        cls.tag = "pgtest_" + uuid.uuid4().hex[:8]
        cls.created_student_ids = []

    @classmethod
    def tearDownClass(cls):
        # remove disposable rows (children first)
        conn = cls.db.get_connection()
        try:
            cur = conn.cursor()
            ids = ",".join(str(i) for i in cls.created_student_ids) or "-1"
            for table in (
                "enrollments", "student_academic_profiles",
                "student_learning_preferences", "notifications",
            ):
                try:
                    cur.execute(
                        f"DELETE FROM {table} WHERE student_id IN ({ids})"
                    )
                except Exception:
                    pass
            cur.execute(
                "DELETE FROM students WHERE email LIKE ?",
                (cls.tag + "%",),
            )
            conn.commit()
        finally:
            conn.close()
        if cls._original_backend is None:
            os.environ.pop("LEARNAI_DB_BACKEND", None)
        else:
            os.environ["LEARNAI_DB_BACKEND"] = cls._original_backend

    def _new_student(self):
        email = f"{self.tag}_{uuid.uuid4().hex[:6]}@example.test"
        sid = self.db.register_student(
            name="PG Test Student", email=email, password="TestPass123!"
        )
        self.created_student_ids.append(sid)
        return sid, email

    def test_01_register_student_lastrowid_and_login(self):
        sid, email = self._new_student()
        self.assertIsInstance(sid, int)
        self.assertGreater(sid, 0)
        row = self.db.login_student(email, "TestPass123!")
        self.assertIsNotNone(row)

    def test_02_duplicate_email_raises_integrity_error(self):
        import sqlite3

        sid, email = self._new_student()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.register_student(
                name="Dup", email=email, password="x" * 12
            )

    def test_03_enroll_and_progress_read(self):
        sid, _ = self._new_student()
        # pick any existing course id (schema is empty of data; create none —
        # enroll should handle missing course gracefully or we insert fixture)
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute("SELECT id FROM courses LIMIT 1")
            row = cur.fetchone()
        finally:
            conn.close()
        if row is None:
            self.skipTest("no courses in test DB")
        course_id = row[0]
        self.db.enroll_student_in_course(sid, course_id)
        enrollments = self.db.get_student_enrollments(sid)
        self.assertTrue(any(e.get("course_id") == course_id for e in enrollments))

    def test_04_transaction_rollback_on_error(self):
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute("BEGIN")
            cur.execute(
                "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
                ("Rollback", f"{self.tag}_rb@example.test", "x" * 20),
            )
            conn.rollback()
            row = cur.execute(
                "SELECT id FROM students WHERE email = ?",
                (f"{self.tag}_rb@example.test",),
            ).fetchone()
            self.assertIsNone(row)
        finally:
            conn.close()

    def test_05_timestamp_and_text_roundtrip(self):
        sid, _ = self._new_student()
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            row = cur.execute(
                "SELECT created_at FROM students WHERE id = ?", (sid,)
            ).fetchone()
            self.assertIsInstance(row[0], str)  # sqlite-like TEXT timestamp
            self.assertRegex(row[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
        finally:
            conn.close()

    def test_06_cooldown_upsert_pattern(self):
        # exercises the rewritten ON CONFLICT cooldown path on PG
        conn = self.db.get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO exam_gen_cooldowns (course_id, kind, failed_at) "
                "VALUES (?, ?, ?) ON CONFLICT(course_id, kind) DO UPDATE SET "
                "failed_at = excluded.failed_at",
                (999999, "paper", 1.0),
            )
            cur.execute(
                "INSERT INTO exam_gen_cooldowns (course_id, kind, failed_at) "
                "VALUES (?, ?, ?) ON CONFLICT(course_id, kind) DO UPDATE SET "
                "failed_at = excluded.failed_at",
                (999999, "paper", 2.0),
            )
            row = cur.execute(
                "SELECT failed_at FROM exam_gen_cooldowns "
                "WHERE course_id = ? AND kind = ?",
                (999999, "paper"),
            ).fetchone()
            self.assertEqual(row[0], 2.0)
            cur.execute(
                "DELETE FROM exam_gen_cooldowns WHERE course_id = ?", (999999,)
            )
            conn.commit()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
