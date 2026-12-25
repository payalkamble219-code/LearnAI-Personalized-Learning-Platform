"""Role-aware auth bridge tokens: issue/validate per role, legacy compat,
and session-restore getters — disposable DB only."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_tmp = tempfile.mkdtemp()
_db_copy = Path(_tmp) / "role_tokens.db"
shutil.copy(ROOT / "learning_platform.db", _db_copy)
os.environ["LEARNAI_DB_PATH"] = str(_db_copy)

import database.data as db  # noqa: E402
from utils.session_token import (  # noqa: E402
    issue_portal_token,
    issue_student_token,
    validate_portal_token,
    validate_student_token,
)


class RoleTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = db.get_connection()
        cls.teacher = cls.conn.execute(
            "SELECT id FROM teachers LIMIT 1").fetchone()
        cls.parent = cls.conn.execute(
            "SELECT id, student_id FROM parents LIMIT 1").fetchone()
        cls.student = cls.conn.execute(
            "SELECT id FROM students LIMIT 1").fetchone()

    def test_student_token_roundtrip(self):
        tok = issue_student_token(self.student[0])
        self.assertEqual(validate_student_token(tok), self.student[0])
        v = validate_portal_token(tok)
        self.assertEqual(v["role"], "student")
        self.assertEqual(v["id"], self.student[0])

    def test_teacher_token_roundtrip(self):
        tok = issue_portal_token("teacher", tid=self.teacher[0])
        v = validate_portal_token(tok)
        self.assertEqual(v["role"], "teacher")
        self.assertEqual(v["id"], self.teacher[0])
        # teacher tokens must not validate as student tokens
        self.assertIsNone(validate_student_token(tok))

    def test_parent_token_roundtrip(self):
        tok = issue_portal_token(
            "parent", pid=self.parent[0], sid=self.parent[1])
        v = validate_portal_token(tok)
        self.assertEqual(v["role"], "parent")
        self.assertEqual(v["id"], self.parent[0])
        self.assertEqual(v["sid"], self.parent[1])

    def test_admin_token_roundtrip(self):
        sess = {"email": "a@b.c", "issued_at": 1, "expires_at": 2,
                "nonce": "n", "signature": "s"}
        tok = issue_portal_token("admin", sess=sess)
        v = validate_portal_token(tok)
        self.assertEqual(v["role"], "admin")
        self.assertEqual(v["sess"], sess)

    def test_tampered_and_garbage_tokens_rejected(self):
        tok = issue_portal_token("teacher", tid=self.teacher[0])
        self.assertIsNone(validate_portal_token(tok[:-2] + "xx"))
        self.assertIsNone(validate_portal_token("not-a-token"))
        self.assertIsNone(validate_portal_token(None))
        self.assertIsNone(validate_portal_token(123))

    def test_teacher_by_id_matches_auth_shape(self):
        t = db.get_teacher_by_id(self.teacher[0])
        self.assertIsInstance(t, dict)
        self.assertEqual(t["id"], self.teacher[0])
        for key in ("name", "email", "department", "avatar"):
            self.assertIn(key, t)
        self.assertIsNone(db.get_teacher_by_id(999999))
        self.assertIsNone(db.get_teacher_by_id("1"))

    def test_parent_session_by_id_matches_auth_shape(self):
        p, s = db.get_parent_session_by_id(self.parent[0])
        self.assertIsInstance(p, dict)
        self.assertIsInstance(s, dict)
        self.assertEqual(p["id"], self.parent[0])
        self.assertEqual(p["student_id"], s["id"])
        for key in ("parent_name", "parent_email", "phone"):
            self.assertIn(key, p)
        self.assertTrue(db.is_parent_authorized_for_student(p["id"], s["id"]))
        p2, s2 = db.get_parent_session_by_id(999999)
        self.assertIsNone(p2)
        self.assertIsNone(s2)


if __name__ == "__main__":
    unittest.main()
