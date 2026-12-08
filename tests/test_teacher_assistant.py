"""AI Teacher Assistant tests — temp DB copies + mocked Gemini.

Covers permission isolation, empty states, topic-mapping certainty,
and the Gemini payload privacy contract.
"""
import json
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}@test.dev"


class AssistantDataTests(unittest.TestCase):
    """Data-layer tests against an isolated temp DB."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-ta-", ignore_cleanup_errors=True)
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
        # course A owned by t1, course B owned by t2 (skill type, no perms needed)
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
            "completed_modules) VALUES (?, ?, 10, '[]')",
            (self.s1, self.cA))
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 90, '[]')",
            (self.s2, self.cB))
        conn.commit()
        conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # ---------- empty states ----------

    def test_teacher_with_no_courses(self):
        s = db.get_teacher_assistant_summary(self.t2)
        # t2 owns cB which HAS an enrollment -> not insufficient
        self.assertFalse(s["insufficient_data"])
        # a teacher with truly nothing:
        conn = db.get_connection()
        t3 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TC','tc@x.com','h')").lastrowid
        conn.commit(); conn.close()
        s3 = db.get_teacher_assistant_summary(t3)
        self.assertTrue(s3["insufficient_data"])
        self.assertIn("No courses", s3["insufficient_reason"])

    def test_courses_without_students(self):
        conn = db.get_connection()
        t4 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TD','td@x.com','h')").lastrowid
        conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Empty Course','empty-crs','skill',?,1,'published','[]','General','Beginner','Self-paced','d')",
            (t4,))
        conn.commit(); conn.close()
        s = db.get_teacher_assistant_summary(t4)
        self.assertTrue(s["insufficient_data"])
        self.assertIn("No students", s["insufficient_reason"])
        self.assertEqual(s["courses"][0]["enrolled"], 0)

    # ---------- permission isolation ----------

    def test_teacher_isolation(self):
        sa = db.get_teacher_assistant_summary(self.t1)
        sb = db.get_teacher_assistant_summary(self.t2)
        self.assertEqual([c["title"] for c in sa["courses"]], ["Python Basics"])
        self.assertEqual([c["title"] for c in sb["courses"]], ["Gardening 101"])
        self.assertEqual([x["name"] for x in sa["struggling_students"]], ["SA"])
        self.assertEqual([x["name"] for x in sb["struggling_students"]], ["SB"])
        # no cross-contamination of course titles in struggling lists
        self.assertNotIn("Gardening 101", json.dumps(sa))
        self.assertNotIn("Python Basics", json.dumps(sb))

    def test_unassigned_legacy_course_invisible(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Orphan Course','orphan','legacy',NULL,1,'published','[]','General','Beginner','Self-paced','d')")
        cid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 5, '[]')", (self.s1, cid))
        conn.commit(); conn.close()
        sa = db.get_teacher_assistant_summary(self.t1)
        titles = [c["title"] for c in sa["courses"]]
        self.assertNotIn("Orphan Course", titles)

    # ---------- struggling detection ----------

    def test_struggling_reasons(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO submissions (assignment_id, student_id, "
            "submission_text, submission_status) VALUES (NULL, ?, 'x', 'Submitted')",
            (self.s1,)) if False else None
        conn.commit(); conn.close()
        sa = db.get_teacher_assistant_summary(self.t1)
        stu = sa["struggling_students"][0]
        self.assertEqual(stu["name"], "SA")
        self.assertTrue(any("progress" in r for r in stu["attention_reasons"]))

    # ---------- difficult-topic mapping ----------

    def _add_assessment(self, sid, topic, weak):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO assessments (student_id, topic, score, total, "
            "percentage, weak_areas, feedback) VALUES (?,?,?,?,?,?,?)",
            (sid, topic, 5, 10, 50.0, weak, "f"))
        conn.commit(); conn.close()

    def test_platform_weak_area_is_unscoped(self):
        # Diagnostic Arena weak areas have no course link — they must be
        # reported as unscoped, never guessed onto a course.
        self._add_assessment(self.s1, "Python for AI & Data", "List Comprehensions")
        s = db.get_teacher_assistant_summary(self.t1)
        row = next(t for t in s["difficult_topics"] if t["area"] == "List Comprehensions")
        self.assertEqual(row["mapping"], "unscoped")
        self.assertEqual(row["scope"], "platform")

    def test_platform_weak_area_unmapped_track_still_unscoped(self):
        self._add_assessment(self.s1, "Underwater Basket Weaving", "Knot Tying")
        s = db.get_teacher_assistant_summary(self.t1)
        row = next(t for t in s["difficult_topics"] if t["area"] == "Knot Tying")
        self.assertEqual(row["mapping"], "unscoped")

    def test_platform_weak_area_dedupes_mentions(self):
        self._add_assessment(self.s1, "Python for AI & Data", "Shared Area")
        self._add_assessment(self.s1, "Underwater Basket Weaving", "Shared Area")
        s = db.get_teacher_assistant_summary(self.t1)
        row = next(t for t in s["difficult_topics"] if t["area"] == "Shared Area")
        self.assertEqual(row["mentions"], 2)


class AssistantViewTests(unittest.TestCase):
    """View-level Gemini behavior via AppTest on a temp DB."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-tav-", ignore_cleanup_errors=True)
        self.db_path = str(Path(self.temp_dir.name) / "test.db")
        self._patcher = patch.object(db, "DB_PATH", self.db_path)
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
            "VALUES ('ViewTeacher','vt@x.com','h')").lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('ViewStudent','vs@x.com','h')").lastrowid
        self.cA = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Python Basics','py-basics','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, "
            "completed_modules) VALUES (?, ?, 10, '[]')",
            (self.s1, self.cA))
        conn.execute(
            "INSERT INTO assessments (student_id, topic, score, total, "
            "percentage, weak_areas, feedback) VALUES (?,?,?,?,?,?,?)",
            (self.s1, "Python for AI & Data", 5, 10, 50.0,
             "List Comprehensions", "f"))
        conn.commit(); conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _apptest(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(
            str(Path(__file__).resolve().parents[1]
                / "views" / "teacher_portal.py"),
            default_timeout=60)
        at.session_state["teacher_logged_in"] = True
        at.session_state["teacher_user"] = {
            "id": self.t1, "name": "ViewTeacher",
            "department": "AI & Machine Learning"}
        at.run()
        return at

    def _gemini_button(self, at):
        for b in at.button:
            if "Generate AI class summary" in str(b.label):
                return b
        return None

    def test_gemini_missing_api_key(self):
        import utils.config as cfg
        real = cfg.get_config_value
        def fake(key, *a, **kw):
            if key == "LEARNAI_GEMINI_API_KEY":
                return ""
            return real(key, *a, **kw)
        with patch.object(cfg, "get_config_value", side_effect=fake):
            at = self._apptest()
            btn = self._gemini_button(at)
            self.assertIsNotNone(btn, "Gemini button not found")
            btn.click()
            at.run()
        infos = [str(i.value) for i in at.info]
        self.assertTrue(any("not configured" in i for i in infos), infos)

    def test_gemini_failure_keeps_verified_data(self):
        import utils.ai_provider as ap
        with patch.object(ap, "call_gemini",
                          return_value=(None, "network")):
            at = self._apptest()
            btn = self._gemini_button(at)
            self.assertIsNotNone(btn)
            btn.click()
            at.run()
        warns = [str(w.value) for w in at.warning]
        self.assertTrue(any("unavailable" in w for w in warns), warns)
        # verified findings still rendered
        self.assertTrue(any("ViewStudent" in str(m.value)
                            for m in at.markdown))

    def test_gemini_payload_has_no_student_pii(self):
        import utils.ai_provider as ap
        captured = {}
        def fake_gemini(api_key, system_prompt, contents):
            captured["contents"] = contents
            return "Summary text", None
        with patch.object(ap, "call_gemini", side_effect=fake_gemini):
            at = self._apptest()
            btn = self._gemini_button(at)
            self.assertIsNotNone(btn)
            btn.click()
            at.run()
        self.assertIn("contents", captured)
        payload_text = json.dumps(captured["contents"])
        self.assertNotIn("ViewStudent", payload_text)
        self.assertNotIn("attention_students", payload_text)
        self.assertNotIn("student_id", payload_text)
        # aggregated facts still present
        self.assertIn("Python Basics", payload_text)
        self.assertIn("students_needing_attention", payload_text)


if __name__ == "__main__":
    unittest.main()
