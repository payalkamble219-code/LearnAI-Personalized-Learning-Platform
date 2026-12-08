"""AI Teacher Assistant Phase 2 — course-wise quiz intelligence tests.

Covers integration of topic_quiz_attempts (exact course linkage via
topic_quizzes -> course_topics -> course_chapters -> courses), separation
of platform-wide Diagnostic Arena data, and teacher permission isolation.
All tests run against temporary DB copies.
"""
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}@test.dev"


class CourseQuizAssistantTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-tac-", ignore_cleanup_errors=True)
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
        self.t2 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TB','tb@x.com','h')").lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SA','sa@x.com','h')").lastrowid
        self.s2 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SB','sb@x.com','h')").lastrowid
        # cA owned by t1, cB owned by t2 — both 'skill' so teacher_id suffices
        self.cA = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Python Basics','py-basics','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        self.cB = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Gardening 101','gardening','skill',?,1,'published','[]','Horticulture','Beginner','Self-paced','d')",
            (self.t2,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 10, '[]')", (self.s1, self.cA))
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 90, '[]')", (self.s2, self.cB))
        conn.commit()
        conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # ---------- helpers ----------

    def _make_quiz(self, course_id, topic_title, quiz_title="Quiz", passing=70):
        """Create chapter -> topic -> quiz chain; return quiz_id."""
        conn = db.get_connection()
        ch = conn.execute(
            "INSERT INTO course_chapters (course_id, title, position) "
            "VALUES (?, 'Ch1', 1)", (course_id,)).lastrowid
        tp = conn.execute(
            "INSERT INTO course_topics (chapter_id, title, position) "
            "VALUES (?, ?, 1)", (ch, topic_title)).lastrowid
        qz = conn.execute(
            "INSERT INTO topic_quizzes (topic_id, title, passing_pct) "
            "VALUES (?, ?, ?)", (tp, quiz_title, passing)).lastrowid
        conn.commit()
        conn.close()
        return qz

    def _add_attempt(self, quiz_id, student_id, pct, passed):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO topic_quiz_attempts "
            "(quiz_id, student_id, answers_json, score, total_marks, "
            "percentage, passed) VALUES (?,?,?,?,?,?,?)",
            (quiz_id, student_id, "{}", int(pct), 100, pct, int(passed)))
        conn.commit()
        conn.close()

    def _add_assessment(self, sid, topic, pct, weak="None"):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO assessments (student_id, topic, score, total, "
            "percentage, weak_areas, feedback) VALUES (?,?,?,?,?,?,?)",
            (sid, topic, int(pct), 100, pct, weak, "f"))
        conn.commit()
        conn.close()

    # ---------- course-wise quiz stats ----------

    def test_course_quiz_averages_exact(self):
        qz = self._make_quiz(self.cA, "Lists", passing=70)
        self._add_attempt(qz, self.s1, 80.0, True)
        self._add_attempt(qz, self.s1, 60.0, False)
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(cq["quiz_attempts"], 2)
        self.assertEqual(cq["students_tested"], 1)
        self.assertEqual(cq["avg_pct"], 70.0)
        self.assertEqual(cq["pass_rate"], 50.0)

    def test_weak_course_topic_flagged(self):
        qz = self._make_quiz(self.cA, "Dictionaries", passing=70)
        self._add_attempt(qz, self.s1, 40.0, False)
        self._add_attempt(qz, self.s1, 50.0, False)
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(len(cq["weak_topics"]), 1)
        self.assertEqual(cq["weak_topics"][0]["topic"], "Dictionaries")
        self.assertEqual(cq["weak_topics"][0]["avg_pct"], 45.0)

    def test_strong_topic_not_flagged_weak(self):
        qz = self._make_quiz(self.cA, "Variables", passing=70)
        self._add_attempt(qz, self.s1, 95.0, True)
        self._add_attempt(qz, self.s1, 90.0, True)
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(cq["weak_topics"], [])

    def test_course_quiz_avg_drives_attention(self):
        # s1 progress is 10% -> already flagged; give a low course quiz avg
        # and verify the reason string references course quiz data.
        qz = self._make_quiz(self.cA, "Loops", passing=70)
        self._add_attempt(qz, self.s1, 30.0, False)
        s = db.get_teacher_assistant_summary(self.t1)
        stu = next(x for x in s["struggling_students"] if x["name"] == "SA")
        self.assertEqual(stu["quiz_avg"], 30.0)
        self.assertTrue(any("course quiz average" in r
                            for r in stu["attention_reasons"]))

    # ---------- platform vs course separation ----------

    def test_platform_assessments_not_in_course_quizzes(self):
        # Diagnostic Arena row must not leak into course-wise quiz stats.
        self._add_assessment(self.s1, "Python for AI & Data", 55.0,
                             "List Comprehensions")
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(cq["quiz_attempts"], 0)
        self.assertIsNone(cq["avg_pct"])
        # but platform diagnostics report it, unscoped
        tracks = s["platform_diagnostics"]["tracks"]
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0]["track"], "Python for AI & Data")
        self.assertEqual(s["platform_diagnostics"]["scope"], "platform")
        row = next(t for t in s["difficult_topics"]
                   if t["area"] == "List Comprehensions")
        self.assertEqual(row["mapping"], "unscoped")

    def test_student_diagnostic_avg_separate(self):
        self._add_assessment(self.s1, "Python for AI & Data", 40.0, "X")
        s = db.get_teacher_assistant_summary(self.t1)
        stu = next(x for x in s["struggling_students"] if x["name"] == "SA")
        self.assertIsNone(stu["quiz_avg"])          # no course quiz data
        self.assertEqual(stu["diagnostic_avg"], 40.0)  # platform, labelled
        self.assertTrue(any("unscoped" in r
                            for r in stu["attention_reasons"]))

    # ---------- permission isolation ----------

    def test_other_teachers_course_quizzes_invisible(self):
        qz_b = self._make_quiz(self.cB, "Compost", passing=70)
        self._add_attempt(qz_b, self.s2, 90.0, True)
        sa = db.get_teacher_assistant_summary(self.t1)
        self.assertNotIn(self.cB, [c["course_id"] for c in sa["course_quizzes"]])
        # and t2 sees only their own
        sb = db.get_teacher_assistant_summary(self.t2)
        cq_b = next(c for c in sb["course_quizzes"]
                    if c["course_id"] == self.cB)
        self.assertEqual(cq_b["quiz_attempts"], 1)
        self.assertEqual(cq_b["avg_pct"], 90.0)

    def test_attempt_by_unenrolled_student_excluded(self):
        # A quiz in t1's course attempted by a student NOT enrolled in any
        # of t1's courses must not appear.
        s3_conn = db.get_connection()
        s3 = s3_conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SC','sc@x.com','h')").lastrowid
        s3_conn.commit(); s3_conn.close()
        qz = self._make_quiz(self.cA, "Sets", passing=70)
        self._add_attempt(qz, s3, 10.0, False)
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(cq["quiz_attempts"], 0)

    # ---------- empty / edge states ----------

    def test_no_quiz_attempts_empty_state(self):
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(cq["quiz_attempts"], 0)
        self.assertIsNone(cq["avg_pct"])
        self.assertIsNone(cq["pass_rate"])
        self.assertEqual(cq["weak_topics"], [])
        self.assertEqual(s["platform_diagnostics"]["tracks"], [])

    def test_topic_without_quiz_no_stats(self):
        # A course topic with no quiz produces no attempts and no weak row.
        conn = db.get_connection()
        ch = conn.execute(
            "INSERT INTO course_chapters (course_id, title, position) "
            "VALUES (?, 'ChX', 1)", (self.cA,)).lastrowid
        conn.execute(
            "INSERT INTO course_topics (chapter_id, title, position) "
            "VALUES (?, 'OrphanTopic', 1)", (ch,))
        conn.commit(); conn.close()
        s = db.get_teacher_assistant_summary(self.t1)
        cq = next(c for c in s["course_quizzes"] if c["course_id"] == self.cA)
        self.assertEqual(cq["quiz_attempts"], 0)
        self.assertEqual(cq["weak_topics"], [])

    def test_multiple_courses_multiple_teachers(self):
        # t1 gets a second course; quiz data must stay per-course.
        conn = db.get_connection()
        cA2 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('ML Basics','ml-basics','skill',?,1,'published','[]','Machine Learning','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 50, '[]')", (self.s1, cA2))
        conn.commit(); conn.close()
        qz1 = self._make_quiz(self.cA, "Lists", passing=70)
        qz2 = self._make_quiz(cA2, "Regression", passing=70)
        self._add_attempt(qz1, self.s1, 90.0, True)
        self._add_attempt(qz2, self.s1, 30.0, False)
        s = db.get_teacher_assistant_summary(self.t1)
        by_id = {c["course_id"]: c for c in s["course_quizzes"]}
        self.assertEqual(by_id[self.cA]["avg_pct"], 90.0)
        self.assertEqual(by_id[cA2]["avg_pct"], 30.0)
        # weak topic only in cA2
        self.assertEqual(by_id[self.cA]["weak_topics"], [])
        self.assertEqual(by_id[cA2]["weak_topics"][0]["topic"], "Regression")

    def test_gemini_payload_includes_course_quiz_facts(self):
        # View-level: aggregated course quiz facts reach the Gemini payload
        # with no student identifiers.
        from streamlit.testing.v1 import AppTest
        import utils.ai_provider as ap

        qz = self._make_quiz(self.cA, "Lists", passing=70)
        self._add_attempt(qz, self.s1, 40.0, False)

        at = AppTest.from_file(
            str(Path(__file__).resolve().parents[1]
                / "views" / "teacher_portal.py"),
            default_timeout=60)
        at.session_state["teacher_logged_in"] = True
        at.session_state["teacher_user"] = {
            "id": self.t1, "name": "TA", "department": "AI"}
        captured = {}

        def fake_gemini(api_key, system_prompt, contents):
            captured["contents"] = contents
            return "ok", None

        import utils.config as cfg
        real_cfg = cfg.get_config_value
        def fake_cfg(key, *a, **kw):
            if key == "LEARNAI_GEMINI_API_KEY":
                return "test-key"
            return real_cfg(key, *a, **kw)

        with patch.object(cfg, "get_config_value", side_effect=fake_cfg), \
                patch.object(ap, "call_gemini", side_effect=fake_gemini):
            at.run()
            btn = next((b for b in at.button
                        if "Generate AI class summary" in str(b.label)), None)
            self.assertIsNotNone(btn, "Gemini button not found")
            btn.click()
            at.run()

        self.assertIn("contents", captured)
        payload = json.dumps(captured["contents"])
        self.assertIn("course_quiz_performance", payload)
        self.assertIn("Python Basics", payload)
        self.assertNotIn('"SA"', payload)
        self.assertNotIn("student_id", payload)


if __name__ == "__main__":
    unittest.main()
