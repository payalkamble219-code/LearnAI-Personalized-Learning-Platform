import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from utils.notification_dispatch import wait_for_email_tasks
import utils.remedial_gen as rg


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


def _gemini_retest_json(n=10, prefix="Fresh Retest Q"):
    return json.dumps([
        {
            "prompt": f"{prefix} {i}?",
            "options": ["alpha", "beta", "gamma", "delta"],
            "correct_answer": "A",
            "explanation": f"Explanation for {i}.",
        }
        for i in range(n)
    ])


class RemedialR3Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-rem3-", ignore_cleanup_errors=True)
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
            "VALUES ('RemC','remc','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        for sid in (self.s1, self.s2):
            conn.execute(
                "INSERT INTO enrollments (student_id, course_id, progress_pct, "
                "completed_modules) VALUES (?, ?, 0, '[]')", (sid, self.c1))
        conn.commit(); conn.close()
        ch = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.chapter = ch
        self.topic = db.create_course_topic(
            self.t1, ch, "Variables",
            notes="Variables store values. Use = to assign.",
            important_concepts="assignment, naming")
        questions = [_question(f"Variables Q{i+1}?") for i in range(4)]
        self.quiz_id = db.save_topic_quiz(self.t1, self.topic, "Quiz", questions)
        conn = db.get_connection()
        self.qrows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions "
            "WHERE quiz_id = ? ORDER BY position, id", (self.quiz_id,)).fetchall()
        conn.close()
        # confirmed weakness: two attempts missing Q0,Q1
        self._ensure_topic_resources(self.topic, self.s1)
        for _ in range(2):
            ans = {str(q): (_wrong(c) if i in (0, 1) else c)
                   for i, (q, c) in enumerate(self.qrows)}
            db.submit_topic_quiz_attempt(self.s1, self.quiz_id, ans)
        self.plan = db.get_or_create_remedial_plan(self.s1, self.topic)

    def tearDown(self):
        wait_for_email_tasks()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # ---------- helpers ----------

    def _complete_lessons(self, plan=None):
        plan = plan or self.plan
        pid = plan["id"]
        for lvl in (1, 2, 3):
            db.submit_remedial_check(self.s1, pid, lvl, "A")
        return db.get_remedial_plan_for_student(self.s1, pid)

    def _gemini_ctx(self, response):
        return (
            patch.object(rg, "get_config_value", return_value="k"),
            patch.object(rg, "call_gemini",
                         side_effect=lambda **kw: (response, None)),
        )

    def _make_retest(self, prefix="Fresh Retest Q"):
        plan = self._complete_lessons()
        p1, p2 = self._gemini_ctx(_gemini_retest_json(prefix=prefix))
        with p1, p2:
            retest = db.get_or_create_remedial_retest(self.s1, plan["id"])
        return plan, retest

    def _answers(self, retest, correct_count):
        # generated questions all have correct_answer "A"
        return {str(q["id"]): ("A" if i < correct_count else "B")
                for i, q in enumerate(retest["questions"])}

    def _fail_cycle(self, prefix, correct_count=7):
        """Complete lessons, generate retest, fail it -> next cycle."""
        plan, retest = self._make_retest(prefix)
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], self._answers(retest, correct_count))
        assert not result["passed"]
        return retest, result

    def _cycle_lessons(self, plan_id, cycle):
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT level, title, content_json FROM remedial_lessons "
            "WHERE plan_id=? AND cycle=? ORDER BY level", (plan_id, cycle)
        ).fetchall()
        conn.close()
        return rows

    def _attempt_count(self, plan_id=None):
        conn = db.get_connection()
        if plan_id is None:
            n = conn.execute("SELECT COUNT(*) FROM remedial_attempts").fetchone()[0]
        else:
            n = conn.execute(
                "SELECT COUNT(*) FROM remedial_attempts a "
                "JOIN remedial_quizzes q ON q.id=a.quiz_id WHERE q.plan_id=?",
                (plan_id,)).fetchone()[0]
        conn.close()
        return n

    # ---------- adaptive cycle creation ----------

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

    def test_failed_retest_starts_new_cycle(self):
        retest, result = self._fail_cycle("Fresh Retest Q")
        self.assertEqual(result["new_cycle"], 1)
        plan = db.get_remedial_plan_for_student(self.s1, self.plan["id"])
        self.assertEqual(plan["cycle_count"], 1)
        self.assertEqual(plan["current_level"], 1)
        self.assertEqual(plan["status"], "active")
        # old quiz deactivated but preserved
        conn = db.get_connection()
        active = conn.execute(
            "SELECT is_active FROM remedial_quizzes WHERE id=?",
            (retest["id"],)).fetchone()[0]
        self.assertEqual(active, 0)
        conn.close()
        self.assertIsNone(db.get_remedial_retest_for_student(
            self.s1, self.plan["id"]))

    def test_new_cycle_has_three_fresh_lessons(self):
        self._fail_cycle("Fresh Retest Q")
        rows = self._cycle_lessons(self.plan["id"], 1)
        self.assertEqual(len(rows), 3)
        self.assertEqual([r[0] for r in rows], [1, 2, 3])
        for _, title, content_raw in rows:
            self.assertIn("Review cycle 2", title)
            content = json.loads(content_raw)
            self.assertIn("sections", content)
            self.assertIn("check", content)

    def test_cycle_lessons_use_latest_retest_misses(self):
        # fail specifically on retest questions 0 and 1
        plan, retest = self._make_retest("Fresh Retest Q")
        ans = self._answers(retest, 8)
        for q in retest["questions"][:2]:
            ans[str(q["id"])] = "B"  # wrong on first two
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], ans)
        self.assertFalse(result["passed"])
        rows = self._cycle_lessons(self.plan["id"], 1)
        level1_content = json.loads(rows[0][2])
        text = " ".join(
            s.get("text", "") for s in level1_content.get("sections", []))
        # the new cycle must explain the student's latest retest misses
        self.assertIn("Fresh Retest Q 0?", text)
        self.assertIn("Fresh Retest Q 1?", text)

    def test_cycle_content_differs_from_previous(self):
        self._fail_cycle("Fresh Retest Q")
        c0 = {r[0]: r[2] for r in self._cycle_lessons(self.plan["id"], 0)}
        c1 = {r[0]: r[2] for r in self._cycle_lessons(self.plan["id"], 1)}
        for lvl in (1, 2, 3):
            self.assertNotEqual(c0[lvl], c1[lvl])

    def test_attempts_and_quizzes_preserved_across_cycles(self):
        self._fail_cycle("Fresh Retest Q")
        n_attempts_1 = self._attempt_count(self.plan["id"])
        self.assertEqual(n_attempts_1, 1)
        # complete cycle-1 lessons and fail again -> cycle 2
        _, retest2 = self._make_retest("Brand New Check")
        db.submit_remedial_quiz_attempt(
            self.s1, retest2["id"], self._answers(retest2, 7))
        self.assertEqual(self._attempt_count(self.plan["id"]), 2)
        plan = db.get_remedial_plan_for_student(self.s1, self.plan["id"])
        self.assertEqual(plan["cycle_count"], 2)
        # both retest quizzes still exist with their questions
        conn = db.get_connection()
        quizzes = conn.execute(
            "SELECT COUNT(*) FROM remedial_quizzes WHERE plan_id=?",
            (self.plan["id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(quizzes, 2)

    # ---------- fresh retest per cycle ----------

    def test_new_cycle_retest_excludes_all_previous_questions(self):
        self._fail_cycle("Fresh Retest Q")
        _, retest2 = self._make_retest("Brand New Check")
        self.assertEqual(len(retest2["questions"]), 10)
        conn = db.get_connection()
        orig = {r[0] for r in conn.execute(
            "SELECT prompt FROM topic_quiz_questions WHERE quiz_id=?",
            (self.quiz_id,)).fetchall()}
        prior_retest = {r[0] for r in conn.execute(
            "SELECT rqq.prompt FROM remedial_quiz_questions rqq "
            "JOIN remedial_quizzes rq ON rq.id=rqq.quiz_id "
            "WHERE rq.plan_id=? AND rq.id!=?",
            (self.plan["id"], retest2["id"])).fetchall()}
        conn.close()
        prompts = {q["prompt"] for q in retest2["questions"]}
        self.assertFalse(prompts & orig)
        self.assertFalse(prompts & prior_retest)
        self.assertEqual(len(prompts), 10)

    def test_same_questions_rejected_in_new_cycle(self):
        self._fail_cycle("Fresh Retest Q")
        self._complete_lessons()  # finish cycle-1 teaching
        # generator returns the SAME prompts as cycle-0 retest -> all dup
        p1, p2 = self._gemini_ctx(_gemini_retest_json(prefix="Fresh Retest Q"))
        with p1, p2:
            with self.assertRaises(ValueError):
                db.get_or_create_remedial_retest(self.s1, self.plan["id"])
        # nothing published for the new cycle
        self.assertIsNone(db.get_remedial_retest_for_student(
            self.s1, self.plan["id"]))

    # ---------- teacher review & unlimited cycles ----------

    def test_teacher_review_data_after_three_failures(self):
        for i in range(3):
            prefix = ("Fresh Retest Q", "Brand New Check", "Novel Practice Item")[i]
            self._fail_cycle(prefix)
        history = db.get_remedial_attempt_history(self.s1, self.plan["id"])
        self.assertEqual(len(history), 3)
        self.assertEqual(sum(1 for h in history if not h["passed"]), 3)
        plan = db.get_remedial_plan_for_student(self.s1, self.plan["id"])
        self.assertEqual(plan["cycle_count"], 3)

    def test_student_can_continue_past_cycle_3(self):
        for i in range(3):
            prefix = ("Fresh Retest Q", "Brand New Check", "Novel Practice Item")[i]
            self._fail_cycle(prefix)
        # cycle 4: teacher review is a recommendation, not a block
        _, retest4 = self._make_retest("Unique Drill")
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest4["id"], self._answers(retest4, 7))
        self.assertFalse(result["passed"])
        plan = db.get_remedial_plan_for_student(self.s1, self.plan["id"])
        self.assertEqual(plan["cycle_count"], 4)
        self.assertEqual(plan["status"], "active")

    def test_pass_in_later_cycle_completes_topic(self):
        self._fail_cycle("Fresh Retest Q")
        db.create_course_topic(self.t1, self.chapter, "Next", notes="n")
        _, retest2 = self._make_retest("Brand New Check")
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest2["id"], self._answers(retest2, 8))
        self.assertTrue(result["passed"])
        self.assertTrue(result["topic_completed"])
        conn = db.get_connection()
        prog = conn.execute(
            "SELECT completed FROM topic_progress WHERE student_id=? AND topic_id=?",
            (self.s1, self.topic)).fetchone()
        conn.close()
        self.assertTrue(prog[0])

    # ---------- security & preservation ----------

    def test_attempt_history_isolation(self):
        self._fail_cycle("Fresh Retest Q")
        self.assertEqual(len(db.get_remedial_attempt_history(
            self.s1, self.plan["id"])), 1)
        with self.assertRaises(PermissionError):
            db.get_remedial_attempt_history(self.s2, self.plan["id"])

    def test_original_quiz_history_unchanged_across_cycles(self):
        conn = db.get_connection()
        before = conn.execute(
            "SELECT COUNT(*) FROM topic_quiz_attempts").fetchone()[0]
        conn.close()
        self._fail_cycle("Fresh Retest Q")
        conn = db.get_connection()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM topic_quiz_attempts").fetchone()[0], before)
        conn.close()

    def test_cycle_advance_needs_no_gemini(self):
        # failed retest -> new fallback lessons generated deterministically
        retest, _ = self._fail_cycle("Fresh Retest Q")
        rows = self._cycle_lessons(self.plan["id"], 1)
        for _, _, content_raw in rows:
            lesson = json.loads(content_raw)
            self.assertTrue(lesson.get("sections"))
        # sources stored as fallback (no Gemini call in cycle advance)
        conn = db.get_connection()
        sources = {r[0] for r in conn.execute(
            "SELECT source FROM remedial_lessons WHERE plan_id=? AND cycle=1",
            (self.plan["id"],)).fetchall()}
        conn.close()
        self.assertEqual(sources, {"fallback"})

    def test_failed_retest_cannot_resubmit_old_quiz(self):
        retest, _ = self._fail_cycle("Fresh Retest Q")
        # old quiz deactivated AND plan back to active -> double block
        with self.assertRaises(PermissionError):
            db.submit_remedial_quiz_attempt(
                self.s1, retest["id"], self._answers(retest, 10))

    def test_xp_awarded_once_across_cycles(self):
        db.create_course_topic(self.t1, self.chapter, "Next", notes="n")
        xp_before = None
        conn = db.get_connection()
        xp_before = conn.execute(
            "SELECT xp_points FROM students WHERE id=?", (self.s1,)).fetchone()[0] or 0
        conn.close()
        self._fail_cycle("Fresh Retest Q")
        _, retest2 = self._make_retest("Brand New Check")
        db.submit_remedial_quiz_attempt(
            self.s1, retest2["id"], self._answers(retest2, 10))
        conn = db.get_connection()
        xp_after = conn.execute(
            "SELECT xp_points FROM students WHERE id=?", (self.s1,)).fetchone()[0] or 0
        conn.close()
        self.assertEqual(xp_after, xp_before + 25)


if __name__ == "__main__":
    unittest.main()
