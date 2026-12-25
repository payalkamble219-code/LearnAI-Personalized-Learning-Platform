import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import database.data as db


class AdminCoursePopulationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-population-tests-")
        self.original_db_path = db.DB_PATH
        self.original_demo_values = {
            name: getattr(db, name)
            for name in (
                "DEMO_STUDENT_EMAIL",
                "DEMO_STUDENT_PASSWORD",
                "DEMO_PARENT_EMAIL",
                "DEMO_PARENT_PASSWORD",
                "DEMO_TEACHER_EMAIL",
                "DEMO_TEACHER_PASSWORD",
            )
        }
        self.original_admin_values = {
            name: os.environ.get(name)
            for name in ("LEARNAI_ADMIN_EMAIL", "LEARNAI_ADMIN_PASSWORD_HASH")
        }
        db.DB_PATH = str(Path(self.temp_dir.name) / "test.db")
        os.environ["LEARNAI_ADMIN_EMAIL"] = "admin@example.test"
        os.environ["LEARNAI_ADMIN_PASSWORD_HASH"] = db.hash_admin_password(
            "admin-password", salt="a" * 32
        )
        for name in self.original_demo_values:
            setattr(db, name, "")
        db.create_tables()
        self.admin_session = db.authenticate_admin(
            "admin@example.test", "admin-password"
        )
        conn = db.get_connection()
        self.student_id = conn.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Learner", "learner@example.test", db.hash_password("password-123")),
        ).lastrowid
        conn.commit()
        conn.close()

    def tearDown(self):
        db.DB_PATH = self.original_db_path
        for name, value in self.original_demo_values.items():
            setattr(db, name, value)
        for name, value in self.original_admin_values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.temp_dir.cleanup()

    @staticmethod
    def _modules(count=3):
        return [
            {
                "id": index,
                "title": f"Module {index}",
                "topics": [
                    f"Module {index} concepts",
                    f"Module {index} practice",
                    "Review checkpoint",
                ],
            }
            for index in range(1, count + 1)
        ]

    def _create_draft_academic(self, title="Population Test Course", modules=None):
        course_id = db.create_admin_course(
            self.admin_session,
            title,
            "Course used for admin population tests.",
            "academic",
            program_code="MCA",
            academic_year="catalogue-library-v1",
            semester_or_year="proposal-pending-review",
            modules=self._modules() if modules is None else modules,
            learning_objectives="Apply the course subject safely.",
        )
        db.set_admin_course_active(self.admin_session, course_id, False)
        return course_id

    def test_populate_from_modules_json_clears_modules_and_preserves_draft(self):
        course_id = self._create_draft_academic()
        result = db.populate_admin_course_content(self.admin_session, course_id)
        self.assertEqual(result["chapters"], 3)
        self.assertEqual(result["topics"], 9)
        self.assertEqual(result["resources"], 0)
        self.assertEqual(result["quizzes"], 0)
        self.assertTrue(result["modules_json_cleared"])
        conn = db.get_connection()
        try:
            modules_json, publication_status, is_active = conn.execute(
                "SELECT modules_json, publication_status, is_active FROM courses WHERE id = ?",
                (course_id,),
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(modules_json, "[]")
        self.assertEqual(publication_status, "draft")
        self.assertEqual(is_active, 0)
        outline = db.get_admin_course_outline(self.admin_session, course_id)
        self.assertEqual(len(outline), 3)
        self.assertTrue(all(len(chapter["topics"]) == 3 for chapter in outline))
        self.assertEqual(
            [topic["title"] for topic in outline[0]["topics"]],
            ["Core concepts", "Guided practice", "Review checkpoint"],
        )
        with self.assertRaises(ValueError):
            db.populate_admin_course_content(self.admin_session, course_id)

    def test_populate_manifest_with_notes_resources_and_quiz(self):
        course_id = self._create_draft_academic(title="Manifest Population Course")
        outline = {
            "chapters": [{
                "title": "Chapter One",
                "description": "Chapter description",
                "learning_objectives": "Chapter objective",
                "topics": [
                    {
                        "title": "Topic A",
                        "description": "Topic A description",
                        "notes": "Topic A notes",
                        "important_concepts": "Topic A concepts",
                        "learning_materials": [
                            {"title": "Reading", "content": "Read this carefully."}
                        ],
                        "youtube_search_suggestions": ["topic a"],
                        "resources": [
                            {
                                "type": "link",
                                "title": "Official docs",
                                "url": "https://example.com/docs",
                            }
                        ],
                        "quiz_questions": [{
                            "prompt": "Choose the correct option.",
                            "options": [
                                {"id": "A", "text": "Yes"},
                                {"id": "B", "text": "No"},
                            ],
                            "correct_answer": "A",
                            "explanation": "A is correct.",
                            "marks": 2,
                        }],
                        "quiz_passing_pct": 80,
                    },
                    {"title": "Topic B", "description": "Topic B description"},
                ],
            }]
        }
        result = db.populate_admin_course_content(
            self.admin_session, course_id, outline
        )
        self.assertEqual(result["chapters"], 1)
        self.assertEqual(result["topics"], 2)
        self.assertEqual(result["resources"], 3)
        self.assertEqual(result["quizzes"], 1)
        populated = db.get_admin_course_outline(self.admin_session, course_id)
        topic = populated[0]["topics"][0]
        self.assertEqual(topic["notes"], "Topic A notes")
        self.assertEqual(len(topic["resources"]), 3)
        self.assertEqual(topic["resources"][2]["type"], "link")
        self.assertEqual(topic["resources"][2]["url"], "https://example.com/docs")
        self.assertEqual(topic["quiz"]["passing_pct"], 80)
        self.assertEqual(len(topic["quiz"]["questions"]), 1)
        self.assertEqual(topic["quiz"]["questions"][0]["correct_answer"], "A")

    def test_population_rejects_unsafe_courses_and_bad_manifest(self):
        active_id = db.create_admin_course(
            self.admin_session,
            "Active Draft Course",
            "Active draft should not be bulk populated.",
            "academic",
            program_code="MCA",
            academic_year="catalogue-library-v1",
            semester_or_year="proposal-pending-review",
            modules=self._modules(),
        )
        with self.assertRaises(ValueError):
            db.populate_admin_course_content(self.admin_session, active_id)

        published_id = self._create_draft_academic(title="Published Course")
        db.set_admin_course_active(self.admin_session, published_id, True)
        conn = db.get_connection()
        conn.execute(
            "UPDATE courses SET publication_status = 'published' WHERE id = ?",
            (published_id,),
        )
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            db.populate_admin_course_content(self.admin_session, published_id)

        skill_id = db.create_admin_course(
            self.admin_session,
            "Skill Course",
            "Skill courses are outside this population path.",
            "skill",
            skill_track="Python",
            modules=self._modules(),
        )
        db.set_admin_course_active(self.admin_session, skill_id, False)
        with self.assertRaises(ValueError):
            db.populate_admin_course_content(self.admin_session, skill_id)

        enrolled_id = self._create_draft_academic(title="Enrolled Course")
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, completed_modules) "
            "VALUES (?, ?, 0, '[]')",
            (self.student_id, enrolled_id),
        )
        conn.commit()
        conn.close()
        with self.assertRaises(ValueError):
            db.populate_admin_course_content(self.admin_session, enrolled_id)

        invalid_id = self._create_draft_academic(title="Invalid Manifest Course")
        with self.assertRaises(ValueError):
            db.populate_admin_course_content(
                self.admin_session,
                invalid_id,
                {"chapters": [{"title": "Bad", "topics": [{"title": ""}]}]},
            )
        outline = db.get_admin_course_outline(self.admin_session, invalid_id)
        self.assertEqual(outline, [])
        conn = db.get_connection()
        try:
            modules_json = conn.execute(
                "SELECT modules_json FROM courses WHERE id = ?", (invalid_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertNotEqual(modules_json, "[]")
        with self.assertRaises(PermissionError):
            db.populate_admin_course_content({"invalid": True}, invalid_id)

    def test_progress_counts_topics_only_after_modules_cleared(self):
        course_id = self._create_draft_academic()
        db.populate_admin_course_content(self.admin_session, course_id)
        db.set_admin_course_active(self.admin_session, course_id, True)
        db.set_admin_course_publication(self.admin_session, course_id, True)
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO student_academic_profiles "
            "(student_id, learner_category, program_code, academic_year, semester_or_year) "
            "VALUES (?, 'current_college_student', 'MCA', 'catalogue-library-v1', 'proposal-pending-review')",
            (self.student_id,),
        )
        conn.commit()
        conn.close()
        db.enroll_student_in_course(self.student_id, course_id)
        outline = db.get_admin_course_outline(self.admin_session, course_id)
        topic_ids = [
            topic["id"]
            for chapter in outline
            for topic in chapter["topics"]
        ]
        conn = db.get_connection()
        conn.executemany(
            "INSERT INTO topic_progress (student_id, topic_id, completed, completed_at) "
            "VALUES (?, ?, 1, CURRENT_TIMESTAMP)",
            [(self.student_id, topic_id) for topic_id in topic_ids],
        )
        conn.commit()
        conn.close()
        enrolled = next(
            course
            for course in db.get_student_enrollments(self.student_id)
            if course["id"] == course_id
        )
        self.assertEqual(enrolled["progress_pct"], 100)


if __name__ == "__main__":
    unittest.main()
