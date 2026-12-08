"""Tests for question paper answer submissions and manual evaluation."""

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


class PaperSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.db_path = make_env()
        self._patcher = patch.object(db, "DB_PATH", self.db_path)
        self._patcher.start()
        db.create_tables()
        conn = sqlite3.connect(self.db_path)
        stu = conn.execute("SELECT id FROM students ORDER BY id LIMIT 1").fetchone()[0]
        stu2 = conn.execute("SELECT id FROM students ORDER BY id DESC LIMIT 1").fetchone()[0]
        course = conn.execute("SELECT id FROM courses ORDER BY id LIMIT 1").fetchone()[0]
        conn.execute("INSERT INTO teachers (name,email,password) VALUES ('T1','t@x.com','h')")
        teacher_id = conn.execute(
            "SELECT id FROM teachers WHERE email='t@x.com'").fetchone()[0]
        conn.execute("UPDATE courses SET teacher_id=? WHERE id=?",
                     (teacher_id, course))
        conn.execute("UPDATE courses SET publication_status='published', "
                     "is_active=1 WHERE id=?", (course,))
        conn.execute("""INSERT INTO question_papers
                       (teacher_id,course_id,topic_label,difficulty,total_marks,status)
                       VALUES (?,?,'T','Easy',10,'approved')""",
                     (teacher_id, course))
        paper_id = conn.execute(
            "SELECT id FROM question_papers ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
        for pos in (0, 1):
            conn.execute("""INSERT INTO paper_questions
                           (paper_id,qtype,prompt,options_json,answer_key,marks,position)
                           VALUES (?,'short',?,NULL,'ans',5,?)""",
                         (paper_id, f"Q{pos+1}?", pos))
        conn.commit()
        conn.close()
        self.paper_id = paper_id
        self.teacher_id = teacher_id
        self.student_id = stu
        self.outsider_id = stu2 if stu2 != stu else stu + 1000
        self.q1 = conn_q = None
        conn = sqlite3.connect(self.db_path)
        self.qids = [r[0] for r in conn.execute(
            "SELECT id FROM paper_questions WHERE paper_id=? ORDER BY position",
            (paper_id,))]
        conn.close()

    def tearDown(self):
        self._patcher.stop()
        os.unlink(self.db_path)

    def _answers(self, a="x", b="y"):
        return {self.qids[0]: a, self.qids[1]: b}

    def test_submit_locks_paper_no_resubmission(self):
        sid = db.submit_paper_answers(self.student_id, self.paper_id,
                                      self._answers("a1", "a2"))
        self.assertIsInstance(sid, int)
        # resubmission is rejected while status is still 'submitted'
        with self.assertRaises(PermissionError):
            db.submit_paper_answers(self.student_id, self.paper_id,
                                    self._answers("a1b", "a2b"))
        papers = db.get_student_paper_submissions(self.student_id)
        self.assertEqual(len(papers), 1)
        sub = papers[0]["submission"]
        self.assertEqual(sub["status"], "submitted")
        self.assertIsNone(sub["total_awarded"])
        # original answers preserved, not overwritten
        self.assertEqual(papers[0]["answers"][self.qids[0]]["student_answer"], "a1")

    def test_no_answer_key_leak_to_student(self):
        db.submit_paper_answers(self.student_id, self.paper_id, self._answers())
        papers = db.get_student_paper_submissions(self.student_id)
        for q in papers[0]["questions"]:
            self.assertNotIn("answer_key", q)
            self.assertNotIn("model_answer", q)

    def test_unenrolled_student_denied(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT INTO students (name,email,password,goal,skill_level) "
                     "VALUES ('S3','s3@x.com','h','G','B')")
        conn.commit()
        outsider = conn.execute(
            "SELECT id FROM students WHERE email='s3@x.com'").fetchone()[0]
        conn.close()
        with self.assertRaises(PermissionError):
            db.submit_paper_answers(outsider, self.paper_id,
                                    {self.qids[0]: "x"})

    def test_evaluate_atomic_lifecycle(self):
        sid = db.submit_paper_answers(self.student_id, self.paper_id,
                                      self._answers())
        with self.assertRaises(ValueError):
            db.evaluate_paper_submission(sid, self.teacher_id,
                                         {self.qids[0]: 5}, "fb")
        with self.assertRaises(ValueError):
            db.evaluate_paper_submission(
                sid, self.teacher_id,
                {self.qids[0]: 6, self.qids[1]: 4}, "fb")
        db.evaluate_paper_submission(
            sid, self.teacher_id,
            {self.qids[0]: 4, self.qids[1]: 5}, "Good", {self.qids[0]: "ok"})
        papers = db.get_student_paper_submissions(self.student_id)
        sub = papers[0]["submission"]
        self.assertEqual(sub["status"], "checked")
        self.assertEqual(sub["total_awarded"], 9.0)
        self.assertEqual(sub["feedback"], "Good")
        self.assertEqual(papers[0]["answers"][self.qids[0]]["awarded_marks"], 4.0)
        with self.assertRaises(PermissionError):
            db.evaluate_paper_submission(
                sid, self.teacher_id, {self.qids[0]: 1, self.qids[1]: 1}, "again")
        with self.assertRaises(PermissionError):
            db.submit_paper_answers(self.student_id, self.paper_id,
                                    self._answers("new", "new"))

    def test_total_marks_cap_below_question_sum(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("UPDATE question_papers SET total_marks=8 WHERE id=?",
                     (self.paper_id,))
        conn.commit()
        conn.close()
        sid = db.submit_paper_answers(self.student_id, self.paper_id,
                                      self._answers())
        with self.assertRaises(ValueError):
            db.evaluate_paper_submission(
                sid, self.teacher_id, {self.qids[0]: 5, self.qids[1]: 4}, "")
        db.evaluate_paper_submission(
            sid, self.teacher_id, {self.qids[0]: 5, self.qids[1]: 3}, "")
        papers = db.get_student_paper_submissions(self.student_id)
        self.assertEqual(papers[0]["submission"]["total_awarded"], 8.0)
        self.assertEqual(papers[0]["submission"]["total_max"], 8.0)

    def test_cross_teacher_denied(self):
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT INTO teachers (name,email,password) "
                     "VALUES ('T2','t2@x.com','h')")
        conn.commit()
        other_teacher = conn.execute(
            "SELECT id FROM teachers WHERE email='t2@x.com'").fetchone()[0]
        conn.close()
        sid = db.submit_paper_answers(self.student_id, self.paper_id,
                                      self._answers())
        with self.assertRaises(PermissionError):
            db.get_paper_submission_detail(sid, other_teacher)
        with self.assertRaises(PermissionError):
            db.evaluate_paper_submission(
                sid, other_teacher, {self.qids[0]: 1, self.qids[1]: 1}, "")
        self.assertEqual(db.get_teacher_paper_submissions(other_teacher), [])
        self.assertEqual(len(db.get_teacher_paper_submissions(self.teacher_id)), 1)

    def test_no_xp_or_existing_records_touched(self):
        conn = sqlite3.connect(self.db_path)
        before = conn.execute(
            "SELECT xp_points FROM students WHERE id=?",
            (self.student_id,)).fetchone()[0]
        conn.close()
        sid = db.submit_paper_answers(self.student_id, self.paper_id,
                                      self._answers())
        db.evaluate_paper_submission(
            sid, self.teacher_id, {self.qids[0]: 5, self.qids[1]: 5}, "")
        conn = sqlite3.connect(self.db_path)
        after = conn.execute(
            "SELECT xp_points FROM students WHERE id=?",
            (self.student_id,)).fetchone()[0]
        conn.close()
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
