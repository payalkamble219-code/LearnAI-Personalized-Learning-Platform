import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _make_mcq(question_id: int, prompt: str):
    return {
        "id": question_id,
        "prompt": prompt,
        "options": [
            {"id": "a", "text": "Option A"},
            {"id": "b", "text": "Option B"},
            {"id": "c", "text": "Option C"},
            {"id": "d", "text": "Option D"},
        ],
        "correct_answer": "a",
        "marks": 1,
        "explanation": "",
    }


class CourseCompletionFinalExamBatch4Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-batch4-")
        self.addCleanup(self.temp_dir.cleanup)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db")
        )
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

        demo_keys = (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD",
        )
        self._demo = {name: getattr(db, name) for name in demo_keys}
        for name in demo_keys:
            setattr(db, name, "")
        self.addCleanup(lambda: [setattr(db, n, v) for n, v in self._demo.items()])

        db.create_tables()
        db.migrate_add_resource_completion_schema()

        conn = db.get_connection()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO teachers (name, email, password) VALUES (?, ?, ?)",
            ("Teacher", "teacher@example.com", "pw"),
        )
        self.teacher_id = cur.lastrowid
        cur.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Student", "student@example.com", "pw"),
        )
        self.student_id = cur.lastrowid
        cur.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Other", "other@example.com", "pw"),
        )
        self.other_student_id = cur.lastrowid
        cur.execute(
            """INSERT INTO courses
               (title, slug, course_type, teacher_id, is_active, publication_status,
                modules_json, category, level, duration, description, completion_pct_required)
               VALUES (?, ?, 'academic', ?, 1, 'published', '[]', 'CS', 'Beginner',
                       'Self-paced', 'desc', 100)""",
            ("MCA Workflow Course", "mca-workflow-course", self.teacher_id),
        )
        self.course_id = cur.lastrowid
        cur.execute(
            """INSERT INTO courses
               (title, slug, course_type, teacher_id, is_active, publication_status,
                modules_json, category, level, duration, description, completion_pct_required)
               VALUES (?, ?, 'academic', ?, 1, 'published', '[]', 'CS', 'Beginner',
                       'Self-paced', 'desc', 100)""",
            ("Other Course", "other-course", self.teacher_id),
        )
        self.other_course_id = cur.lastrowid
        cur.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, completed_modules) VALUES (?, ?, 0, '[]')",
            (self.student_id, self.course_id),
        )
        cur.execute(
            "INSERT INTO enrollments (student_id, course_id, progress_pct, completed_modules) VALUES (?, ?, 0, '[]')",
            (self.student_id, self.other_course_id),
        )
        conn.commit()
        conn.close()

        self.chapter_id = db.create_course_chapter(self.teacher_id, self.course_id, "Chapter 1")
        self.t1 = db.create_course_topic(self.teacher_id, self.chapter_id, "Topic 1")
        self.t2 = db.create_course_topic(self.teacher_id, self.chapter_id, "Topic 2")
        self.q1 = self._create_quiz(self.t1, "Q1")
        self.q2 = self._create_quiz(self.t2, "Q2")

        self.other_chapter_id = db.create_course_chapter(self.teacher_id, self.other_course_id, "Other Chapter")
        self.other_topic_id = db.create_course_topic(self.teacher_id, self.other_chapter_id, "Other Topic")
        self.other_quiz_id = self._create_quiz(self.other_topic_id, "Other Q")

        self._add_required_resources(self.t1)
        self._add_required_resources(self.t2)
        self._add_required_resources(self.other_topic_id)

        self.paper_id = self._publish_exam(self.course_id, title="Course 1 Final")
        self.other_paper_id = self._publish_exam(self.other_course_id, title="Course 2 Final")

    def _create_quiz(self, topic_id: int, title: str) -> int:
        questions = [_make_mcq(i + 1, f"{title} question {i + 1}") for i in range(10)]
        return db.save_topic_quiz(self.teacher_id, topic_id, title, questions, passing_pct=70)

    def _add_required_resources(self, topic_id: int):
        for category in ["notes", "videos", "examples", "exercises"]:
            db.save_topic_resource(
                self.teacher_id,
                topic_id,
                "reading",
                f"{category} resource",
                category=category,
                content=f"{category} content".encode("utf-8"),
                original_filename=f"{category}.txt",
                mime_type="text/plain",
            )

    def _publish_exam(self, course_id: int, title: str) -> int:
        questions = []
        for i in range(35):
            questions.append({
                "qtype": "mcq",
                "prompt": f"{title} Q{i + 1}",
                "options": ["A", "B", "C", "D"],
                "answer_key": "A",
                "marks": 2,
            })
        paper_id = db.create_exam_paper_draft(self.teacher_id, course_id, title, questions)
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        return paper_id

    def _complete_resources(self, topic_id: int, student_id: int | None = None):
        sid = self.student_id if student_id is None else student_id
        enrollment_id = db.get_enrollment_id(sid, self.course_id)
        resources = db.get_topic_resource_progress(sid, enrollment_id, topic_id)
        for resource in resources:
            db.mark_topic_resource_completed(sid, enrollment_id, resource["id"])

    def _pass_quiz(self, quiz_id: int, student_id: int | None = None):
        sid = self.student_id if student_id is None else student_id
        quiz = db.get_topic_quiz_for_student(sid, quiz_id)
        answers = {q["id"]: "a" for q in quiz["questions"]}
        return db.submit_topic_quiz_attempt(sid, quiz_id, answers)

    def _fail_quiz(self, quiz_id: int, student_id: int | None = None):
        sid = self.student_id if student_id is None else student_id
        quiz = db.get_topic_quiz_for_student(sid, quiz_id)
        answers = {}
        for idx, q in enumerate(quiz["questions"]):
            answers[q["id"]] = "a" if idx < 6 else "b"  # 6/10 fail (<8/10 mastery and <passing_pct)
        return db.submit_topic_quiz_attempt(sid, quiz_id, answers)

    def test_ineligible_student_sees_remaining_topics_and_resources(self):
        status = db.get_course_completion_status(self.student_id, self.course_id)
        self.assertFalse(status["eligible"])
        self.assertEqual(status["reason"], "topics_incomplete")
        self.assertEqual(status["total_topics"], 2)
        self.assertEqual(status["completed_topics"], 0)
        self.assertEqual(status["remaining_count"], 2)
        self.assertEqual(status["exam_paper"]["id"], self.paper_id)
        self.assertEqual(status["exam_paper"]["course_id"], self.course_id)
        reasons = [item["reason"] for item in status["remaining_topics"]]
        self.assertTrue(any("complete required resources" in r or "missing required resources" in r for r in reasons))
        self.assertTrue(any("pass topic quiz" in r for r in reasons))

        # direct URL/access style bypass attempts
        self.assertIsNone(db.get_published_exam_for_student(self.student_id, self.course_id))
        with self.assertRaises(PermissionError):
            db.get_or_create_exam_draft(self.student_id, self.paper_id)
        with self.assertRaises(PermissionError):
            db.submit_exam_attempt(self.student_id, self.paper_id, {})

    def test_resources_complete_but_quiz_not_passed_blocks_completion(self):
        self._complete_resources(self.t1)
        result = self._fail_quiz(self.q1)
        self.assertFalse(result["passed"])
        status = db.get_course_completion_status(self.student_id, self.course_id)
        self.assertFalse(status["eligible"])
        remaining = {item["topic_id"]: item for item in status["remaining_topics"]}
        self.assertIn(self.t1, remaining)
        self.assertFalse(remaining[self.t1]["topic_passed"])
        self.assertIn("pass topic quiz", remaining[self.t1]["reason"])

    def test_quiz_passed_but_resources_missing_blocks_completion(self):
        # complete resources for topic 1 only, pass topic 1; topic 2 still blocked
        self._complete_resources(self.t1)
        self._pass_quiz(self.q1)
        status = db.get_course_completion_status(self.student_id, self.course_id)
        self.assertFalse(status["eligible"])
        remaining = {item["topic_id"]: item for item in status["remaining_topics"]}
        self.assertIn(self.t2, remaining)
        reason = remaining[self.t2]["reason"]
        self.assertTrue("missing required resources" in reason or "complete required resources" in reason)

    def test_eligible_student_gets_course_mapped_exam_access(self):
        self._complete_resources(self.t1)
        self._pass_quiz(self.q1)
        self._complete_resources(self.t2)
        self._pass_quiz(self.q2)

        status = db.get_course_completion_status(self.student_id, self.course_id)
        self.assertTrue(status["eligible"])
        self.assertEqual(status["remaining_count"], 0)
        self.assertEqual(status["completed_topics"], 2)
        self.assertEqual(status["exam_paper"]["id"], self.paper_id)
        self.assertEqual(status["exam_paper"]["course_id"], self.course_id)

        paper = db.get_published_exam_for_student(self.student_id, self.course_id)
        self.assertIsNotNone(paper)
        self.assertEqual(paper["id"], self.paper_id)
        self.assertEqual(paper["course_id"], self.course_id)
        self.assertNotIn("answer_key", paper["questions"][0])

        # correct course-to-exam mapping: course 2 paper not exposed via course 1
        other_paper = db.get_published_exam_for_student(self.student_id, self.other_course_id)
        self.assertIsNone(other_paper)
        other_status = db.get_course_completion_status(self.student_id, self.other_course_id)
        self.assertEqual(other_status["exam_paper"]["id"], self.other_paper_id)
        self.assertNotEqual(other_status["exam_paper"]["id"], status["exam_paper"]["id"])

    def test_refresh_relogin_style_status_is_db_backed(self):
        self._complete_resources(self.t1)
        self._pass_quiz(self.q1)
        status_mid = db.get_course_completion_status(self.student_id, self.course_id)
        self.assertFalse(status_mid["eligible"])

        # Simulate refresh/re-login by re-reading from DB with no session state.
        self._complete_resources(self.t2)
        self._pass_quiz(self.q2)
        status_after = db.get_course_completion_status(self.student_id, self.course_id)
        self.assertTrue(status_after["eligible"])
        self.assertEqual(status_after["remaining_count"], 0)

    def test_course_exam_mapping_blocks_cross_course_submission(self):
        self._complete_resources(self.t1)
        self._pass_quiz(self.q1)
        self._complete_resources(self.t2)
        self._pass_quiz(self.q2)
        # Student eligible for course 1 but not enrolled in course 2's exam context? They are enrolled in course 2 but incomplete there.
        with self.assertRaises(PermissionError):
            db.submit_exam_attempt(self.student_id, self.other_paper_id, {})


