import json
import re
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


def _gemini_lesson_json():
    return json.dumps({
        "title": "AI Personalized Basic Lesson",
        "tagline": "tailored to your misses",
        "sections": [
            {"type": "explanation", "text": "Simple explanation of the weak idea."},
            {"type": "example", "text": "Fresh example you have not seen."},
            {"type": "exercise", "text": "Practice this yourself."},
        ],
        "check": {
            "prompt": "Brand-new check question?",
            "options": [
                {"id": "A", "text": "right"},
                {"id": "B", "text": "wrong"},
            ],
            "correct_answer": "A",
            "explanation": "A is correct.",
        },
    })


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


class RemedialR2Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-rem2-", ignore_cleanup_errors=True)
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
        # create confirmed weakness: two attempts missing Q0,Q1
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

    def _complete_lessons(self, plan=None):
        plan = plan or self.plan
        pid = plan["id"]
        for lvl in (1, 2, 3):
            db.submit_remedial_check(self.s1, pid, lvl, "A")
        return db.get_remedial_plan_for_student(self.s1, pid)

    def _xp(self, sid):
        conn = db.get_connection()
        row = conn.execute("SELECT xp_points FROM students WHERE id=?", (sid,)).fetchone()
        conn.close()
        return row[0] or 0

    # ---------- Gemini lesson generation ----------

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

    def test_gemini_lesson_all_three_levels(self):
        pid = self.plan["id"]
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: (_gemini_lesson_json(), None)):
            for lvl, expected_next in ((1, 2), (2, 3), (3, 3)):
                upgraded = db.upgrade_remedial_lesson(self.s1, pid, lvl)
                self.assertEqual(upgraded["source"], "gemini")
                self.assertEqual(upgraded["content"]["level"], lvl)
                self.assertTrue(upgraded["content"]["sections"])
                self.assertEqual(
                    upgraded["content"]["check"]["correct_answer"], "A")
                # advance via the (fallback-stored? no—gemini check also A)
                res = db.submit_remedial_check(self.s1, pid, lvl, "A")
                self.assertTrue(res["passed"])
        final = db.get_remedial_plan_for_student(self.s1, pid)
        sources = {l["level"]: l["source"] for l in final["lessons"]}
        self.assertEqual(sources, {1: "gemini", 2: "gemini", 3: "gemini"})

    def test_gemini_failure_keeps_fallback(self):
        pid = self.plan["id"]
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: ("", "quota")):
            upgraded = db.upgrade_remedial_lesson(self.s1, pid, 1)
        self.assertEqual(upgraded["source"], "fallback")
        self.assertIn("sections", upgraded["content"])

    def test_gemini_exception_keeps_fallback(self):
        pid = self.plan["id"]
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=RuntimeError("boom")):
            upgraded = db.upgrade_remedial_lesson(self.s1, pid, 1)
        self.assertEqual(upgraded["source"], "fallback")

    def test_no_pii_in_gemini_prompt(self):
        pid = self.plan["id"]
        captured = {}

        def fake(**kw):
            captured["prompt"] = kw["contents"][0]["parts"][0]["text"]
            return (_gemini_lesson_json(), None)

        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini", side_effect=fake):
            db.upgrade_remedial_lesson(self.s1, pid, 1)
        prompt = captured["prompt"]
        self.assertNotIn("sa@x.com", prompt)
        self.assertIsNone(re.search(r"\bSA\b", prompt))  # student name

    def test_upgrade_requires_current_or_past_level(self):
        pid = self.plan["id"]
        with self.assertRaises(PermissionError):
            db.upgrade_remedial_lesson(self.s1, pid, 2)  # level 2 locked

    # ---------- retest generation ----------

    def _retest_ctx_patch(self, response):
        return (
            patch.object(rg, "get_config_value", return_value="k"),
            patch.object(rg, "call_gemini",
                         side_effect=lambda **kw: (response, None)),
        )

    def test_retest_generates_10_valid_questions(self):
        plan = self._complete_lessons()
        p1, p2 = self._retest_ctx_patch(_gemini_retest_json())
        with p1, p2:
            retest = db.get_or_create_remedial_retest(self.s1, plan["id"])
        self.assertEqual(len(retest["questions"]), 10)
        conn = db.get_connection()
        total = conn.execute(
            "SELECT SUM(marks) FROM remedial_quiz_questions WHERE quiz_id=?",
            (retest["id"],)).fetchone()[0]
        count = conn.execute(
            "SELECT COUNT(*) FROM remedial_quiz_questions WHERE quiz_id=?",
            (retest["id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(count, 10)
        self.assertEqual(total, 10)
        prompts = [q["prompt"] for q in retest["questions"]]
        self.assertEqual(len(set(prompts)), 10)
        # no original quiz question reused
        conn = db.get_connection()
        orig_prompts = {r[0] for r in conn.execute(
            "SELECT prompt FROM topic_quiz_questions WHERE quiz_id=?",
            (self.quiz_id,)).fetchall()}
        conn.close()
        self.assertFalse(set(prompts) & orig_prompts)

    def test_retest_created_once_and_reused(self):
        plan = self._complete_lessons()
        p1, p2 = self._retest_ctx_patch(_gemini_retest_json())
        with p1, p2:
            r1 = db.get_or_create_remedial_retest(self.s1, plan["id"])
            r2 = db.get_or_create_remedial_retest(self.s1, plan["id"])
        self.assertEqual(r1["id"], r2["id"])

    def test_retest_requires_completed_plan(self):
        with self.assertRaises(PermissionError):
            db.get_or_create_remedial_retest(self.s1, self.plan["id"])

    def test_duplicate_questions_rejected(self):
        # generator keeps returning the ORIGINAL quiz prompts -> all dup
        plan = self._complete_lessons()
        conn = db.get_connection()
        orig = [r[0] for r in conn.execute(
            "SELECT prompt FROM topic_quiz_questions WHERE quiz_id=?",
            (self.quiz_id,)).fetchall()]
        conn.close()
        dup_json = json.dumps([
            {"prompt": orig[i % len(orig)], "options": ["a", "b", "c", "d"],
             "correct_answer": "A", "explanation": "x"}
            for i in range(10)
        ])
        p1, p2 = self._retest_ctx_patch(dup_json)
        with p1, p2:
            with self.assertRaises(ValueError):
                db.get_or_create_remedial_retest(self.s1, plan["id"])
        # nothing stored
        conn = db.get_connection()
        n = conn.execute("SELECT COUNT(*) FROM remedial_quizzes").fetchone()[0]
        conn.close()
        self.assertEqual(n, 0)

    def test_near_duplicate_rejected(self):
        # a long original prompt reworded only slightly must be caught
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO topic_quiz_questions (quiz_id, prompt, options_json, "
            "correct_answer, explanation, marks, position) VALUES (?,?,?,?,?,?,?)",
            (self.quiz_id,
             "Explain the difference between mutable and immutable data types in Python with examples",
             json.dumps([{"id": "A", "text": "a"}, {"id": "B", "text": "b"}]),
             "A", "e", 1, 99))
        conn.commit(); conn.close()
        plan = self._complete_lessons()
        near = json.dumps([
            {"prompt": "Explain the difference between mutable and immutable data types in Python with example",
             "options": ["a", "b", "c", "d"], "correct_answer": "A",
             "explanation": "x"}
            for _ in range(10)
        ])
        p1, p2 = self._retest_ctx_patch(near)
        with p1, p2:
            with self.assertRaises(ValueError):
                db.get_or_create_remedial_retest(self.s1, plan["id"])

    def test_invalid_mcq_rejected(self):
        bad = json.dumps([
            {"prompt": f"Bad Q{i}?", "options": ["only", "two"],
             "correct_answer": "A", "explanation": "x"}
            for i in range(10)
        ])
        # no api key configured -> safe None, never a live call
        with patch.object(rg, "get_config_value", return_value=""):
            questions = rg.generate_retest_questions(
                {"topic_title": "T", "evidence": []}, [])
        self.assertIsNone(questions)
        # direct validation check
        self.assertIsNone(rg._validate_retest_question(
            {"prompt": "x", "options": ["a", "b"], "correct_answer": "A",
             "explanation": "e"}, 0))
        self.assertIsNotNone(rg._validate_retest_question(
            {"prompt": "x", "options": ["a", "b", "c", "d"],
             "correct_answer": "B", "explanation": "e"}, 0))

    def test_is_duplicate_prompt_unit(self):
        forbidden = rg._forbidden_index(["What is a variable in Python?"])
        self.assertTrue(rg.is_duplicate_prompt(
            "What is a variable in Python?", forbidden))
        self.assertTrue(rg.is_duplicate_prompt(
            "What is a variable in python", forbidden))
        self.assertFalse(rg.is_duplicate_prompt(
            "How do you swap two variables?", forbidden))

    # ---------- retest submission & Phase 1 mastery ----------

    def _make_retest(self):
        plan = self._complete_lessons()
        p1, p2 = self._retest_ctx_patch(_gemini_retest_json())
        with p1, p2:
            retest = db.get_or_create_remedial_retest(self.s1, plan["id"])
        return plan, retest

    def _answers_all(self, retest, correct_count):
        # all generated questions have correct_answer "A"
        ans = {}
        for i, q in enumerate(retest["questions"]):
            ans[str(q["id"])] = "A" if i < correct_count else "B"
        return ans

    def test_10_of_10_pass_completes_topic_and_unlocks(self):
        plan, retest = self._make_retest()
        topic2 = db.create_course_topic(
            self.t1, self._chapter_id(), "Next", notes="n")
        xp_before = self._xp(self.s1)
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], self._answers_all(retest, 10))
        self.assertTrue(result["passed"])
        self.assertTrue(result["topic_completed"])
        self.assertEqual(result["score"], 10)
        self.assertEqual(result["total_marks"], 10)
        conn = db.get_connection()
        prog = conn.execute(
            "SELECT completed FROM topic_progress WHERE student_id=? AND topic_id=?",
            (self.s1, self.topic)).fetchone()
        self.assertTrue(prog[0])
        self.assertTrue(db._topic_is_unlocked(
            conn.cursor(), self.s1, self.c1, topic2))
        conn.close()
        self.assertEqual(self._xp(self.s1), xp_before + 25)

    def test_8_of_10_is_mastery_pass(self):
        plan, retest = self._make_retest()
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], self._answers_all(retest, 8))
        self.assertTrue(result["passed"])
        self.assertTrue(result["topic_completed"])
        self.assertEqual(result["percentage"], 80.0)

    def test_7_of_10_fails_no_completion(self):
        plan, retest = self._make_retest()
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], self._answers_all(retest, 7))
        self.assertFalse(result["passed"])
        self.assertFalse(result["topic_completed"])
        conn = db.get_connection()
        prog = conn.execute(
            "SELECT completed FROM topic_progress WHERE student_id=? AND topic_id=?",
            (self.s1, self.topic)).fetchone()
        conn.close()
        self.assertFalse(prog and prog[0])
        # attempt preserved
        conn = db.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) FROM remedial_attempts WHERE quiz_id=?",
            (retest["id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

    def test_xp_awarded_once_across_retests(self):
        # second topic keeps course progress <100% so no certificate XP
        # bonus interferes — isolates the +25 topic-completion award.
        db.create_course_topic(self.t1, self._chapter_id(), "Next", notes="n")
        plan, retest = self._make_retest()
        xp_before = self._xp(self.s1)
        db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], self._answers_all(retest, 10))
        after_first = self._xp(self.s1)
        self.assertEqual(after_first, xp_before + 25)
        # Passed retest is deactivated — resubmission is rejected and XP
        # cannot be awarded twice.
        with self.assertRaises(PermissionError):
            db.submit_remedial_quiz_attempt(
                self.s1, retest["id"], self._answers_all(retest, 10))
        self.assertEqual(self._xp(self.s1), after_first)

    def test_original_quiz_history_unchanged(self):
        plan, retest = self._make_retest()
        conn = db.get_connection()
        before = conn.execute(
            "SELECT COUNT(*) FROM topic_quiz_attempts").fetchone()[0]
        conn.close()
        db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], self._answers_all(retest, 10))
        conn = db.get_connection()
        self.assertEqual(conn.execute(
            "SELECT COUNT(*) FROM topic_quiz_attempts").fetchone()[0], before)
        conn.close()

    def test_retest_student_isolation(self):
        plan, retest = self._make_retest()
        with self.assertRaises(PermissionError):
            db.get_remedial_retest_for_student(self.s2, plan["id"])
        with self.assertRaises(PermissionError):
            db.get_or_create_remedial_retest(self.s2, plan["id"])
        with self.assertRaises(PermissionError):
            db.submit_remedial_quiz_attempt(
                self.s2, retest["id"], self._answers_all(retest, 10))

    def test_retest_blocked_on_active_plan(self):
        # craft a quiz on the still-active plan directly
        conn = db.get_connection()
        cur = conn.execute(
            "INSERT INTO remedial_quizzes (plan_id, title, passing_pct, is_active) "
            "VALUES (?, 'x', 80, 1)", (self.plan["id"],))
        qid = cur.lastrowid
        conn.execute(
            "INSERT INTO remedial_quiz_questions (quiz_id, prompt, options_json, "
            "correct_answer, explanation, marks, position) VALUES (?,?,?,?,?,?,?)",
            (qid, "p", json.dumps([{"id": "A", "text": "a"}, {"id": "B", "text": "b"}]),
             "A", "e", 1, 0))
        conn.commit()
        with self.assertRaises(PermissionError):
            db.submit_remedial_quiz_attempt(self.s1, qid, {"1": "A"})
        conn.close()

    def _chapter_id(self):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT chapter_id FROM course_topics WHERE id=?",
            (self.topic,)).fetchone()
        conn.close()
        return row[0]


if __name__ == "__main__":
    unittest.main()
