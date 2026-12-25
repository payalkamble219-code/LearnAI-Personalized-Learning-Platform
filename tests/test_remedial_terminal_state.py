"""Regression tests: remedial retest terminal state.

After a student passes the fresh remedial retest (>= 80%), the retest
quiz must be deactivated, the plan must reach a terminal state, and the
retest must never be offered again — while XP, attempt history, topic
mastery and next-topic unlock are preserved. Runs on disposable DBs.
"""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _options():
    return json.dumps([
        {"id": "A", "text": "Correct answer"},
        {"id": "B", "text": "Wrong answer"},
    ])


class RemedialTerminalStateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-remterm-", ignore_cleanup_errors=True)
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
            "is_active, publication_status, modules_json, category, level, "
            "duration, description) VALUES ('RemT','remt','skill',?,1,"
            "'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 0, '[]')",
            (self.s1, self.c1))
        conn.commit(); conn.close()
        ch = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.chapter_id = ch["id"] if isinstance(ch, dict) else ch
        self.topic = db.create_course_topic(
            self.t1, ch, "Variables",
            notes="Variables store values.", important_concepts="assignment")
        self.topic_id = self.topic["id"] if isinstance(self.topic, dict) else self.topic
        self.enrollment_id = db.get_connection().execute(
            "SELECT id FROM enrollments WHERE student_id=? AND course_id=?",
            (self.s1, self.c1)).fetchone()[0]
        # Complete all four required resource categories.
        conn = db.get_connection()
        rids = []
        for cat, rtype in (("notes", "document"), ("videos", "video"),
                           ("examples", "link"), ("exercises", "reading")):
            rids.append(conn.execute(
                "INSERT INTO topic_resources (topic_id, resource_type, "
                "title, category) VALUES (?, ?, ?, ?)",
                (self.topic_id, rtype, f"{cat} res", cat)).lastrowid)
        conn.commit()
        for rid in rids:
            db.mark_topic_resource_completed(self.s1, self.enrollment_id, rid)
        # Remedial plan already through all 3 levels.
        self.plan_id = conn.execute(
            "INSERT INTO remedial_plans (student_id, topic_id, course_id, "
            "status, current_level, cycle_count, evidence_json) "
            "VALUES (?, ?, ?, 'lessons_completed', 3, 0, '[]')",
            (self.s1, self.topic_id, self.c1)).lastrowid
        self.quiz_id = conn.execute(
            "INSERT INTO remedial_quizzes (plan_id, title, passing_pct, "
            "is_active) VALUES (?, 'Retest', 80, 1)",
            (self.plan_id,)).lastrowid
        self.qids = []
        for i in range(10):
            self.qids.append(conn.execute(
                "INSERT INTO remedial_quiz_questions (quiz_id, prompt, "
                "options_json, correct_answer, explanation, marks, "
                "position) VALUES (?, ?, ?, 'A', 'exp', 1, ?)",
                (self.quiz_id, f"Q{i}", _options(), i)).lastrowid)
        conn.commit(); conn.close()

    def tearDown(self):
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _answers(self, letter):
        return {str(q): letter for q in self.qids}

    def _plan_status(self):
        conn = db.get_connection()
        try:
            return conn.execute(
                "SELECT status FROM remedial_plans WHERE id=?",
                (self.plan_id,)).fetchone()[0]
        finally:
            conn.close()

    def _quiz_active(self):
        conn = db.get_connection()
        try:
            return conn.execute(
                "SELECT is_active FROM remedial_quizzes WHERE id=?",
                (self.quiz_id,)).fetchone()[0]
        finally:
            conn.close()

    def test_pass_deactivates_quiz_and_blocks_retest(self):
        result = db.submit_remedial_quiz_attempt(
            self.s1, self.quiz_id, self._answers("A"))
        self.assertTrue(result["passed"])
        self.assertTrue(result["topic_completed"])
        self.assertEqual(self._quiz_active(), 0)
        # Pre-migration schema keeps 'lessons_completed' but the
        # passed-attempt guard provides the terminal state.
        self.assertEqual(self._plan_status(), "lessons_completed")
        # Retest is never offered again.
        self.assertIsNone(db.get_remedial_retest_for_student(
            self.s1, self.plan_id))
        with self.assertRaises(PermissionError):
            db.get_or_create_remedial_retest(self.s1, self.plan_id)
        # Re-submitting the deactivated quiz is rejected.
        with self.assertRaises(PermissionError):
            db.submit_remedial_quiz_attempt(
                self.s1, self.quiz_id, self._answers("A"))
        # Attempt history + XP preserved.
        conn = db.get_connection()
        try:
            att = conn.execute(
                "SELECT passed, percentage FROM remedial_attempts "
                "WHERE quiz_id=?", (self.quiz_id,)).fetchall()
            self.assertEqual(len(att), 1)
            self.assertEqual(att[0][0], 1)
            tp = conn.execute(
                "SELECT completed FROM topic_progress WHERE student_id=? "
                "AND topic_id=?", (self.s1, self.topic_id)).fetchone()
            self.assertEqual(tp[0], 1)
            xp = conn.execute(
                "SELECT xp_points FROM students WHERE id=?",
                (self.s1,)).fetchone()[0]
            self.assertGreaterEqual(xp, 25)
        finally:
            conn.close()

    def test_pass_then_refresh_is_stable(self):
        db.submit_remedial_quiz_attempt(
            self.s1, self.quiz_id, self._answers("A"))
        for _ in range(3):
            plan = db.get_remedial_plan_for_student(self.s1, self.plan_id)
            self.assertIsNotNone(plan)
            self.assertIsNone(db.get_remedial_retest_for_student(
                self.s1, self.plan_id))
        plans = db.get_student_remedial_plans(self.s1)
        self.assertTrue(any(p["id"] == self.plan_id for p in plans))

    def test_fail_still_starts_new_cycle(self):
        result = db.submit_remedial_quiz_attempt(
            self.s1, self.quiz_id, self._answers("B"))
        self.assertFalse(result["passed"])
        self.assertEqual(result["new_cycle"], 1)
        self.assertEqual(self._quiz_active(), 0)
        self.assertEqual(self._plan_status(), "active")
        conn = db.get_connection()
        try:
            lvl = conn.execute(
                "SELECT current_level FROM remedial_plans WHERE id=?",
                (self.plan_id,)).fetchone()[0]
            self.assertEqual(lvl, 1)
            lessons = conn.execute(
                "SELECT COUNT(*) FROM remedial_lessons WHERE plan_id=? "
                "AND cycle=1", (self.plan_id,)).fetchone()[0]
            self.assertEqual(lessons, 3)
        finally:
            conn.close()

    def test_migration_marks_completed_and_is_idempotent(self):
        # Pre-migration: pass uses fallback status.
        db.submit_remedial_quiz_attempt(
            self.s1, self.quiz_id, self._answers("A"))
        self.assertEqual(self._plan_status(), "lessons_completed")
        out = db.migrate_remedial_plan_completed_status()
        self.assertTrue(any("completed" in a for a in out["actions"]))
        # Passed-attempt plan is promoted.
        self.assertEqual(self._plan_status(), "completed")
        # Idempotent second run.
        out2 = db.migrate_remedial_plan_completed_status()
        self.assertEqual(out2["actions"], ["already migrated"])
        # Post-migration pass path writes 'completed' directly.
        # (UNIQUE(student_id, topic_id) requires a second topic.)
        topic2 = db.create_course_topic(
            self.t1, self.chapter_id, "Loops",
            notes="Loops repeat code.", important_concepts="for, while")
        topic2_id = topic2["id"] if isinstance(topic2, dict) else topic2
        conn = db.get_connection()
        rids2 = [conn.execute(
            "INSERT INTO topic_resources (topic_id, resource_type, title, "
            "category) VALUES (?, ?, ?, ?)",
            (topic2_id, rt, f"{cat} res", cat)).lastrowid
            for cat, rt in (("notes", "document"), ("videos", "video"),
                            ("examples", "link"), ("exercises", "reading"))]
        conn.commit(); conn.close()
        for rid in rids2:
            db.mark_topic_resource_completed(self.s1, self.enrollment_id, rid)
        conn = db.get_connection()
        plan2 = conn.execute(
            "INSERT INTO remedial_plans (student_id, topic_id, course_id, "
            "status, current_level, cycle_count, evidence_json) "
            "VALUES (?, ?, ?, 'lessons_completed', 3, 0, '[]')",
            (self.s1, topic2_id, self.c1)).lastrowid
        quiz2 = conn.execute(
            "INSERT INTO remedial_quizzes (plan_id, title, passing_pct, "
            "is_active) VALUES (?, 'Retest2', 80, 1)", (plan2,)).lastrowid
        qids2 = [conn.execute(
            "INSERT INTO remedial_quiz_questions (quiz_id, prompt, "
            "options_json, correct_answer, explanation, marks, position) "
            "VALUES (?, ?, ?, 'A', 'exp', 1, ?)",
            (quiz2, f"Q2-{i}", _options(), i)).lastrowid for i in range(10)]
        conn.commit(); conn.close()
        db.submit_remedial_quiz_attempt(
            self.s1, quiz2, {str(q): "A" for q in qids2})
        self.assertEqual(self._plan_status_of(plan2), "completed")
        self.assertIsNone(db.get_remedial_retest_for_student(
            self.s1, plan2))

    def _plan_status_of(self, plan_id):
        conn = db.get_connection()
        try:
            return conn.execute(
                "SELECT status FROM remedial_plans WHERE id=?",
                (plan_id,)).fetchone()[0]
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
