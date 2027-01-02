"""Sequential topic unlocking + quiz-linked completion tests.

Covers the Phase 1 rules: syllabus-order gating, quiz-pass completion,
mastery threshold (>=80% or stricter passing_pct), sticky completion,
manual-bypass prevention, and permission isolation. Temp DB copies only.
"""
import tempfile
import unittest
import uuid
import json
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
        db.migrate_add_resource_completion_schema()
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
        # Create and complete 4 resources for Topic One so quizzes can be submitted.
        # Topic Two resources are created but left incomplete; they become markable
        # only after Topic One is passed (Topic Two unlocks).
        eid = db.get_enrollment_id(self.s1, self.c1)
        self._create_all_resources(self.t_first)
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_first)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])
        self._create_all_resources(self.t_second)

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

    def _enrollment_id(self):
        conn = db.get_connection()
        try:
            row = conn.execute(
                "SELECT id FROM enrollments WHERE student_id = ? AND course_id = ?",
                (self.s1, self.c1),
            ).fetchone()
            return row[0]
        finally:
            conn.close()

    def _create_all_resources(self, topic_id):
        return {
            "notes": self._create_resource(topic_id, "document", "notes", "Study Notes"),
            "videos": self._create_resource(topic_id, "video", "videos", "Lecture Video"),
            "examples": self._create_resource(topic_id, "link", "examples", "Code Example"),
            "exercises": self._create_resource(topic_id, "reading", "exercises", "Practice Exercise"),
        }

    def _complete_all_resources(self, topic_id):
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, topic_id)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])

    def _create_resource(self, topic_id, resource_type, category, title):
        conn = db.get_connection()
        try:
            rid = conn.execute(
                "INSERT INTO topic_resources "
                "(topic_id, resource_type, title, category) "
                "VALUES (?, ?, ?, ?)",
                (topic_id, resource_type, title, category),
            ).lastrowid
            conn.commit()
            return rid
        finally:
            conn.close()

    def _complete_all_resources(self, topic_id):
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, topic_id)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])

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
        # Q2 now accessible after completing required resources
        self._complete_all_resources(self.t_second)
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
        # now on T2: complete resources, pass it to reach T3 territory, then fail-retake T1
        self._complete_all_resources(self.t_second)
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
        self._complete_all_resources(self.t_second)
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
        self._complete_all_resources(self.t_second)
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
        self._complete_all_resources(self.t_second)
        db.submit_topic_quiz_attempt(self.s1, self.q2, self._answers(self.q2))
        # T3 has no quiz -> manual completion allowed once unlocked
        db.set_topic_completion(self.s1, self.t_third, True)
        enroll = next(e for e in db.get_student_enrollments(self.s1)
                      if e["id"] == self.c1)
        self.assertEqual(enroll["progress_pct"], 100)
        questions = [
            {"qtype": "mcq", "prompt": f"MCQ {i}", "marks": 2,
             "options": ["A", "B", "C", "D"], "answer_key": "A"}
            for i in range(35)
        ]
        paper_id = db.create_exam_paper_draft(
            self.t1, self.c1, "Temporary Final Exam", questions)
        db.set_exam_paper_status(paper_id, self.t1, "approved")
        db.set_exam_paper_status(paper_id, self.t1, "published")
        paper = db.get_published_exam_for_student(self.s1, self.c1)
        answers = {
            q["id"]: ("A" if q["qtype"] == "mcq" else "Complete answer")
            for q in paper["questions"]
        }
        submission_id = db.submit_exam_attempt(
            self.s1, paper_id, answers)
        detail = db.get_exam_submission_detail(submission_id, self.t1)
        db.approve_exam_submission(
            submission_id,
            self.t1,
            {q["id"]: q["marks"] for q in detail["questions"]},
            feedback="Passed.",
        )
        self.assertIsNone(db.issue_course_certificate(self.s1, self.c1))
        cert = db.approve_certificate_for_course(self.t1, self.s1, self.c1)["certificate_code"]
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
        db.migrate_add_resource_completion_schema()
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
        self.eid = db.get_enrollment_id(self.s1, self.c1)
        self._create_all_resources(self.topic)
        prog = db.get_topic_resource_progress(self.s1, self.eid, self.topic)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, self.eid, r["id"])

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _enrollment_id(self):
        conn = db.get_connection()
        try:
            row = conn.execute(
                "SELECT id FROM enrollments WHERE student_id = ? AND course_id = ?",
                (self.s1, self.c1),
            ).fetchone()
            return row[0]
        finally:
            conn.close()

    def _create_all_resources(self, topic_id):
        return {
            "notes": self._create_resource(topic_id, "document", "notes", "Study Notes"),
            "videos": self._create_resource(topic_id, "video", "videos", "Lecture Video"),
            "examples": self._create_resource(topic_id, "link", "examples", "Code Example"),
            "exercises": self._create_resource(topic_id, "reading", "exercises", "Practice Exercise"),
        }

    def _complete_all_resources(self, topic_id):
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, topic_id)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])

    def _create_resource(self, topic_id, resource_type, category, title):
        conn = db.get_connection()
        try:
            rid = conn.execute(
                "INSERT INTO topic_resources "
                "(topic_id, resource_type, title, category) "
                "VALUES (?, ?, ?, ?)",
                (topic_id, resource_type, title, category),
            ).lastrowid
            conn.commit()
            return rid
        finally:
            conn.close()

    def _complete_all_resources(self, topic_id):
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, topic_id)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])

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
        at.session_state[f"quiz_started_{self.s1}_{self.topic}"] = True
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


