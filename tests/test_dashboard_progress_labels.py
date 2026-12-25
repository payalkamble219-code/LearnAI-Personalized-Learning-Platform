"""Regression tests for dashboard progress labels and recommendation dedupe.

All tests run on isolated temporary databases; the live DB is never touched.
"""

import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import database.data as db


def _course(course_id, title, course_type, modules=None):
    return {
        "id": course_id, "title": title, "slug": title.lower().replace(" ", "-"),
        "category": "Test", "level": "Beginner", "duration": "Self-paced",
        "description": "desc", "modules_json": json.dumps(modules or []),
        "icon": "📚", "course_type": course_type, "is_active": 1,
        "publication_status": "published",
    }


class DashboardLabelTests(unittest.TestCase):
    def setUp(self):
        self.db_path = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
        self._patcher = patch.object(db, "DB_PATH", self.db_path)
        self._patcher.start()
        os.environ["SMTP_EMAIL"] = ""
        os.environ["SMTP_APP_PASSWORD"] = ""
        db.create_tables()
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S','s@x.com','h')")
        self.student_id = self.conn.execute(
            "SELECT id FROM students WHERE email='s@x.com'").fetchone()[0]
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._patcher.stop()
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def _add_course(self, course, chapters_topics):
        """chapters_topics: list of (chapter_title, [topic_titles])."""
        cur = self.conn.cursor()
        cur.execute("""INSERT INTO courses
            (id,title,slug,category,level,duration,description,modules_json,
             course_type,is_active,publication_status,learning_objectives,
             completion_pct_required,quiz_pass_pct_required)
            VALUES (?,?,?,?,?,?,?,?,?,'1','published','','80','80')""",
            (course["id"], course["title"], course["slug"], course["category"],
             course["level"], course["duration"], course["description"],
             course["modules_json"], course["course_type"]))
        for pos, (cht, topics) in enumerate(chapters_topics):
            cur.execute("""INSERT INTO course_chapters
                (course_id,title,description,learning_objectives,position,is_active,created_at,updated_at)
                VALUES (?,?,?,'',?,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""",
                (course["id"], cht, cht, pos))
            chid = cur.lastrowid
            for tpos, t in enumerate(topics):
                cur.execute("""INSERT INTO course_topics
                    (chapter_id,title,description,learning_objectives,notes,
                     important_concepts,position,is_active,created_at,updated_at)
                    VALUES (?,?,?,'','','',?,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)""",
                    (chid, t, t, tpos))
        self.conn.commit()

    def _enroll(self, course_id):
        self.conn.execute(
            "INSERT INTO enrollments (student_id,course_id,progress_pct,completed_modules)"
            " VALUES (?,?,'0','[]')", (self.student_id, course_id))
        self.conn.commit()

    def _complete_topic(self, course_id, topic_index=0):
        row = self.conn.execute("""
            SELECT t.id FROM course_topics t
            JOIN course_chapters ch ON ch.id = t.chapter_id
            WHERE ch.course_id = ? ORDER BY t.id LIMIT 1 OFFSET ?
        """, (course_id, topic_index)).fetchone()
        self.conn.execute(
            "INSERT OR REPLACE INTO topic_progress (student_id,topic_id,completed)"
            " VALUES (?,?,1)", (self.student_id, row[0]))
        self.conn.commit()

    def _enrollment(self, course_id):
        for e in db.get_student_enrollments(self.student_id):
            if e["id"] == course_id:
                return e
        return None

    def test_academic_course_shows_topic_counts(self):
        self._add_course(_course(101, "Advanced Java", "academic"),
                         [("Ch1", ["T1", "T2"]), ("Ch2", ["T3"])])
        self._enroll(101)
        e = self._enrollment(101)
        self.assertEqual(e["topic_total"], 3)
        self.assertEqual(e["topic_completed"], 0)
        self.assertEqual(e["module_total"], 0)
        self.assertEqual(e["progress_pct"], 0)

    def test_skill_course_shows_topic_counts_and_percent(self):
        self._add_course(_course(102, "Python Fundamentals", "skill"),
                         [("Ch1", ["Only Topic"])])
        self._enroll(102)
        self._complete_topic(102)
        e = self._enrollment(102)
        self.assertEqual(e["topic_total"], 1)
        self.assertEqual(e["topic_completed"], 1)
        self.assertEqual(e["progress_pct"], 100)

    def test_legacy_course_keeps_module_counts(self):
        modules = [{"id": 1, "title": "M1"}, {"id": 2, "title": "M2"}]
        self._add_course(_course(103, "Legacy Track", "legacy", modules), [])
        self._enroll(103)
        self.conn.execute(
            "UPDATE enrollments SET completed_modules='[1]' WHERE student_id=? AND course_id=?",
            (self.student_id, 103))
        self.conn.commit()
        e = self._enrollment(103)
        self.assertEqual(e["module_total"], 2)
        self.assertEqual(e["module_completed"], 1)
        self.assertEqual(e["topic_total"], 0)
        self.assertEqual(e["progress_pct"], 50)

    def test_zero_content_course_has_no_zero_zero_label(self):
        self._add_course(_course(104, "Empty Course", "legacy", []), [])
        self._enroll(104)
        e = self._enrollment(104)
        self.assertEqual(e["module_total"], 0)
        self.assertEqual(e["topic_total"], 0)
        self.assertEqual(e["progress_pct"], 0)

    def test_completed_topic_produces_correct_percentage(self):
        self._add_course(_course(105, "Mixed", "academic"),
                         [("Ch1", ["A", "B", "C", "D"])])
        self._enroll(105)
        self._complete_topic(105, 0)
        self._complete_topic(105, 1)
        e = self._enrollment(105)
        self.assertEqual(e["topic_completed"], 2)
        self.assertEqual(e["progress_pct"], 50)


class RecommendationDedupeTests(unittest.TestCase):
    def setUp(self):
        self.db_path = tempfile.NamedTemporaryFile(suffix=".db", delete=False).name
        self._patcher = patch.object(db, "DB_PATH", self.db_path)
        self._patcher.start()
        os.environ["SMTP_EMAIL"] = ""
        os.environ["SMTP_APP_PASSWORD"] = ""
        db.create_tables()
        self.conn = sqlite3.connect(self.db_path)
        self.conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S','s@x.com','h')")
        self.student_id = self.conn.execute(
            "SELECT id FROM students WHERE email='s@x.com'").fetchone()[0]
        # Oldest -> newest: same subject twice, another subject once.
        for title, cat, score in [
            ("Old rec", "Topic A", "20%"),
            ("Other", "Topic B", "90%"),
            ("New rec", "Topic A", "30%"),
        ]:
            self.conn.execute("""INSERT INTO recommendations
                (student_id,title,category,priority,reason,created_at)
                VALUES (?,?,?,'High',?,datetime('now'))""",
                (self.student_id, title, cat, f"score {score}"))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self._patcher.stop()
        try:
            os.unlink(self.db_path)
        except OSError:
            pass

    def test_latest_first_and_deduped_by_subject(self):
        recs = db.get_student_recommendations(self.student_id)
        titles = [r["title"] for r in recs]
        cats = [r["category"] for r in recs]
        self.assertEqual(titles, ["New rec", "Other"])
        self.assertEqual(cats, ["Topic A", "Topic B"])
        # Latest record for Topic A wins; history preserved in DB.
        self.assertIn("30%", recs[0]["reason"])
        total = self.conn.execute(
            "SELECT COUNT(*) FROM recommendations WHERE student_id=?",
            (self.student_id,)).fetchone()[0]
        self.assertEqual(total, 3)


if __name__ == "__main__":
    unittest.main()
