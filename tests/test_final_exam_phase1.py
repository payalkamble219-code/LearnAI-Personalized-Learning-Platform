"""Phase 1 Final Exam tests: proctoring authorization, attempt-numbered
retakes, parent result email and post-approval result privacy.

All tests run on isolated temporary databases.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
import utils.notification_dispatch as _notification_dispatch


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


class ExamPhase1Base(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-p1-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        # Never attempt real SMTP during tests; individual tests may layer
        # their own patch on top to assert dispatch behaviour.
        self._mail_patcher = patch.object(
            _notification_dispatch, "send_to_linked_parents",
            return_value={"linked": True, "sent": 0, "failed": 0})
        self._mail_patcher.start()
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
        self.other_teacher = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('Other','other-t@x.com','h')").lastrowid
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
        db.set_topic_completion(self.student, self.topic, True)

    def tearDown(self):
        self._gemini.stop()
        self._mail_patcher.stop()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _submit(self, correct=True):
        return db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions, correct))

    def _approve(self, submission_id, marks_value=0.0):
        detail = db.get_exam_submission_detail(submission_id, self.teacher)
        marks = {q["id"]: marks_value for q in detail["questions"]}
        db.approve_exam_submission(
            submission_id, self.teacher, marks, feedback="Reviewed.")


class TestProctoringSecurity(ExamPhase1Base):
    def test_network_status_events_are_recorded_as_non_punitive_evidence(self):
        n = db.record_exam_proctoring_events(
            self.student,
            self.paper_id,
            [
                {"type": "network_offline", "detail": "disconnected", "ts": "t"},
                {"type": "network_online", "detail": "reconnected", "ts": "t"},
                {"type": "unknown_event", "ts": "t"},
            ],
        )
        self.assertEqual(n, 2)
        events = db.get_exam_proctoring_events(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(
            {event["event_type"] for event in events},
            {"network_offline", "network_online"},
        )

    def test_events_require_published_paper_enrollment_and_eligibility(self):
        events = [{"type": "tab_hidden", "ts": "t"}]
        # eligible enrolled student -> accepted
        n = db.record_exam_proctoring_events(
            self.student, self.paper_id, events)
        self.assertEqual(n, 1)
        # unenrolled student -> rejected
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('NoEnroll','ne@x.com','h')")
        ne = conn.execute(
            "SELECT id FROM students WHERE email='ne@x.com'").fetchone()[0]
        conn.commit(); conn.close()
        with self.assertRaises(PermissionError):
            db.record_exam_proctoring_events(ne, self.paper_id, events)
        # enrolled but topic-incomplete -> rejected
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Partial','p@x.com','h')")
        partial = conn.execute(
            "SELECT id FROM students WHERE email='p@x.com'").fetchone()[0]
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 50, '[]')",
            (partial, self.course))
        conn.commit(); conn.close()
        with self.assertRaises(PermissionError):
            db.record_exam_proctoring_events(partial, self.paper_id, events)

    def test_events_link_to_submission_after_submit(self):
        db.record_exam_proctoring_events(
            self.student, self.paper_id,
            [{"type": "session_start", "ts": "t"},
             {"type": "bogus_type", "ts": "t"}])
        sub_id = self._submit()
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT submission_id, event_type FROM exam_proctoring_events "
            "WHERE student_id=? AND paper_id=? ORDER BY id",
            (self.student, self.paper_id)).fetchall()
        conn.close()
        self.assertEqual(len(rows), 1)  # bogus type dropped
        self.assertEqual(rows[0][0], sub_id)
        self.assertEqual(rows[0][1], "session_start")

    def test_proctoring_read_requires_teacher_authorization(self):
        db.record_exam_proctoring_events(
            self.student, self.paper_id, [{"type": "heartbeat", "ts": "t"}])
        with self.assertRaises(PermissionError):
            db.get_exam_proctoring_events(
                self.student, self.paper_id, self.other_teacher)
        events = db.get_exam_proctoring_events(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(len(events), 1)
        self.assertIn("submission_id", events[0])


class TestRetakeWorkflow(ExamPhase1Base):
    def test_retake_blocked_until_approved_and_authorized(self):
        sub1 = self._submit(correct=False)
        # previous attempt still under review -> cannot resubmit at all
        with self.assertRaises(PermissionError):
            self._submit()
        self._approve(sub1, 0.0)
        # approved but no authorization -> still blocked
        with self.assertRaises(PermissionError):
            self._submit()
        # unauthorized teacher cannot authorize
        with self.assertRaises(PermissionError):
            db.authorize_exam_retake(sub1, self.other_teacher)
        # authorized but duplicate active authorization rejected

    def test_full_retake_cycle_preserves_attempts(self):
        sub1 = self._submit(correct=False)
        self._approve(sub1, 0.0)
        before = db.get_exam_submission_detail(sub1, self.teacher)
        self.assertEqual(before["result"], "FAIL")

        auth_id = db.authorize_exam_retake(sub1, self.teacher)
        self.assertIsInstance(auth_id, int)
        auth = db.get_exam_retake_authorization(self.student, self.paper_id)
        self.assertEqual(auth["submission_id"], sub1)
        # duplicate active authorization rejected
        with self.assertRaises(PermissionError):
            db.authorize_exam_retake(sub1, self.teacher)
        # student notified
        conn = db.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE student_id=? "
            "AND notification_type='exam_retake_authorized'",
            (self.student,)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

        sub2 = self._submit(correct=True)
        self.assertNotEqual(sub2, sub1)
        # attempt numbers and preservation
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT id, attempt_no, status, result FROM exam_submissions "
            "WHERE paper_id=? AND student_id=? ORDER BY attempt_no",
            (self.paper_id, self.student)).fetchall()
        conn.close()
        self.assertEqual([r[1] for r in rows], [1, 2])
        self.assertEqual(rows[0][0], sub1)
        self.assertEqual(rows[0][3], "FAIL")  # attempt 1 untouched
        # authorization consumed -> no third attempt without new auth
        self.assertIsNone(
            db.get_exam_retake_authorization(self.student, self.paper_id))
        with self.assertRaises(PermissionError):
            self._submit()
        # student view shows latest attempt only
        view = db.get_student_exam_submission(self.student, self.paper_id)
        self.assertEqual(view["id"], sub2)
        self.assertEqual(view["attempt_no"], 2)
        self.assertEqual(view["status"], "evaluated")
        attempts = db.get_exam_submission_attempts(
            self.student, self.paper_id)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0]["attempt_no"], 2)

    def test_retake_pass_issues_certificate_and_preserves_fail(self):
        sub1 = self._submit(correct=False)
        self._approve(sub1, 0.0)
        self.assertIsNone(db.issue_course_certificate(self.student, self.course))
        db.authorize_exam_retake(sub1, self.teacher)
        sub2 = self._submit(correct=True)
        detail = db.get_exam_submission_detail(sub2, self.teacher)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        db.approve_exam_submission(sub2, self.teacher, marks)
        view = db.get_student_exam_submission(self.student, self.paper_id)
        self.assertEqual(view["result"], "PASS")
        self.assertIsNone(db.issue_course_certificate(self.student, self.course))
        cert = db.approve_certificate_for_course(self.teacher, self.student, self.course)["certificate_code"]
        self.assertIsNotNone(cert)
        # both attempts still present
        conn = db.get_connection()
        count = conn.execute(
            "SELECT COUNT(*) FROM exam_submissions WHERE paper_id=? "
            "AND student_id=?", (self.paper_id, self.student)).fetchone()[0]
        conn.close()
        self.assertEqual(count, 2)


class TestParentEmailAndPrivacy(ExamPhase1Base):
    def setUp(self):
        super().setUp()
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO parents (student_id, parent_name, parent_email, "
            "password, phone) VALUES (?, 'Parent', 'parent@x.com', 'h', '')",
            (self.student,))
        conn.commit(); conn.close()

    def test_parent_result_email_dispatched_on_approval(self):
        sub_id = self._submit(correct=True)
        detail = db.get_exam_submission_detail(sub_id, self.teacher)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        with patch("utils.notification_dispatch.send_to_linked_parents") as m:
            m.return_value = {"linked": True, "sent": 1, "failed": 0}
            db.approve_exam_submission(sub_id, self.teacher, marks)
            _notification_dispatch.wait_for_email_tasks(timeout=2)
        self.assertTrue(m.called)
        titles = [c.kwargs.get("title", "") for c in m.call_args_list]
        self.assertTrue(any("Final Exam" in t for t in titles), titles)

    def test_email_failure_does_not_break_approval(self):
        sub_id = self._submit(correct=False)
        detail = db.get_exam_submission_detail(sub_id, self.teacher)
        marks = {q["id"]: 0 for q in detail["questions"]}
        with patch(
                "utils.notification_dispatch.send_to_linked_parents",
                side_effect=RuntimeError("smtp down")):
            db.approve_exam_submission(sub_id, self.teacher, marks)
        view = db.get_student_exam_submission(self.student, self.paper_id)
        self.assertEqual(view["status"], "approved")
        self.assertEqual(view["result"], "FAIL")

    def test_result_reasons_only_after_approval_and_no_keys(self):
        sub_id = self._submit(correct=True)
        conn = db.get_connection()
        conn.execute(
            "UPDATE exam_submission_answers SET teacher_note='note-x', "
            "eval_detail='reason-y' WHERE submission_id=?",
            (sub_id,))
        conn.commit(); conn.close()
        view = db.get_student_exam_submission(self.student, self.paper_id)
        self.assertEqual(view["status"], "evaluated")
        for a in view["answers"].values():
            self.assertIsNone(a["teacher_note"])
            self.assertIsNone(a["eval_detail"])
            self.assertNotIn("model_answer", a)
            self.assertNotIn("marking_guide", a)
        detail = db.get_exam_submission_detail(sub_id, self.teacher)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        notes = {q["id"]: "graded" for q in detail["questions"]}
        db.approve_exam_submission(
            sub_id, self.teacher, marks, notes_map=notes)
        view = db.get_student_exam_submission(self.student, self.paper_id)
        self.assertEqual(view["status"], "approved")
        seen_note = seen_reason = False
        for a in view["answers"].values():
            if a.get("teacher_note"):
                seen_note = True
            if a.get("eval_detail"):
                seen_reason = True
            self.assertNotIn("model_answer", a)
            self.assertNotIn("marking_guide", a)
        self.assertTrue(seen_note)
        self.assertTrue(seen_reason)

    def test_other_student_sees_no_submission(self):
        self._submit(correct=True)
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Other','o@x.com','h')")
        other = conn.execute(
            "SELECT id FROM students WHERE email='o@x.com'").fetchone()[0]
        conn.commit(); conn.close()
        self.assertIsNone(
            db.get_student_exam_submission(other, self.paper_id))
        self.assertEqual(
            db.get_exam_submission_attempts(other, self.paper_id), [])


class TestEligibilityInDAO(ExamPhase1Base):
    def test_published_exam_hidden_until_topics_complete(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Partial','pp@x.com','h')")
        partial = conn.execute(
            "SELECT id FROM students WHERE email='pp@x.com'").fetchone()[0]
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 100, '[]')",
            (partial, self.course))
        conn.commit(); conn.close()
        # enrolled + 100% legacy progress but topic incomplete -> hidden
        self.assertIsNone(
            db.get_published_exam_for_student(partial, self.course))
        # eligible student still receives the paper without keys
        paper = db.get_published_exam_for_student(self.student, self.course)
        self.assertIsNotNone(paper)
        for q in paper["questions"]:
            self.assertNotIn("answer_key", q)


class TestAttemptMigration(unittest.TestCase):
    """Legacy exam_submissions (UNIQUE paper+student, no attempt_no) must be
    rebuilt preserving rows and children."""

    def test_legacy_table_rebuild_preserves_rows(self):
        temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-mig-", ignore_cleanup_errors=True)
        self.addCleanup(temp_dir.cleanup)
        with patch.object(
                db, "DB_PATH",
                str(Path(temp_dir.name) / "test.db")):
            for n in ("DEMO_STUDENT_EMAIL", "DEMO_TEACHER_EMAIL"):
                pass
            demo = {n: getattr(db, n) for n in (
                "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
                "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
                "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
            for n in demo:
                setattr(db, n, "")
            self.addCleanup(
                lambda: [setattr(db, n, v) for n, v in demo.items()])
            db.create_tables()
            conn = db.get_connection()
            teacher = conn.execute(
                "INSERT INTO teachers (name,email,password) "
                "VALUES ('T','t@x.com','h')").lastrowid
            student = conn.execute(
                "INSERT INTO students (name,email,password) "
                "VALUES ('S','s@x.com','h')").lastrowid
            course = conn.execute(
                "INSERT INTO courses (title, slug, course_type, teacher_id, "
                "is_active, publication_status, modules_json, category, "
                "level, duration, description) "
                "VALUES ('C','c','skill',?,1,'published','[]','Cat',"
                "'B','Self','d')", (teacher,)).lastrowid
            conn.commit()

            # Simulate the pre-retake legacy table + one legacy submission
            # with a child answer row.
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("DROP TABLE exam_submissions")
            conn.execute("""
                CREATE TABLE exam_submissions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    paper_id INTEGER NOT NULL,
                    student_id INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'submitted'
                        CHECK (status IN ('submitted','evaluated','approved')),
                    total_awarded REAL, total_max REAL, percentage REAL,
                    result TEXT CHECK (result IS NULL OR result IN ('PASS','FAIL')),
                    feedback TEXT, eval_model TEXT, eval_error TEXT,
                    submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    evaluated_at TIMESTAMP, approved_at TIMESTAMP,
                    approved_by INTEGER,
                    FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
                    FOREIGN KEY (student_id) REFERENCES students(id),
                    FOREIGN KEY (approved_by) REFERENCES teachers(id),
                    UNIQUE(paper_id, student_id)
                )
            """)
            paper = conn.execute("""
                INSERT INTO exam_papers (teacher_id, course_id, title,
                    status, total_marks, generated_by)
                VALUES (?, ?, 'P', 'published', 70, 'manual')
            """, (teacher, course)).lastrowid
            conn.execute("""
                INSERT INTO exam_submissions (paper_id, student_id, status,
                    total_awarded, total_max, percentage, result)
                VALUES (?, ?, 'approved', 55, 70, 78.57, 'PASS')
            """, (paper, student))
            legacy_sub = conn.execute(
                "SELECT id FROM exam_submissions").fetchone()[0]
            q = conn.execute("""
                INSERT INTO exam_questions (paper_id, qtype, prompt, marks,
                    position) VALUES (?, 'mcq', 'Q?', 2, 0)
            """, (paper,)).lastrowid
            conn.execute("""
                INSERT INTO exam_submission_answers
                    (submission_id, question_id, student_answer,
                     awarded_marks)
                VALUES (?, ?, 'Alpha', 2)
            """, (legacy_sub, q))
            conn.commit()
            conn.execute("PRAGMA foreign_keys = ON")
            conn.close()

            # Re-run schema migration -> rebuild must preserve everything.
            db.create_tables()
            conn = db.get_connection()
            row = conn.execute(
                "SELECT id, attempt_no, status, result, total_awarded "
                "FROM exam_submissions WHERE id=?", (legacy_sub,)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[1], 1)
            self.assertEqual(row[2], "approved")
            self.assertEqual(row[3], "PASS")
            self.assertEqual(row[4], 55)
            ans = conn.execute(
                "SELECT COUNT(*) FROM exam_submission_answers "
                "WHERE submission_id=?", (legacy_sub,)).fetchone()[0]
            self.assertEqual(ans, 1)
            # new uniqueness allows a second attempt for same student+paper
            conn.execute("""
                INSERT INTO exam_submissions (paper_id, student_id, attempt_no)
                VALUES (?, ?, 2)
            """, (paper, student))
            conn.commit()
            violations = conn.execute(
                "PRAGMA foreign_key_check").fetchall()
            conn.close()
            self.assertEqual(violations, [])


class TestSmtpSafetyGuard(unittest.TestCase):
    """Automated tests must never reach real SMTP, even with a missing mock."""

    def test_real_smtp_suppressed_under_unittest(self):
        import smtplib
        import utils.email_otp as email_otp
        self.assertFalse(isinstance(
            smtplib.SMTP, unittest.mock.NonCallableMock))
        # Force configured SMTP creds so the result does not depend on
        # ambient .env/environment state or test execution order.
        with patch("utils.email_otp.get_config_value", side_effect=lambda k: {
            "SMTP_EMAIL": "sender@example.test",
            "SMTP_APP_PASSWORD": "mocked-secret",
        }.get(k, "")):
            sent, status = email_otp.send_parent_event_email(
                "parent@x.com", "Student", "Title", "Message")
        self.assertFalse(sent)
        self.assertIn("disabled while automated tests", status)

    def test_mocked_smtp_still_reaches_sender(self):
        import utils.email_otp as email_otp
        server = unittest.mock.MagicMock()
        server.sendmail.return_value = {}
        context = unittest.mock.MagicMock()
        context.__enter__.return_value = server
        with (
            patch("utils.email_otp.get_config_value", side_effect=lambda k: {
                "SMTP_EMAIL": "sender@example.test",
                "SMTP_APP_PASSWORD": "mocked-secret",
            }.get(k, "")),
            patch("utils.email_otp.smtplib.SMTP", return_value=context),
        ):
            sent, status = email_otp.send_parent_event_email(
                "guardian@example.test", "Student", "Title", "Message")
        self.assertTrue(sent, status)


if __name__ == "__main__":
    unittest.main()