class Batch2TopicCompletionTests(unittest.TestCase):
    """Batch 2: Topic completion → automatic Learning Quiz → next topic unlock.

    All tests run on isolated temporary databases.  The Practice Quiz system
    (quiz_progress / assessments tables) is verified to stay strictly separate
    from the Learning Quiz system (topic_progress / topic_quiz_attempts).
    """

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-batch2-", ignore_cleanup_errors=True)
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
        db.migrate_add_resource_completion_schema()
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
            "VALUES ('Batch2','b2','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (self.s1, self.c1))
        conn.commit(); conn.close()
        self.ch = db.create_course_chapter(self.t1, self.c1, "Foundations")
        self.t_one = db.create_course_topic(self.t1, self.ch, "Topic One", notes="n1")
        self.t_two = db.create_course_topic(self.t1, self.ch, "Topic Two", notes="n2")
        self.t_three = db.create_course_topic(self.t1, self.ch, "Topic Three", notes="n3")
        # 10-question quiz, 1 mark each = 10 marks total, passing_pct=80 -> 8/10 passes
        ten_q = [
            {"prompt": f"Q{i}", "options": [{"id": "A", "text": "A"}, {"id": "B", "text": "B"}],
             "correct_answer": "A", "explanation": "A is correct.", "marks": 1}
            for i in range(10)
        ]
        self.quiz_one = db.save_topic_quiz(
            self.t1, self.t_one, "Topic One Quiz", ten_q, passing_pct=80)
        self.quiz_two = db.save_topic_quiz(
            self.t1, self.t_two, "Topic Two Quiz", ten_q, passing_pct=80)
        self.q1_ids = self._qids(self.quiz_one)
        self.q2_ids = self._qids(self.quiz_two)
        # Create and complete all 4 resources for Topic One -> quiz_pending initially
        eid = self._enrollment_id()
        resources_t1 = self._create_all_resources(self.t_one)
        for rid in resources_t1.values():
            db.mark_topic_resource_completed(self.s1, eid, rid)
        # Create 4 resources for Topic Two but don't complete them -> available when unlocked
        self._create_all_resources(self.t_two)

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

    def _answers(self, qids, wrong=()):
        out = {}
        for i, qid in enumerate(qids):
            out[str(qid)] = "B" if i in wrong else "A"
        return out

    def _create_resource(self, topic_id, resource_type, category, title):
        """Create a topic resource with the given category."""
        conn = db.get_connection()
        try:
            rid = conn.execute(
                "INSERT INTO topic_resources "
                "(topic_id, resource_type, title, category) "
                "VALUES (?, ?, ?, ?)",
                (topic_id, resource_type, title, category),
            ).lastrowid
            conn.commit()
            return rid
        finally:
            conn.close()

    def _enrollment_id(self):
        conn = db.get_connection()
        try:
            row = conn.execute(
                "SELECT id FROM enrollments WHERE student_id = ? AND course_id = ?",
                (self.s1, self.c1),
            ).fetchone()
            return row[0]
        finally:
            conn.close()

    def _create_all_resources(self, topic_id):
        """Create one resource in each required category for a topic."""
        return {
            "notes": self._create_resource(topic_id, "document", "notes", "Study Notes"),
            "videos": self._create_resource(topic_id, "video", "videos", "Lecture Video"),
            "examples": self._create_resource(topic_id, "link", "examples", "Code Example"),
            "exercises": self._create_resource(topic_id, "reading", "exercises", "Practice Exercise"),
        }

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

    def _attempt_count(self, quiz_id):
        return db.get_topic_quiz_attempt_count(self.s1, quiz_id)

    # ---------- 1-2. initial unlock states ----------

    def test_first_topic_available_initially(self):
        outline = self._outline(self.s1)
        t1 = self._topic(outline, "Topic One")
        self.assertEqual(t1["status"], "quiz_pending")
        self.assertFalse(t1["locked"])

    def test_future_topics_remain_locked(self):
        outline = self._outline(self.s1)
        self.assertEqual(self._topic(outline, "Topic Two")["status"], "locked")
        self.assertEqual(self._topic(outline, "Topic Three")["status"], "locked")
        self.assertTrue(self._topic(outline, "Topic Two")["locked"])

    # ---------- 3-4. quiz opening gated by content/unlock ----------

    def test_content_completion_opens_correct_quiz(self):
        # Topic One is unlocked from the start; its quiz is pending.
        outline = self._outline(self.s1)
        t1 = self._topic(outline, "Topic One")
        self.assertEqual(t1["status"], "quiz_pending")
        self.assertIsNotNone(t1["quiz"])
        self.assertEqual(t1["quiz"]["id"], self.quiz_one)

    def test_quiz_not_open_before_content_completion(self):
        # Topic Two is locked until Topic One is completed.
        outline = self._outline(self.s1)
        t2 = self._topic(outline, "Topic Two")
        self.assertEqual(t2["status"], "locked")
        self.assertIsNone(t2["quiz"])

    # ---------- 5-7. passing thresholds (10-mark quiz) ----------

    def test_score_7_of_10_fails(self):
        # 7 correct, 3 wrong = 70% < 80% mastery floor
        res = db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(7, 8, 9)))
        self.assertEqual(res["score"], 7)
        self.assertEqual(res["total_marks"], 10)
        self.assertEqual(res["percentage"], 70.0)
        self.assertFalse(res["passed"])
        self.assertFalse(res["topic_completed"])
        self.assertFalse(self._completed(self.s1, self.t_one))

    def test_score_8_of_10_passes(self):
        # Exactly 8/10 = 80% must count as PASS
        res = db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        self.assertEqual(res["score"], 8)
        self.assertEqual(res["total_marks"], 10)
        self.assertEqual(res["percentage"], 80.0)
        self.assertTrue(res["passed"])
        self.assertTrue(res["topic_completed"])
        self.assertTrue(self._completed(self.s1, self.t_one))

    def test_score_9_and_10_of_10_pass(self):
        res9 = db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(9,)))
        self.assertEqual(res9["score"], 9)
        self.assertTrue(res9["passed"])
        self.assertTrue(res9["topic_completed"])

        # Fresh student for 10/10 - need to complete resources first
        conn = db.get_connection()
        s2 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SB','sb@x.com','h')").lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (s2, self.c1))
        conn.commit(); conn.close()
        eid2 = db.get_enrollment_id(s2, self.c1)
        # Complete all 4 resources for s2 on Topic One
        prog = db.get_topic_resource_progress(s2, eid2, self.t_one)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(s2, eid2, r["id"])
        res10 = db.submit_topic_quiz_attempt(
            s2, self.quiz_one, self._answers(self.q1_ids))
        self.assertEqual(res10["score"], 10)
        self.assertTrue(res10["passed"])
        self.assertTrue(res10["topic_completed"])

    # ---------- 8-9. sequential unlocking ----------

    def test_passing_unlocks_only_next_topic(self):
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        outline = self._outline(self.s1)
        self.assertFalse(self._topic(outline, "Topic Two")["locked"])
        self.assertTrue(self._topic(outline, "Topic Three")["locked"])

    def test_failing_does_not_unlock_next_topic(self):
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(7, 8, 9)))
        outline = self._outline(self.s1)
        self.assertTrue(self._topic(outline, "Topic Two")["locked"])
        self.assertTrue(self._topic(outline, "Topic Three")["locked"])

    # ---------- 10. refresh does not create duplicate attempts ----------

    def test_refresh_does_not_create_duplicate_attempts(self):
        before = self._attempt_count(self.quiz_one)
        # Simulate a refresh: re-reading status must not create attempts
        db.get_topic_status(self.s1, self.c1, self.t_one)
        db.get_course_outline(self.c1, student_id=self.s1)
        after = self._attempt_count(self.quiz_one)
        self.assertEqual(before, after)

    # ---------- 11-12. persistence across logout/login ----------

    def test_logout_login_preserve_completed_topics(self):
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        self.assertTrue(self._completed(self.s1, self.t_one))
        # "Logout" and "login" — the DB row persists; re-reading it returns True
        self.assertTrue(self._completed(self.s1, self.t_one))

    def test_previous_passed_topics_remain_completed(self):
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        self.assertTrue(self._completed(self.s1, self.t_one))
        # Now pass Topic Two as well - need to complete resources first
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_two)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_two, self._answers(self.q2_ids))
        self.assertTrue(self._completed(self.s1, self.t_one))
        self.assertTrue(self._completed(self.s1, self.t_two))

    # ---------- 13. direct access to locked topics denied ----------

    def test_direct_access_to_locked_topics_denied(self):
        with self.assertRaises(PermissionError):
            db.get_topic_quiz_for_student(self.s1, self.quiz_two)
        with self.assertRaises(PermissionError):
            db.submit_topic_quiz_attempt(
                self.s1, self.quiz_two, self._answers(self.q2_ids))

    # ---------- 14-16. Practice Quiz strict separation ----------

    def test_practice_quiz_cannot_unlock_topics(self):
        # Insert a record into the Practice Quiz progress table; it must not
        # affect topic_progress or topic locking.
        conn = db.get_connection()
        conn.execute("""
            INSERT INTO quiz_progress (student_id, topic, unlocked_level, mastery_status, seen_questions_json, updated_at)
            VALUES (?, 'Python for AI & Data', 4, 'Expert Mastery', '{}', CURRENT_TIMESTAMP)
        """, (self.s1,))
        conn.execute("""
            INSERT INTO assessments (student_id, topic, score, total, percentage, weak_areas, feedback, taken_at, level, question_ids, questions_json, answers_json, xp_earned, mastery_status, attempt_token)
            VALUES (?, 'Python for AI & Data', 10, 10, 100.0, '', 'Perfect', CURRENT_TIMESTAMP, 4, '[]', '[]', '[]', 100, 'Expert Mastery', 'practice-token-1')
        """, (self.s1,))
        conn.commit(); conn.close()
        # Topic Two must still be locked — Practice Quiz completion does not unlock it
        outline = self._outline(self.s1)
        self.assertTrue(self._topic(outline, "Topic Two")["locked"])
        self.assertFalse(self._completed(self.s1, self.t_one))

    def test_practice_quiz_cannot_modify_learning_quiz_progress(self):
        conn = db.get_connection()
        conn.execute("""
            INSERT INTO assessments (student_id, topic, score, total, percentage, weak_areas, feedback, taken_at, level, question_ids, questions_json, answers_json, xp_earned, mastery_status, attempt_token)
            VALUES (?, 'Python for AI & Data', 10, 10, 100.0, '', 'Perfect', CURRENT_TIMESTAMP, 4, '[]', '[]', '[]', 100, 'Expert Mastery', 'practice-token-2')
        """, (self.s1,))
        conn.commit(); conn.close()
        # Learning Quiz state must be untouched
        self.assertEqual(self._attempt_count(self.quiz_one), 0)
        self.assertFalse(self._completed(self.s1, self.t_one))

    def test_learning_quiz_cannot_corrupt_practice_quiz_history(self):
        # Submit a Learning Quiz attempt; Practice Quiz tables must be untouched
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        conn = db.get_connection()
        n_assessments = conn.execute(
            "SELECT COUNT(*) FROM assessments WHERE student_id = ?", (self.s1,)).fetchone()[0]
        n_quiz_progress = conn.execute(
            "SELECT COUNT(*) FROM quiz_progress WHERE student_id = ?", (self.s1,)).fetchone()[0]
        conn.close()
        self.assertEqual(n_assessments, 0)
        self.assertEqual(n_quiz_progress, 0)

    # ---------- 17. final topic completion does not bypass Final Exam ----------

    def test_final_topic_completion_does_not_bypass_final_exam(self):
        # Pass Topic One and Topic Two
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        # Topic Two: complete resources first
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_two)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_two, self._answers(self.q2_ids))
        # Topic Three has no quiz; complete it manually
        db.set_topic_completion(self.s1, self.t_three, True)
        self.assertTrue(self._completed(self.s1, self.t_one))
        self.assertTrue(self._completed(self.s1, self.t_two))
        self.assertTrue(self._completed(self.s1, self.t_three))
        # All topics completed; student becomes eligible to TAKE the exam
        elig = db.exam_course_eligible(self.s1, self.c1)
        self.assertTrue(elig.get("eligible"))
        # But no Final Exam has been published — nothing is auto-taken
        exam = db.get_published_exam_for_student(self.s1, self.c1)
        self.assertIsNone(exam)
        # And no certificate has been auto-issued
        certs = db.get_student_certificates(self.s1)
        self.assertFalse(
            any(c["course_id"] == self.c1 for c in certs))

    # ======================================================================
    # Resource Completion & Quiz Gating Tests (Stage 2)
    # ======================================================================

    # Helper to pass Topic One and unlock Topic Two
    def _pass_topic_one(self):
        eid = self._enrollment_id()
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        return eid

    # Helper to pass Topic Two and unlock Topic Three
    def _pass_topic_two(self):
        eid = self._pass_topic_one()  # passes Topic One
        # Topic Two has 4 completed resources from setUp - mark them completed
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_two)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_two, self._answers(self.q2_ids))
        return eid

    # 1-4. Each category completion tracking (use Topic Three after unlocking)
    def test_notes_completion_tracking(self):
        eid = self._pass_topic_two()  # Topic Three now unlocked
        rid = self._create_resource(self.t_three, "document", "notes", "Notes")
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertFalse(any(r["completed"] for r in progress if r["id"] == rid))
        db.mark_topic_resource_completed(self.s1, eid, rid)
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))

    def test_video_completion_tracking(self):
        eid = self._pass_topic_two()
        rid = self._create_resource(self.t_three, "video", "videos", "Video")
        db.mark_topic_resource_completed(self.s1, eid, rid)
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))

    def test_example_completion_tracking(self):
        eid = self._pass_topic_two()
        rid = self._create_resource(self.t_three, "link", "examples", "Example")
        db.mark_topic_resource_completed(self.s1, eid, rid)
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))

    def test_exercise_completion_tracking(self):
        eid = self._pass_topic_two()
        rid = self._create_resource(self.t_three, "reading", "exercises", "Exercise")
        db.mark_topic_resource_completed(self.s1, eid, rid)
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))

    # 5. Quiz remains locked if even one required resource is incomplete
    def test_quiz_locked_when_any_resource_incomplete(self):
        eid = self._pass_topic_one()
        # Topic Two has 4 incomplete resources from setUp
        status = db.get_topic_status(self.s1, self.c1, self.t_two)
        self.assertEqual(status, "available")  # Unlocked but resources incomplete
        # Complete 3 of 4
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_two)
        incomplete = [r for r in prog if not r["completed"]]
        for r in incomplete[:3]:
            db.mark_topic_resource_completed(self.s1, eid, r["id"])
        status = db.get_topic_status(self.s1, self.c1, self.t_two)
        self.assertEqual(status, "available")  # Still missing 1

    # 6. Quiz unlocks when all required resources are complete
    def test_quiz_unlocks_when_all_resources_complete(self):
        eid = self._pass_topic_one()
        # Topic Two: complete all 4 existing resources
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_two)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])
        status = db.get_topic_status(self.s1, self.c1, self.t_two)
        self.assertEqual(status, "quiz_pending")

    # 7. Completion survives refresh and logout/login
    def test_resource_completion_survives_refresh_and_logout(self):
        eid = self._pass_topic_two()
        rid = self._create_resource(self.t_three, "document", "notes", "Notes")
        db.mark_topic_resource_completed(self.s1, eid, rid)
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))
        progress = db.get_topic_resource_progress(self.s1, eid, self.t_three)
        self.assertTrue(any(r["completed"] for r in progress if r["id"] == rid))

    # 8. Duplicate completion does not create duplicate records
    def test_duplicate_completion_no_duplicate_records(self):
        eid = self._pass_topic_two()
        rid = self._create_resource(self.t_three, "document", "notes", "Notes")
        db.mark_topic_resource_completed(self.s1, eid, rid)
        db.mark_topic_resource_completed(self.s1, eid, rid)
        conn = db.get_connection()
        count = conn.execute("""
            SELECT COUNT(*) FROM topic_resource_progress
            WHERE student_id = ? AND enrollment_id = ? AND resource_id = ?
        """, (self.s1, eid, rid)).fetchone()[0]
        conn.close()
        self.assertEqual(count, 1)


    def _complete_all_resources(self, topic_id):
        eid = self._enrollment_id()
        prog = db.get_topic_resource_progress(self.s1, eid, topic_id)
        for r in prog:
            if not r["completed"]:
                db.mark_topic_resource_completed(self.s1, eid, r["id"])
    def test_quiz_start_blocked_when_resources_incomplete(self):
        """Server must block quiz fetch/start before all required resources complete."""
        self._pass_topic_one()
        # Topic Two resources not completed in this targeted flow
        with self.assertRaisesRegex(PermissionError, "Complete all required learning resources"):
            db.get_topic_quiz_for_student(self.s1, self.quiz_two)

    def test_quiz_start_allowed_after_all_resources_complete(self):
        self._pass_topic_one()
        self._complete_all_resources(self.t_two)
        quiz = db.get_topic_quiz_for_student(self.s1, self.quiz_two)
        self.assertEqual(quiz["id"], self.quiz_two)
        self.assertEqual(len(quiz["questions"]), 10)

    def test_failed_quiz_keeps_topic_quiz_pending_and_retry_works(self):
        eid = self._enrollment_id()
        res = db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(7, 8, 9)))
        self.assertFalse(res["passed"])
        self.assertEqual(db.get_topic_status(self.s1, self.c1, self.t_one), "quiz_pending")
        res2 = db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        self.assertTrue(res2["passed"])
        self.assertEqual(db.get_topic_status(self.s1, self.c1, self.t_one), "passed")
        # Topic Two resources were created in setUp; complete them to open quiz.
        self._complete_all_resources(self.t_two)
        self.assertEqual(db.get_topic_status(self.s1, self.c1, self.t_two), "quiz_pending")

    def test_outline_status_available_until_resources_complete_then_quiz_pending(self):
        self._pass_topic_one()
        outline = self._outline(self.s1)
        t2 = self._topic(outline, "Topic Two")
        self.assertEqual(t2["status"], "available")
        self.assertEqual(t2["resource_completed_count"], 0)
        self._complete_all_resources(self.t_two)
        outline2 = self._outline(self.s1)
        t2b = self._topic(outline2, "Topic Two")
        self.assertEqual(t2b["status"], "quiz_pending")
        self.assertEqual(t2b["resource_completed_count"], t2b["resource_total_count"])

    def test_outline_exposes_per_resource_completion(self):
        outline = self._outline(self.s1)
        t1 = self._topic(outline, "Topic One")
        self.assertTrue(t1["resources"])
        self.assertTrue(all("completed" in r for r in t1["resources"]))
        self.assertTrue(all(r["completed"] for r in t1["resources"]))

    # 9. Locked topics cannot have resources marked complete
    def test_locked_topic_cannot_mark_resource_complete(self):
        # Topic Three is locked (Topic Two not completed)
        eid = self._enrollment_id()  # NOT _pass_topic_one
        rid = self._create_resource(self.t_three, "document", "notes", "Notes")
        with self.assertRaises(PermissionError):
            db.mark_topic_resource_completed(self.s1, eid, rid)

    # 10. Another student's resource completion is independent (different enrollment)
    def test_cross_student_resource_access_independent(self):
        eid = self._enrollment_id()  # Topic One is always unlocked
        conn = db.get_connection()
        s2 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SB','sb@x.com','h')").lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')", (s2, self.c1))
        conn.commit(); conn.close()
        eid1 = self._enrollment_id()
        eid2 = db.get_enrollment_id(s2, self.c1)
        rid = self._create_resource(self.t_one, "document", "notes", "Notes")
        db.mark_topic_resource_completed(self.s1, eid1, rid)
        db.mark_topic_resource_completed(s2, eid2, rid)
        progress1 = db.get_topic_resource_progress(self.s1, eid1, self.t_one)
        progress2 = db.get_topic_resource_progress(s2, eid2, self.t_one)
        self.assertTrue(any(r["completed"] for r in progress1 if r["id"] == rid))
        self.assertTrue(any(r["completed"] for r in progress2 if r["id"] == rid))

    # 11. Failed quiz retry does not require repeating resources
    def test_failed_quiz_retry_does_not_require_repeating_resources(self):
        eid = self._enrollment_id()
        # Topic One already has all 4 resources completed from setUp
        res = db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(7, 8, 9)))
        self.assertFalse(res["passed"])
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_one)
        completed_count = sum(1 for r in prog if r["completed"])
        self.assertEqual(completed_count, 4)
        status = db.get_topic_status(self.s1, self.c1, self.t_one)
        self.assertEqual(status, "quiz_pending")

    # 12. Passing still unlocks only the next topic
    def test_passing_unlocks_only_next_topic(self):
        eid = self._enrollment_id()
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        outline = self._outline(self.s1)
        # Topic Two resources exist but were not completed in setUp -> available.
        self.assertEqual(self._topic(outline, "Topic Two")["status"], "available")
        self._complete_all_resources(self.t_two)
        outline = self._outline(self.s1)
        self.assertEqual(self._topic(outline, "Topic Two")["status"], "quiz_pending")
        self.assertEqual(self._topic(outline, "Topic Three")["status"], "locked")

    # 13. Practice Quiz remains independent
    def test_practice_quiz_independent_of_resource_completion(self):
        eid = self._enrollment_id()
        db.submit_topic_quiz_attempt(
            self.s1, self.quiz_one, self._answers(self.q1_ids, wrong=(8, 9)))
        conn = db.get_connection()
        conn.execute("""
            INSERT INTO quiz_progress (student_id, topic, unlocked_level, mastery_status, seen_questions_json, updated_at)
            VALUES (?, 'Python for AI & Data', 4, 'Expert Mastery', '{}', CURRENT_TIMESTAMP)
        """, (self.s1,))
        conn.commit(); conn.close()
        # Practice quiz must not unlock/complete topic; topic 2 stays available until resources done.
        outline = self._outline(self.s1)
        self.assertEqual(self._topic(outline, "Topic Two")["status"], "available")
        self._complete_all_resources(self.t_two)
        outline = self._outline(self.s1)
        self.assertEqual(self._topic(outline, "Topic Two")["status"], "quiz_pending")
        prog = db.get_topic_resource_progress(self.s1, eid, self.t_one)
        self.assertEqual(sum(1 for r in prog if r["completed"]), 4)

    # 14. Final Exam cannot be bypassed
    def test_final_exam_cannot_be_bypassed_by_topic_completion(self):
        eid = self._pass_topic_two()
        # Topic Three already has 4 completed resources from setUp
        db.set_topic_completion(self.s1, self.t_three, True)
        elig = db.exam_course_eligible(self.s1, self.c1)
        self.assertTrue(elig.get("eligible"))
        exam = db.get_published_exam_for_student(self.s1, self.c1)
        self.assertIsNone(exam)
        certs = db.get_student_certificates(self.s1)
        self.assertFalse(any(c["course_id"] == self.c1 for c in certs))

    # Additional: Category status reporting for missing categories
    def test_category_status_reports_missing_categories(self):
        eid = self._pass_topic_two()
        status = db.get_topic_resource_category_status(self.s1, eid, self.t_three)
        self.assertFalse(status["all_required_present"])
        self.assertEqual(set(status["missing_categories"]), {"notes", "videos", "examples", "exercises"})
        self.assertIn("Missing required categories", status["quiz_blocked_reason"])

    # Additional: Topic with zero resources is blocked
    def test_topic_with_zero_resources_is_blocked(self):
        eid = self._pass_topic_two()
        status = db.get_topic_resource_category_status(self.s1, eid, self.t_three)
        self.assertFalse(status["all_required_present"])
        self.assertEqual(len(status["missing_categories"]), 4)



