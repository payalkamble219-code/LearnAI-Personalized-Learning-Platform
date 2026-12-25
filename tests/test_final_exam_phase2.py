"""Phase 2 Final Exam tests: timed drafts, autosave, deadline enforcement,
early submission, retake answer isolation and concurrency — isolated DBs."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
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


def _paper(prefix="Exam"):
    return [_mcq(f"{prefix} mcq {i}") for i in range(35)]


def _answers(questions, correct=True, skip=0):
    out = {}
    for i, q in enumerate(questions):
        if i < skip:
            continue
        if q["qtype"] == "mcq":
            out[q["id"]] = "Alpha" if correct else "Beta"
        else:
            out[q["id"]] = f"Student answer for {q['prompt']}"
    return out


class ExamPhase2Base(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-p2-", ignore_cleanup_errors=True)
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
        db.set_topic_completion(self.student, self.topic, True)

    def tearDown(self):
        self._gemini.stop()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _draft(self):
        return db.get_or_create_exam_draft(self.student, self.paper_id)

    def _expire_draft(self, draft_id, delta_seconds):
        conn = db.get_connection()
        new_deadline = (
            datetime.now(timezone.utc)
            + timedelta(seconds=delta_seconds)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE exam_attempt_drafts SET deadline=? WHERE id=?",
            (new_deadline, draft_id))
        conn.commit()
        conn.close()


class TestTimedDraft(ExamPhase2Base):
    def test_draft_created_with_180_minute_deadline_and_persists(self):
        d1 = self._draft()
        self.assertEqual(d1["attempt_no"], 1)
        self.assertEqual(d1["duration_minutes"], 180)
        started = datetime.strptime(d1["started_at"], "%Y-%m-%d %H:%M:%S")
        deadline = datetime.strptime(d1["deadline"], "%Y-%m-%d %H:%M:%S")
        self.assertAlmostEqual(
            (deadline - started).total_seconds(), 180 * 60, delta=5)
        # refresh/reconnect returns the SAME draft — timer never resets
        d2 = self._draft()
        self.assertEqual(d1["id"], d2["id"])
        self.assertEqual(d1["deadline"], d2["deadline"])

    def test_draft_requires_eligibility_enrollment_published(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Out','out@x.com','h')")
        out = conn.execute(
            "SELECT id FROM students WHERE email='out@x.com'").fetchone()[0]
        conn.commit(); conn.close()
        with self.assertRaises(PermissionError):
            db.get_or_create_exam_draft(out, self.paper_id)

    def test_custom_duration_respected(self):
        conn = db.get_connection()
        conn.execute(
            "UPDATE exam_papers SET duration_minutes=30 WHERE id=?",
            (self.paper_id,))
        conn.commit(); conn.close()
        d = self._draft()
        self.assertEqual(d["duration_minutes"], 30)
        started = datetime.strptime(d["started_at"], "%Y-%m-%d %H:%M:%S")
        deadline = datetime.strptime(d["deadline"], "%Y-%m-%d %H:%M:%S")
        self.assertAlmostEqual(
            (deadline - started).total_seconds(), 30 * 60, delta=5)


class TestAutosave(ExamPhase2Base):
    def test_save_and_restore_answers_and_marks(self):
        d = self._draft()
        q = self.questions[0]
        payload = {
            q["id"]: {"answer": "Alpha", "marked": True},
            self.questions[1]["id"]: "Beta",
            999999: {"answer": "bogus", "marked": False},
        }
        r = db.save_exam_draft_answers(
            self.student, self.paper_id, d["attempt_no"], payload)
        self.assertEqual(r["saved"], 2)  # unknown qid ignored
        got = db.get_exam_draft(self.student, self.paper_id, 1)
        self.assertEqual(got["answers"][q["id"]]["answer"], "Alpha")
        self.assertTrue(got["answers"][q["id"]]["marked"])
        self.assertEqual(
            got["answers"][self.questions[1]["id"]]["answer"], "Beta")
        self.assertNotIn(999999, got["answers"])

    def test_save_rejected_after_submission(self):
        d = self._draft()
        sub = db.submit_exam_attempt(
            self.student, self.paper_id,
            _answers(self.questions, skip=5))
        with self.assertRaises(PermissionError):
            db.save_exam_draft_answers(
                self.student, self.paper_id, 1,
                {self.questions[0]["id"]: "Alpha"})
        # draft linked to the submission
        got = db.get_exam_draft(self.student, self.paper_id, 1)
        self.assertEqual(got["submitted_submission_id"], sub)

    def test_save_rejected_after_deadline_plus_grace(self):
        d = self._draft()
        self._expire_draft(d["id"], -(db._EXAM_DEADLINE_GRACE_SECONDS + 30))
        with self.assertRaises(PermissionError):
            db.save_exam_draft_answers(
                self.student, self.paper_id, 1,
                {self.questions[0]["id"]: "Alpha"})


class TestDeadlineEnforcement(ExamPhase2Base):
    def test_submit_within_grace_after_deadline_accepted(self):
        d = self._draft()
        # deadline passed 60s ago — inside the 120s grace (auto-submit case)
        self._expire_draft(d["id"], -60)
        sub = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        self.assertIsInstance(sub, int)

    def test_submit_after_deadline_plus_grace_uses_frozen_draft_answers(self):
        """D1 fix: a fully-expired attempt must reach a terminal state.

        Autosaved answers are frozen post-grace, so the submission stores
        exactly the draft answers — caller-supplied answers are ignored.
        """
        d = self._draft()
        saved = {q["id"]: f"Frozen answer {i}" for i, q in
                 enumerate(self.questions)}
        db.save_exam_draft_answers(
            self.student, self.paper_id, 1,
            {qid: {"answer": txt, "marked": False}
             for qid, txt in saved.items()})
        self._expire_draft(d["id"], -(db._EXAM_DEADLINE_GRACE_SECONDS + 30))
        # Caller passes DIFFERENT answers — they must be ignored.
        sub = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        self.assertIsInstance(sub, int)
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT question_id, student_answer FROM "
            "exam_submission_answers WHERE submission_id=?",
            (sub,)).fetchall()
        conn.close()
        stored = {qid: txt for qid, txt in rows}
        for qid, txt in saved.items():
            self.assertEqual(stored[qid], txt)
        # draft marked as submitted and linked
        got = db.get_exam_draft(self.student, self.paper_id, 1)
        self.assertEqual(got["submitted_submission_id"], sub)

    def test_submit_after_grace_with_no_saved_answers_submits_blanks(self):
        d = self._draft()
        self._expire_draft(d["id"], -(db._EXAM_DEADLINE_GRACE_SECONDS + 30))
        sub = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        self.assertIsInstance(sub, int)
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT student_answer FROM exam_submission_answers "
            "WHERE submission_id=?", (sub,)).fetchall()
        conn.close()
        self.assertEqual(len(rows), len(self.questions))
        self.assertTrue(all(not (r[0] or "").strip() for r in rows))

    def test_repeated_submit_after_grace_cannot_duplicate(self):
        d = self._draft()
        self._expire_draft(d["id"], -(db._EXAM_DEADLINE_GRACE_SECONDS + 30))
        sub1 = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        # second call: attempt now 'evaluated' -> blocked before insert
        with self.assertRaises(PermissionError):
            db.submit_exam_attempt(
                self.student, self.paper_id, _answers(self.questions))
        conn = db.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) FROM exam_submissions WHERE paper_id=? "
            "AND student_id=?", (self.paper_id, self.student)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)
        self.assertIsInstance(sub1, int)

    def test_expired_attempt_recovers_full_teacher_retake_cycle(self):
        """D1 recovery: expired auto-submit -> teacher approve -> retake."""
        d = self._draft()
        db.save_exam_draft_answers(
            self.student, self.paper_id, 1,
            {self.questions[0]["id"]: {"answer": "kept", "marked": True}})
        self._expire_draft(d["id"], -(db._EXAM_DEADLINE_GRACE_SECONDS + 60))
        # refresh/re-login path returns the same expired draft
        again = db.get_or_create_exam_draft(self.student, self.paper_id)
        self.assertEqual(again["id"], d["id"])
        self.assertEqual(again["attempt_no"], 1)
        sub = db.submit_exam_attempt(
            self.student, self.paper_id, {})
        self.assertIsInstance(sub, int)
        # teacher approves -> retake authorized -> attempt 2 draft allowed
        detail = db.get_exam_submission_detail(sub, self.teacher)
        marks = {q["id"]: 0 for q in detail["questions"]}
        db.approve_exam_submission(sub, self.teacher, marks)
        db.authorize_exam_retake(sub, self.teacher)
        d2 = db.get_or_create_exam_draft(self.student, self.paper_id)
        self.assertEqual(d2["attempt_no"], 2)
        self.assertIsNone(d2["submitted_submission_id"])
        # attempt-1 draft answers still preserved
        conn = db.get_connection()
        kept = conn.execute(
            "SELECT answer_text FROM exam_draft_answers da JOIN "
            "exam_attempt_drafts dd ON dd.id=da.draft_id "
            "WHERE dd.student_id=? AND dd.attempt_no=1",
            (self.student,)).fetchall()
        conn.close()
        self.assertIn(("kept",), kept)

    def test_submit_without_draft_has_no_deadline(self):
        # API-level submit with no draft still works (backward compatible)
        sub = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        self.assertIsInstance(sub, int)


class TestEarlySubmission(ExamPhase2Base):
    def test_partial_answers_submit_with_blanks(self):
        sub = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions, skip=10))
        self.assertIsInstance(sub, int)
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT student_answer FROM exam_submission_answers "
            "WHERE submission_id=?", (sub,)).fetchall()
        conn.close()
        self.assertEqual(len(rows), len(self.questions))
        blanks = sum(1 for r in rows if not r[0].strip())
        self.assertEqual(blanks, 10)

    def test_unknown_question_rejected(self):
        bad = _answers(self.questions)
        bad["999999"] = "x"
        with self.assertRaises(ValueError):
            db.submit_exam_attempt(self.student, self.paper_id, bad)


class TestRetakeIsolation(ExamPhase2Base):
    def test_retake_gets_fresh_draft_and_no_prefill(self):
        d1 = self._draft()
        db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        # approve FAIL then authorize retake
        conn = db.get_connection()
        sub1 = conn.execute(
            "SELECT id FROM exam_submissions WHERE paper_id=?",
            (self.paper_id,)).fetchone()[0]
        conn.close()
        detail = db.get_exam_submission_detail(sub1, self.teacher)
        marks = {q["id"]: 0 for q in detail["questions"]}
        db.approve_exam_submission(sub1, self.teacher, marks)
        db.authorize_exam_retake(sub1, self.teacher)

        d2 = self._draft()
        self.assertEqual(d2["attempt_no"], 2)
        got = db.get_exam_draft(self.student, self.paper_id, 2)
        self.assertEqual(got["answers"], {})  # nothing prefilled
        # attempt-1 draft untouched and consumed by submission 1
        got1 = db.get_exam_draft(self.student, self.paper_id, 1)
        self.assertEqual(got1["id"], d1["id"])
        self.assertEqual(got1["submitted_submission_id"], sub1)
        # save on attempt 2, submit attempt 2 -> separate rows
        db.save_exam_draft_answers(
            self.student, self.paper_id, 2,
            {self.questions[0]["id"]: {"answer": "Gamma", "marked": True}})
        sub2 = db.submit_exam_attempt(
            self.student, self.paper_id,
            {self.questions[0]["id"]: "Gamma"})
        self.assertNotEqual(sub2, sub1)
        conn = db.get_connection()
        att = conn.execute(
            "SELECT attempt_no FROM exam_submissions WHERE id=?",
            (sub2,)).fetchone()[0]
        drows = conn.execute(
            "SELECT attempt_no, submitted_submission_id "
            "FROM exam_attempt_drafts WHERE paper_id=? AND student_id=? "
            "ORDER BY attempt_no", (self.paper_id, self.student)).fetchall()
        conn.close()
        self.assertEqual(att, 2)
        self.assertEqual([r[0] for r in drows], [1, 2])
        self.assertEqual(drows[1][1], sub2)


class TestConcurrency(ExamPhase2Base):
    def test_duplicate_draft_and_submit_protected(self):
        d1 = self._draft()
        d2 = self._draft()
        self.assertEqual(d1["id"], d2["id"])  # UNIQUE -> same session
        sub1 = db.submit_exam_attempt(
            self.student, self.paper_id, _answers(self.questions))
        with self.assertRaises(PermissionError):
            db.submit_exam_attempt(
                self.student, self.paper_id, _answers(self.questions))

    def test_draft_answers_isolated_per_attempt_and_student(self):
        d = self._draft()
        db.save_exam_draft_answers(
            self.student, self.paper_id, 1,
            {self.questions[0]["id"]: "Alpha"})
        # another student cannot read/write this draft
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('Other','other@x.com','h')")
        other = conn.execute(
            "SELECT id FROM students WHERE email='other@x.com'").fetchone()[0]
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 100, '[]')",
            (other, self.course))
        conn.commit(); conn.close()
        self.assertIsNone(
            db.get_exam_draft(other, self.paper_id, 1))
        with self.assertRaises(PermissionError):
            db.save_exam_draft_answers(
                other, self.paper_id, 1,
                {self.questions[0]["id"]: "Beta"})


if __name__ == "__main__":
    unittest.main()
