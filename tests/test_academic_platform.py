import hashlib
import os
import json as json_module
import smtplib
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests
import database.data as db
from utils.course_generation import (
    _COURSE_GENERATION_MODELS,
    generate_course_outline,
    prepare_outline_for_storage,
    validate_course_outline,
)
from utils.ai_provider import call_gemini
from utils.email_otp import send_lesson_completion_email, send_quiz_progress_email
from utils.parent_notifications import send_to_linked_parents


class AcademicPlatformTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-academic-tests-")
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
        db.DB_PATH = str(Path(self.temp_dir.name) / "test.db")
        self.original_admin_values = {
            name: os.environ.get(name)
            for name in (
                "LEARNAI_ADMIN_EMAIL",
                "LEARNAI_ADMIN_PASSWORD_HASH",
            )
        }
        os.environ["LEARNAI_ADMIN_EMAIL"] = "admin@example.test"
        os.environ["LEARNAI_ADMIN_PASSWORD_HASH"] = db.hash_admin_password(
            "admin-password", salt="a" * 32
        )
        for name in self.original_demo_values:
            setattr(db, name, "")

        db.create_tables()
        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name, email, password) VALUES (?, ?, ?)",
            ("Course Teacher", "teacher@example.test", db.hash_password("password-123")),
        ).lastrowid
        self.other_teacher_id = conn.execute(
            "INSERT INTO teachers (name, email, password) VALUES (?, ?, ?)",
            ("Other Teacher", "other@example.test", db.hash_password("password-123")),
        ).lastrowid
        self.admin_id = conn.execute(
            "INSERT INTO teachers (name, email, password) VALUES (?, ?, ?)",
            ("Admin Teacher", "admin@example.test", db.hash_password("admin-password")),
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
        for name, value in self.original_demo_values.items():
            setattr(db, name, value)
        for name, value in self.original_admin_values.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        self.temp_dir.cleanup()

    def assign_mca(self):
        db.set_teacher_program_permissions(
            self.admin_session, self.teacher_id, ["MCA"]
        )

    @staticmethod
    def generation_config(name, default=""):
        return "test-api-key" if name == "LEARNAI_GEMINI_API_KEY" else default

    @staticmethod
    def generation_config_with(overrides):
        def config_value(name, default=""):
            if name == "LEARNAI_GEMINI_API_KEY":
                return "test-api-key"
            return str(overrides.get(name, default))

        return config_value

    @staticmethod
    def valid_generated_course(track="Python", quiz_count=6):
        questions = [
            {
                "prompt": f"What does {track} concept {number} do?",
                "options": [
                    {"id": "A", "text": "Correct"},
                    {"id": "B", "text": "Incorrect one"},
                    {"id": "C", "text": "Incorrect two"},
                    {"id": "D", "text": "Incorrect three"},
                ],
                "correct_answer": "A",
                "explanation": "The selected answer is correct.",
                "marks": 1,
            }
            for number in range(1, quiz_count + 1)
        ]
        topics = []
        for number in range(3):
            notes = (
                f"### Explanation\n{track} concept {number} is described in detail.\n\n"
                f"### Example\n```python\nprint('{track} example {number}')\n```\n\n"
                f"### Expected output\n```text\n{track} example {number}\n```\n\n"
                "### Real-world application\nThis is used in practice."
            )
            topics.append({
                "title": f"{track} topic {number + 1}",
                "description": f"Detailed {track} topic.",
                "learning_objectives": f"Apply {track} concept.",
                "notes": notes,
                "important_concepts": f"{track} concept",
                "exercises": [{
                    "title": f"Exercise {number + 1}",
                    "task": f"Apply {track} to a practical problem.",
                    "difficulty": "easy" if number == 0 else "moderate",
                    "expected_output": f"Expected {track} result {number}.",
                }],
                "learning_materials": [],
                "youtube_search_suggestions": [],
                "quiz_questions": [],
            })
        for number, question in enumerate(questions):
            topics[number % len(topics)]["quiz_questions"].append(question)
        return {
            "overview": f"A {track} course.",
            "description": f"Learn {track}.",
            "learning_objectives": [f"Understand {track}."],
            "final_project": {
                "requirements": ["Meet the project goals."],
                "implementation_steps": ["Implement and test the project."],
                "complete_code": "print('project complete')",
                "sample_output": "project complete",
            },
            "chapters": [{
                "title": f"{track} foundations",
                "description": f"An introduction to {track}.",
                "learning_objectives": f"Learn {track}.",
                "topics": topics,
            }],
        }

    @staticmethod
    def generated_course_plan(outline):
        return {
            "overview": outline["overview"],
            "description": outline["description"],
            "learning_objectives": outline["learning_objectives"],
            "chapters": [
                {
                    "title": chapter["title"],
                    "description": chapter["description"],
                    "learning_objectives": chapter["learning_objectives"],
                    "topics": [
                        {
                            "title": topic["title"],
                            "description": topic["description"],
                            "learning_objectives": topic["learning_objectives"],
                        }
                        for topic in chapter["topics"]
                    ],
                }
                for chapter in outline["chapters"]
            ],
        }

    @staticmethod
    def gemini_response(outline):
        response = MagicMock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.json.return_value = {
            "candidates": [{
                "content": {
                    "parts": [{"text": json_module.dumps(outline)}]
                }
            }]
        }
        return response

    def create_academic_course(self, quiz_pass_pct_required=0):
        return db.create_teacher_course(
            self.teacher_id,
            "Data Analytics",
            "Learn data analysis.",
            "academic",
            program_code="MCA",
            academic_year="2026-27",
            semester_or_year="Semester 1",
            learning_objectives="Analyze and explain data.",
            quiz_pass_pct_required=quiz_pass_pct_required,
        )

    def test_program_codes_and_student_profiles(self):
        self.assertEqual(
            [item["code"] for item in db.get_academic_programs()],
            ["MCA", "MBA", "BCA", "BBA", "BCom", "BA", "BSc"],
        )
        db.update_student_academic_profile(
            self.student_id, "current_college_student", "bcom", "2026-27", "Semester 1"
        )
        self.assertEqual(
            db.get_student_academic_profile(self.student_id)["program_code"], "BCom"
        )
        with self.assertRaises(ValueError):
            db.update_student_academic_profile(
                self.student_id, "current_college_student", "MCom", "2026-27", "Semester 1"
            )
        db.update_student_academic_profile(self.student_id, "external_learner")
        self.assertIsNone(db.get_student_academic_profile(self.student_id)["program_code"])

    def test_admin_session_and_program_permission_revocation(self):
        self.assertTrue(db.is_admin_session_valid(self.admin_session))
        invalid_session = dict(self.admin_session)
        invalid_session["signature"] = "0" * 64
        with self.assertRaises(PermissionError):
            db.set_teacher_program_permissions(
                invalid_session, self.teacher_id, ["MCA"]
            )
        self.assign_mca()
        course_id = self.create_academic_course()
        chapter_id = db.create_course_chapter(self.teacher_id, course_id, "Foundations")
        topic_id = db.create_course_topic(
            self.teacher_id, chapter_id, "Data lifecycle", notes="A lesson."
        )
        db.publish_teacher_course(self.teacher_id, course_id)

        db.set_teacher_program_permissions(
            self.admin_session, self.teacher_id, []
        )
        with self.assertRaises(PermissionError):
            db.update_course_topic(self.teacher_id, topic_id, "Unauthorized edit")
        conn = db.get_connection()
        row = conn.execute(
            "SELECT publication_status, is_active FROM courses WHERE id = ?",
            (course_id,),
        ).fetchone()
        conn.close()
        self.assertEqual(row, ("published", 1))

    def test_admin_course_access_is_explicit_and_revocable(self):
        legacy_course = db.get_all_courses()[0]["id"]
        self.assertNotIn(
            legacy_course,
            [item["id"] for item in db.get_teacher_courses(self.teacher_id)],
        )
        db.grant_teacher_course_access(
            self.admin_session, self.teacher_id, legacy_course
        )
        self.assertIn(
            legacy_course,
            [item["id"] for item in db.get_teacher_courses(self.teacher_id)],
        )
        self.assertEqual(db.get_course_outline(legacy_course, teacher_id=self.teacher_id), [])
        with self.assertRaises(PermissionError):
            db.get_course_outline(legacy_course, teacher_id=self.other_teacher_id)

        db.enroll_student_in_course(self.student_id, legacy_course)
        self.assertIn(
            self.student_id,
            [item["id"] for item in db.get_all_students_full_roster(self.teacher_id)],
        )
        assignment_id = db.create_assignment(
            self.teacher_id,
            legacy_course,
            "Legacy course work",
            "Complete the requested exercise.",
            "",
            "2026-12-01",
        )
        self.assertIn(
            assignment_id,
            [item["id"] for item in db.get_all_assignments(self.teacher_id)],
        )
        with self.assertRaises(PermissionError):
            db.create_assignment(
                self.other_teacher_id,
                legacy_course,
                "Unauthorized work",
                "This should be rejected.",
                "",
                "2026-12-01",
            )

        db.revoke_teacher_course_access(
            self.admin_session, self.teacher_id, legacy_course
        )
        self.assertNotIn(
            legacy_course,
            [item["id"] for item in db.get_teacher_courses(self.teacher_id)],
        )
        self.assertEqual(db.get_all_students_full_roster(self.teacher_id), [])
        with self.assertRaises(PermissionError):
            db.get_assignment_submissions(assignment_id, self.teacher_id)

    def test_admin_course_management_and_reporting(self):
        dashboard_before = db.get_admin_dashboard(self.admin_session)
        course_id = db.create_admin_course(
            self.admin_session,
            "Admin-managed Python",
            "A course created by the administrator.",
            "skill",
            category="Programming",
            skill_track="Python",
            modules=[{"id": 1, "title": "Python foundations"}],
        )
        self.assertIsNone(
            next(
                course["teacher_id"]
                for course in db.get_admin_courses(self.admin_session)
                if course["id"] == course_id
            )
        )
        db.update_admin_course(
            self.admin_session,
            course_id,
            "Admin-managed Python edited",
            "Updated course description.",
            "Programming",
            "Beginner",
            "Self-paced",
            modules=[{"id": 1, "title": "Updated foundations"}],
        )
        db.set_admin_course_publication(self.admin_session, course_id, True)
        db.grant_teacher_course_access(
            self.admin_session, self.other_teacher_id, course_id
        )
        self.assertIn(
            course_id,
            [item["id"] for item in db.get_teacher_courses(self.other_teacher_id)],
        )
        db.update_teacher_course(
            self.other_teacher_id,
            course_id,
            "Teacher-edited admin course",
            "Teacher has an explicit admin grant.",
            "skill",
            category="Programming",
            level="Beginner",
            duration="Self-paced",
            skill_track="Python",
        )
        self.assertEqual(
            db.get_course_outline(course_id, teacher_id=self.other_teacher_id), []
        )
        self.assertIn(
            (self.other_teacher_id, course_id),
            [
                (item["teacher_id"], item["course_id"])
                for item in db.get_admin_course_access(self.admin_session)
            ],
        )
        db.set_admin_course_publication(self.admin_session, course_id, False)
        db.set_admin_course_active(self.admin_session, course_id, False)
        db.delete_admin_course(self.admin_session, course_id)
        self.assertNotIn(
            (self.other_teacher_id, course_id),
            [
                (item["teacher_id"], item["course_id"])
                for item in db.get_admin_course_access(self.admin_session)
            ],
        )

        legacy_course = db.get_all_courses()[0]["id"]
        db.enroll_student_in_course(self.student_id, legacy_course)
        enrollments = db.get_admin_enrollments(self.admin_session, legacy_course)
        self.assertTrue(any(row["student_id"] == self.student_id for row in enrollments))
        self.assertEqual(
            db.get_admin_dashboard(self.admin_session)["courses"],
            dashboard_before["courses"],
        )
        self.assertGreaterEqual(
            db.get_admin_dashboard(self.admin_session)["students"], 1
        )

    def test_admin_authentication_uses_single_configured_account(self):
        self.assertIsNone(
            db.authenticate_admin("someone-else@example.test", "admin-password")
        )
        self.assertIsNone(
            db.authenticate_admin("admin@example.test", "wrong-password")
        )
        self.assertFalse(db.is_admin_session_valid({"email": "admin@example.test"}))
        self.assertTrue(db.get_admin_teachers(self.admin_session))
        session_state = {
            "admin_session": self.admin_session,
            "admin_last_activity": self.admin_session["issued_at"],
            "user": {"id": self.student_id},
        }
        db.logout_admin(session_state)
        self.assertNotIn("admin_session", session_state)
        self.assertNotIn("admin_last_activity", session_state)
        self.assertIn("user", session_state)

    def test_admin_authentication_accepts_non_ascii_email(self):
        configured_email = "adმინისტратор-管理者@example.test"
        os.environ["LEARNAI_ADMIN_EMAIL"] = configured_email

        admin_session = db.authenticate_admin(configured_email, "admin-password")

        self.assertIsNotNone(admin_session)
        self.assertEqual(admin_session["email"], configured_email.casefold())
        self.assertTrue(db.is_admin_session_valid(admin_session))

    def test_student_course_quiz_progress_and_certificate_criteria(self):
        self.assign_mca()
        course_id = self.create_academic_course(quiz_pass_pct_required=80)
        chapter_id = db.create_course_chapter(self.teacher_id, course_id, "Foundations")
        topic_id = db.create_course_topic(
            self.teacher_id,
            chapter_id,
            "Data lifecycle",
            description="An overview.",
            notes="Collection, cleaning, analysis, and communication.",
        )
        quiz_id = db.save_topic_quiz(
            self.teacher_id,
            topic_id,
            "Lifecycle quiz",
            [{
                "prompt": "Which step prepares raw data?",
                "options": [
                    {"id": "A", "text": "Cleaning"},
                    {"id": "B", "text": "Presentation"},
                ],
                "correct_answer": "A",
                "explanation": "Cleaning prepares raw data.",
            }],
            passing_pct=70,
        )
        db.publish_teacher_course(self.teacher_id, course_id)
        db.update_student_academic_profile(
            self.student_id, "current_college_student", "MCA", "2026-27", "Semester 1"
        )
        self.assertIn(
            course_id, [item["id"] for item in db.get_courses_for_student(self.student_id)]
        )
        db.enroll_student_in_course(self.student_id, course_id)

        questions = db.get_topic_quiz_for_student(self.student_id, quiz_id)["questions"]
        question_id = questions[0]["id"]
        with self.assertRaisesRegex(ValueError, "Answer every question"):
            db.submit_topic_quiz_attempt(self.student_id, quiz_id, {})
        # Quiz-gated topics cannot be completed manually — the quiz decides.
        with self.assertRaisesRegex(ValueError, "passing its quiz"):
            db.set_topic_completion(self.student_id, topic_id, True)
        failed = db.submit_topic_quiz_attempt(
            self.student_id, quiz_id, {str(question_id): "B"}
        )
        self.assertFalse(failed["passed"])
        self.assertFalse(failed["topic_completed"])
        conn = db.get_connection()
        self.assertIsNone(conn.execute(
            "SELECT id FROM certificates WHERE student_id = ? AND course_id = ?",
            (self.student_id, course_id),
        ).fetchone())
        conn.close()

        passed = db.submit_topic_quiz_attempt(
            self.student_id, quiz_id, {str(question_id): "A"}
        )
        self.assertTrue(passed["passed"])
        self.assertTrue(passed["topic_completed"])
        conn = db.get_connection()
        # Quiz-gated academic courses must also pass the published Final
        # Exam before a certificate is issued.
        self.assertIsNone(conn.execute(
            "SELECT id FROM certificates WHERE student_id = ? AND course_id = ?",
            (self.student_id, course_id),
        ).fetchone())
        progress_row = conn.execute(
            "SELECT COUNT(*), MAX(completed_at) FROM topic_progress "
            "WHERE student_id = ? AND topic_id = ?",
            (self.student_id, topic_id),
        ).fetchone()
        self.assertEqual(progress_row[0], 1)
        self.assertIsNotNone(progress_row[1])
        conn.close()
        # Retakes stay possible and never revoke a passed completion or
        # award duplicate XP.
        xp_before_repeat = db.get_student_by_id(self.student_id)["xp_points"]
        retake = db.submit_topic_quiz_attempt(
            self.student_id, quiz_id, {str(question_id): "A"}
        )
        self.assertTrue(retake["topic_completed"])
        self.assertEqual(
            db.get_student_by_id(self.student_id)["xp_points"], xp_before_repeat
        )

        # Certificate stays blocked until published 70-mark Final Exam is
        # approved with PASS AND teacher separately approves certificate.
        exam_questions = [
            {"qtype": "mcq", "prompt": f"Final mcq {i}", "marks": 2,
             "options": ["Alpha", "Beta", "Gamma", "Delta"],
             "answer_key": "A"}
            for i in range(35)
        ]
        paper_id = db.create_exam_paper_draft(
            self.teacher_id, course_id, "Final Exam", exam_questions)
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        exam_rows = db.get_exam_questions(paper_id, self.teacher_id)
        submission_id = db.submit_exam_attempt(
            self.student_id, paper_id, {q["id"]: "A" for q in exam_rows})
        detail = db.get_exam_submission_detail(
            submission_id, self.teacher_id)
        marks = {q["id"]: q["marks"] for q in detail["questions"]}
        db.approve_exam_submission(
            submission_id, self.teacher_id, marks, feedback="Passed.")
        self.assertIsNone(db.issue_course_certificate(self.student_id, course_id))
        cert = db.approve_certificate_for_course(self.teacher_id, self.student_id, course_id)
        self.assertTrue(cert and cert.get("certificate_code"))
        conn = db.get_connection()
        self.assertIsNotNone(conn.execute(
            "SELECT id FROM certificates WHERE student_id = ? AND course_id = ?",
            (self.student_id, course_id),
        ).fetchone())
        conn.close()

    def test_guardian_registration_requires_student_authorization(self):
        success, message, result = db.register_parent(
            "Learner Guardian",
            "guardian@example.test",
            "guardian-password",
            None,
        )
        self.assertFalse(success)
        self.assertIsNone(result)
        self.assertIn("Sign in as the student", message)

        success, message, result = db.register_parent(
            "Learner Guardian",
            "guardian@example.test",
            "guardian-password",
            self.student_id,
        )
        self.assertTrue(success, message)
        parent, linked_student = result
        self.assertEqual(linked_student["id"], self.student_id)
        self.assertEqual(parent["student_id"], self.student_id)
        self.assertEqual(
            db.authenticate_parent("guardian@example.test", "guardian-password")[0]["id"],
            parent["id"],
        )
        self.assertTrue(
            db.is_parent_authorized_for_student(parent["id"], self.student_id)
        )
        self.assertFalse(
            db.is_parent_authorized_for_student(parent["id"], self.admin_id)
        )
        self.assertEqual(
            db.authenticate_parent("student@example.test", "password-123"),
            (None, None),
        )

    def test_lesson_progress_and_xp_are_saved_once_per_completion(self):
        student_id = self.student_id
        if student_id is None:
            raise AssertionError("The test student should have a database ID.")
        self.assign_mca()
        course_id = db.create_teacher_course(
            self.teacher_id,
            "Progress test course",
            "Course for testing transactional lesson progress.",
            "academic",
            program_code="MCA",
            academic_year="2026-27",
            semester_or_year="Semester 1",
            learning_objectives="Practice transactional progress tracking.",
            modules=[
                {"id": 1, "title": "First lesson", "duration": "10 min"},
                {"id": 2, "title": "Second lesson", "duration": "10 min"},
            ],
        )
        if course_id is None:
            raise AssertionError("The test course should have a database ID.")
        chapter_id = db.create_course_chapter(
            self.teacher_id, course_id, "Progress tracking"
        )
        topic_id = db.create_course_topic(
            self.teacher_id, chapter_id, "Completion", notes="Track completion safely."
        )
        db.publish_teacher_course(self.teacher_id, course_id)
        db.update_student_academic_profile(
            self.student_id, "current_college_student", "MCA", "2026-27", "Semester 1"
        )
        db.enroll_student_in_course(self.student_id, course_id)

        conn = db.get_connection()
        outsider_id = conn.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Other Learner", "other-student@example.test", db.hash_password("password-123")),
        ).lastrowid
        if outsider_id is None:
            raise AssertionError("The outsider student should have a database ID.")
        conn.commit()
        conn.close()
        with self.assertRaises(PermissionError):
            db.get_lesson_resources(course_id, outsider_id)
        with self.assertRaises(PermissionError):
            db.update_module_completion(outsider_id, course_id, 1, True)

        starting_xp = db.get_student_by_id(student_id)["xp_points"]
        first = db.update_module_completion(student_id, course_id, 1, True)
        repeated = db.update_module_completion(student_id, course_id, 1, True)
        self.assertTrue(first["newly_completed"])
        self.assertFalse(repeated["newly_completed"])
        self.assertEqual(first["progress_pct"], 33)
        self.assertEqual(
            db.get_student_by_id(student_id)["xp_points"], starting_xp + 25
        )
        student_course = next(
            item
            for item in db.get_courses_for_student(student_id)
            if item["id"] == course_id
        )
        self.assertEqual(student_course["progress_pct"], 33)
        self.assertEqual(student_course["completed_modules"], [1])
        admin_enrollment = next(
            item
            for item in db.get_admin_enrollments(self.admin_session, course_id)
            if item["student_id"] == student_id
        )
        self.assertEqual(admin_enrollment["progress_pct"], 33)
        self.assertEqual(admin_enrollment["completed_modules"], [1])
        db.update_module_completion(student_id, course_id, 1, False)
        recompleted = db.update_module_completion(student_id, course_id, 1, True)
        self.assertTrue(recompleted["newly_completed"])
        self.assertEqual(recompleted["progress_pct"], 33)
        self.assertEqual(
            db.get_student_by_id(student_id)["xp_points"], starting_xp + 25
        )
        self.assertEqual(
            next(
                item["completed_modules"]
                for item in db.get_student_enrollments(student_id)
                if item["id"] == course_id
            ),
            [1],
        )
        self.assertEqual(
            db.set_topic_completion(student_id, topic_id, True),
            67,
        )
        final_completion = db.update_module_completion(student_id, course_id, 2, True)
        self.assertEqual(final_completion["progress_pct"], 100)
        exam_questions = [
            {"qtype": "mcq", "prompt": f"Final mcq {i}", "marks": 2,
             "options": ["Alpha", "Beta", "Gamma", "Delta"], "answer_key": "A"}
            for i in range(35)
        ]
        paper_id = db.create_exam_paper_draft(
            self.teacher_id, course_id, "Final Exam", exam_questions)
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        paper = db.get_published_exam_for_student(student_id, course_id)
        answers = {}
        for question in paper["questions"]:
            answers[question["id"]] = (
                "Alpha" if question["qtype"] == "mcq"
                else "Complete answer")
        submission_id = db.submit_exam_attempt(
            student_id, paper_id, answers)
        detail = db.get_exam_submission_detail(
            submission_id, self.teacher_id)
        db.approve_exam_submission(
            submission_id,
            self.teacher_id,
            {q["id"]: q["marks"] for q in detail["questions"]},
            feedback="Passed.",
        )
        # Separate teacher certificate approval required before issuance.
        self.assertIsNone(db.issue_course_certificate(student_id, course_id))
        cert = db.approve_certificate_for_course(self.teacher_id, student_id, course_id)
        self.assertTrue(cert and cert.get("certificate_code"))
        with self.assertRaises(PermissionError):
            db.update_module_completion(student_id, course_id + 100, 1, True)
        db.unpublish_teacher_course(self.teacher_id, course_id)
        enrollment = next(
            item
            for item in db.get_student_enrollments(student_id)
            if item["id"] == course_id
        )
        self.assertEqual(enrollment["publication_status"], "draft")
        with self.assertRaises(PermissionError):
            db.get_lesson_resources(course_id, student_id)
        with self.assertRaises(PermissionError):
            db.get_course_outline(course_id, student_id=student_id)

    def test_admin_course_content_management_preserves_quiz_attempt_history(self):
        course_id = db.create_admin_course(
            self.admin_session,
            "Admin content course",
            "Course used for admin content management tests.",
            "skill",
            category="Programming",
            skill_track="Python",
            modules=[],
        )
        with self.assertRaises(PermissionError):
            db.get_admin_course_outline({"invalid": True}, course_id)
        with self.assertRaises(PermissionError):
            db.create_admin_course_chapter({"invalid": True}, course_id, "Unauthorized")

        chapter_id = db.create_admin_course_chapter(
            self.admin_session, course_id, "Foundations", "Chapter description"
        )
        db.update_admin_course_chapter(
            self.admin_session,
            chapter_id,
            "Foundations updated",
            "Edited description",
        )
        topic_id = db.create_admin_course_topic(
            self.admin_session,
            chapter_id,
            "First topic",
            notes="Topic notes",
        )
        db.update_admin_course_topic(
            self.admin_session,
            topic_id,
            "First topic updated",
            notes="Updated topic notes",
        )
        resource_id = db.save_admin_topic_resource(
            self.admin_session,
            topic_id,
            "reading",
            "Reading notes",
            original_filename="notes.txt",
            mime_type="text/plain",
            content=b"Study material",
        )
        db.update_admin_topic_resource(
            self.admin_session, resource_id, "Updated reading title"
        )
        with self.assertRaises(PermissionError):
            db.update_admin_topic_resource(
                {"invalid": True}, resource_id, "Unauthorized edit"
            )
        with self.assertRaises(ValueError):
            db.save_admin_topic_quiz(
                self.admin_session, topic_id, "Malformed", [None]
            )
        quiz_question = {
            "prompt": "Choose the correct option.",
            "options": [
                {"id": "A", "text": "Correct"},
                {"id": "B", "text": "Incorrect"},
            ],
            "correct_answer": "A",
            "explanation": "A is correct.",
            "marks": 1,
        }
        quiz_id = db.save_admin_topic_quiz(
            self.admin_session,
            topic_id,
            "Knowledge check",
            [quiz_question],
        )
        db.set_admin_course_publication(self.admin_session, course_id, True)
        db.enroll_student_in_course(self.student_id, course_id)
        quiz = db.get_topic_quiz_for_student(self.student_id, quiz_id)
        db.submit_topic_quiz_attempt(
            self.student_id,
            quiz_id,
            {str(quiz["questions"][0]["id"]): "A"},
        )
        question_id_before_metadata_update = quiz["questions"][0]["id"]
        db.save_admin_topic_quiz(
            self.admin_session,
            topic_id,
            "Knowledge check updated",
            [quiz_question],
            passing_pct=80,
        )
        updated_quiz = db.get_admin_course_outline(
            self.admin_session, course_id
        )[0]["topics"][0]["quiz"]
        self.assertEqual(updated_quiz["title"], "Knowledge check updated")
        self.assertEqual(
            updated_quiz["questions"][0]["id"],
            question_id_before_metadata_update,
        )
        with self.assertRaisesRegex(ValueError, "student attempts"):
            db.save_admin_topic_quiz(
                self.admin_session,
                topic_id,
                "Revised quiz",
                [{
                    "prompt": "Replacement question.",
                    "options": [
                        {"id": "A", "text": "Yes"},
                        {"id": "B", "text": "No"},
                    ],
                    "correct_answer": "A",
                }],
            )
        outline = db.get_admin_course_outline(self.admin_session, course_id)
        self.assertEqual(outline[0]["topics"][0]["resources"][0]["title"], "Updated reading title")
        self.assertEqual(
            outline[0]["topics"][0]["resources"][0]["content_text"], "Study material"
        )
        db.update_admin_topic_resource(
            self.admin_session,
            resource_id,
            "Updated reading title",
            content=b"Revised reading material",
        )
        self.assertEqual(
            db.get_admin_course_outline(self.admin_session, course_id)[0]["topics"][0]
            ["resources"][0]["content_text"],
            "Revised reading material",
        )
        self.assertEqual(outline[0]["topics"][0]["quiz"]["attempt_count"], 1)
        self.assertEqual(outline[0]["topics"][0]["quiz"]["id"], quiz_id)
        with self.assertRaises(PermissionError):
            db.set_admin_topic_quiz_active({"invalid": True}, topic_id, False)
        db.set_admin_topic_quiz_active(self.admin_session, topic_id, False)
        db.archive_admin_course_topic(self.admin_session, topic_id)
        self.assertFalse(
            db.get_admin_course_outline(self.admin_session, course_id)[0]["topics"][0]["is_active"]
        )
        db.set_admin_course_topic_active(self.admin_session, topic_id, True)
        db.archive_admin_course_chapter(self.admin_session, chapter_id)
        with self.assertRaisesRegex(ValueError, "parent chapter"):
            db.set_admin_course_topic_active(self.admin_session, topic_id, True)
        db.set_admin_course_chapter_active(self.admin_session, chapter_id, True)
        db.set_admin_course_topic_active(self.admin_session, topic_id, True)
        self.assertTrue(
            db.get_admin_course_outline(self.admin_session, course_id)[0]["topics"][0]["is_active"]
        )
        db.delete_admin_topic_resource(self.admin_session, resource_id)
        with self.assertRaises(PermissionError):
            db.delete_admin_topic_resource({"invalid": True}, resource_id)

    def test_admin_submission_and_certificate_reporting_is_authorized(self):
        legacy_course_id = db.get_all_courses()[0]["id"]
        legacy_resources = db.get_admin_legacy_lesson_resources(
            self.admin_session, legacy_course_id
        )
        self.assertTrue(legacy_resources)
        first_resource = legacy_resources[0]
        db.update_admin_legacy_lesson_resource(
            self.admin_session,
            legacy_course_id,
            first_resource["module_id"],
            "Admin-managed objectives",
            "Admin-managed lesson notes.",
            "Course video",
            "https://example.test/lesson",
            "Example",
            False,
        )
        updated_resource = db.get_admin_legacy_lesson_resources(
            self.admin_session, legacy_course_id
        )[0]
        self.assertEqual(updated_resource["notes"], "Admin-managed lesson notes.")
        with self.assertRaises(PermissionError):
            db.update_admin_legacy_lesson_resource(
                {"invalid": True},
                legacy_course_id,
                first_resource["module_id"],
                "Objectives",
                "Notes",
                "Video",
                "https://example.test",
                "Example",
                False,
            )
        with self.assertRaises(ValueError):
            db.update_admin_legacy_lesson_resource(
                self.admin_session,
                legacy_course_id,
                999999,
                "Objectives",
                "Notes",
                "Video",
                "https://example.test",
                "Example",
                False,
            )

        db.grant_teacher_course_access(
            self.admin_session, self.teacher_id, legacy_course_id
        )
        db.enroll_student_in_course(self.student_id, legacy_course_id)
        assignment_id = db.create_assignment(
            self.teacher_id,
            legacy_course_id,
            "Review assignment",
            "Submit your work.",
            "",
            "2026-12-01",
        )
        db.submit_student_assignment(assignment_id, self.student_id, "Student response")
        submission_rows = db.get_admin_assignment_submissions(
            self.admin_session, assignment_id
        )
        self.assertEqual(len(submission_rows), 1)
        self.assertEqual(submission_rows[0]["submission_text"], "Student response")

        conn = db.get_connection()
        conn.execute(
            "UPDATE enrollments SET progress_pct = 100 WHERE student_id = ? AND course_id = ?",
            (self.student_id, legacy_course_id),
        )
        conn.commit()
        conn.close()
        # Legacy course without teacher-approved final exam must not issue certificate.
        self.assertIsNone(db.issue_course_certificate(self.student_id, legacy_course_id))
        certificates = db.get_admin_certificates(self.admin_session)
        self.assertFalse(
            any(item["student_id"] == self.student_id
                and item["course_id"] == legacy_course_id
                for item in certificates)
        )
        with self.assertRaises(PermissionError):
            db.get_admin_assignment_submissions({"invalid": True}, assignment_id)
        with self.assertRaises(PermissionError):
            db.get_admin_certificates({"invalid": True})

    def test_gemini_handles_malformed_empty_quota_and_network_responses(self):
        success = MagicMock(status_code=200)
        success.json.return_value = {
            "candidates": [{
                "content": {"parts": [
                    {"text": "  A grounded answer.  "},
                    {"text": "hidden thought", "thought": True},
                ]}
            }]
        }
        with (
            patch("utils.ai_provider.requests.post", return_value=success),
            patch("utils.ai_provider.logger.warning") as warning,
        ):
            answer, error = call_gemini("test-key-not-real", "System", [{"role": "user"}])
        self.assertEqual(answer, "A grounded answer.")
        self.assertIsNone(error)
        self.assertNotIn("test-key-not-real", repr(warning.call_args_list))

        malformed = MagicMock(status_code=200)
        malformed.json.return_value = {"candidates": [{"content": {"parts": "bad"}}]}
        quota = MagicMock(status_code=429)
        quota.json.return_value = {"error": {"message": "quota"}}
        with patch(
            "utils.ai_provider.requests.post",
            side_effect=[quota, malformed, malformed],
        ):
            answer, error = call_gemini("test-key-not-real", "System", [])
        self.assertIsNone(answer)
        self.assertEqual(error, "quota")

        quota = MagicMock(status_code=429)
        quota.json.return_value = {"error": {"message": "quota"}}
        with patch(
            "utils.ai_provider.requests.post",
            side_effect=[quota, success],
        ):
            answer, error = call_gemini("test-key-not-real", "System", [])
        self.assertEqual(answer, "A grounded answer.")
        self.assertIsNone(error)

        empty = MagicMock(status_code=200)
        empty.json.return_value = {"candidates": []}
        with patch("utils.ai_provider.requests.post", return_value=empty):
            answer, error = call_gemini("test-key-not-real", "System", [])
        self.assertIsNone(answer)
        self.assertEqual(error, "empty")

        invalid_key = MagicMock(status_code=400)
        invalid_key.json.return_value = {"error": {"message": "invalid API key"}}
        with (
            patch("utils.ai_provider.requests.post", return_value=invalid_key),
            self.assertLogs("utils.ai_provider", level="WARNING") as captured,
        ):
            answer, error = call_gemini("test-key-not-real", "System", [])
        self.assertIsNone(answer)
        self.assertEqual(error, "provider")
        self.assertNotIn("test-key-not-real", "\n".join(captured.output))

        import requests
        with patch(
            "utils.ai_provider.requests.post",
            side_effect=requests.ConnectionError("network unavailable"),
        ):
            answer, error = call_gemini("test-key-not-real", "System", [])
        self.assertIsNone(answer)
        self.assertEqual(error, "network")

    def test_parent_notifications_only_use_linked_guardians_and_handle_smtp(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO parents (student_id, parent_name, parent_email, password) "
            "VALUES (?, ?, ?, ?)",
            (
                self.student_id,
                "Linked Guardian",
                "guardian@example.test",
                db.hash_password("guardian-password"),
            ),
        )
        other_student_id = conn.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Other Learner", "other-learner@example.test", db.hash_password("password-123")),
        ).lastrowid
        conn.execute(
            "INSERT INTO parents (student_id, parent_name, parent_email, password) "
            "VALUES (?, ?, ?, ?)",
            (
                other_student_id,
                "Other Guardian",
                "other-guardian@example.test",
                db.hash_password("guardian-password"),
            ),
        )
        conn.commit()
        conn.close()

        sender = MagicMock(return_value=(True, "sent"))
        result = send_to_linked_parents(
            self.student_id,
            sender,
            student_name="Learner",
            quiz_name="Python",
            score=8,
            total=10,
            percentage=80.0,
        )
        self.assertEqual(result, {"linked": True, "sent": 1, "failed": 0})
        self.assertEqual(
            sender.call_args.kwargs["receiver_email"], "guardian@example.test"
        )
        self.assertNotIn(
            "other-guardian@example.test",
            [call.kwargs["receiver_email"] for call in sender.call_args_list],
        )

        failed_sender = MagicMock(return_value=(False, "SMTP failed"))
        failure = send_to_linked_parents(
            self.student_id,
            failed_sender,
            student_name="Learner",
            course_name="Python",
            lesson_title="Basics",
            progress_pct=20,
            completed_at="2026-11-04",
        )
        self.assertEqual(failure, {"linked": True, "sent": 0, "failed": 1})

        smtp_server = MagicMock()
        smtp_context = MagicMock()
        smtp_context.__enter__.return_value = smtp_server
        smtp_server.sendmail.return_value = {}
        with (
            patch("utils.email_otp.get_config_value", side_effect=lambda key: {
                "SMTP_EMAIL": "sender@example.test",
                "SMTP_APP_PASSWORD": "mocked-secret",
            }.get(key, "")),
            patch("utils.email_otp.smtplib.SMTP", return_value=smtp_context) as smtp,
        ):
            sent, status = send_quiz_progress_email(
                "guardian@example.test", "Learner", "Python", 8, 10, 80.0
            )
        self.assertTrue(sent, status)
        smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=6)
        self.assertEqual(
            smtp_server.sendmail.call_args.args[1], "guardian@example.test"
        )

        smtp_server.sendmail.return_value = {
            "guardian@example.test": (550, b"mailbox unavailable")
        }
        with (
            patch("utils.email_otp.get_config_value", side_effect=lambda key: {
                "SMTP_EMAIL": "sender@example.test",
                "SMTP_APP_PASSWORD": "mocked-secret",
            }.get(key, "")),
            patch("utils.email_otp.smtplib.SMTP", return_value=smtp_context),
        ):
            sent, status = send_quiz_progress_email(
                "guardian@example.test", "Learner", "Python", 8, 10, 80.0
            )
        self.assertFalse(sent)
        self.assertIn("recipient was rejected", status)

        smtp_server.starttls.side_effect = OSError("mocked transport failure")
        with (
            patch("utils.email_otp.get_config_value", side_effect=lambda key: {
                "SMTP_EMAIL": "sender@example.test",
                "SMTP_APP_PASSWORD": "mocked-secret",
            }.get(key, "")),
            patch("utils.email_otp.smtplib.SMTP", return_value=smtp_context),
        ):
            sent, status = send_lesson_completion_email(
                "guardian@example.test",
                "Learner",
                "Python",
                "Basics",
                20,
                "2026-11-04",
            )
        self.assertFalse(sent)
        self.assertIn("failed", status.lower())

        smtp_server.starttls.side_effect = None
        smtp_server.login.side_effect = smtplib.SMTPAuthenticationError(
            535, b"mocked authentication rejection"
        )
        with (
            patch("utils.email_otp.get_config_value", side_effect=lambda key: {
                "SMTP_EMAIL": "sender@example.test",
                "SMTP_APP_PASSWORD": "mocked-secret",
            }.get(key, "")),
            patch("utils.email_otp.smtplib.SMTP", return_value=smtp_context),
        ):
            sent, status = send_lesson_completion_email(
                "guardian@example.test",
                "Learner",
                "Python",
                "Basics",
                20,
                "2026-11-04",
            )
        self.assertFalse(sent)
        self.assertIn("failed", status.lower())

    def test_teacher_assignment_access_is_scoped(self):
        self.assign_mca()
        course_id = self.create_academic_course()
        chapter_id = db.create_course_chapter(self.teacher_id, course_id, "Foundations")
        topic_id = db.create_course_topic(
            self.teacher_id, chapter_id, "Data lifecycle", notes="A lesson."
        )
        db.publish_teacher_course(self.teacher_id, course_id)
        db.update_student_academic_profile(
            self.student_id, "current_college_student", "MCA", "2026-27", "Semester 1"
        )
        db.enroll_student_in_course(self.student_id, course_id)
        assignment_id = db.create_assignment(
            self.teacher_id,
            course_id,
            "Analyze data",
            "Analyze the supplied dataset.",
            "",
            "2026-12-01",
            100,
            topic_id,
        )
        db.submit_student_assignment(assignment_id, self.student_id, "Analysis")
        submissions = db.get_assignment_submissions(assignment_id, self.teacher_id)
        self.assertEqual(len(submissions), 1)
        with self.assertRaises(PermissionError):
            db.get_assignment_submissions(assignment_id, self.other_teacher_id)
        db.grade_student_submission(
            submissions[0]["id"], self.teacher_id, 50, "Good work."
        )
        with self.assertRaises(PermissionError):
            db.grade_student_submission(
                submissions[0]["id"], self.other_teacher_id, 50, "Tampering."
            )

    def test_assignment_extended_fields_roundtrip_and_derivation(self):
        self.assign_mca()
        course_id = self.create_academic_course()
        chapter_id = db.create_course_chapter(self.teacher_id, course_id, "Foundations")
        topic_id = db.create_course_topic(
            self.teacher_id, chapter_id, "Data lifecycle", notes="A lesson."
        )
        db.publish_teacher_course(self.teacher_id, course_id)
        db.update_student_academic_profile(
            self.student_id, "current_college_student", "MCA", "2026-27", "Semester 1"
        )
        db.enroll_student_in_course(self.student_id, course_id)
        assignment_id = db.create_assignment(
            self.teacher_id,
            course_id,
            "Extended fields assignment",
            "Brief description for students.",
            "starter = 1",
            "2026-12-01",
            100,
            topic_id,
            problem_statement="Full problem statement text.",
            detailed_instructions="Step 1 then step 2.",
            requirements="Python 3.10+ and numpy",
            input_dataset="X = [1, 2, 3]",
            expected_output="Total = 6",
            programming_language="Python",
            max_marks=80,
        )
        item = next(
            row
            for row in db.get_assignments_with_submission_status(self.student_id)
            if row["id"] == assignment_id
        )
        self.assertEqual(item["problem_statement"], "Full problem statement text.")
        self.assertEqual(item["detailed_instructions"], "Step 1 then step 2.")
        self.assertEqual(item["requirements"], "Python 3.10+ and numpy")
        self.assertEqual(item["input_dataset"], "X = [1, 2, 3]")
        self.assertEqual(item["expected_output"], "Total = 6")
        self.assertEqual(item["programming_language"], "Python")
        self.assertEqual(item["max_marks"], 80)
        self.assertEqual(item["subject_course"], "Data Analytics")
        self.assertEqual(item["chapter_topic"], "Data lifecycle")
        self.assertEqual(item["teacher_name"], "Course Teacher")
        self.assertEqual(item["status"], "Pending Submission")

    def test_assignment_legacy_schema_migration_preserves_rows(self):
        legacy_dir = tempfile.TemporaryDirectory(prefix="learnai-legacy-migration-")
        self.addCleanup(legacy_dir.cleanup)
        legacy_path = str(Path(legacy_dir.name) / "legacy.db")
        raw = sqlite3.connect(legacy_path)
        raw.execute("""
            CREATE TABLE assignments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                teacher_id INTEGER NOT NULL,
                course_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                starter_code TEXT DEFAULT '',
                due_date TEXT NOT NULL,
                max_xp INTEGER DEFAULT 100,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                topic_id INTEGER
            )
        """)
        raw.execute("""
            CREATE TABLE submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                assignment_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                submission_text TEXT NOT NULL,
                status TEXT DEFAULT 'Submitted',
                score_xp INTEGER DEFAULT 0,
                teacher_feedback TEXT DEFAULT '',
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                graded_at TIMESTAMP,
                UNIQUE(assignment_id, student_id)
            )
        """)
        raw.execute(
            "INSERT INTO assignments (teacher_id, course_id, title, description, "
            "due_date) VALUES (1, 1, 'Legacy work', 'Old description', '2026-01-01')"
        )
        raw.execute(
            "INSERT INTO submissions (assignment_id, student_id, submission_text, "
            "status, score_xp, teacher_feedback) VALUES (1, 1, 'legacy answer', "
            "'Graded', 40, 'Keep this feedback')"
        )
        raw.commit()
        raw.close()

        original_db_path = db.DB_PATH
        db.DB_PATH = legacy_path
        try:
            db.create_tables()
            db.create_tables()
            conn = sqlite3.connect(legacy_path)
            assignment_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(assignments)")
            }
            submission_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(submissions)")
            }
            self.assertIn("subject_course", assignment_cols)
            self.assertIn("problem_statement", assignment_cols)
            self.assertIn("expected_output", assignment_cols)
            self.assertIn("created_at", assignment_cols)
            self.assertIn("submission_status", submission_cols)
            self.assertNotIn("status", submission_cols)
            self.assertIn("is_late", submission_cols)
            assignment_row = conn.execute(
                "SELECT title, created_at FROM assignments WHERE id = 1"
            ).fetchone()
            self.assertEqual(assignment_row[0], "Legacy work")
            self.assertIsNotNone(assignment_row[1])
            submission_row = conn.execute(
                "SELECT submission_text, submission_status, score_xp, "
                "teacher_feedback FROM submissions WHERE id = 1"
            ).fetchone()
            self.assertEqual(
                submission_row, ("legacy answer", "Graded", 40, "Keep this feedback")
            )
            conn.close()
        finally:
            db.DB_PATH = original_db_path

    def test_managed_courses_and_course_outline_remain_owner_scoped(self):
        self.assertEqual(db.get_teacher_courses(self.teacher_id), [])
        teacher_course = db.create_teacher_course(
            self.teacher_id,
            "Teacher One Course",
            "Owned by teacher one.",
            "skill",
            skill_track="Python",
        )
        other_course = db.create_teacher_course(
            self.other_teacher_id,
            "Teacher Two Course",
            "Owned by teacher two.",
            "skill",
            skill_track="Java",
        )
        self.assertEqual(
            [course["id"] for course in db.get_teacher_courses(self.teacher_id)],
            [teacher_course],
        )
        with self.assertRaises(PermissionError):
            db.get_course_outline(other_course, teacher_id=self.teacher_id)
        legacy_course = db.get_all_courses()[0]["id"]
        with self.assertRaises(PermissionError):
            db.get_course_outline(legacy_course, teacher_id=self.teacher_id)

    def test_empty_teacher_portal_queries_return_empty_collections(self):
        self.assertEqual(db.get_teacher_courses(self.teacher_id), [])
        self.assertEqual(db.get_all_assignments(self.teacher_id), [])
        self.assertEqual(db.get_all_students_full_roster(self.teacher_id), [])
        self.assertEqual(db.get_teacher_course_progress(self.teacher_id), [])
        self.assertEqual(db.get_teacher_leaderboard(self.teacher_id), [])
        self.assertEqual(db.get_teacher_program_permissions(self.teacher_id), [])
        self.assertTrue(db.get_teacher_accounts())

    def test_course_generation_retries_http_503_with_exponential_backoff(self):
        unavailable = MagicMock()
        unavailable.status_code = 503
        unavailable.raise_for_status.side_effect = requests.HTTPError(
            "service unavailable", response=MagicMock(status_code=503)
        )
        successful = self.gemini_response(self.valid_generated_course())
        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config_with({
                    "LEARNAI_GEMINI_MAX_RETRIES": 2,
                    "LEARNAI_GEMINI_BACKOFF_SECONDS": 0.25,
                    "LEARNAI_GEMINI_READ_TIMEOUT": 60,
                }),
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=[unavailable, unavailable, successful, successful],
            ) as post,
            patch("utils.course_generation.time.sleep") as sleep,
        ):
            outline = generate_course_outline(
                "skill", None, "Python", "Python Retry Course", None, None,
                "Python course", "Beginner", "Self-paced", "Python basics",
            )

        self.assertEqual(len(outline["chapters"]), 1)
        self.assertEqual(post.call_count, 4)
        self.assertEqual(
            [call.args[0] for call in sleep.call_args_list],
            [0.25, 0.5],
        )
        self.assertTrue(all(call.kwargs["timeout"] == (5, 60) for call in post.call_args_list))

    def test_course_generation_retries_read_timeout_with_configured_timeout(self):
        successful = self.gemini_response(
            self.valid_generated_course("Machine Learning")
        )
        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config_with({
                    "LEARNAI_GEMINI_MAX_RETRIES": 1,
                    "LEARNAI_GEMINI_BACKOFF_SECONDS": 0,
                    "LEARNAI_GEMINI_READ_TIMEOUT": 60,
                }),
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=[
                    requests.ReadTimeout("slow response"),
                    successful,
                    successful,
                ],
            ) as post,
            patch("utils.course_generation.time.sleep") as sleep,
        ):
            outline = generate_course_outline(
                "skill", None, "Machine Learning", "ML Timeout Course", None, None,
                "Machine learning course", "Beginner", "Self-paced", "ML basics",
            )

        self.assertEqual(outline["chapters"][0]["title"], "Machine Learning foundations")
        self.assertEqual(post.call_count, 3)
        self.assertTrue(all(call.kwargs["timeout"] == (5, 60) for call in post.call_args_list))
        sleep.assert_called_once_with(0)

    def test_course_generation_repairs_only_chapter_with_incomplete_quiz(self):
        incomplete = self.valid_generated_course("Deep Learning", quiz_count=4)
        complete_chapter = self.valid_generated_course("Deep Learning")["chapters"][0]
        incomplete["chapters"][0]["title"] = "Deep Learning foundations"
        untouched_chapter = json_module.loads(json_module.dumps(complete_chapter))
        untouched_chapter["title"] = "Deep Learning applications"
        incomplete["chapters"].append(untouched_chapter)
        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config_with({
                    "LEARNAI_GEMINI_MAX_RETRIES": 0,
                }),
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=[
                    self.gemini_response(self.generated_course_plan(incomplete)),
                    self.gemini_response(incomplete),
                    self.gemini_response({
                        "topic_repairs": [{
                            "topic_index": 1,
                            "topic": complete_chapter["topics"][1],
                        }]
                    }),
                ],
            ) as post,
        ):
            outline = generate_course_outline(
                "skill", None, "Deep Learning", "DL Course", None, None,
                "Deep learning course", "Beginner", "Self-paced", "DL basics",
            )

        self.assertEqual(len(outline["chapters"]), 2)
        self.assertEqual(
            outline["chapters"][1]["title"], "Deep Learning applications"
        )
        self.assertEqual(
            outline["chapters"][1]["topics"],
            untouched_chapter["topics"],
        )
        repair_prompt = post.call_args_list[2].kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("Repair only the listed topics", repair_prompt)
        self.assertIn("at least 5 valid four-option MCQs", repair_prompt)
        self.assertNotIn(
            "Plan a detailed, subject-specific course",
            repair_prompt,
        )
        self.assertEqual(post.call_count, 3)

    def test_course_generation_falls_back_to_next_configured_model(self):
        successful = self.gemini_response(
            self.valid_generated_course("Generative AI")
        )
        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config_with({
                    "LEARNAI_GEMINI_MAX_RETRIES": 0,
                }),
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=[
                    requests.ReadTimeout("first model timed out"),
                    successful,
                    successful,
                ],
            ) as post,
        ):
            outline = generate_course_outline(
                "skill", None, "Generative AI", "GenAI Course", None, None,
                "Generative AI course", "Beginner", "Self-paced", "GenAI basics",
            )

        requested_models = [
            call.args[0].split("/models/")[1].split(":")[0]
            for call in post.call_args_list
        ]
        self.assertEqual(
            requested_models,
            [
                _COURSE_GENERATION_MODELS[0],
                _COURSE_GENERATION_MODELS[1],
                _COURSE_GENERATION_MODELS[1],
            ],
        )
        self.assertEqual(outline["chapters"][0]["title"], "Generative AI foundations")

    def test_course_generation_reports_failure_without_accepting_incomplete_course(self):
        incomplete_course = self.valid_generated_course("Python", quiz_count=4)
        plan = self.gemini_response(self.generated_course_plan(incomplete_course))
        incomplete_batch = self.gemini_response(incomplete_course)
        invalid_repair = self.gemini_response({"topic_repairs": []})

        def generation_response(url, json, headers, timeout):
            self.assertIn("generateContent", url)
            self.assertEqual(headers["x-goog-api-key"], "test-api-key")
            self.assertEqual(timeout, (5, 25))
            prompt = json["contents"][0]["parts"][0]["text"]
            if "Plan a detailed" in prompt:
                return plan
            if "Generate detailed learning material" in prompt:
                return incomplete_batch
            return invalid_repair

        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config_with({
                    "LEARNAI_GEMINI_MAX_RETRIES": 0,
                }),
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=generation_response,
            ) as post,
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "could not be repaired without regenerating valid chapters",
            ) as failure:
                generate_course_outline(
                    "skill", None, "Python", "Incomplete Course", None, None,
                    "Python course", "Beginner", "Self-paced", "Python basics",
                )

        message = str(failure.exception)
        self.assertTrue(all(model in message for model in _COURSE_GENERATION_MODELS))
        self.assertGreater(post.call_count, 3)

    def test_course_generation_batches_chapters_concurrently_with_progress(self):
        complete = self.valid_generated_course("Generative AI")
        base_chapter = complete["chapters"][0]
        complete["chapters"] = []
        for number in range(4):
            chapter = json_module.loads(json_module.dumps(base_chapter))
            chapter["title"] = f"Generative AI chapter {number + 1}"
            for topic_number, topic in enumerate(chapter["topics"], start=1):
                topic["title"] = f"Chapter {number + 1} topic {topic_number}"
            complete["chapters"].append(chapter)

        plan = self.generated_course_plan(complete)
        batch_barrier = threading.Barrier(2)
        progress_updates = []

        def mocked_post(url, json, headers, timeout):
            self.assertIn("generateContent", url)
            self.assertEqual(headers["x-goog-api-key"], "test-api-key")
            self.assertEqual(timeout, (5, 25))
            prompt = json["contents"][0]["parts"][0]["text"]
            if "Plan a detailed" in prompt:
                return self.gemini_response(plan)
            batch_barrier.wait(timeout=2)
            planned_json = prompt.split("Planned chapters:\n", 1)[1].split(
                "\nInclude final_project:", 1
            )[0]
            planned = json_module.loads(planned_json)
            chapter_titles = {chapter["title"] for chapter in planned}
            result = {
                "chapters": [
                    chapter for chapter in complete["chapters"]
                    if chapter["title"] in chapter_titles
                ]
            }
            if "Include final_project: true" in prompt:
                result["final_project"] = complete["final_project"]
            return self.gemini_response(result)

        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config,
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=mocked_post,
            ) as post,
        ):
            start_time = time.perf_counter()
            outline = generate_course_outline(
                "skill", None, "Generative AI", "Concurrent GenAI", None, None,
                "Concurrent generation test", "Beginner", "Self-paced",
                "Generative AI fundamentals",
                progress_callback=lambda message, completed, total: (
                    progress_updates.append((message, completed, total))
                ),
            )
            elapsed = time.perf_counter() - start_time

        self.assertEqual(len(outline["chapters"]), 4)
        self.assertEqual(post.call_count, 3)
        self.assertLess(elapsed, 2)
        progress_messages = [message for message, _, _ in progress_updates]
        self.assertIn("Generated chapters 1-2", progress_messages)
        self.assertIn("Generated chapters 3-4", progress_messages)
        self.assertIn("Validating complete course", progress_messages)

    def test_batch_fallback_retries_only_the_failed_batch(self):
        complete = self.valid_generated_course("Machine Learning")
        base_chapter = complete["chapters"][0]
        complete["chapters"] = []
        for number in range(4):
            chapter = json_module.loads(json_module.dumps(base_chapter))
            chapter["title"] = f"ML chapter {number + 1}"
            complete["chapters"].append(chapter)
        plan = self.generated_course_plan(complete)
        batch_models = []

        def mocked_post(url, json, headers, timeout):
            self.assertIn("generateContent", url)
            self.assertEqual(headers["x-goog-api-key"], "test-api-key")
            self.assertEqual(timeout, (5, 25))
            model_name = url.split("/models/")[1].split(":")[0]
            prompt = json["contents"][0]["parts"][0]["text"]
            if "Plan a detailed" in prompt:
                return self.gemini_response(plan)
            planned_json = prompt.split("Planned chapters:\n", 1)[1].split(
                "\nInclude final_project:", 1
            )[0]
            planned = json_module.loads(planned_json)
            titles = {chapter["title"] for chapter in planned}
            batch_models.append((model_name, titles))
            if "ML chapter 3" in titles and model_name == _COURSE_GENERATION_MODELS[0]:
                raise requests.ReadTimeout("chapter batch timed out")
            result = {
                "chapters": [
                    chapter for chapter in complete["chapters"]
                    if chapter["title"] in titles
                ]
            }
            if "Include final_project: true" in prompt:
                result["final_project"] = complete["final_project"]
            return self.gemini_response(result)

        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config,
            ),
            patch(
                "utils.course_generation.requests.post",
                side_effect=mocked_post,
            ) as post,
        ):
            outline = generate_course_outline(
                "skill", None, "Machine Learning", "ML Batch Fallback", None, None,
                "ML batch fallback test", "Beginner", "Self-paced",
                "Machine learning foundations",
            )

        self.assertEqual(len(outline["chapters"]), 4)
        self.assertEqual(post.call_count, 4)
        failed_batch_models = [
            model for model, titles in batch_models if "ML chapter 3" in titles
        ]
        self.assertEqual(
            failed_batch_models,
            [_COURSE_GENERATION_MODELS[0], _COURSE_GENERATION_MODELS[1]],
        )
        self.assertEqual(
            [chapter["title"] for chapter in outline["chapters"]],
            [f"ML chapter {number}" for number in range(1, 5)],
        )

    def test_ai_skill_course_publishing_and_assignment_workflow(self):
        course_id = db.create_teacher_course_with_outline(
            self.teacher_id,
            "AI Python Foundations",
            "A reviewed AI-generated Python course.",
            "skill",
            [{
                "title": "Python Basics",
                "topics": [{
                    "title": "Working with lists",
                    "description": "Create and inspect Python lists.",
                    "notes": "Lists are ordered, mutable collections.",
                }],
            }],
            skill_track="Python",
            learning_objectives="Practice core Python concepts.",
        )

        draft = next(
            course for course in db.get_teacher_courses(self.teacher_id)
            if course["id"] == course_id
        )
        self.assertEqual(draft["teacher_id"], self.teacher_id)
        self.assertEqual(draft["publication_status"], "draft")
        with self.assertRaisesRegex(ValueError, "Publish the course"):
            db.create_assignment(
                self.teacher_id,
                course_id,
                "Draft assignment",
                "This should wait until publication.",
                "print('starter')",
                "2026-12-01",
            )

        db.publish_teacher_course(self.teacher_id, course_id)
        published = next(
            course for course in db.get_teacher_courses(self.teacher_id)
            if course["id"] == course_id
        )
        self.assertEqual(published["publication_status"], "published")
        self.assertTrue(published["is_active"])

        db.enroll_student_in_course(self.student_id, course_id)
        assignment_id = db.create_assignment(
            self.teacher_id,
            course_id,
            "List analysis",
            "Analyze the supplied list.",
            "values = [1, 2, 3]",
            "2026-12-01",
            100,
        )
        conn = db.get_connection()
        assignment = conn.execute(
            "SELECT teacher_id, course_id FROM assignments WHERE id = ?",
            (assignment_id,),
        ).fetchone()
        conn.close()
        self.assertEqual(assignment, (self.teacher_id, course_id))
        self.assertEqual(
            [item["id"] for item in db.get_all_assignments(self.teacher_id)],
            [assignment_id],
        )
        self.assertEqual(
            [item["id"] for item in db.get_assignments_with_submission_status(self.student_id)],
            [assignment_id],
        )
        with self.assertRaises(PermissionError):
            db.create_assignment(
                self.other_teacher_id,
                course_id,
                "Unauthorized assignment",
                "Another teacher cannot post here.",
                "",
                "2026-12-01",
            )

        db.submit_student_assignment(assignment_id, self.student_id, "values = [1, 2, 3]")
        submissions = db.get_assignment_submissions(assignment_id, self.teacher_id)
        self.assertEqual(len(submissions), 1)
        with self.assertRaises(PermissionError):
            db.get_assignment_submissions(assignment_id, self.other_teacher_id)
        db.grade_student_submission(
            submissions[0]["id"], self.teacher_id, 50, "Good work."
        )
        with self.assertRaises(PermissionError):
            db.grade_student_submission(
                submissions[0]["id"], self.other_teacher_id, 50, "Unauthorized grade."
            )

        db.unpublish_teacher_course(self.teacher_id, course_id)
        self.assertEqual(db.get_all_assignments(self.teacher_id), [])
        self.assertEqual(
            db.get_assignments_with_submission_status(self.student_id), []
        )

    def test_atomic_ai_outline_creation_and_draft_validation(self):
        self.assign_mca()
        course_id = db.create_teacher_course_with_outline(
            self.teacher_id,
            "AI Draft",
            "Detailed course draft.",
            "academic",
            [{
                "title": "Chapter 1",
                "topics": [{
                    "title": "Topic 1",
                    "notes": "Detailed notes.",
                    "quiz_questions": [{
                        "prompt": "Question?",
                        "options": [
                            {"id": "A", "text": "Correct"},
                            {"id": "B", "text": "Incorrect"},
                        ],
                        "correct_answer": "A",
                        "explanation": "Reason.",
                    }],
                }],
            }],
            program_code="MCA",
            academic_year="2026-27",
            semester_or_year="Semester 1",
            learning_objectives="Learn the topic.",
        )
        self.assertEqual(
            db.get_teacher_courses(self.teacher_id)[0]["publication_status"], "draft"
        )
        db.publish_teacher_course(self.teacher_id, course_id)
        self.assertEqual(
            db.get_teacher_courses(self.teacher_id)[0]["publication_status"], "published"
        )
        conn = db.get_connection()
        self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        conn.close()

    def test_dynamic_course_generation_persistence_and_student_display(self):
        tracks = ("Python", "Machine Learning", "Deep Learning", "Generative AI")
        generated_prompts = []
        course_ids = []

        def make_outline(track):
            quiz_questions = [
                {
                    "prompt": f"What is the purpose of {track} concept {number}?",
                    "options": [
                        {"id": "A", "text": f"Correct {track} answer {number}"},
                        {"id": "B", "text": "Distractor one"},
                        {"id": "C", "text": "Distractor two"},
                        {"id": "D", "text": "Distractor three"},
                    ],
                    "correct_answer": "A",
                    "explanation": f"This is the {track}-specific explanation {number}.",
                    "marks": 1,
                }
                for number in range(1, 7)
            ]
            topics = []
            for number in range(1, 4):
                topics.append({
                    "title": f"{track} concept {number}",
                    "description": f"An introduction to {track} concept {number}.",
                    "learning_objectives": f"Apply {track} concept {number}.",
                    "notes": (
                        f"### Explanation\n{track} concept {number} is subject-specific.\n\n"
                        f"### Example\n```python\nprint('{track} result {number}')\n```\n\n"
                        f"### Expected output\n```text\n{track} result {number}\n```\n\n"
                        f"### Real-world connection\nUse {track} concept {number} in practice."
                    ),
                    "important_concepts": f"{track} concept {number}",
                    "exercises": [{
                        "title": f"{track} exercise {number}",
                        "task": f"Apply {track} concept {number} to a practical scenario.",
                        "difficulty": "easy" if number == 1 else "moderate",
                        "expected_output": f"Expected {track} result {number}.",
                    }],
                    "learning_materials": [{
                        "title": f"{track} reference {number}",
                        "content": f"Additional {track} material {number}.",
                    }],
                    "quiz_questions": quiz_questions[:2],
                })
            topics[-1]["quiz_questions"] = quiz_questions[4:]
            return {
                "overview": f"A course about {track}.",
                "description": f"Subject-specific {track} course.",
                "learning_objectives": [f"Use {track} concepts."],
                "final_project": {
                    "requirements": [f"Build a {track} solution."],
                    "implementation_steps": [f"Apply the {track} workflow."],
                    "complete_code": f"# Complete {track} project code",
                    "sample_output": f"Successful {track} project result.",
                },
                "chapters": [{
                    "title": f"{track} foundations",
                    "description": f"Foundational {track} material.",
                    "learning_objectives": f"Understand {track}.",
                    "topics": topics,
                }],
            }

        def mocked_post(url, json, headers, timeout):
            self.assertIn("generateContent", url)
            self.assertEqual(headers["x-goog-api-key"], "test-api-key")
            self.assertEqual(timeout, (5, 25))
            prompt = json["contents"][0]["parts"][0]["text"]
            generated_prompts.append(prompt)
            track = next(track for track in tracks if f"Skill track: {track}" in prompt)
            response = MagicMock()
            response.raise_for_status.return_value = None
            response.json.return_value = {
                "candidates": [{
                    "content": {
                        "parts": [{"text": json_module.dumps(make_outline(track))}]
                    }
                }]
            }
            return response

        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config,
            ),
            patch("utils.course_generation.requests.post", side_effect=mocked_post),
        ):
            for track in tracks:
                title = f"{track} Applications"
                outline = generate_course_outline(
                    "skill",
                    None,
                    track,
                    title,
                    None,
                    None,
                    f"Learn practical {track}.",
                    "Beginner",
                    "Self-paced",
                    f"Focus on {track} fundamentals and real-world applications.",
                )
                course_id = db.create_teacher_course_with_outline(
                    self.teacher_id,
                    title,
                    outline["description"],
                    "skill",
                    prepare_outline_for_storage(outline),
                    skill_track=track,
                    learning_objectives="\n".join(outline["learning_objectives"]),
                )
                db.publish_teacher_course(self.teacher_id, course_id)
                db.enroll_student_in_course(self.student_id, course_id)
                course_ids.append(course_id)

                course = next(
                    item for item in db.get_teacher_courses(self.teacher_id)
                    if item["id"] == course_id
                )
                self.assertEqual(course["teacher_id"], self.teacher_id)
                self.assertEqual(course["skill_track"], track)
                student_outline = db.get_course_outline(
                    course_id, student_id=self.student_id
                )
                self.assertEqual(len(student_outline[0]["topics"]), 3)
                self.assertGreaterEqual(
                    sum(
                        len(topic["quiz_questions"])
                        for topic in outline["chapters"][0]["topics"]
                    ),
                    5,
                )
                self.assertGreaterEqual(
                    sum(
                        len(topic["exercises"])
                        for topic in outline["chapters"][0]["topics"]
                    ),
                    3,
                )
                self.assertIn(track, student_outline[0]["topics"][0]["notes"])
                self.assertIn(
                    f"{track} exercise 1",
                    student_outline[0]["topics"][0]["notes"],
                )
                # Sequential gating: only the first topic is unlocked, so the
                # final topic's notes are withheld until predecessors finish.
                self.assertTrue(student_outline[0]["topics"][-1]["locked"])
                self.assertEqual(student_outline[0]["topics"][-1]["notes"], "")
                teacher_preview = db.get_course_outline(
                    course_id, teacher_id=self.teacher_id
                )
                self.assertIn(
                    "Course final project",
                    teacher_preview[0]["topics"][-1]["notes"],
                )
                quiz_id = student_outline[0]["topics"][0]["quiz"]["id"]
                quiz = db.get_topic_quiz_for_student(self.student_id, quiz_id)
                self.assertEqual(
                    len(quiz["questions"]),
                    2,
                )
                self.assertTrue(all(
                    len(question["options"]) == 4 for question in quiz["questions"]
                ))
                self.assertIn(
                    f"{track} reference 1",
                    student_outline[0]["topics"][0]["resources"][0]["title"],
                )
                self.assertIn(
                    f"Skill track: {track}",
                    generated_prompts[-1],
                )
                self.assertIn(
                    f"Focus on {track} fundamentals",
                    generated_prompts[-2],
                )
                with self.assertRaisesRegex(ValueError, "already have a course"):
                    db.create_teacher_course_with_outline(
                        self.teacher_id,
                        title,
                        outline["description"],
                        "skill",
                        prepare_outline_for_storage(outline),
                        skill_track=track,
                    )

        python_prompt = next(
            prompt for prompt in generated_prompts
            if "Skill track: Python" in prompt
        )
        self.assertIn("exactly 8 chapters", python_prompt)
        python_batch_prompt = next(
            prompt for prompt in generated_prompts
            if "Include final_project: true" in prompt
            and "Skill track: Python" in prompt
        )
        self.assertIn("complete working code", python_batch_prompt)

        from streamlit.testing.v1 import AppTest

        creator = AppTest.from_file(
            str(Path(__file__).parent.parent / "views" / "teacher_portal.py")
        )
        creator.session_state["teacher_logged_in"] = True
        creator.session_state["teacher_user"] = {
            "id": self.teacher_id,
            "name": "Course Teacher",
        }
        creator.run(timeout=60)
        creator.selectbox(key="ai_skill_track_choice").set_value("Python")
        [
            widget for widget in creator.text_input
            if widget.label == "Course name"
        ][-1].set_value("Python UI Generated Course")
        [
            widget for widget in creator.text_area
            if widget.label == "Course description"
        ][-1].set_value("Generated through the Teacher Portal UI.")
        [
            widget for widget in creator.text_area
            if widget.label == "Subject / syllabus details"
        ][0].set_value(
            "Focus on Python syntax, data structures, and useful applications."
        )
        with (
            patch(
                "utils.course_generation.get_config_value",
                side_effect=self.generation_config,
            ),
            patch("utils.course_generation.requests.post", side_effect=mocked_post),
        ):
            [
                widget for widget in creator.button
                if widget.label == "Generate editable draft"
            ][0].click()
            creator.run(timeout=60)
            self.assertFalse(creator.exception)
            self.assertIn(
                "Python concept 1",
                creator.text_area(key="ai_course_draft_json").value,
            )
            [
                widget for widget in creator.button
                if widget.label == "Save reviewed AI course as draft"
            ][0].click()
            creator.run(timeout=60)
        self.assertFalse(creator.exception)
        ui_course = next(
            item for item in db.get_teacher_courses(self.teacher_id)
            if item["title"] == "Python UI Generated Course"
        )
        self.assertEqual(ui_course["publication_status"], "draft")
        self.assertEqual(ui_course["teacher_id"], self.teacher_id)

        with self.assertRaisesRegex(ValueError, "eight-module structure"):
            validate_course_outline(
                make_outline("Python"), "Python", "Python Programming Fundamentals"
            )

        app = AppTest.from_file(
            str(Path(__file__).parent.parent / "views" / "courses.py")
        )
        app.session_state["logged_in"] = True
        app.session_state["user"] = {"id": self.student_id, "name": "Learner"}
        app.run(timeout=60)
        self.assertFalse(app.exception)
        for course_id, track in zip(course_ids, tracks):
            app.session_state["selected_course_id"] = course_id
            app.run(timeout=60)
            self.assertFalse(app.exception)
            track_selector = next(
                widget for widget in app.selectbox
                if widget.label == "Select Track to Learn:"
            )
            self.assertEqual(track_selector.value, course_id)
            rendered_markdown = "\n".join(str(item.value) for item in app.markdown)
            self.assertIn(f"{track} concept 1", rendered_markdown)
            self.assertIn(f"{track} exercise 1", rendered_markdown)
            # Sequential gating: the final topic stays locked, so its notes
            # and project content are not rendered for the student.
            self.assertNotIn("Course final project", rendered_markdown)
            self.assertFalse(app.exception)
            rendered_info = "\n".join(str(item.value) for item in app.info)
            self.assertIn("locked", rendered_info.lower())

    def test_ai_tutor_offline_fallback_and_live_failure(self):
        from streamlit.testing.v1 import AppTest

        def run_tutor(config_side_effect, post_side_effect=None):
            patches = [
                patch(
                    "utils.config.get_config_value",
                    side_effect=config_side_effect,
                )
            ]
            if post_side_effect is not None:
                patches.append(
                    patch(
                        "utils.ai_provider.requests.post",
                        side_effect=post_side_effect,
                    )
                )
            for active in patches:
                active.start()
            self.addCleanup(lambda: [p.stop() for p in patches])
            creator = AppTest.from_file(
                str(Path(__file__).parent.parent / "views" / "ai_tutor.py")
            )
            creator.session_state["logged_in"] = True
            creator.session_state["user"] = {
                "id": self.student_id,
                "name": "Learner",
                "goal": "AI Engineer",
                "skill_level": "Beginner",
                "streak_days": 3,
            }
            creator.run(timeout=60)
            self.assertFalse(creator.exception)
            return creator

        offline_config = lambda name, default="": ""  # noqa: E731
        creator = run_tutor(offline_config)
        creator.chat_input[0].set_value("How does gradient descent work?")
        creator.run(timeout=60)
        self.assertFalse(creator.exception)
        rendered = "\n".join(str(item.value) for item in creator.markdown)
        self.assertIn("Gradient Descent", rendered)
        creator.chat_input[0].set_value("What is the capital of France?")
        creator.run(timeout=60)
        self.assertFalse(creator.exception)
        rendered = "\n".join(str(item.value) for item in creator.markdown)
        self.assertIn("offline mode", rendered.lower())

        failing_config = lambda name, default="": (  # noqa: E731
            "fake-key" if name == "LEARNAI_GEMINI_API_KEY" else ""
        )
        creator = run_tutor(
            failing_config, post_side_effect=requests.ConnectionError("down")
        )
        creator.chat_input[0].set_value("Explain self-attention")
        creator.run(timeout=60)
        self.assertFalse(creator.exception)
        rendered = "\n".join(str(item.value) for item in creator.markdown)
        self.assertIn("Self-Attention", rendered)
        self.assertNotIn("couldn't get a response", rendered)
        creator.chat_input[0].set_value("What is the capital of France?")
        creator.run(timeout=60)
        self.assertFalse(creator.exception)
        rendered = "\n".join(str(item.value) for item in creator.markdown)
        self.assertIn("temporarily unavailable", rendered)

    def test_password_hashing_pbkdf2_and_legacy_upgrade(self):
        hashed = db.hash_password("new-secret-pass")
        self.assertTrue(hashed.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(hashed, db.hash_password("new-secret-pass"))
        self.assertTrue(db.verify_password("new-secret-pass", hashed))
        self.assertFalse(db.verify_password("wrong-pass", hashed))

        legacy_hash = hashlib.sha256(b"legacy-pass").hexdigest()
        conn = db.get_connection()
        student_id = conn.execute(
            "INSERT INTO students (name, email, password) VALUES (?, ?, ?)",
            ("Legacy Learner", "legacy@example.test", legacy_hash),
        ).lastrowid
        conn.commit()
        conn.close()

        self.assertIsNotNone(db.login_student("legacy@example.test", "legacy-pass"))
        conn = db.get_connection()
        stored = conn.execute(
            "SELECT password FROM students WHERE id = ?", (student_id,)
        ).fetchone()[0]
        conn.close()
        self.assertTrue(stored.startswith("pbkdf2_sha256$"))
        self.assertTrue(db.verify_password("legacy-pass", stored))

        student_id = db.register_student(
            "Hash Only", "hashonly@example.test", password_hash=hashed
        )
        self.assertIsNotNone(
            db.login_student("hashonly@example.test", "new-secret-pass")
        )


if __name__ == "__main__":
    unittest.main()