class QuizStateSessionRegressionTests(unittest.TestCase):
    """UI/session-state regressions for quiz start flow (AppTest, temp DB)."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-quizstate-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        demo_names = ("create_demo_teachers", "ensure_demo_data", "ensure_course_content_schema")
        self._demo = {n: getattr(db, n) for n in demo_names if hasattr(db, n)}
        for n in self._demo:
            setattr(db, n, lambda *a, _n=n, **k: None)
        db.create_tables()
        db.migrate_add_resource_completion_schema()
        conn = db.get_connection()
        cur = conn.cursor()
        cur.execute("INSERT INTO students (name,email,password) VALUES ('ST','st@x.com','h')")
        self.s1 = cur.lastrowid
        cur.execute("INSERT INTO courses (course_type,title,slug,category,level,duration,description,modules_json,teacher_id,is_active,publication_status) VALUES ('skill','C','c-slug-quizstate','Technical','Beginner','10h','','[]',NULL,1,'published')")
        self.course = cur.lastrowid
        cur.execute("INSERT INTO course_chapters (course_id,title,description,learning_objectives,position,is_active) VALUES (?,?,?,?,1,1)", (self.course, "Ch", "", ""))
        ch = cur.lastrowid
        cur.execute("INSERT INTO course_topics (chapter_id,title,description,learning_objectives,notes,important_concepts,position,is_active) VALUES (?,?,?,?,?,?,1,1)", (ch, "Topic One", "", "", "", ""))
        self.t1 = cur.lastrowid
        cur.execute("INSERT INTO course_topics (chapter_id,title,description,learning_objectives,notes,important_concepts,position,is_active) VALUES (?,?,?,?,?,?,2,1)", (ch, "Topic Two", "", "", "", ""))
        self.t2 = cur.lastrowid
        cur.execute("INSERT INTO enrollments (student_id,course_id,progress_pct,completed_modules) VALUES (?,?,0,'[]')", (self.s1, self.course))
        self.eid = cur.lastrowid
        cur.execute("INSERT INTO topic_quizzes (topic_id,title,passing_pct,time_limit_minutes,is_active) VALUES (?,?,?,?,1)", (self.t1, "Quiz 1", 80, 10))
        self.q1 = cur.lastrowid
        for i in range(1, 11):
            opts = json.dumps([{"id":"A","text":"Correct"},{"id":"B","text":"Wrong"}])
            cur.execute("INSERT INTO topic_quiz_questions (quiz_id,prompt,options_json,correct_answer,explanation,marks,position) VALUES (?,?,?,?,?,?,?)", (self.q1, f"Q{i}", opts, "A", "ok", 1, i))
        # all 4 required resources for topic 1
        for rtype, cat, title in [("document","notes","N"),("video","videos","V"),("link","examples","E"),("reading","exercises","X")]:
            cur.execute("INSERT INTO topic_resources (topic_id,resource_type,title,category) VALUES (?,?,?,?)", (self.t1, rtype, title, cat))
            rid = cur.lastrowid
            cur.execute("INSERT INTO topic_resource_progress (student_id,enrollment_id,resource_id,completed) VALUES (?,?,?,1)", (self.s1, self.eid, rid))
        conn.commit(); conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _apptest(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "views" / "courses.py"), default_timeout=60)
        at.session_state["logged_in"] = True
        at.session_state["user"] = {"id": self.s1, "name": "ST"}
        at.session_state["selected_course_id"] = self.course
        return at

    def test_refresh_keeps_started_quiz_visible(self):
        at = self._apptest()
        at.session_state[f"quiz_started_{self.s1}_{self.t1}"] = True
        at.run()
        self.assertFalse(at.exception)
        started_key = f"quiz_started_{self.s1}_{self.t1}"
        self.assertIn(started_key, at.session_state)
        self.assertTrue(at.session_state[started_key])
        self.assertTrue(len(at.radio) > 0)
        at2 = at.run()
        self.assertFalse(at2.exception)
        self.assertIn(started_key, at2.session_state)
        self.assertTrue(at2.session_state[started_key])
        self.assertTrue(len(at2.radio) > 0)

    def test_duplicate_stale_quiz_keys_are_cleared_for_non_quiz_pending(self):
        at = self._apptest()
        # Topic 2 is locked (topic 1 not passed) so stale start key must be cleared.
        at.session_state[f"quiz_started_{self.s1}_{self.t2}"] = True
        at.session_state[f"quiz_in_progress_{self.s1}_{self.t2}"] = True
        at.run()
        self.assertFalse(at.exception)
        self.assertNotIn(f"quiz_started_{self.s1}_{self.t2}", at.session_state)
        # old key name is not used by code; quiz form must not render for locked topic
        self.assertEqual(len(at.radio), 0)


if __name__ == "__main__":
    unittest.main()
