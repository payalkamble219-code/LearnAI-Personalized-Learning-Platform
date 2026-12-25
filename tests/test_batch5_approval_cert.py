
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _make_questions():
    return [{
        "qtype": "mcq",
        "prompt": f"Q{i+1}",
        "options": ["A", "B", "C", "D"],
        "answer_key": "A",
        "marks": 2,
    } for i in range(35)]


class Batch5ApprovalCertTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-batch5-")
        self.addCleanup(self.temp_dir.cleanup)
        self._db = patch.object(db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._db.start()
        self.addCleanup(self._db.stop)
        demo_keys = ("DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD", "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD", "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")
        self._demo = {k: getattr(db, k) for k in demo_keys}
        for k in demo_keys:
            setattr(db, k, "")
        self.addCleanup(lambda: [setattr(db, k, v) for k, v in self._demo.items()])
        db.create_tables()
        db.migrate_add_resource_completion_schema()
        conn = db.get_connection()
        cur = conn.cursor()
        cur.execute("INSERT INTO teachers (name,email,password) VALUES ('T','t@x.com','pw')")
        self.teacher_id = cur.lastrowid
        cur.execute("INSERT INTO teachers (name,email,password) VALUES ('T2','t2@x.com','pw')")
        self.other_teacher_id = cur.lastrowid
        cur.execute("INSERT INTO students (name,email,password) VALUES ('S','s@x.com','pw')")
        self.student_id = cur.lastrowid
        cur.execute("INSERT INTO courses (title, slug, course_type, teacher_id, is_active, publication_status, modules_json, category, level, duration, description, completion_pct_required) VALUES ('C1','c1','academic',?,1,'published','[]','CS','Beginner','Self-paced','d',100)", (self.teacher_id,))
        self.course_id = cur.lastrowid
        cur.execute("INSERT INTO enrollments (student_id,course_id,progress_pct,completed_modules) VALUES (?,?,100,'[]')", (self.student_id, self.course_id))
        conn.commit(); conn.close()

        chapter_id = db.create_course_chapter(self.teacher_id, self.course_id, "Ch")
        topic_id = db.create_course_topic(self.teacher_id, chapter_id, "Topic")
        qid = db.save_topic_quiz(self.teacher_id, topic_id, "Quiz", [{
            "id": i + 1,
            "prompt": f"Q{i+1}",
            "options": [{"id":"a","text":"A"},{"id":"b","text":"B"},{"id":"c","text":"C"},{"id":"d","text":"D"}],
            "correct_answer": "a",
            "marks": 1,
            "explanation": "",
        } for i in range(10)], passing_pct=70)
        for cat in ["notes","videos","examples","exercises"]:
            db.save_topic_resource(self.teacher_id, topic_id, "reading", cat, category=cat, content=b"x", original_filename=f"{cat}.txt", mime_type="text/plain")
        enrollment_id = db.get_enrollment_id(self.student_id, self.course_id)
        for r in db.get_topic_resource_progress(self.student_id, enrollment_id, topic_id):
            db.mark_topic_resource_completed(self.student_id, enrollment_id, r["id"])
        quiz = db.get_topic_quiz_for_student(self.student_id, qid)
        db.submit_topic_quiz_attempt(self.student_id, qid, {q["id"]: "a" for q in quiz["questions"]})

        paper_id = db.create_exam_paper_draft(self.teacher_id, self.course_id, "Final", _make_questions())
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        self.paper_id = paper_id

    def _submit(self, correct=True):
        paper = db.get_published_exam_for_student(self.student_id, self.course_id)
        self.assertIsNotNone(paper)
        answers = {}
        for q in paper["questions"]:
            answers[q["id"]] = "A" if correct else "B"
        return db.submit_exam_attempt(self.student_id, self.paper_id, answers)

    def _approve(self, submission_id, marks=None, **kwargs):
        detail = db.get_exam_submission_detail(submission_id, self.teacher_id)
        if marks is None:
            marks = {q["id"]: q["marks"] for q in detail["questions"]}
        return db.approve_exam_submission(submission_id, self.teacher_id, marks, **kwargs)

    def test_pass_requires_40_of_70_and_result_notification_sent(self):
        sub = self._submit(correct=True)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {}
        for i, q in enumerate(detail["questions"]):
            marks[q["id"]] = 2 if i < 20 else 0  # 40/70
        db.approve_exam_submission(sub, self.teacher_id, marks, final_result="PASS")
        view = db.get_student_exam_submission(self.student_id, self.paper_id)
        self.assertEqual(view["result"], "PASS")
        self.assertEqual(view["total_awarded"], 40.0)
        notifs = db.get_student_notifications(self.student_id)
        types = [n["type"] for n in notifs]
        self.assertIn("exam_result_approved", types)
        self.assertIn("certificate_eligible", types)

    def test_39_of_70_is_fail_boundary(self):
        sub = self._submit(correct=False)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {}
        for i, q in enumerate(detail["questions"]):
            if i < 19:
                marks[q["id"]] = 2
            elif i == 19:
                marks[q["id"]] = 1  # 39/70
            else:
                marks[q["id"]] = 0
        db.approve_exam_submission(sub, self.teacher_id, marks)
        view = db.get_student_exam_submission(self.student_id, self.paper_id)
        self.assertEqual(view["total_awarded"], 39.0)
        self.assertEqual(view["percentage"], 55.71)
        self.assertEqual(view["result"], "FAIL")

    def test_below_40_cannot_be_passed(self):
        sub = self._submit(correct=False)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {q["id"]: 0 for q in detail["questions"]}
        with self.assertRaises(ValueError):
            db.approve_exam_submission(sub, self.teacher_id, marks, final_result="PASS")

    def test_override_reason_recorded_and_final_decision_respected(self):
        sub = self._submit(correct=True)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        db.approve_exam_submission(sub, self.teacher_id, marks, final_result="FAIL", override_reason="Academic misconduct")
        view = db.get_student_exam_submission(self.student_id, self.paper_id)
        self.assertEqual(view["result"], "FAIL")
        self.assertIn("Academic misconduct", view.get("feedback") or "")

    def test_fail_override_without_reason_blocked(self):
        sub = self._submit(correct=True)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        with self.assertRaises(ValueError):
            db.approve_exam_submission(sub, self.teacher_id, marks, final_result="FAIL", override_reason="")

    def test_certificate_requires_separate_teacher_approval_and_blocks_direct_issue(self):
        sub = self._submit(correct=True)
        self._approve(sub)
        self.assertIsNone(db.issue_course_certificate(self.student_id, self.course_id))
        status = db.get_certificate_approval_status(self.student_id, self.course_id)
        self.assertTrue(status["has_approved_pass"])
        self.assertFalse(status["certificate_approved"])
        self.assertIsNone(status["certificate_code"])

        with self.assertRaises(PermissionError):
            db.approve_certificate_for_course(self.other_teacher_id, self.student_id, self.course_id, "x")

        res = db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id, "Approved")
        self.assertTrue(res["certificate_code"])
        certs = db.get_student_certificates(self.student_id)
        self.assertEqual(len(certs), 1)
        notifs = db.get_student_notifications(self.student_id)
        self.assertIn("certificate_approved", [n["type"] for n in notifs])
        res2 = db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id, "again")
        self.assertTrue(res2["already_issued"])

    def test_certificate_blocked_when_not_pass(self):
        sub = self._submit(correct=False)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {q["id"]: 0 for q in detail["questions"]}
        db.approve_exam_submission(sub, self.teacher_id, marks, final_result="FAIL")
        with self.assertRaises(PermissionError):
            db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id)
        self.assertIsNone(db.issue_course_certificate(self.student_id, self.course_id))

    def test_student_cannot_get_unapproved_marks(self):
        sub = self._submit(correct=True)
        view = db.get_student_exam_submission(self.student_id, self.paper_id)
        self.assertIn(view["status"], ("submitted", "evaluated"))
        self.assertIsNone(view["total_awarded"])
        self.assertIsNone(view["result"])
        self.assertTrue(all(a["awarded_marks"] is None for a in view["answers"].values()))


if __name__ == "__main__":
    unittest.main()
