import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from utils.notification_dispatch import wait_for_email_tasks


def _question(prompt, correct="A", n_options=4):
    letters = "ABCDEFGH"[:n_options]
    return {
        "prompt": prompt,
        "options": [{"id": l, "text": f"{prompt} opt {l}"} for l in letters],
        "correct_answer": correct,
        "explanation": f"Because {prompt}.",
        "marks": 1,
    }


def _wrong(correct="A"):
    return "B" if correct == "A" else "A"


class RemedialFoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-rem-", ignore_cleanup_errors=True)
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
        self.s3 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SC','sc@x.com','h')").lastrowid  # never enrolled
        self.c1 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('RemC','remc','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        for sid in (self.s1, self.s2):
            conn.execute(
                "INSERT INTO enrollments (student_id, course_id, progress_pct, "
                "completed_modules) VALUES (?, ?, 0, '[]')", (sid, self.c1))
        conn.commit(); conn.close()
        ch = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.topic = db.create_course_topic(
            self.t1, ch, "Variables",
            notes="Variables store values. Use = to assign.",
            important_concepts="assignment, naming")
        self.quiz_id, self.qrows = self._quiz(self.topic, 4)

    def tearDown(self):
        wait_for_email_tasks()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _quiz(self, topic_id, n):
        questions = [_question(f"{topic_id} Q{i+1}?") for i in range(n)]
        quiz_id = db.save_topic_quiz(self.t1, topic_id, "Quiz", questions)
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions "
            "WHERE quiz_id = ? ORDER BY position, id", (quiz_id,)).fetchall()
        conn.close()
        return quiz_id, rows

    def _attempt(self, sid, quiz_id, qrows, wrong=()):
        ans = {str(qid): (_wrong(c) if i in wrong else c)
               for i, (qid, c) in enumerate(qrows)}
        # ensure Batch 2 resource gate satisfied for the quiz's topic
        conn = db.get_connection()
        row = conn.execute("SELECT topic_id FROM topic_quizzes WHERE id=?", (quiz_id,)).fetchone()
        conn.close()
        if row:
            self._ensure_topic_resources(row[0], sid)
        return db.submit_topic_quiz_attempt(sid, quiz_id, ans)

    def _make_weak(self, sid=None, wrong=(0, 1), times=2):
        sid = sid or self.s1
        for _ in range(times):
            self._attempt(sid, self.quiz_id, self.qrows, wrong=wrong)

    def _plan(self):
        return db.get_or_create_remedial_plan(self.s1, self.topic)

    # ---------- creation gating ----------

    def _ensure_topic_resources(self, topic_id, student_id=None):
        """Create/complete required Batch 2 resources for topic so quiz is allowed."""
        sid = student_id or self.s1
        conn = db.get_connection()
        cur = conn.cursor()
        # find enrollment
        row = cur.execute("""SELECT e.id FROM enrollments e JOIN course_topics t ON 1=1
            JOIN course_chapters ch ON ch.id=t.chapter_id AND ch.course_id=e.course_id
            WHERE t.id=? AND e.student_id=?""", (topic_id, sid)).fetchone()
        if not row:
            conn.close(); return
        eid = row[0]
        existing = {(r[0] or '').strip().lower() for r in cur.execute("SELECT category FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()}
        for cat, rtype, title in [("notes","document","Notes"),("videos","video","Video"),("examples","link","Example"),("exercises","reading","Exercise")]:
            if cat not in existing:
                cur.execute("INSERT INTO topic_resources (topic_id,resource_type,title,category) VALUES (?,?,?,?)", (topic_id, rtype, title, cat))
        conn.commit()
        rids = [r[0] for r in cur.execute("SELECT id FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()]
        for rid in rids:
            cur.execute("""INSERT OR IGNORE INTO topic_resource_progress
                (student_id,enrollment_id,resource_id,completed,completed_at)
                VALUES (?,?,?,1,CURRENT_TIMESTAMP)""", (sid, eid, rid))
            cur.execute("""UPDATE topic_resource_progress SET completed=1, completed_at=CURRENT_TIMESTAMP
                WHERE student_id=? AND enrollment_id=? AND resource_id=?""", (sid, eid, rid))
        conn.commit(); conn.close()

    def test_confirmed_weakness_creates_plan(self):
        self._make_weak()
        plan = self._plan()
        self.assertEqual(plan["student_id"], self.s1)
        self.assertEqual(plan["topic_id"], self.topic)
        self.assertEqual(plan["status"], "active")
        self.assertEqual(plan["current_level"], 1)
        self.assertEqual(len(plan["lessons"]), 3)
        self.assertEqual([l["level"] for l in plan["lessons"]], [1, 2, 3])
        ev = plan["evidence"]
        self.assertGreaterEqual(ev["missed"], 2)
        self.assertLess(ev["accuracy"], 70)

    def test_watchlist_only_cannot_create_plan(self):
        # single miss -> watchlist, not a confirmed gap
        self._attempt(self.s1, self.quiz_id, self.qrows, wrong=(0,))
        with self.assertRaises(ValueError):
            self._plan()
        self.assertEqual(db.get_student_remedial_plans(self.s1), [])

    def test_high_accuracy_misses_cannot_create_plan(self):
        # 2 misses out of many -> accuracy >= 70 -> no plan
        topic2 = db.create_course_topic(self.t1, self._chapter_id(), "Big", notes="n")
        # complete Variables first so Big is unlocked
        self._attempt(self.s1, self.quiz_id, self.qrows)
        quiz2, qrows2 = self._quiz(topic2, 10)
        self._attempt(self.s1, quiz2, qrows2)
        self._attempt(self.s1, quiz2, qrows2, wrong=(0, 1))
        with self.assertRaises(ValueError):
            db.get_or_create_remedial_plan(self.s1, topic2)

    def _chapter_id(self):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT chapter_id FROM course_topics WHERE id = ?",
            (self.topic,)).fetchone()
        conn.close()
        return row[0]

    def test_plan_created_once(self):
        self._make_weak()
        p1 = self._plan()
        p2 = self._plan()
        self.assertEqual(p1["id"], p2["id"])
        self.assertEqual(len(db.get_student_remedial_plans(self.s1)), 1)

    # ---------- security ----------

    def test_student_isolation(self):
        self._make_weak()
        plan = self._plan()
        with self.assertRaises(PermissionError):
            db.get_remedial_plan_for_student(self.s2, plan["id"])
        with self.assertRaises(PermissionError):
            db.submit_remedial_check(self.s2, plan["id"], 1, "A")
        self.assertEqual(db.get_student_remedial_plans(self.s2), [])

    def test_unenrolled_student_denied(self):
        self._make_weak()
        self._make_weak(sid=self.s2)  # s2 also weak but same topic ok
        with self.assertRaises(PermissionError):
            db.get_or_create_remedial_plan(self.s3, self.topic)

    def test_locked_topic_denied(self):
        topic2 = db.create_course_topic(self.t1, self._chapter_id(), "Later", notes="n")
        # give s1 weakness evidence on locked topic2 is impossible via quiz
        # (quiz can't be attempted while locked) — insert raw attempt instead
        quiz2, qrows2 = self._quiz(topic2, 4)
        conn = db.get_connection()
        for _ in range(2):
            conn.execute(
                "INSERT INTO topic_quiz_attempts (quiz_id, student_id, "
                "answers_json, score, total_marks, percentage, passed) "
                "VALUES (?,?,?,?,?,?,?)",
                (quiz2, self.s1, json.dumps({str(q): "B" for q, _ in qrows2}),
                 0, 4, 0.0, 0))
        conn.commit(); conn.close()
        with self.assertRaises(PermissionError):
            db.get_or_create_remedial_plan(self.s1, topic2)

    # ---------- progression ----------

    def test_level_progression_and_completion(self):
        self._make_weak()
        plan = self._plan()
        pid = plan["id"]
        # all checks' correct answer is "A" (our questions all correct=A)
        r1 = db.submit_remedial_check(self.s1, pid, 1, "A")
        self.assertTrue(r1["passed"])
        self.assertEqual(r1["new_level"], 2)
        r2 = db.submit_remedial_check(self.s1, pid, 2, "A")
        self.assertTrue(r2["passed"])
        self.assertEqual(r2["new_level"], 3)
        r3 = db.submit_remedial_check(self.s1, pid, 3, "A")
        self.assertTrue(r3["passed"])
        self.assertTrue(r3["plan_completed"])
        final = db.get_remedial_plan_for_student(self.s1, pid)
        self.assertEqual(final["status"], "lessons_completed")

    def test_failed_check_does_not_unlock(self):
        self._make_weak()
        plan = self._plan()
        pid = plan["id"]
        r = db.submit_remedial_check(self.s1, pid, 1, "B")
        self.assertFalse(r["passed"])
        self.assertEqual(r["new_level"], 1)
        after = db.get_remedial_plan_for_student(self.s1, pid)
        self.assertEqual(after["current_level"], 1)
        # cannot skip to level 2
        with self.assertRaises(ValueError):
            db.submit_remedial_check(self.s1, pid, 2, "A")
        # can retry level 1 and pass
        r2 = db.submit_remedial_check(self.s1, pid, 1, "A")
        self.assertTrue(r2["passed"])
        self.assertEqual(r2["new_level"], 2)

    def test_completed_plan_rejects_checks(self):
        self._make_weak()
        plan = self._plan()
        pid = plan["id"]
        for lvl in (1, 2, 3):
            db.submit_remedial_check(self.s1, pid, lvl, "A")
        with self.assertRaises(ValueError):
            db.submit_remedial_check(self.s1, pid, 3, "A")

    def test_levels_have_distinct_content(self):
        self._make_weak()
        plan = self._plan()
        lessons = {l["level"]: l for l in plan["lessons"]}
        self.assertEqual(lessons[1]["content"]["check"]["correct_answer"], "A")
        self.assertNotEqual(
            lessons[1]["content"]["sections"],
            lessons[2]["content"]["sections"])
        self.assertNotEqual(
            lessons[2]["content"]["sections"],
            lessons[3]["content"]["sections"])
        # evidence-based: lesson mentions the missed question prompt
        texts = json.dumps(lessons[1]["content"])
        self.assertIn("Q1?", texts)  # first missed question prompt fragment

    # ---------- data safety ----------

    def test_malformed_lesson_content_fails_safely(self):
        self._make_weak()
        plan = self._plan()
        pid = plan["id"]
        conn = db.get_connection()
        conn.execute(
            "UPDATE remedial_lessons SET content_json = '{bad' WHERE plan_id = ? AND level = 1",
            (pid,))
        conn.commit(); conn.close()
        with self.assertRaises(ValueError):
            db.submit_remedial_check(self.s1, pid, 1, "A")

    def test_existing_records_untouched(self):
        self._make_weak()
        conn = db.get_connection()
        before_attempts = conn.execute(
            "SELECT COUNT(*) FROM topic_quiz_attempts").fetchone()[0]
        before_progress = conn.execute(
            "SELECT COUNT(*) FROM topic_progress").fetchone()[0]
        conn.close()
        plan = self._plan()
        for lvl in (1, 2, 3):
            db.submit_remedial_check(self.s1, plan["id"], lvl, "A")
        conn = db.get_connection()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM topic_quiz_attempts").fetchone()[0],
            before_attempts)
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM topic_progress").fetchone()[0],
            before_progress)
        conn.close()

    def test_phase1_unlock_unchanged(self):
        # Completing all remedial levels must NOT unlock the next topic.
        topic2 = db.create_course_topic(self.t1, self._chapter_id(), "Next", notes="n")
        self._make_weak()
        plan = self._plan()
        for lvl in (1, 2, 3):
            db.submit_remedial_check(self.s1, plan["id"], lvl, "A")
        conn = db.get_connection()
        locked = db._topic_is_unlocked(conn.cursor(), self.s1, self.c1, topic2)
        conn.close()
        self.assertFalse(locked)
        # completing the actual topic quiz still unlocks it
        self._attempt(self.s1, self.quiz_id, self.qrows)
        conn = db.get_connection()
        self.assertTrue(db._topic_is_unlocked(
            conn.cursor(), self.s1, self.c1, topic2))
        conn.close()

    def test_no_gemini_or_external_calls(self):
        # builder is deterministic; ensure no api key needed
        self._make_weak()
        plan = self._plan()
        self.assertEqual(plan["lessons"][0]["source"], "fallback")


if __name__ == "__main__":
    unittest.main()