class RealMcaReadOnlyVerificationTests(unittest.TestCase):
    def test_real_mca_course_completion_gate_read_only(self):
        db_path = Path(__file__).resolve().parents[1] / "learning_platform.db"
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            paper1 = conn.execute(
                "select id, course_id, title, status, total_marks from exam_papers where id=1"
            ).fetchone()
            self.assertEqual(paper1[0], 1)
            self.assertEqual(paper1[1], 39193)
            self.assertIn("Python for Data Science", str(paper1[2]))
            self.assertIn("Final Examination", str(paper1[2]))
            self.assertEqual(paper1[3], "published")
            self.assertEqual(paper1[4], 70)
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            fk = conn.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(integrity, "ok")
            self.assertEqual(fk, [])
            enrolled = conn.execute("select count(*) from enrollments where course_id=39193").fetchone()[0]
        finally:
            conn.close()

        # Read-only status evaluation against real DB by pointing DB_PATH at real file.
        # No writes are performed by get_course_completion_status.
        with patch.object(db, "DB_PATH", str(db_path)):
            status = db.get_course_completion_status(student_id=1, course_id=39193)
        # Real DB currently has no enrollment for course 39193; gate must block.
        self.assertFalse(status["eligible"])
        if enrolled == 0:
            self.assertEqual(status["reason"], "not_enrolled")
        else:
            self.assertIn(status["reason"], ("topics_incomplete", "course_incomplete"))
