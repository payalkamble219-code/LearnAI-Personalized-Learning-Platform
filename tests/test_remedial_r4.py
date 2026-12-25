import json
import tempfile
import time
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
        "title": "AI Lesson",
        "tagline": "tailored",
        "sections": [
            {"type": "explanation", "text": "Simple explanation."},
            {"type": "example", "text": "Fresh example."},
            {"type": "exercise", "text": "Practice."},
        ],
        "check": {
            "prompt": "New check?",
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


class RemedialR4Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-rem4-", ignore_cleanup_errors=True)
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
        self.chapter = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.topic = db.create_course_topic(
            self.t1, self.chapter, "Variables",
            notes="Variables store values. Use = to assign.",
            important_concepts="assignment, naming")
        questions = [_question(f"Variables Q{i+1}?") for i in range(4)]
        self.quiz_id = db.save_topic_quiz(self.t1, self.topic, "Quiz", questions)
        conn = db.get_connection()
        self.qrows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions "
            "WHERE quiz_id = ? ORDER BY position, id", (self.quiz_id,)).fetchall()
        conn.close()
        # s1 confirmed weakness: misses Q0,Q1 (two attempts)
        self._ensure_topic_resources(self.topic, self.s1)
        for _ in range(2):
            ans = {str(q): (_wrong(c) if i in (0, 1) else c)
                   for i, (q, c) in enumerate(self.qrows)}
            db.submit_topic_quiz_attempt(self.s1, self.quiz_id, ans)
        # s2 weakness on the SAME quiz but different questions (Q2,Q3)
        self._ensure_topic_resources(self.topic, self.s2)
        for _ in range(2):
            ans = {str(q): (_wrong(c) if i in (2, 3) else c)
                   for i, (q, c) in enumerate(self.qrows)}
            db.submit_topic_quiz_attempt(self.s2, self.quiz_id, ans)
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

    def _capture_gemini(self, response):
        captured = {}

        def fake(**kw):
            captured["prompt"] = kw["contents"][0]["parts"][0]["text"]
            return (response, None)

        return captured, (
            patch.object(rg, "get_config_value", return_value="k"),
            patch.object(rg, "call_gemini", side_effect=fake),
        )

    def _fail_cycle_targeted(self):
        """Cycle 0: complete lessons, retest, miss Q0-Q2 -> cycle 1."""
        self._complete_lessons()
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: (_gemini_retest_json(), None)):
            retest = db.get_or_create_remedial_retest(self.s1, self.plan["id"])
        ans = {str(q["id"]): ("B" if i < 3 else "A")
               for i, q in enumerate(retest["questions"])}
        result = db.submit_remedial_quiz_attempt(
            self.s1, retest["id"], ans)
        assert not result["passed"]
        return retest

    # ================= Finding 1: latest cycle evidence =================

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

    def test_cycle0_lesson_uses_original_misses(self):
        captured, (p1, p2) = self._capture_gemini(_gemini_lesson_json())
        with p1, p2:
            db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        prompt = captured["prompt"]
        # original topic-quiz misses are the evidence
        self.assertIn("Variables Q1?", prompt)
        self.assertIn("Variables Q2?", prompt)
        # no retest evidence exists yet at cycle 0
        self.assertNotIn("Fresh Retest Q", prompt)

    def test_cycle1_lesson_uses_latest_retest_misses(self):
        retest = self._fail_cycle_targeted()
        captured, (p1, p2) = self._capture_gemini(_gemini_lesson_json())
        with p1, p2:
            db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        prompt = captured["prompt"]
        # latest failed-retest mistakes are now the primary evidence
        self.assertIn("Fresh Retest Q 0?", prompt)
        self.assertIn("Fresh Retest Q 1?", prompt)
        self.assertIn("Fresh Retest Q 2?", prompt)
        # original misses retained only as supporting context, later
        self.assertIn("Variables Q1?", prompt)
        self.assertLess(prompt.index("Fresh Retest Q 0?"),
                        prompt.index("Variables Q1?"))

    def test_cycle1_retest_generation_uses_latest_misses(self):
        self._fail_cycle_targeted()
        self._complete_lessons()  # finish cycle-1 teaching
        captured, (p1, p2) = self._capture_gemini(_gemini_retest_json(
            prefix="Brand New Check"))
        with p1, p2:
            db.get_or_create_remedial_retest(self.s1, self.plan["id"])
        prompt = captured["prompt"]
        self.assertIn("Fresh Retest Q 0?", prompt)
        self.assertIn("Fresh Retest Q 2?", prompt)
        self.assertLess(prompt.index("Fresh Retest Q 0?"),
                        prompt.index("Variables Q1?"))

    def test_other_students_misses_not_in_prompt(self):
        # s2 missed Q3,Q4 on the same quiz — must never appear as s1 evidence
        captured, (p1, p2) = self._capture_gemini(_gemini_lesson_json())
        with p1, p2:
            db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        prompt = captured["prompt"]
        self.assertIn("Variables Q1?", prompt)   # s1's own miss
        self.assertNotIn("Variables Q3?", prompt)  # s2-only miss
        self.assertNotIn("Variables Q4?", prompt)
        self.assertNotIn("sb@x.com", prompt)
        self.assertNotIn("sa@x.com", prompt)

    def test_malformed_attempt_evidence_safe(self):
        # a corrupt remedial_attempts row must not break cycle evidence
        self._fail_cycle_targeted()
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO remedial_attempts (quiz_id, student_id, answers_json, "
            "score, total_marks, percentage, passed) VALUES (?,?,?,?,?,?,0)",
            (1, self.s1, "{not json", 0, 10, 0.0))
        conn.commit(); conn.close()
        plan = db.get_remedial_plan_for_student(self.s1, self.plan["id"])
        self.assertEqual(plan["cycle_count"], 1)  # still advanced fine
        rows = conn_rows = None
        conn = db.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) FROM remedial_lessons WHERE plan_id=? AND cycle=1",
            (self.plan["id"],)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 3)  # fallback lessons still generated

    # ================= Finding 2: generation cooldown =================

    def _cooldown_row(self):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT failed_at FROM remedial_gen_cooldowns "
            "WHERE plan_id=? AND level=1 AND cycle=0",
            (self.plan["id"],)).fetchone()
        conn.close()
        return row

    def test_failure_activates_cooldown_no_repeat_calls(self):
        calls = {"n": 0}

        def fake(**kw):
            calls["n"] += 1
            return ("", "quota exceeded")

        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini", side_effect=fake):
            r1 = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
            self.assertEqual(r1["source"], "fallback")
            after_first = calls["n"]
            self.assertGreater(after_first, 0)
            # repeated "page renders" during cooldown: zero API calls
            for _ in range(3):
                r = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
                self.assertEqual(r["source"], "fallback")
            self.assertEqual(calls["n"], after_first)
        self.assertIsNotNone(self._cooldown_row())

    def test_cooldown_expires_and_retry_works(self):
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: ("", "quota")):
            db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        # age the failure beyond the 30-minute window
        conn = db.get_connection()
        conn.execute(
            "UPDATE remedial_gen_cooldowns SET failed_at=? "
            "WHERE plan_id=? AND level=1 AND cycle=0",
            (time.time() - (31 * 60), self.plan["id"]))
        conn.commit(); conn.close()
        captured, (p1, p2) = self._capture_gemini(_gemini_lesson_json())
        with p1, p2:
            r = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        self.assertEqual(r["source"], "gemini")
        self.assertIn("prompt", captured)
        # cooldown row cleared on success
        self.assertIsNone(self._cooldown_row())
        # cached gemini lesson: further upgrades make no API calls
        calls = {"n": 0}
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: (calls.__setitem__("n", calls["n"]+1), ("", "x"))[1]):
            r2 = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        self.assertEqual(r2["source"], "gemini")
        self.assertEqual(calls["n"], 0)

    def test_malformed_response_activates_cooldown(self):
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: ("this is not json", None)):
            r = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        self.assertEqual(r["source"], "fallback")
        self.assertTrue(r["content"].get("sections"))  # fallback intact
        self.assertIsNotNone(self._cooldown_row())

    def test_fallback_lesson_usable_during_cooldown(self):
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=RuntimeError("boom")):
            r = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        self.assertEqual(r["source"], "fallback")
        # during cooldown the same fallback content is served, no error
        r2 = db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        self.assertEqual(r2["source"], "fallback")
        self.assertEqual(r2["content"], r["content"])

    def test_cooldown_scoped_per_plan(self):
        # complete topic 1 so topic 2 unlocks (Phase 1 sequential rules)
        perfect = {str(q): c for q, c in self.qrows}
        self._ensure_topic_resources(self.topic, self.s1)
        db.submit_topic_quiz_attempt(self.s1, self.quiz_id, perfect)
        # second topic + plan for the same student
        topic2 = db.create_course_topic(
            self.t1, self.chapter, "Loops",
            notes="Loops repeat. Use for/while.", important_concepts="iteration")
        q2 = [_question(f"Loops Q{i}?") for i in range(4)]
        quiz2 = db.save_topic_quiz(self.t1, topic2, "Quiz2", q2)
        conn = db.get_connection()
        q2rows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions "
            "WHERE quiz_id=? ORDER BY position,id", (quiz2,)).fetchall()
        conn.close()
        self._ensure_topic_resources(topic2, self.s1)
        for _ in range(2):
            ans = {str(q): (_wrong(c) if i in (0, 1) else c)
                   for i, (q, c) in enumerate(q2rows)}
            db.submit_topic_quiz_attempt(self.s1, quiz2, ans)
        plan2 = db.get_or_create_remedial_plan(self.s1, topic2)
        # fail generation on plan 1
        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini",
                          side_effect=lambda **kw: ("", "quota")):
            db.upgrade_remedial_lesson(self.s1, self.plan["id"], 1)
        # plan 2 is unaffected: its upgrade still calls Gemini
        calls = {"n": 0}

        def counting(**kw):
            calls["n"] += 1
            return ("", "quota")

        with patch.object(rg, "get_config_value", return_value="k"), \
             patch.object(rg, "call_gemini", side_effect=counting):
            db.upgrade_remedial_lesson(self.s1, plan2["id"], 1)
        self.assertGreater(calls["n"], 0)


if __name__ == "__main__":
    unittest.main()
