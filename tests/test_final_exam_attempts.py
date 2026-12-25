"""Phase 27 tests: Final Exam student attempts, evaluation, approval,
result visibility and certificate gating on isolated databases."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _mcq(prompt, marks=2, key="A"):
    return {
        "qtype": "mcq", "prompt": prompt, "marks": marks,
        "options": ["Alpha", "Beta", "Gamma", "Delta"],
        "answer_key": key,
    }


def _short(prompt, marks=5):
    return {
        "qtype": "short", "prompt": prompt, "marks": marks,
        "model_answer": f"Model answer for {prompt}",
        "marking_guide": "Award marks for the key idea.",
    }


def _long(prompt, marks=10):
    return {
        "qtype": "long", "prompt": prompt, "marks": marks,
        "model_answer": f"Detailed model answer for {prompt}",
        "marking_guide": "Content, structure and examples.",
    }


def _paper(prefix="Exam"):
    return [_mcq(f"{prefix} mcq {i}") for i in range(35)]


def _answers(questions, correct=True):
    out = {}
    for q in questions:
        if q["qtype"] == "mcq":
            out[q["id"]] = "Alpha" if correct else "Beta"
        else:
            out[q["id"]] = f"Student answer for {q['prompt']}"
    return out


class FinalExamAttemptsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-attempts-", ignore_cleanup_errors=True)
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
        self.teacher = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('Teacher','teacher@x.com','h')").lastrowid
        self.student = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Student','student@x.com','h')").lastrowid
        self.course = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description, completion_pct_required) "
            "VALUES ('Course','course','skill',?,1,'published','[]','Cat',"
            "'Beginner','Self-paced','desc',100)", (self.teacher,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 100, '[]')",
            (self.student, self.course))
        conn.commit()
        conn.close()

        self.chapter = db.create_course_chapter(self.teacher, self.course, "Ch1")
        self.topic = db.create_course_topic(
            self.teacher, self.chapter, "Topic", notes="Notes")
        self.paper_id = db.create_exam_paper_draft(
            self.teacher, self.course, "Final Exam", _paper())
        db.set_exam_paper_status(self.paper_id, self.teacher, "approved")
        db.set_exam_paper_status(self.paper_id, self.teacher, "published")
        self.questions = db.get_exam_questions(self.paper_id, self.teacher)
        self._gemini = patch(
            "utils.exam_eval.call_gemini",
            return_value=('{"evaluations": []}', None))
        self._gemini.start()
        # Completing the topic would normally auto-issue a certificate; with
        # the published exam already live, the new gate blocks it until the
        # exam result is approved.
        db.set_topic_completion(self.student, self.topic, True)

    def tearDown(self):
        self._gemini.stop()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def test_submit_attempt_evaluates_and_hides_result_until_approval(self):
        submission_id = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions, correct=True))
        self.assertIsInstance(submission_id, int)

        detail = db.get_exam_submission_detail(submission_id, self.teacher)
        self.assertEqual(detail["status"], "evaluated")
        mcq_marks = [q["ai_suggested_marks"] for q in detail["questions"]
                     if q["qtype"] == "mcq"]
        self.assertEqual(mcq_marks, [2.0] * 35)

        student_view = db.get_student_exam_submission(
            self.student, self.paper_id)
        self.assertEqual(student_view["status"], "evaluated")
        self.assertIsNone(student_view["total_awarded"])
        self.assertIsNone(student_view["result"])
        self.assertTrue(all(
            a["awarded_marks"] is None for a in student_view["answers"].values()))

        # Duplicate submission is locked.
        with self.assertRaises(PermissionError):
            db.submit_exam_attempt(
                self.student, self.paper_id, _answers(self.questions))

    def test_teacher_approval_publishes_result_and_certificate_gate(self):
        submission_id = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions, correct=False))

        # Certificate is blocked before an approved exam PASS.
        self.assertIsNone(db.issue_course_certificate(self.student, self.course))

        detail = db.get_exam_submission_detail(submission_id, self.teacher)
        marks = {}
        for q in detail["questions"]:
            marks[q["id"]] = (
                q["marks"] if q["qtype"] in ("mcq", "short") else 0
            )
        db.approve_exam_submission(
            submission_id, self.teacher, marks,
            feedback="Reviewed.")

        student_view = db.get_student_exam_submission(
            self.student, self.paper_id)
        self.assertEqual(student_view["status"], "approved")
        self.assertEqual(student_view["result"], "PASS")
        self.assertEqual(student_view["percentage"], 100.0)
        self.assertIsNotNone(student_view["approved_at"])

        # Separate teacher certificate approval is required (no auto-issue).
        self.assertIsNone(db.issue_course_certificate(self.student, self.course))
        cert_res = db.approve_certificate_for_course(self.teacher, self.student, self.course, "Approved after review")
        cert = cert_res["certificate_code"]
        self.assertTrue(cert.startswith("LAI-2026-"))
        cert_rows = db.get_student_certificates(self.student)
        cert_row = next(
            row for row in cert_rows
            if row["course_id"] == self.course
        )
        self.assertEqual(cert_row["exam_result"], "PASS")

    def test_fail_result_blocks_certificate(self):
        submission_id = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions, correct=False))
        detail = db.get_exam_submission_detail(submission_id, self.teacher)
        marks = {q["id"]: 0 for q in detail["questions"]}
        db.approve_exam_submission(submission_id, self.teacher, marks)
        student_view = db.get_student_exam_submission(
            self.student, self.paper_id)
        self.assertEqual(student_view["result"], "FAIL")
        self.assertIsNone(db.issue_course_certificate(self.student, self.course))

    def test_ineligible_student_cannot_submit(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Other','other@x.com','h')")
        other = conn.execute(
            "SELECT id FROM students WHERE email='other@x.com'").fetchone()[0]
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (other, self.course))
        conn.commit()
        conn.close()
        with self.assertRaises(PermissionError):
            db.submit_exam_attempt(other, self.paper_id, {})

    def test_student_exam_payload_never_contains_keys(self):
        paper = db.get_published_exam_for_student(self.student, self.course)
        for q in paper["questions"]:
            self.assertNotIn("answer_key", q)
            self.assertNotIn("model_answer", q)
            self.assertNotIn("marking_guide", q)

    def test_result_pdf_contains_exam_date_and_approved_result(self):
        from io import BytesIO
        from pypdf import PdfReader
        from utils.exam_result_pdf import build_exam_result_pdf

        pdf_bytes = build_exam_result_pdf(
            student_name="Temporary Student",
            course_title="Temporary Course",
            paper_title="Temporary Final Exam",
            total_awarded=40,
            total_max=70,
            percentage=57.14,
            result="PASS",
            feedback="Approved.",
            exam_date="2026-12-14",
            approved_at="2026-12-14 12:00:00",
            questions=[{
                "qtype": "mcq",
                "prompt": "Question",
                "marks": 2,
                "awarded_marks": 2,
            }],
        )
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertGreater(len(pdf_bytes), 500)
        self.assertEqual(pdf_bytes[:4], b"%PDF")
        reader = PdfReader(BytesIO(pdf_bytes))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        for expected in [
            "Temporary Student",
            "Temporary Course",
            "Temporary Final Exam",
            "PASS",
            "40",
            "70",
            "57.14",
            "2026-12-14",
            "Approved.",
            "Question",
        ]:
            self.assertIn(expected, text)

    def test_legacy_course_never_bypasses_final_exam_certificate_gate(self):
        conn = db.get_connection()
        legacy_id = conn.execute(
            "INSERT INTO courses "
            "(title,slug,course_type,teacher_id,is_active,publication_status,"
            "modules_json,category,level,duration,description,"
            "completion_pct_required) "
            "VALUES ('Legacy Temp','legacy-temp','legacy',?,1,'published','[]',"
            "'Legacy','Beginner','Self-paced','Temp',100)",
            (1,),
        ).lastrowid
        conn.execute(
            "INSERT INTO enrollments "
            "(student_id,course_id,progress_pct,completed_modules) "
            "VALUES (?, ?,100,'[]')",
            (self.student, legacy_id),
        )
        conn.commit()
        conn.close()
        self.assertIsNone(
            db.issue_course_certificate(self.student, legacy_id)
        )

    def test_student_exam_overview_reports_course_status(self):
        overview = db.get_student_final_exam_overview(self.student)
        item = next(
            entry for entry in overview
            if entry["course_id"] == self.course
        )
        self.assertEqual(item["course_title"], "Course")
        self.assertTrue(item["paper"]["id"] == self.paper_id)


if __name__ == "__main__":
    unittest.main()
