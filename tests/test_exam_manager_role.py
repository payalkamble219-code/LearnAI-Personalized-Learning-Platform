"""Tests: temporary global Final Exam Manager role.

Config-driven via LEARNAI_FINAL_EXAM_MANAGER_IDS; exam-scoped only.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _mcq(prompt, marks=2, key="A"):
    return {"qtype": "mcq", "prompt": prompt, "marks": marks,
            "options": ["a", "b", "c", "d"], "answer_key": key}


def _short(prompt, marks=5):
    return {"qtype": "short", "prompt": prompt, "marks": marks,
            "model_answer": "m", "marking_guide": "g"}


def _long(prompt, marks=10):
    return {"qtype": "long", "prompt": prompt, "marks": marks,
            "model_answer": "m", "marking_guide": "g"}


def _paper70():
    return [_mcq(f"m{i}") for i in range(35)]


class ExamManagerRoleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-mgr-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        self._demo = {n: getattr(db, n) for n in (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
        for n in self._demo:
            setattr(db, n, "")
        db.create_tables()
        conn = db.get_connection()
        # manager=5, owner=1, unrelated=9 ; two courses owned by teacher 1
        self.t_mgr = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('Mgr','mgr@x.com','h')").lastrowid
        self.t_owner = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('Own','own@x.com','h')").lastrowid
        self.t_none = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('None','non@x.com','h')").lastrowid
        for slug in ("cA", "cB"):
            conn.execute(
                "INSERT INTO courses (title,slug,course_type,teacher_id,"
                "is_active,publication_status,modules_json,category,level,"
                "duration,description,program_code) VALUES (?,?,?,?,1,"
                "'published','[]','Cat','Beginner','Self','d','MCA')",
                (slug.upper(), slug, "academic", self.t_owner))
        conn.execute(
            "INSERT INTO teacher_program_permissions "
            "(teacher_id, program_code) VALUES (?, 'MCA')",
            (self.t_owner,))
        conn.commit()
        conn.close()
        # manager id must equal the configured value used in tests
        self.t_mgr = 5 if False else self.t_mgr  # keep dynamic; config set per-test
        self.cA = db.get_connection().execute(
            "SELECT id FROM courses WHERE slug='cA'").fetchone()[0]
        self.cB = db.get_connection().execute(
            "SELECT id FROM courses WHERE slug='cB'").fetchone()[0]
        self.paperA = db.create_exam_paper_draft(
            self.t_owner, self.cA, "PaperA", _paper70())

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _mgr_env(self, ids):
        return patch.dict(os.environ,
                          {"LEARNAI_FINAL_EXAM_MANAGER_IDS": ids})

    # 1. manager sees ALL papers incl. foreign courses
    def test_manager_sees_all_papers(self):
        pidB = db.create_exam_paper_draft(self.t_owner, self.cB, "PaperB",
                                          _paper70())
        with self._mgr_env(str(self.t_mgr)):
            ids = {p["id"] for p in db.get_exam_papers_for_teacher(self.t_mgr)}
        self.assertIn(self.paperA, ids)
        self.assertIn(pidB, ids)

    # 2. manager creates draft on foreign course
    def test_manager_creates_foreign_draft(self):
        with self._mgr_env(str(self.t_mgr)):
            pid = db.create_exam_paper_draft(self.t_mgr, self.cA, "MgrPaper",
                                             _paper70())
        self.assertTrue(pid)

    # 3. non-manager cannot create on foreign course
    def test_nonmanager_foreign_draft_rejected(self):
        with self.assertRaises(PermissionError):
            db.create_exam_paper_draft(self.t_none, self.cA, "Nope", _paper70())

    # 4. manager backend access to foreign paper questions
    def test_manager_reads_foreign_questions(self):
        with self._mgr_env(str(self.t_mgr)):
            qs = db.get_exam_questions(self.paperA, self.t_mgr)
        self.assertEqual(len(qs), 35)

    # 5. manager proctoring access on foreign paper
    def test_manager_proctoring_access(self):
        with self._mgr_env(str(self.t_mgr)):
            ev = db.get_exam_proctoring_events(1, self.paperA, self.t_mgr)
        self.assertIsInstance(ev, list)

    # 6. non-exam boundary: manage-course assert still rejects manager
    def test_nonexam_boundary(self):
        conn = db.get_connection()
        cur = conn.cursor()
        try:
            with self._mgr_env(str(self.t_mgr)):
                with self.assertRaises(PermissionError):
                    db._assert_teacher_can_manage_course(
                        cur, self.t_mgr, "MCA", self.cA)
        finally:
            conn.close()

    # 7. revocation: empty config -> manager loses access
    def test_revocation(self):
        with self._mgr_env(""):
            ids = {p["id"] for p in db.get_exam_papers_for_teacher(self.t_mgr)}
            self.assertNotIn(self.paperA, ids)
            with self.assertRaises(PermissionError):
                db.get_exam_questions(self.paperA, self.t_mgr)


if __name__ == "__main__":
    unittest.main()
