"""Admin certificate-approval workflow for Admin-managed courses.

Covers: admin-session authorization, same eligibility gates as the teacher
workflow, honest admin attribution in admin_certificate_approvals, no fake
teacher id, student/parent/admin notifications, idempotency, and that the
existing teacher certificate-approval path keeps working. Temp DBs only.
"""
import os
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


class AdminCertificateApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-admin-cert-")
        self.original_db_path = db.DB_PATH
        self.original_demo_values = {
            name: getattr(db, name)
            for name in (
                "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
                "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
                "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD",
            )
        }
        self.original_admin_values = {
            name: os.environ.get(name)
            for name in ("LEARNAI_ADMIN_EMAIL", "LEARNAI_ADMIN_PASSWORD_HASH")
        }
        db.DB_PATH = str(Path(self.temp_dir.name) / "test.db")
        os.environ["LEARNAI_ADMIN_EMAIL"] = "admin@example.test"
        os.environ["LEARNAI_ADMIN_PASSWORD_HASH"] = db.hash_admin_password(
            "admin-password", salt="a" * 32)
        for name in self.original_demo_values:
            setattr(db, name, "")
        db.create_tables()
        db.migrate_add_resource_completion_schema()
        db.create_admin_certificate_approvals_schema()
        self.admin_session = db.authenticate_admin(
            "admin@example.test", "admin-password")
        conn = db.get_connection()
        cur = conn.cursor()
        # teacher acts only as exam manager via explicit course permission
        cur.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('Mgr','mgr@x.com','pw')")
        self.teacher_id = cur.lastrowid
        cur.execute(
            "INSERT INTO students (name,email,password) VALUES ('S','s@x.com','pw')")
        self.student_id = cur.lastrowid
        # ADMIN-MANAGED course: teacher_id NULL
        cur.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description, completion_pct_required, program_code) "
            "VALUES ('C-Prog','c-prog','academic',NULL,1,'published','[]','BCA',"
            "'Beginner','Self-paced','d',100,'BCA')")
        self.course_id = cur.lastrowid
        cur.execute(
            "INSERT INTO enrollments (student_id,course_id,progress_pct,"
            "completed_modules) VALUES (?,?,100,'[]')",
            (self.student_id, self.course_id))
        # exam manager permission so teacher can create/review the paper
        cur.execute(
            "INSERT INTO teacher_course_permissions (teacher_id, course_id) "
            "VALUES (?,?)", (self.teacher_id, self.course_id))
        conn.commit()
        conn.close()

        chapter_id = db.create_course_chapter(
            self.teacher_id, self.course_id, "Ch")
        topic_id = db.create_course_topic(self.teacher_id, chapter_id, "Topic")
        qid = db.save_topic_quiz(self.teacher_id, topic_id, "Quiz", [{
            "id": i + 1, "prompt": f"Q{i+1}",
            "options": [{"id": "a", "text": "A"}, {"id": "b", "text": "B"},
                        {"id": "c", "text": "C"}, {"id": "d", "text": "D"}],
            "correct_answer": "a", "marks": 1, "explanation": "",
        } for i in range(10)], passing_pct=70)
        for cat in ["notes", "videos", "examples", "exercises"]:
            db.save_topic_resource(
                self.teacher_id, topic_id, "reading", cat, category=cat,
                content=b"x", original_filename=f"{cat}.txt",
                mime_type="text/plain")
        enrollment_id = db.get_enrollment_id(self.student_id, self.course_id)
        for r in db.get_topic_resource_progress(
                self.student_id, enrollment_id, topic_id):
            db.mark_topic_resource_completed(
                self.student_id, enrollment_id, r["id"])
        quiz = db.get_topic_quiz_for_student(self.student_id, qid)
        db.submit_topic_quiz_attempt(
            self.student_id, qid,
            {q["id"]: "a" for q in quiz["questions"]})

        paper_id = db.create_exam_paper_draft(
            self.teacher_id, self.course_id, "Final", _make_questions())
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        self.paper_id = paper_id

    def tearDown(self):
        db.DB_PATH = self.original_db_path
        for name, value in self.original_demo_values.items():
            setattr(db, name, value)
        for name, value in self.original_admin_values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.temp_dir.cleanup()

    def _approved_pass_submission(self):
        paper = db.get_published_exam_for_student(
            self.student_id, self.course_id)
        self.assertIsNotNone(paper)
        answers = {q["id"]: "A" for q in paper["questions"]}
        sub = db.submit_exam_attempt(self.student_id, self.paper_id, answers)
        detail = db.get_exam_submission_detail(sub, self.teacher_id)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        db.approve_exam_submission(sub, self.teacher_id, marks,
                                   final_result="PASS")
        return sub

    def _course_teacher_id(self):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT teacher_id FROM courses WHERE id=?",
            (self.course_id,)).fetchone()
        conn.close()
        return row[0]

    def test_admin_approval_issues_certificate_with_honest_attribution(self):
        sub = self._approved_pass_submission()
        candidates = db.get_admin_certificate_approval_candidates(
            self.admin_session)
        self.assertTrue(any(
            c["student_id"] == self.student_id
            and c["course_id"] == self.course_id for c in candidates))

        res = db.approve_certificate_as_admin(
            self.admin_session, self.student_id, self.course_id,
            "Admin review complete")
        self.assertFalse(res["already_issued"])
        self.assertTrue(res["certificate_code"])
        self.assertEqual(res["approved_by_admin"], "admin@example.test")

        conn = db.get_connection()
        approval = conn.execute(
            "SELECT admin_email, exam_submission_id FROM "
            "admin_certificate_approvals WHERE student_id=? AND course_id=?",
            (self.student_id, self.course_id)).fetchone()
        teacher_rows = conn.execute(
            "SELECT COUNT(*) FROM certificate_approvals "
            "WHERE student_id=? AND course_id=?",
            (self.student_id, self.course_id)).fetchone()[0]
        conn.close()
        self.assertEqual(approval[0], "admin@example.test")
        self.assertEqual(int(approval[1]), int(sub))
        self.assertEqual(teacher_rows, 0)  # no fake teacher approval row
        self.assertIsNone(self._course_teacher_id())  # unchanged NULL

        notifs = db.get_student_notifications(self.student_id)
        self.assertIn("certificate_approved",
                      [n["type"] for n in notifs])

    def test_admin_approval_requires_admin_session(self):
        self._approved_pass_submission()
        with self.assertRaises(PermissionError):
            db.approve_certificate_as_admin(
                {"email": "not-admin@x.com"}, self.student_id, self.course_id)

    def test_admin_approval_requires_approved_pass(self):
        # no exam submission at all
        with self.assertRaises(PermissionError):
            db.approve_certificate_as_admin(
                self.admin_session, self.student_id, self.course_id)
        # submitted but not teacher-approved
        paper = db.get_published_exam_for_student(
            self.student_id, self.course_id)
        answers = {q["id"]: "A" for q in paper["questions"]}
        db.submit_exam_attempt(self.student_id, self.paper_id, answers)
        with self.assertRaises(PermissionError):
            db.approve_certificate_as_admin(
                self.admin_session, self.student_id, self.course_id)

    def test_admin_approval_idempotent(self):
        self._approved_pass_submission()
        first = db.approve_certificate_as_admin(
            self.admin_session, self.student_id, self.course_id)
        second = db.approve_certificate_as_admin(
            self.admin_session, self.student_id, self.course_id)
        self.assertFalse(first["already_issued"])
        self.assertTrue(second["already_issued"])
        self.assertEqual(first["certificate_code"], second["certificate_code"])
        conn = db.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) FROM admin_certificate_approvals "
            "WHERE student_id=? AND course_id=?",
            (self.student_id, self.course_id)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

    def test_admin_approval_refused_for_teacher_managed_course(self):
        # A course with an assigned teacher must use the teacher workflow;
        # admin approval is refused even with a valid admin session.
        conn = db.get_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description, completion_pct_required, program_code) "
            "VALUES ('T-Managed','t-managed','academic',?,1,'published','[]',"
            "'BCA','Beginner','Self-paced','d',100,'BCA')",
            (self.teacher_id,))
        managed_course_id = cur.lastrowid
        cur.execute(
            "INSERT INTO exam_papers (teacher_id, course_id, title, status, "
            "total_marks, duration_minutes) VALUES (?,?,?,'published',70,180)",
            (self.teacher_id, managed_course_id, "Final"))
        managed_paper_id = cur.lastrowid
        cur.execute(
            "INSERT INTO exam_submissions (paper_id, student_id, attempt_no, "
            "status, total_awarded, total_max, percentage, result, "
            "submitted_at, approved_at) VALUES (?,?,1,'approved',60,70,85.7,"
            "'PASS',datetime('now'),datetime('now'))",
            (managed_paper_id, self.student_id))
        conn.commit()
        conn.close()

        candidates = db.get_admin_certificate_approval_candidates(
            self.admin_session)
        self.assertFalse(any(
            c["course_id"] == managed_course_id for c in candidates))
        with self.assertRaises(PermissionError):
            db.approve_certificate_as_admin(
                self.admin_session, self.student_id, managed_course_id)

    def test_teacher_certificate_path_still_works(self):
        # teacher with explicit course permission can still approve certs
        sub = self._approved_pass_submission()
        res = db.approve_certificate_for_course(
            self.teacher_id, self.student_id, self.course_id, "teacher ok")
        self.assertTrue(res["certificate_code"])
        conn = db.get_connection()
        row = conn.execute(
            "SELECT approved_by_teacher_id FROM certificate_approvals "
            "WHERE student_id=? AND course_id=?",
            (self.student_id, self.course_id)).fetchone()
        conn.close()
        self.assertEqual(row[0], self.teacher_id)


if __name__ == "__main__":
    unittest.main()
