import json
import os
import tempfile
import unittest
from pathlib import Path

import database.data as db


class ProgressAccuracyTests(unittest.TestCase):
    """Stored enrollments.progress_pct is a cache; reports must recompute."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-progress-tests-")
        self.original_db_path = db.DB_PATH
        db.DB_PATH = str(Path(self.temp_dir.name) / "test.db")
        self.original_admin_values = {
            name: os.environ.get(name)
            for name in ("LEARNAI_ADMIN_EMAIL", "LEARNAI_ADMIN_PASSWORD_HASH")
        }
        os.environ["LEARNAI_ADMIN_EMAIL"] = "admin@example.test"
        os.environ["LEARNAI_ADMIN_PASSWORD_HASH"] = db.hash_admin_password(
            "admin-password", salt="a" * 32
        )
        db.create_tables()
        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name, email, password) VALUES (?, ?, ?)",
            ("Course Teacher", "teacher@example.test", db.hash_password("password-123")),
        ).lastrowid
        self.student_id = conn.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Learner", "student@example.test", db.hash_password("password-123")),
        ).lastrowid
        conn.commit()
        conn.close()
        self.admin_session = db.authenticate_admin(
            "admin@example.test", "admin-password"
        )

    def tearDown(self):
        db.DB_PATH = self.original_db_path
        for name, value in self.original_admin_values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.temp_dir.cleanup()

    def _insert_course(self, course_type, modules):
        conn = db.get_connection()
        course_id = conn.execute(
            """
            INSERT INTO courses (
                title, slug, category, level, duration, description,
                modules_json, course_type, teacher_id, is_active,
                publication_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'published')
            """,
            (
                f"{course_type.title()} Course", f"{course_type}-course",
                "General", "Beginner", "1 hour", "Test course",
                json.dumps(modules), course_type, self.teacher_id,
            ),
        ).lastrowid
        conn.commit()
        conn.close()
        return course_id

    def _enroll_with_stale_progress(self, course_id, stored_pct, completed_modules):
        db.enroll_student_in_course(self.student_id, course_id)
        conn = db.get_connection()
        conn.execute(
            "UPDATE enrollments SET progress_pct = ?, completed_modules = ? "
            "WHERE student_id = ? AND course_id = ?",
            (stored_pct, json.dumps(completed_modules), self.student_id, course_id),
        )
        conn.commit()
        conn.close()

    def test_teacher_progress_uses_computed_not_stored(self):
        modules = [
            {"id": 1, "title": "Module One", "duration": "10 min"},
            {"id": 2, "title": "Module Two", "duration": "10 min"},
        ]
        course_id = self._insert_course("legacy", modules)
        # Stored cache claims 100% with one module done; real progress is 50%.
        self._enroll_with_stale_progress(course_id, 100, [1])

        rows = db.get_teacher_course_progress(self.teacher_id)
        row = next(r for r in rows if r["student_id"] == self.student_id)
        self.assertEqual(row["course_id"], course_id)
        self.assertEqual(row["progress_pct"], 50)

    def test_topic_completion_drives_skill_course_progress(self):
        course_id = self._insert_course("skill", [])
        db.enroll_student_in_course(self.student_id, course_id)
        chapter_id = db.create_course_chapter(
            self.teacher_id, course_id, "Foundations"
        )
        topic_id = db.create_course_topic(
            self.teacher_id, chapter_id, "Variables", notes="Lesson notes."
        )

        rows = db.get_teacher_course_progress(self.teacher_id)
        row = next(r for r in rows if r["student_id"] == self.student_id)
        self.assertEqual(row["progress_pct"], 0)
        self.assertEqual((row["completed_topics"], row["total_topics"]), (0, 1))

        db.set_topic_completion(self.student_id, topic_id, True)
        rows = db.get_teacher_course_progress(self.teacher_id)
        row = next(r for r in rows if r["student_id"] == self.student_id)
        self.assertEqual(row["progress_pct"], 100)
        self.assertEqual((row["completed_topics"], row["total_topics"]), (1, 1))

    def test_admin_aggregates_use_computed_progress(self):
        modules = [
            {"id": 1, "title": "Module One", "duration": "10 min"},
            {"id": 2, "title": "Module Two", "duration": "10 min"},
        ]
        course_id = self._insert_course("legacy", modules)
        self._enroll_with_stale_progress(course_id, 100, [1])

        conn = db.get_connection()
        computed = list(db._iter_enrollment_progress(conn.cursor()))
        conn.close()
        expected_overall = round(
            sum(pct for _, _, pct in computed) / len(computed), 1
        )
        student_pcts = [
            pct for sid, _, pct in computed if sid == self.student_id
        ]
        expected_student = round(sum(student_pcts) / len(student_pcts), 1)

        dashboard = db.get_admin_dashboard(self.admin_session)
        self.assertEqual(dashboard["overall_progress_pct"], expected_overall)

        students = db.get_admin_students(self.admin_session)
        student = next(s for s in students if s["id"] == self.student_id)
        self.assertEqual(student["average_progress_pct"], expected_student)
        self.assertEqual(expected_student, 50)  # stale 100 must not leak through

    def test_teacher_leaderboard_uses_computed_progress(self):
        modules = [
            {"id": 1, "title": "Module One", "duration": "10 min"},
            {"id": 2, "title": "Module Two", "duration": "10 min"},
        ]
        course_id = self._insert_course("legacy", modules)
        self._enroll_with_stale_progress(course_id, 100, [1])

        board = db.get_teacher_leaderboard(self.teacher_id)
        entry = next(r for r in board if r["student_id"] == self.student_id)
        self.assertEqual(entry["course_progress_pct"], 50)


if __name__ == "__main__":
    unittest.main()
