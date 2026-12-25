"""Tests: Final Exam paper visibility follows teacher_course_permissions.

Owner always sees own papers; teachers with an explicit
teacher_course_permissions row for the course also see them;
teachers without permission see nothing and backend actions reject.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _mcq(prompt, marks=2, key="A"):
    return {
        "qtype": "mcq", "prompt": prompt, "marks": marks,
        "options": ["opt A", "opt B", "opt C", "opt D"],
        "answer_key": key,
    }


def _short(prompt, marks=5):
    return {
        "qtype": "short", "prompt": prompt, "marks": marks,
        "model_answer": f"Model answer for {prompt}",
        "marking_guide": "Award 1 mark per key point.",
    }


def _long(prompt, marks=10):
    return {
        "qtype": "long", "prompt": prompt, "marks": marks,
        "model_answer": f"Detailed model answer for {prompt}",
        "marking_guide": "Content 5m, structure 3m, examples 2m.",
    }


def _seventy_mark_paper():
    return [_mcq(f"Q mcq {i}") for i in range(35)]


class ExamTeacherVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-vis-", ignore_cleanup_errors=True)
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
        # t_owner creates course+paper; t_perm gets course permission;
        # t_none has no relation to the course.
        self.t_owner = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('Owner','own@x.com','h')").lastrowid
        self.t_perm = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('Perm','perm@x.com','h')").lastrowid
        self.t_none = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('None','none@x.com','h')").lastrowid
        self.c_course = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description, program_code) "
            "VALUES ('VisC','visc','academic',?,1,'published','[]','Cat',"
            "'Beginner','Self-paced','d','MCA')", (self.t_owner,)).lastrowid
        conn.execute(
            "INSERT INTO teacher_course_permissions (teacher_id, course_id) "
            "VALUES (?, ?)", (self.t_perm, self.c_course))
        for tid in (self.t_owner, self.t_perm):
            conn.execute(
                "INSERT INTO teacher_program_permissions "
                "(teacher_id, program_code) VALUES (?, 'MCA')", (tid,))
        conn.commit()
        conn.close()
        self.paper_id = db.create_exam_paper_draft(
            self.t_owner, self.c_course, "Final", _seventy_mark_paper())

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _paper_ids(self, teacher_id):
        return {p["id"] for p in db.get_exam_papers_for_teacher(teacher_id)}

    def test_owner_sees_own_paper(self):
        self.assertIn(self.paper_id, self._paper_ids(self.t_owner))

    def test_permission_teacher_sees_paper(self):
        self.assertIn(self.paper_id, self._paper_ids(self.t_perm))

    def test_unrelated_teacher_sees_nothing(self):
        self.assertNotIn(self.paper_id, self._paper_ids(self.t_none))
        self.assertEqual(db.get_exam_papers_for_teacher(self.t_none), [])

    def test_ownership_preserved(self):
        conn = db.get_connection()
        owner = conn.execute(
            "SELECT teacher_id FROM exam_papers WHERE id=?",
            (self.paper_id,)).fetchone()[0]
        conn.close()
        self.assertEqual(owner, self.t_owner)

    def test_permission_teacher_backend_access(self):
        # _assert_exam_teacher-gated read works for permission holder
        qs = db.get_exam_questions(self.paper_id, self.t_perm)
        self.assertEqual(len(qs), 35)

    def test_unrelated_teacher_backend_rejected(self):
        with self.assertRaises(PermissionError):
            db.get_exam_questions(self.paper_id, self.t_none)


if __name__ == "__main__":
    unittest.main()
