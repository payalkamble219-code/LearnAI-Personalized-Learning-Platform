import importlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from utils import learning_insights as li


def _wrong(correct, options=("A", "B", "C", "D")):
    for o in options:
        if o != correct:
            return o
    return "B"


class RemedialImportSafetyTests(unittest.TestCase):
    def test_import_views_remedial_without_streamlit_session(self):
        """Module import must be safe in bare mode (no logged-in session)."""
        root = Path(__file__).resolve().parents[1]
        code = (
            "import importlib, sys; "
            "m = importlib.import_module('views.remedial'); "
            "print(hasattr(m, 'render_remedial_page'))"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + "\n" + proc.stderr)
        self.assertIn("True", proc.stdout)


class WeaknessThresholdConsistencyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-b3-audit-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        self._demo = {n: getattr(db, n) for n in (
            "create_demo_teachers",
            "ensure_demo_data", "ensure_course_content_schema")
            if hasattr(db, n)}
        for n in self._demo:
            setattr(db, n, lambda *a, _n=n, **k: None)
        db.create_tables()
        db.migrate_add_resource_completion_schema()
        self._seed()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _seed(self):
        conn = db.get_connection()
        cur = conn.cursor()
        cur.execute("INSERT INTO students (name,email,password) VALUES ('S1','s1@test.dev','h')")
        self.s1 = cur.lastrowid
        cur.execute("""
            INSERT INTO courses (course_type,title,slug,category,level,duration,description,modules_json,teacher_id,is_active,publication_status)
            VALUES ('skill','C','c-slug','Technical','Beginner','10h','','[]',NULL,1,'published')
        """)
        self.course = cur.lastrowid
        cur.execute("INSERT INTO course_chapters (course_id,title,description,learning_objectives,position,is_active) VALUES (?,?,?,?,1,1)", (self.course, 'Ch', 'desc', 'obj'))
        self.ch = cur.lastrowid
        cur.execute("INSERT INTO course_topics (chapter_id,title,description,learning_objectives,notes,important_concepts,position,is_active) VALUES (?,?,?,?,?,?,1,1)", (self.ch, 'Topic 1', 'd', 'o', 'Notes', 'concepts'))
        self.topic = cur.lastrowid
        cur.execute("INSERT INTO enrollments (student_id,course_id,progress_pct,completed_modules) VALUES (?,?,0,'[]')", (self.s1, self.course))
        self.eid = cur.lastrowid
        cur.execute("INSERT INTO topic_quizzes (topic_id,title,passing_pct,time_limit_minutes,is_active) VALUES (?,?,?,?,1)", (self.topic, 'Quiz 1', 80, 10))
        self.quiz = cur.lastrowid
        self.qids = []
        for i in range(1, 11):
            opts = json.dumps([{"id": "A", "text": "Correct"}, {"id": "B", "text": "Wrong"}])
            cur.execute(
                "INSERT INTO topic_quiz_questions (quiz_id,prompt,options_json,correct_answer,explanation,marks,position) VALUES (?,?,?,?,?,?,?)",
                (self.quiz, f"Q{i}", opts, "A", "ok", 1, i))
            self.qids.append(cur.lastrowid)
        for cat, rtype, title in [("notes", "document", "Notes"), ("videos", "video", "Video"), ("examples", "link", "Example"), ("exercises", "reading", "Exercise")]:
            cur.execute("INSERT INTO topic_resources (topic_id,resource_type,title,category) VALUES (?,?,?,?)", (self.topic, rtype, title, cat))
            rid = cur.lastrowid
            cur.execute("INSERT INTO topic_resource_progress (student_id,enrollment_id,resource_id,completed,completed_at) VALUES (?,?,?,1,CURRENT_TIMESTAMP)", (self.s1, self.eid, rid))
        conn.commit()
        conn.close()

    def _attempt(self, wrong_indexes):
        answers = {}
        for i, qid in enumerate(self.qids):
            answers[str(qid)] = _wrong("A") if i in wrong_indexes else "A"
        return db.submit_topic_quiz_attempt(self.s1, self.quiz, answers)

    def test_seventy_percent_accuracy_is_confirmed_gap_consistent_with_plan(self):
        """70% (7/10, 3 misses) is below 8/10 passing rule and must be a gap."""
        res = self._attempt(wrong_indexes=(0, 1, 2))
        self.assertFalse(res["passed"])
        self.assertEqual(res["percentage"], 70.0)

        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertFalse(report["insufficient_data"])
        self.assertEqual(len(report["gaps"]), 1)
        gap = report["gaps"][0]
        self.assertEqual(gap["topic_id"], self.topic)
        self.assertEqual(gap["accuracy_pct"], 70.0)
        self.assertEqual(gap["questions_missed"], 3)

        plan = db.get_or_create_remedial_plan(self.s1, self.topic)
        self.assertEqual(plan["topic_id"], self.topic)
        self.assertEqual(plan["status"], "active")

    def test_eighty_percent_or_above_not_confirmed_gap(self):
        """8/10 is passing; should not be flagged as confirmed weakness gap."""
        res = self._attempt(wrong_indexes=(0, 1))
        self.assertTrue(res["passed"])
        self.assertEqual(res["percentage"], 80.0)

        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertEqual(report["gaps"], [])
        # 2 misses can remain watchlist evidence, but no confirmed gap / no plan
        with self.assertRaises(ValueError):
            db.get_or_create_remedial_plan(self.s1, self.topic)


if __name__ == "__main__":
    unittest.main()
