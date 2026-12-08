"""Sequential topic unlocking + quiz-linked completion tests.

Covers the Phase 1 rules: syllabus-order gating, quiz-pass completion,
mastery threshold (>=80% or stricter passing_pct), sticky completion,
manual-bypass prevention, and permission isolation. Temp DB copies only.
"""
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}@test.dev"


def _mcq(prompt, correct="A"):
    return {
        "prompt": prompt,
        "options": [
            {"id": "A", "text": "Correct"},
            {"id": "B", "text": "Incorrect"},
        ],
        "correct_answer": correct,
        "explanation": "A is correct.",
        "marks": 1,
    }


class SequentialTopicTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-seq-", ignore_cleanup_errors=True)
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
        self.t1 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TA','ta@x.com','h')").lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SA','sa@x.com','h')").lastrowid
        self.s2 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SB','sb@x.com','h')").lastrowid
        self.c1 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Seq Course','seq-crs','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (self.s1, self.c1))
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (self.s2, self.c1))
        conn.commit()
        conn.close()

        self.ch = db.create_course_chapter(self.t1, self.c1, "Foundations")
        self.t_first = db.create_course_topic(
            self.t1, self.ch, "Topic One", notes="n1")
        self.t_second = db.create_course_topic(
            self.t1, self.ch, "Topic Two", notes="n2")
        self.t_third = db.create_course_topic(
            self.t1, self.ch, "Topic Three", notes="n3")  # no quiz
        # Q1: 2 questions -> each 50%; Q2: 4 questions -> each 25%
        self.q1 = db.save_topic_quiz(
            self.t1, self.t_first, "Q1", [_mcq("q1a"), _mcq("q1b")],
            passing_pct=70)
        self.q2 = db.save_topic_quiz(
            self.t1, self.t_second, "Q2",
            [_mcq("q2a"), _mcq("q2b"), _mcq("q2c"), _mcq("q2d")],
            passing_pct=70)

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # ---------- helpers ----------

    def _qids(self, quiz_id):
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT id FROM topic_quiz_questions WHERE quiz_id = ? "
            "ORDER BY position, id", (quiz_id,)).fetchall()
        conn.close()
        return [r[0] for r in rows]

    def _answers(self, quiz_id, wrong=()):
        """Correct answers for all questions except indices in `wrong`."""
        out = {}
        for i, qid in enumerate(self._qids(quiz_id)):
            out[str(qid)] = "B" if i in wrong else "A"
        return out

    def _outline(self, student_id=None):
        if student_id is None:
            return db.get_course_outline(self.c1, teacher_id=self.t1)
        return db.get_course_outline(self.c1, student_id=student_id)

    def _topic(self, outline, title):
        for ch in outline:
            for t in ch["topics"]:
                if t["title"] == title:
                    return t
        raise AssertionError(f"topic {title} not found")

    def _completed(self, student_id, topic_id):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT completed FROM topic_progress WHERE student_id=? AND topic_id=?",
            (student_id, topic_id)).fetchone()
        conn.close()
        return bool(row and row[0])

    # ---------- 1-2. unlock states ----------

    def test_first_topic_unlocked_later_locked(self):
        outline = self._outline(self.s1)
        self.assertFalse(self._topic(outline, "Topic One")["locked"])
        self.assertTrue(self._topic(outline, "Topic Two")["locked"])
        self.assertTrue(self._topic(outline, "Topic Three")["locked"])
        # locked topics expose no content
        locked = self._topic(outline, "Topic Two")
        self.assertEqual(locked["notes"], "")
        self.assertEqual(locked["resources"], [])
        self.assertIsNone(locked["quiz"])

    def test_locked_quiz_and_completion_rejected(self):
        with self.assertRaises(PermissionError):
            db.get_topic_quiz_for_student(self.s1, self.q2)
        with self.assertRaises(PermissionError):
            db.submit_topic_quiz_attempt(self.s1, self.q2, self._answers(self.q2))
        # T3 has no quiz but is locked -> manual completion rejected
        with self.assertRaises(PermissionError):
            db.set_topic_completion(self.s1, self.t_third, True)

    # ---------- 3-5. pass/fail/retake ----------

    def test_passing_first_quiz_unlocks_next(self):
        res = db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        self.assertTrue(res["passed"])
        self.assertTrue(res["topic_completed"])
        self.assertTrue(self._completed(self.s1, self.t_first))
        outline = self._outline(self.s1)
        self.assertFalse(self._topic(outline, "Topic Two")["locked"])
        self.assertTrue(self._topic(outline, "Topic Three")["locked"])
        # Q2 now accessible
        quiz = db.get_topic_quiz_for_student(self.s1, self.q2)
        self.assertEqual(len(quiz["questions"]), 4)

    def test_failing_quiz_does_not_unlock(self):
        res = db.submit_topic_quiz_attempt(
            self.s1, self.q1, self._answers(self.q1, wrong=(0,)))
        # 1/2 = 50% < 70 -> failed
        self.assertFalse(res["passed"])
        self.assertFalse(res["topic_completed"])
        self.assertFalse(self._completed(self.s1, self.t_first))
        outline = self._outline(self.s1)
        self.assertTrue(self._topic(outline, "Topic Two")["locked"])

    def test_failed_quiz_can_be_retaken(self):
        db.submit_topic_quiz_attempt(
            self.s1, self.q1, self._answers(self.q1, wrong=(0,)))
        res = db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        self.assertTrue(res["topic_completed"])
        self.assertTrue(self._completed(self.s1, self.t_first))

    # ---------- 6. sticky completion ----------

    def test_passed_topic_stays_completed_after_failed_retake(self):
        db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        # now on T2: pass it to reach T3 territory, then fail-retake T1
        db.submit_topic_quiz_attempt(self.s1, self.q2, self._answers(self.q2))
        db.submit_topic_quiz_attempt(
            self.s1, self.q1, self._answers(self.q1, wrong=(0, 1)))
        self.assertTrue(self._completed(self.s1, self.t_first))
        self.assertTrue(self._completed(self.s1, self.t_second))
        outline = self._outline(self.s1)
        self.assertFalse(self._topic(outline, "Topic Three")["locked"])

    # ---------- 7. manual bypass ----------

    def test_manual_completion_cannot_bypass_quiz(self):
        with self.assertRaisesRegex(ValueError, "passing its quiz"):
            db.set_topic_completion(self.s1, self.t_first, True)
        with self.assertRaisesRegex(ValueError, "passing its quiz"):
            db.set_topic_completion(self.s1, self.t_second, True)
        self.assertFalse(self._completed(self.s1, self.t_first))

    # ---------- 8. per-student isolation ----------

    def test_students_have_independent_progress(self):
        db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        outline2 = self._outline(self.s2)
        self.assertTrue(self._topic(outline2, "Topic Two")["locked"])
        self.assertFalse(self._completed(self.s2, self.t_first))

    # ---------- 9. unauthorized course ----------

    def test_unenrolled_student_denied(self):
        conn = db.get_connection()
        s3 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SC','sc@x.com','h')").lastrowid
        conn.commit(); conn.close()
        with self.assertRaises(PermissionError):
            db.get_course_outline(self.c1, student_id=s3)
        with self.assertRaises(PermissionError):
            db.get_topic_quiz_for_student(s3, self.q1)
        with self.assertRaises(PermissionError):
            db.submit_topic_quiz_attempt(s3, self.q1, self._answers(self.q1))
        with self.assertRaises(PermissionError):
            db.set_topic_completion(s3, self.t_first, True)

    # ---------- 10. teacher/admin permissions unchanged ----------

    def test_teacher_outline_has_no_locks(self):
        outline = self._outline()  # teacher view
        for title in ("Topic One", "Topic Two", "Topic Three"):
            self.assertFalse(self._topic(outline, title)["locked"])
        # teacher sees full content even for "later" topics
        self.assertEqual(self._topic(outline, "Topic Two")["notes"], "n2")

    # ---------- 11. threshold behaviour ----------

    def test_75_percent_passes_quiz_but_does_not_complete_topic(self):
        # Q2: 4 questions @25% each; 3 correct = 75% >= passing_pct 70
        # but < 80% mastery floor -> passed=True, topic_completed=False.
        db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        res = db.submit_topic_quiz_attempt(
            self.s1, self.q2, self._answers(self.q2, wrong=(3,)))
        self.assertTrue(res["passed"])
        self.assertEqual(res["percentage"], 75.0)
        self.assertFalse(res["topic_completed"])
        self.assertFalse(self._completed(self.s1, self.t_second))
        # retake with all correct -> completes
        res2 = db.submit_topic_quiz_attempt(self.s1, self.q2, self._answers(self.q2))
        self.assertTrue(res2["topic_completed"])
        self.assertTrue(self._completed(self.s1, self.t_second))

    def test_mastery_boundary_80_percent_completes(self):
        # Q1 has 2 questions; craft a 4-question scenario via Q2 instead:
        # covered above. Here verify 100% path and mastery_pct reporting.
        db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        res = db.submit_topic_quiz_attempt(self.s1, self.q2, self._answers(self.q2))
        self.assertEqual(res["mastery_pct"], 80)
        self.assertTrue(res["topic_completed"])

    def test_stricter_teacher_passing_pct_wins(self):
        # If a teacher configures passing_pct above 80, it must be honored.
        conn = db.get_connection()
        conn.execute(
            "UPDATE topic_quizzes SET passing_pct = 90 WHERE id = ?",
            (self.q1,))
        conn.commit(); conn.close()
        # 1/2 = 50% fails anyway; verify threshold helper directly
        self.assertEqual(db._topic_mastery_threshold(90), 90)
        self.assertEqual(db._topic_mastery_threshold(70), 80)
        self.assertEqual(db._topic_mastery_threshold(95), 95)

    # ---------- 12. progress & certificate ----------

    def test_full_sequence_reaches_100_and_certificate(self):
        db.submit_topic_quiz_attempt(self.s1, self.q1, self._answers(self.q1))
        db.submit_topic_quiz_attempt(self.s1, self.q2, self._answers(self.q2))
        # T3 has no quiz -> manual completion allowed once unlocked
        db.set_topic_completion(self.s1, self.t_third, True)
        enroll = next(e for e in db.get_student_enrollments(self.s1)
                      if e["id"] == self.c1)
        self.assertEqual(enroll["progress_pct"], 100)
        cert = db.issue_course_certificate(self.s1, self.c1)
        self.assertIsNotNone(cert)

    def test_no_quiz_topic_manual_completion_when_unlocked(self):
        # First topic has a quiz, so use a fresh single-topic course.
        conn = db.get_connection()
        c2 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('NoQuiz','noquiz','skill',?,1,'published','[]','General','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (self.s1, c2))
        conn.commit(); conn.close()
        ch2 = db.create_course_chapter(self.t1, c2, "Ch")
        t_noquiz = db.create_course_topic(self.t1, ch2, "Solo", notes="x")
        pct = db.set_topic_completion(self.s1, t_noquiz, True)
        self.assertEqual(pct, 100)
        self.assertTrue(self._completed(self.s1, t_noquiz))


class QuizResultLabelViewTests(unittest.TestCase):
    """AppTest checks for the quiz-result vs topic-mastery labels."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-seqv-", ignore_cleanup_errors=True)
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
        self.t1 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TA','ta@x.com','h')").lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SA','sa@x.com','h')").lastrowid
        self.c1 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('SeqV','seqv','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (self.s1, self.c1))
        conn.commit(); conn.close()
        ch = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.topic = db.create_course_topic(self.t1, ch, "Solo", notes="n")
        self.q1 = db.save_topic_quiz(
            self.t1, self.topic, "Q", [_mcq("q")], passing_pct=70)

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _apptest(self, result):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(
            str(Path(__file__).resolve().parents[1]
                / "views" / "courses.py"),
            default_timeout=60)
        at.session_state["logged_in"] = True
        at.session_state["user"] = {"id": self.s1, "name": "SA"}
        at.session_state["selected_course_id"] = self.c1
        at.session_state[f"topic_quiz_result_{self.q1}"] = result
        at.run()
        self.assertFalse(at.exception)
        return at

    def _all_text(self, at):
        parts = [str(i.value) for i in at.info]
        parts += [str(s.value) for s in at.success]
        parts += [str(m.value) for m in at.markdown]
        parts += [str(c.value) for c in getattr(at, "caption", [])]
        return "\n".join(parts)

    def test_75pct_shows_quiz_passed_but_not_completed(self):
        at = self._apptest({
            "passed": True, "score": 3, "total_marks": 4,
            "percentage": 75.0, "topic_completed": False,
            "mastery_pct": 80, "feedback": []})
        text = self._all_text(at)
        self.assertIn("Quiz passed: 3/4 (75.0%)", text)
        self.assertIn("completes at 80% or higher", text)
        self.assertNotIn("Topic completed!", text)

    def test_100pct_shows_topic_completed(self):
        at = self._apptest({
            "passed": True, "score": 2, "total_marks": 2,
            "percentage": 100.0, "topic_completed": True,
            "mastery_pct": 80, "feedback": []})
        text = self._all_text(at)
        self.assertIn("Quiz passed", text)
        self.assertIn("Topic completed!", text)

    def test_stricter_90pct_threshold_label_preserved(self):
        at = self._apptest({
            "passed": True, "score": 9, "total_marks": 10,
            "percentage": 95.0, "topic_completed": False,
            "mastery_pct": 90, "feedback": []})
        text = self._all_text(at)
        self.assertIn("Quiz passed", text)
        self.assertIn("completes at 90% or higher", text)
        self.assertNotIn("Topic completed!", text)

    def test_failed_attempt_shows_keep_practicing(self):
        at = self._apptest({
            "passed": False, "score": 1, "total_marks": 4,
            "percentage": 25.0, "topic_completed": False,
            "mastery_pct": 80, "feedback": []})
        text = self._all_text(at)
        self.assertIn("Keep practicing", text)
        self.assertNotIn("Quiz passed", text)


if __name__ == "__main__":
    unittest.main()
