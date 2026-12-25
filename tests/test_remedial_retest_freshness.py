import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from utils.notification_dispatch import wait_for_email_tasks
import utils.remedial_gen as rg


def _question(prompt, correct="A"):
    return {
        "prompt": prompt,
        "options": [{"id": "A", "text": "opt A"}, {"id": "B", "text": "opt B"},
                    {"id": "C", "text": "opt C"}, {"id": "D", "text": "opt D"}],
        "correct_answer": correct,
        "explanation": f"Because {prompt}.",
        "marks": 1,
    }


def _wrong(correct="A"):
    return "B" if correct == "A" else "A"


def _retest_questions(prefix, n=10):
    return [
        {
            "prompt": f"{prefix} {i}?",
            "options": [{"id": "A", "text": "a"}, {"id": "B", "text": "b"},
                        {"id": "C", "text": "c"}, {"id": "D", "text": "d"}],
            "correct_answer": "A",
            "explanation": f"Explanation {i}.",
            "marks": 1,
            "position": i,
        }
        for i in range(n)
    ]


class RemedialRetestFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-remfresh-", ignore_cleanup_errors=True)
        self._patcher = patch.object(db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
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
            "INSERT INTO teachers (name,email,password) VALUES ('TA','ta@x.com','h')").lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('SA','sa@x.com','h')").lastrowid
        self.c1 = conn.execute(
            """INSERT INTO courses (title, slug, course_type, teacher_id, is_active, publication_status,
               modules_json, category, level, duration, description)
               VALUES ('RemC','remc','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')""",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, completed_modules) VALUES (?,?,0,'[]')",
            (self.s1, self.c1))
        conn.commit()
        conn.close()
        self.chapter = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.topic = db.create_course_topic(
            self.t1, self.chapter, "Variables",
            notes="Variables store values. Use = to assign.",
            important_concepts="assignment, naming")
        questions = [_question(f"Original Quiz Q{i+1}?") for i in range(4)]
        self.quiz_id = db.save_topic_quiz(self.t1, self.topic, "Quiz", questions)
        conn = db.get_connection()
        self.qrows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions WHERE quiz_id=? ORDER BY position,id",
            (self.quiz_id,)).fetchall()
        conn.close()
        # Confirmed weakness: 2 attempts missing Q0,Q1.
        self._ensure_topic_resources(self.topic, self.s1)
        for _ in range(2):
            ans = {str(q): (_wrong(c) if i in (0, 1) else c) for i, (q, c) in enumerate(self.qrows)}
            db.submit_topic_quiz_attempt(self.s1, self.quiz_id, ans)
        self.plan = db.get_or_create_remedial_plan(self.s1, self.topic)

    def tearDown(self):
        wait_for_email_tasks()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _ensure_topic_resources(self, topic_id, student_id=None):
        sid = student_id or self.s1
        conn = db.get_connection()
        cur = conn.cursor()
        row = cur.execute(
            """SELECT e.id FROM enrollments e
               JOIN course_chapters ch ON ch.course_id=e.course_id
               JOIN course_topics t ON t.chapter_id=ch.id
               WHERE t.id=? AND e.student_id=?""", (topic_id, sid)).fetchone()
        if not row:
            conn.close()
            return
        eid = row[0]
        existing = {(r[0] or '').strip().lower() for r in cur.execute(
            "SELECT category FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()}
        for cat, rtype, title in [("notes", "document", "Notes"), ("videos", "video", "Video"),
                                  ("examples", "link", "Example"), ("exercises", "reading", "Exercise")]:
            if cat not in existing:
                cur.execute("INSERT INTO topic_resources (topic_id,resource_type,title,category) VALUES (?,?,?,?)",
                            (topic_id, rtype, title, cat))
        conn.commit()
        rids = [r[0] for r in cur.execute("SELECT id FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()]
        for rid in rids:
            cur.execute("""INSERT OR IGNORE INTO topic_resource_progress
                (student_id,enrollment_id,resource_id,completed,completed_at)
                VALUES (?,?,?,1,CURRENT_TIMESTAMP)""", (sid, eid, rid))
            cur.execute("""UPDATE topic_resource_progress SET completed=1, completed_at=CURRENT_TIMESTAMP
                WHERE student_id=? AND enrollment_id=? AND resource_id=?""", (sid, eid, rid))
        conn.commit()
        conn.close()

    def _complete_lessons(self, plan_id=None):
        pid = plan_id or self.plan["id"]
        for lvl in (1, 2, 3):
            db.submit_remedial_check(self.s1, pid, lvl, "A")
        return db.get_remedial_plan_for_student(self.s1, pid)

    def _answers(self, retest, correct_count):
        # Generated retest questions all use correct_answer "A".
        return {str(q["id"]): ("A" if i < correct_count else "B") for i, q in enumerate(retest["questions"])}

    def _no_live_gemini_patches(self, gen_side_effect):
        return (
            patch.object(rg, "generate_retest_questions", side_effect=gen_side_effect),
            patch.object(rg, "get_config_value", return_value="test-key-no-live"),
            patch.object(rg, "call_gemini", side_effect=AssertionError("live Gemini must not be called")),
        )

    def test_first_retest_generated_and_stored(self):
        captured = {}

        def fake_generate(context, forbidden_prompts):
            captured["context"] = context
            captured["forbidden"] = list(forbidden_prompts)
            return _retest_questions("Fresh Retest A")

        self._complete_lessons()
        p_gen, p_cfg, p_call = self._no_live_gemini_patches(fake_generate)
        with p_gen, p_cfg, p_call:
            retest = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        self.assertEqual(len(retest["questions"]), 10)
        self.assertEqual([q["prompt"] for q in retest["questions"]],
                         [f"Fresh Retest A {i}?" for i in range(10)])
        # Stored and reusable (no second generation).
        p_gen2, p_cfg2, p_call2 = self._no_live_gemini_patches(
            lambda *a, **k: (_ for _ in ()).throw(AssertionError("generator must not run for stored retest")))
        with p_gen2, p_cfg2, p_call2:
            retest2 = db.get_or_create_remedial_retest(self.s1, self.plan["id"])
        self.assertEqual(retest2["id"], retest["id"])
        conn = db.get_connection()
        n = conn.execute("SELECT COUNT(*) FROM remedial_quiz_questions WHERE quiz_id=?", (retest["id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 10)

    def test_second_cycle_forbidden_prompts_include_original_and_prior_retest(self):
        first_forbidden = {}
        second_forbidden = {}

        def first_gen(context, forbidden_prompts):
            first_forbidden["prompts"] = list(forbidden_prompts)
            return _retest_questions("Fresh Retest A")

        def second_gen(context, forbidden_prompts):
            second_forbidden["prompts"] = list(forbidden_prompts)
            return _retest_questions("Brand New Check B")

        # Cycle 0 retest
        self._complete_lessons()
        p_gen, p_cfg, p_call = self._no_live_gemini_patches(first_gen)
        with p_gen, p_cfg, p_call:
            retest1 = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        # First generation must exclude original topic quiz prompts.
        for i in range(1, 5):
            self.assertIn(f"Original Quiz Q{i}?", first_forbidden["prompts"])

        # Fail retest1 -> advances to cycle 1.
        result = db.submit_remedial_quiz_attempt(self.s1, retest1["id"], self._answers(retest1, 7))
        self.assertFalse(result["passed"])
        self.assertEqual(result["new_cycle"], 1)

        # Complete cycle-1 lessons and request next retest.
        self._complete_lessons()
        p_gen2, p_cfg2, p_call2 = self._no_live_gemini_patches(second_gen)
        with p_gen2, p_cfg2, p_call2:
            retest2 = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        # Second generation must exclude original quiz AND prior retest prompts.
        for i in range(1, 5):
            self.assertIn(f"Original Quiz Q{i}?", second_forbidden["prompts"])
        for i in range(10):
            self.assertIn(f"Fresh Retest A {i}?", second_forbidden["prompts"])
        self.assertNotEqual(retest1["id"], retest2["id"])

    def test_failed_retest_then_next_retest_is_different_and_history_preserved(self):
        def first_gen(context, forbidden_prompts):
            return _retest_questions("Fresh Retest A")

        def second_gen(context, forbidden_prompts):
            return _retest_questions("Brand New Check B")

        self._complete_lessons()
        p1, p2, p3 = self._no_live_gemini_patches(first_gen)
        with p1, p2, p3:
            retest1 = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        fail_result = db.submit_remedial_quiz_attempt(self.s1, retest1["id"], self._answers(retest1, 7))
        self.assertFalse(fail_result["passed"])
        self.assertEqual(fail_result["new_cycle"], 1)

        self._complete_lessons()
        p1, p2, p3 = self._no_live_gemini_patches(second_gen)
        with p1, p2, p3:
            retest2 = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        prompts1 = {q["prompt"] for q in retest1["questions"]}
        prompts2 = {q["prompt"] for q in retest2["questions"]}
        self.assertEqual(len(prompts1), 10)
        self.assertEqual(len(prompts2), 10)
        self.assertTrue(prompts1.isdisjoint(prompts2))

        # Attempt history preserved.
        history = db.get_remedial_attempt_history(self.s1, self.plan["id"])
        self.assertEqual(len(history), 1)
        self.assertFalse(history[0]["passed"])
        self.assertEqual(history[0]["score"], 7)
        self.assertEqual(history[0]["total_marks"], 10)

        # Both quiz records still exist (old deactivated, new active).
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT id, is_active FROM remedial_quizzes WHERE plan_id=? ORDER BY id", (self.plan["id"],)).fetchall()
        conn.close()
        self.assertEqual([r[0] for r in rows], [retest1["id"], retest2["id"]])
        self.assertEqual([r[1] for r in rows], [0, 1])

    def test_pass_on_retest_respects_mastery_threshold_and_records_pass(self):
        # Add next topic so certificate/progress side effects don't interfere with isolation.
        db.create_course_topic(self.t1, self.chapter, "Next", notes="n")

        def gen(context, forbidden_prompts):
            return _retest_questions("Fresh Retest A")

        self._complete_lessons()
        p1, p2, p3 = self._no_live_gemini_patches(gen)
        with p1, p2, p3:
            retest = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        # 7/10 is below 80% mastery threshold -> fail, no completion.
        fail = db.submit_remedial_quiz_attempt(self.s1, retest["id"], self._answers(retest, 7))
        self.assertFalse(fail["passed"])
        self.assertFalse(fail["topic_completed"])
        self.assertEqual(fail["mastery_pct"], 80.0)
        conn = db.get_connection()
        prog = conn.execute(
            "SELECT completed FROM topic_progress WHERE student_id=? AND topic_id=?",
            (self.s1, self.topic)).fetchone()
        conn.close()
        self.assertFalse(prog and prog[0])

        # After fail, cycle advanced; complete lessons and get new retest.
        self._complete_lessons()
        p1, p2, p3 = self._no_live_gemini_patches(lambda c, f: _retest_questions("Brand New Check B"))
        with p1, p2, p3:
            retest2 = db.get_or_create_remedial_retest(self.s1, self.plan["id"])

        # 8/10 meets 80% threshold -> pass and topic completion recorded.
        passed = db.submit_remedial_quiz_attempt(self.s1, retest2["id"], self._answers(retest2, 8))
        self.assertTrue(passed["passed"])
        self.assertTrue(passed["topic_completed"])
        self.assertEqual(passed["percentage"], 80.0)
        self.assertEqual(passed["mastery_pct"], 80.0)

        conn = db.get_connection()
        prog2 = conn.execute(
            "SELECT completed FROM topic_progress WHERE student_id=? AND topic_id=?",
            (self.s1, self.topic)).fetchone()
        conn.close()
        self.assertTrue(prog2 and prog2[0])

        history = db.get_remedial_attempt_history(self.s1, self.plan["id"])
        self.assertEqual([h["passed"] for h in history], [False, True])
        self.assertEqual([h["percentage"] for h in history], [70.0, 80.0])


if __name__ == "__main__":
    unittest.main()
