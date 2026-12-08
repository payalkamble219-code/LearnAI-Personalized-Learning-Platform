"""Tests for assignment resubmission status guard (post-grading lock)."""

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import database.data as db


def make_env():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    return tmp.name


class AssignmentResubmissionTests(unittest.TestCase):
    def setUp(self):
        self.db_path = make_env()
        self._patcher = patch.object(db, "DB_PATH", self.db_path)
        self._patcher.start()
        db.create_tables()
        conn = sqlite3.connect(self.db_path)
        self.student_id = conn.execute(
            "SELECT id FROM students ORDER BY id LIMIT 1").fetchone()[0]
        self.course_id = conn.execute(
            "SELECT id FROM courses ORDER BY id LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('T','t@x.com','h')")
        self.teacher_id = conn.execute(
            "SELECT id FROM teachers WHERE email='t@x.com'").fetchone()[0]
        conn.execute(
            "UPDATE courses SET teacher_id=?, is_active=1, "
            "publication_status='published' WHERE id=?",
            (self.teacher_id, self.course_id))
        conn.execute("""INSERT INTO assignments
                       (teacher_id, course_id, title, description, due_date, max_xp)
                       VALUES (?,?,'A1','desc','2030-01-01',100)""",
                     (self.teacher_id, self.course_id))
        self.assignment_id = conn.execute(
            "SELECT id FROM assignments ORDER BY id DESC LIMIT 1").fetchone()[0]
        # Target the assignment directly at our student (no enrollment needed)
        conn.execute(
            "INSERT INTO assignment_targets (assignment_id, student_id) "
            "VALUES (?,?)", (self.assignment_id, self.student_id))
        conn.commit()
        conn.close()

    def tearDown(self):
        self._patcher.stop()
        os.unlink(self.db_path)

    def _sub_row(self):
        conn = sqlite3.connect(self.db_path)
        row = conn.execute(
            "SELECT submission_status, score_xp, teacher_feedback, graded_at, "
            "submission_text FROM submissions WHERE assignment_id=? AND student_id=?",
            (self.assignment_id, self.student_id)).fetchone()
        xp = conn.execute(
            "SELECT xp_points FROM students WHERE id=?",
            (self.student_id,)).fetchone()[0]
        conn.close()
        return row, xp

    def _set_status(self, status, score=25, feedback="", graded_at=None):
        conn = sqlite3.connect(self.db_path)
        conn.execute(
            "UPDATE submissions SET submission_status=?, score_xp=?, "
            "teacher_feedback=?, graded_at=? WHERE assignment_id=? AND student_id=?",
            (status, score, feedback, graded_at,
             self.assignment_id, self.student_id))
        conn.commit()
        conn.close()

    def test_first_submit_then_resubmit_allowed(self):
        db.submit_student_assignment(self.assignment_id, self.student_id, "v1")
        row, xp1 = self._sub_row()
        self.assertEqual(row[0], "Submitted")
        # resubmit while Submitted -> allowed, text updated
        db.submit_student_assignment(self.assignment_id, self.student_id, "v2")
        row, xp2 = self._sub_row()
        self.assertEqual(row[0], "Submitted")
        self.assertEqual(row[4], "v2")
        self.assertEqual(xp2, xp1)  # XP credited once only

    def test_resubmission_required_allowed(self):
        db.submit_student_assignment(self.assignment_id, self.student_id, "v1")
        self._set_status("Resubmission Required")
        db.submit_student_assignment(self.assignment_id, self.student_id, "v2")
        row, _ = self._sub_row()
        self.assertEqual(row[0], "Submitted")
        self.assertEqual(row[4], "v2")

    def test_graded_resubmission_rejected_and_data_preserved(self):
        db.submit_student_assignment(self.assignment_id, self.student_id, "v1")
        self._set_status("Graded", score=80, feedback="good work",
                         graded_at="2026-01-01 10:00:00")
        before, xp_before = self._sub_row()
        with self.assertRaises(PermissionError):
            db.submit_student_assignment(self.assignment_id, self.student_id, "v2")
        after, xp_after = self._sub_row()
        self.assertEqual(before, after)
        self.assertEqual(xp_before, xp_after)
        self.assertEqual(after[0], "Graded")
        self.assertEqual(after[1], 80)
        self.assertEqual(after[2], "good work")
        self.assertEqual(after[3], "2026-01-01 10:00:00")
        self.assertEqual(after[4], "v1")

    def test_evaluated_resubmission_rejected(self):
        db.submit_student_assignment(self.assignment_id, self.student_id, "v1")
        self._set_status("Evaluated", score=90, feedback="eval",
                         graded_at="2026-01-01 10:00:00")
        with self.assertRaises(PermissionError):
            db.submit_student_assignment(self.assignment_id, self.student_id, "v2")
        row, _ = self._sub_row()
        self.assertEqual(row[0], "Evaluated")
        self.assertEqual(row[4], "v1")


if __name__ == "__main__":
    unittest.main()
