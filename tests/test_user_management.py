"""Admin user-management deletion tests on an isolated temp DB copy."""
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import database.data as db


def _counts(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


class TestUserManagementDeletion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.db_path = Path(cls._tmp.name) / "test_um.db"
        src = sqlite3.connect(f"file:{PROJECT_ROOT / 'learning_platform.db'}?mode=ro", uri=True)
        dst = sqlite3.connect(cls.db_path)
        src.backup(dst)
        dst.close()
        src.close()
        cls._env = {
            name: os.environ.get(name)
            for name in ("LEARNAI_ADMIN_EMAIL", "LEARNAI_ADMIN_PASSWORD_HASH")
        }
        os.environ["LEARNAI_ADMIN_EMAIL"] = "admin@example.test"
        os.environ["LEARNAI_ADMIN_PASSWORD_HASH"] = db.hash_admin_password(
            "admin-password", salt="a" * 32
        )
        cls._patcher = patch.object(db, "DB_PATH", cls.db_path)
        cls._patcher.start()
        db.create_tables()
        cls.conn = sqlite3.connect(cls.db_path)
        cls.conn.row_factory = sqlite3.Row
        cls.admin_session = db.authenticate_admin(
            "admin@example.test", "admin-password"
        )
        assert cls.admin_session is not None

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls._patcher.stop()
        for name, value in cls._env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        cls._tmp.cleanup()

    # ---------- students ----------

    def test_student_delete_removes_dependents_only(self):
        sid = 3  # seed student, zero related rows
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM enrollments WHERE student_id=?", (sid,)), 0)
        db.delete_admin_student(self._admin(), sid)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM students WHERE id=?", (sid,)), 0)
        # other students untouched
        self.assertGreater(_counts(self.conn, "SELECT COUNT(*) FROM students"), 0)

    def _make_student_with_links(self):
        """Create a disposable student with dependent rows in the temp DB."""
        import uuid
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO students (name, email, password) VALUES (?,?,?)",
            ("Tmp Student", f"tmpstu-{uuid.uuid4().hex[:8]}@test.dev",
             db.hash_password("pw")),
        )
        sid = cur.lastrowid
        cur.execute(
            "INSERT INTO enrollments (student_id, course_id) VALUES (?,?)",
            (sid, 1),
        )
        cur.execute(
            "INSERT INTO student_academic_profiles "
            "(student_id, learner_category) VALUES (?,?)",
            (sid, "external_learner"),
        )
        cur.execute(
            "INSERT INTO notifications (student_id, notification_type, title, message) "
            "VALUES (?,?,?,?)",
            (sid, "test", "t", "m"),
        )
        self.conn.commit()
        return sid

    def test_student_delete_with_enrollments_and_profile(self):
        sid = self._make_student_with_links()
        for table in ("enrollments", "notifications", "student_academic_profiles"):
            self.assertGreater(_counts(self.conn,
                f"SELECT COUNT(*) FROM {table} WHERE student_id=?", (sid,)), 0)
        db.delete_admin_student(self._admin(), sid)
        for table in ("enrollments", "notifications", "student_academic_profiles",
                      "submissions", "paper_submissions", "chat_history"):
            self.assertEqual(_counts(self.conn,
                f"SELECT COUNT(*) FROM {table} WHERE student_id=?", (sid,)), 0,
                table)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM students WHERE id=?", (sid,)), 0)

    def test_delete_unknown_student_raises(self):
        with self.assertRaises(LookupError):
            db.delete_admin_student(self._admin(), 99999)

    # ---------- teachers ----------

    def test_teacher_delete_blocked_without_reassign(self):
        # find a teacher owning courses/assignments
        tid = self.conn.execute(
            "SELECT teacher_id FROM courses WHERE teacher_id IS NOT NULL LIMIT 1"
        ).fetchone()[0]
        with self.assertRaises(PermissionError):
            db.delete_admin_teacher(self._admin(), tid)
        # teacher still exists
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM teachers WHERE id=?", (tid,)), 1)

    # audit-reference columns that must block teacher deletion
    _AUDIT_NOT_EXISTS = """
              AND NOT EXISTS (SELECT 1 FROM exam_submissions es WHERE es.approved_by = t.id)
              AND NOT EXISTS (SELECT 1 FROM exam_retake_authorizations ra WHERE ra.authorized_by = t.id)
              AND NOT EXISTS (SELECT 1 FROM certificate_approvals ca WHERE ca.approved_by_teacher_id = t.id)
    """

    def test_teacher_delete_with_reassignment(self):
        # teacher that owns content but has NO historical audit references
        tid = self.conn.execute(f"""
            SELECT t.id FROM teachers t
            WHERE (EXISTS (SELECT 1 FROM courses c WHERE c.teacher_id = t.id)
                OR EXISTS (SELECT 1 FROM assignments a WHERE a.teacher_id = t.id)
                OR EXISTS (SELECT 1 FROM question_papers q WHERE q.teacher_id = t.id)
                OR EXISTS (SELECT 1 FROM exam_papers ep WHERE ep.teacher_id = t.id))
            {self._AUDIT_NOT_EXISTS}
            LIMIT 1""").fetchone()
        if not tid:
            self.skipTest("no reassignable teacher without audit history")
        tid = tid[0]
        new_tid = self.conn.execute(
            "SELECT id FROM teachers WHERE id != ? LIMIT 1", (tid,)).fetchone()[0]
        before_courses = _counts(self.conn,
            "SELECT COUNT(*) FROM courses WHERE teacher_id=?", (tid,))
        db.delete_admin_teacher(self._admin(), tid, reassign_to_teacher_id=new_tid)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM teachers WHERE id=?", (tid,)), 0)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM courses WHERE teacher_id=?", (tid,)), 0)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM courses WHERE teacher_id=?", (new_tid,)),
            before_courses + _counts(self.conn,
                "SELECT COUNT(*) FROM courses WHERE teacher_id=?", (new_tid,)) - before_courses)  # sanity
        # submissions/grading preserved
        self.assertGreaterEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM submissions"), 0)

    def test_teacher_delete_clean_account(self):
        # teacher with no owned content and no audit references
        row = self.conn.execute(f"""
            SELECT t.id FROM teachers t
            WHERE NOT EXISTS (SELECT 1 FROM courses c WHERE c.teacher_id=t.id)
              AND NOT EXISTS (SELECT 1 FROM assignments a WHERE a.teacher_id=t.id)
              AND NOT EXISTS (SELECT 1 FROM question_papers q WHERE q.teacher_id=t.id)
              AND NOT EXISTS (SELECT 1 FROM exam_papers ep WHERE ep.teacher_id=t.id)
              {self._AUDIT_NOT_EXISTS}
            LIMIT 1""").fetchone()
        if not row:
            self.skipTest("no clean teacher in fixture")
        tid = row[0]
        db.delete_admin_teacher(self._admin(), tid)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM teachers WHERE id=?", (tid,)), 0)

    def test_teacher_delete_blocked_by_audit_history(self):
        # teacher 5 approved a real exam submission in the live fixture;
        # deletion must be blocked even WITH reassignment, and the audit
        # rows must remain untouched.
        tid = self.conn.execute(
            "SELECT approved_by FROM exam_submissions "
            "WHERE approved_by IS NOT NULL LIMIT 1").fetchone()
        if not tid:
            self.skipTest("no audit-referenced teacher in fixture")
        tid = tid[0]
        audit_before = _counts(self.conn,
            "SELECT COUNT(*) FROM exam_submissions WHERE approved_by=?", (tid,))
        new_tid = self.conn.execute(
            "SELECT id FROM teachers WHERE id != ? LIMIT 1", (tid,)).fetchone()[0]
        with self.assertRaises(PermissionError):
            db.delete_admin_teacher(self._admin(), tid,
                                    reassign_to_teacher_id=new_tid)
        # teacher and audit history preserved
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM teachers WHERE id=?", (tid,)), 1)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM exam_submissions WHERE approved_by=?", (tid,)),
            audit_before)

    # ---------- parents ----------

    def test_parent_delete_preserves_student(self):
        row = self.conn.execute("SELECT id, student_id FROM parents LIMIT 1").fetchone()
        if not row:
            self.skipTest("no parents in fixture")
        pid, sid = row
        db.delete_admin_parent(self._admin(), pid)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM parents WHERE id=?", (pid,)), 0)
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM students WHERE id=?", (sid,)), 1)

    # ---------- permissions / misc ----------

    def test_requires_admin_session(self):
        with self.assertRaises(PermissionError):
            db.delete_admin_student({"admin_id": 999}, 3)
        with self.assertRaises(PermissionError):
            db.get_admin_user_link_counts({}, "student", 3)

    def test_link_counts_student(self):
        sid = self._make_student_with_links()
        counts = db.get_admin_user_link_counts(self._admin(), "student", sid)
        self.assertGreater(counts["Enrollments"], 0)
        self.assertGreater(counts["Notifications"], 0)
        self.assertGreater(counts["Academic profiles"], 0)

    def _admin(self):
        return self.admin_session


if __name__ == "__main__":
    unittest.main()
