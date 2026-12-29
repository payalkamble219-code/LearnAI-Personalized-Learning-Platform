"""Student A / Student B data-isolation and privacy regression tests.

Uses a disposable SQLite database (patched db.DB_PATH) and synthetic
accounts only — no real student data, no live database, no SMTP.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


class PrivacyIsolationTests(unittest.TestCase):
    """Cross-student privacy: function-level authorization checks."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-privacy-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)
        self._demo = {n: getattr(db, n) for n in (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
        for n in self._demo:
            setattr(db, n, "")
        self.addCleanup(self._restore_demo)

        db.create_tables()
        conn = db.get_connection()
        try:
            cur = conn.cursor()
            # Teachers: tx owns course cx; ty owns course cy.
            self.tx = cur.execute(
                "INSERT INTO teachers (name,email,password) "
                "VALUES ('TeacherX','tx@x.com','h')").lastrowid
            self.ty = cur.execute(
                "INSERT INTO teachers (name,email,password) "
                "VALUES ('TeacherY','ty@x.com','h')").lastrowid
            # Students A and B with distinct PII.
            self.a = cur.execute(
                "INSERT INTO students (name,email,password,goal,skill_level,xp_points) "
                "VALUES ('Alice Private','alice.priv@x.com','h','GoalA','Beginner',50)"
            ).lastrowid
            self.b = cur.execute(
                "INSERT INTO students (name,email,password,goal,skill_level,xp_points) "
                "VALUES ('Bob Private','bob.priv@x.com','h','GoalB','Advanced',900)"
            ).lastrowid
            # Parent linked ONLY to student A.
            self.pa = cur.execute(
                "INSERT INTO parents (student_id,parent_name,parent_email,password) "
                "VALUES (?, 'ParentA', 'pa@x.com', ?)",
                (self.a, db.hash_password("parentpw"))).lastrowid
            # Courses.
            self.cx = cur.execute(
                "INSERT INTO courses (title,slug,course_type,teacher_id,is_active,"
                "publication_status,modules_json,category,level,duration,description) "
                "VALUES ('CourseX','cx','skill',?,1,'published','[]','Cat','Beginner','Self','d')",
                (self.tx,)).lastrowid
            self.cy = cur.execute(
                "INSERT INTO courses (title,slug,course_type,teacher_id,is_active,"
                "publication_status,modules_json,category,level,duration,description) "
                "VALUES ('CourseY','cy','skill',?,1,'published','[]','Cat','Beginner','Self','d')",
                (self.ty,)).lastrowid
            # Chapter + topic + quiz inside course Y (B's private data).
            self.chY = cur.execute(
                "INSERT INTO course_chapters (course_id,title,position,is_active) "
                "VALUES (?, 'ChY', 1, 1)", (self.cy,)).lastrowid
            self.tpY = cur.execute(
                "INSERT INTO course_topics (chapter_id,title,position,is_active) "
                "VALUES (?, 'TpY', 1, 1)", (self.chY,)).lastrowid
            self.qY = cur.execute(
                "INSERT INTO topic_quizzes (topic_id,title,passing_pct,is_active) "
                "VALUES (?, 'QuizY', 80, 1)", (self.tpY,)).lastrowid
            cur.execute(
                "INSERT INTO topic_quiz_questions (quiz_id,prompt,options_json,"
                "correct_answer,marks,position) VALUES (?, 'Q?', '[]', 'A', 1, 1)",
                (self.qY,))
            # Enrollments: A->cx only; B->cy only.
            cur.execute(
                "INSERT INTO enrollments (student_id,course_id) VALUES (?,?)",
                (self.a, self.cx))
            cur.execute(
                "INSERT INTO enrollments (student_id,course_id) VALUES (?,?)",
                (self.b, self.cy))
            # B's private learning data.
            cur.execute(
                "INSERT INTO topic_quiz_attempts (quiz_id,student_id,answers_json,"
                "score,total_marks,percentage,passed,attempted_at) "
                "VALUES (?,?, '{\"1\":\"A\"}', 5, 10, 50.0, 0, '2026-01-01')",
                (self.qY, self.b))
            cur.execute(
                "INSERT INTO topic_progress (student_id,topic_id,completed) "
                "VALUES (?, ?, 1)", (self.b, self.tpY))
            # B's remedial plan + retest quiz (status lessons_completed).
            self.planB = cur.execute(
                "INSERT INTO remedial_plans (student_id,topic_id,course_id,status,"
                "current_level,cycle_count,evidence_json) "
                "VALUES (?, ?, ?, 'lessons_completed', 3, 1, '{}')",
                (self.b, self.tpY, self.cy)).lastrowid
            self.retestB = cur.execute(
                "INSERT INTO remedial_quizzes (plan_id,title,passing_pct,is_active) "
                "VALUES (?, 'RetestB', 80, 1)", (self.planB,)).lastrowid
            # B's certificate.
            self.certB = cur.execute(
                "INSERT INTO certificates (student_id,course_id,certificate_code,"
                "issue_date,grade_honors,verification_hash) "
                "VALUES (?, ?, 'LAI-TEST-B-0001', '2026-01-01', 'Distinction', 'SECRET_HASH')",
                (self.b, self.cy)).lastrowid
            conn.commit()
        finally:
            conn.close()

    def _restore_demo(self):
        for n, v in self._demo.items():
            setattr(db, n, v)

    # 1. Quiz attempts / marks / answers are student-scoped.
    def test_01_attempts_not_visible_across_students(self):
        self.assertEqual(db.get_topic_quiz_attempt_count(self.a, self.qY), 0)
        self.assertEqual(db.get_topic_quiz_attempt_count(self.b, self.qY), 1)
        # A's diagnostic progress is empty even though B has attempt data.
        prog_a = db.get_quiz_progress(self.a, "any-topic")
        self.assertEqual(prog_a["unlocked_level"], 1)
        self.assertEqual(prog_a["seen_questions"], {})

    # 2. Progress / enrollment reads are student-scoped.
    def test_02_enrollments_and_progress_scoped(self):
        enroll_a = {e["id"] for e in db.get_student_enrollments(self.a)}
        enroll_b = {e["id"] for e in db.get_student_enrollments(self.b)}
        self.assertIn(self.cx, enroll_a)
        self.assertNotIn(self.cy, enroll_a)
        self.assertIn(self.cy, enroll_b)
        self.assertNotIn(self.cx, enroll_b)

    # 3. Remedial plan ownership enforced on every read path.
    def test_03_remedial_plan_ownership(self):
        with self.assertRaises(PermissionError):
            db.get_remedial_plan_for_student(self.a, self.planB)
        with self.assertRaises(PermissionError):
            db.get_remedial_retest_for_student(self.a, self.planB)
        with self.assertRaises(PermissionError):
            db.get_or_create_remedial_retest(self.a, self.planB)
        self.assertEqual(db.get_student_remedial_plans(self.a), [])
        plans_b = db.get_student_remedial_plans(self.b)
        self.assertEqual(len(plans_b), 1)
        self.assertEqual(plans_b[0]["id"], self.planB)

    # 4. Certificates are student-scoped.
    def test_04_certificates_scoped(self):
        self.assertEqual(db.get_student_certificates(self.a), [])
        certs_b = db.get_student_certificates(self.b)
        self.assertEqual(len(certs_b), 1)
        self.assertEqual(certs_b[0]["certificate_code"], "LAI-TEST-B-0001")

    # 5. Student A cannot submit a retest against B's plan/quiz.
    def test_05_remedial_retest_submit_blocked(self):
        with self.assertRaises(PermissionError):
            db.submit_remedial_quiz_attempt(self.a, self.retestB, {})

    # 6. Manipulated quiz ID: A is not enrolled in course Y -> denied.
    def test_06_quiz_id_manipulation_blocked(self):
        with self.assertRaises(PermissionError):
            db.get_topic_quiz_for_student(self.a, self.qY)
        # Positive control: enrolled student B with unlocked first topic and
        # no required resources legitimately receives the shared quiz.
        quiz_b = db.get_topic_quiz_for_student(self.b, self.qY)
        self.assertEqual(quiz_b["id"], self.qY)

    # 7. Parent linked to A cannot reach B's records.
    def test_07_parent_linkage_enforced(self):
        self.assertFalse(db.is_parent_authorized_for_student(self.pa, self.b))
        self.assertTrue(db.is_parent_authorized_for_student(self.pa, self.a))
        parent, student = db.authenticate_parent("pa@x.com", "parentpw")
        self.assertIsNotNone(parent)
        self.assertEqual(student["id"], self.a)
        self.assertNotEqual(student["id"], self.b)
        # Login via child's email resolves only the linked child.
        _p, student2 = db.authenticate_parent("alice.priv@x.com", "parentpw")
        self.assertEqual(student2["id"], self.a)

    # 8. Teacher roster excludes students outside authorized courses.
    def test_08_teacher_roster_scoped(self):
        roster_x = {s["id"] for s in db.get_all_students_full_roster(self.tx)}
        roster_y = {s["id"] for s in db.get_all_students_full_roster(self.ty)}
        self.assertIn(self.a, roster_x)
        self.assertNotIn(self.b, roster_x)
        self.assertIn(self.b, roster_y)
        self.assertNotIn(self.a, roster_y)

    # 9. Leaderboard payload contains no private profile data.
    def test_09_leaderboard_privacy(self):
        board = db.get_platform_leaderboard(limit=50, viewer_id=self.a)
        self.assertTrue(board)
        allowed = {"rank", "rank_label", "name", "avatar",
                   "streak_days", "xp_points", "tier", "is_me"}
        real_names = {"Alice Private", "Bob Private"}
        own_seen = False
        for item in board:
            self.assertLessEqual(set(item.keys()), allowed)
            for forbidden in ("email", "goal", "skill_level", "avg_quiz",
                              "badge_count", "id"):
                self.assertNotIn(forbidden, item)
            self.assertNotIn(item["name"], real_names)
            self.assertTrue(item["name"].startswith("Learner-"))
            self.assertRegex(item["name"], r"^Learner-[0-9A-F]{8}$")
            if item["is_me"]:
                own_seen = True
        # viewer_id marks exactly the caller's own row, if on the board.
        self.assertTrue(own_seen)

    # 10. Public certificate verification exposes minimal data only.
    def test_10_certificate_verify_privacy(self):
        res = db.get_certificate_by_code("LAI-TEST-B-0001")
        self.assertIsNotNone(res)
        self.assertEqual(
            set(res.keys()),
            {"certificate_code", "issue_date", "grade_honors",
             "course_title", "level", "student_name"})
        for forbidden in ("student_email", "email", "exam_percentage",
                          "exam_total_awarded", "exam_total_max",
                          "exam_result", "exam_approved_at",
                          "verification_hash", "id", "course_id"):
            self.assertNotIn(forbidden, res)
        self.assertIsNone(db.get_certificate_by_code("NOPE-404"))


if __name__ == "__main__":
    unittest.main()


class CertificateHardeningTests(unittest.TestCase):
    """CSPRNG certificate codes and verification rate limiting."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-certs-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)
        self._demo = {n: getattr(db, n) for n in (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
        for n in self._demo:
            setattr(db, n, "")
        self.addCleanup(self._restore_demo)
        db.create_tables()

    def _restore_demo(self):
        for n, v in self._demo.items():
            setattr(db, n, v)

    # 1. Code format: LAI-2026-<SLUG>-<8 digits>, CSPRNG-backed.
    def test_code_format_and_randomness(self):
        import re
        codes = {db._generate_certificate_code("python-for-ai") for _ in range(200)}
        self.assertEqual(len(codes), 200)  # no collisions in 200 draws
        for code in codes:
            self.assertRegex(code, r"^LAI-2026-PYTH-\d{8}$")
        # suffix space is 1e8, not the old 1e4
        suffixes = {int(c.rsplit("-", 1)[1]) for c in codes}
        self.assertTrue(any(s >= 10000 for s in suffixes))

    # 2. Rate limiting: failures throttle, successes do not count.
    def test_rate_limit_failures_only(self):
        key = "test-client-1"
        self.assertFalse(db.cert_verify_throttled(key))
        for _ in range(db._CERT_VERIFY_MAX_FAILURES):
            db.record_cert_verify_attempt(key, "BAD-CODE", False)
        self.assertTrue(db.cert_verify_throttled(key))
        # A different client key is unaffected.
        self.assertFalse(db.cert_verify_throttled("test-client-2"))
        # Successful attempts never throttle.
        key2 = "test-client-3"
        for _ in range(db._CERT_VERIFY_MAX_FAILURES + 5):
            db.record_cert_verify_attempt(key2, "GOOD", True)
        self.assertFalse(db.cert_verify_throttled(key2))

    # 3. Existing issued certificates remain verifiable (legacy format).
    def test_legacy_certificate_still_verifies(self):
        conn = db.get_connection()
        try:
            cur = conn.cursor()
            sid = cur.execute(
                "INSERT INTO students (name,email,password) "
                "VALUES ('Legacy','l@x.com','h')").lastrowid
            cid = cur.execute(
                "INSERT INTO courses (title,slug,course_type,is_active,"
                "publication_status,modules_json,category,level,duration,"
                "description) VALUES ('C','c','skill',1,'published','[]',"
                "'Cat','Beginner','Self','d')").lastrowid
            cur.execute(
                "INSERT INTO certificates (student_id,course_id,"
                "certificate_code,issue_date,grade_honors,verification_hash) "
                "VALUES (?,?,'LAI-2026-OLD1-1234','2026-01-01','Honors','h')",
                (sid, cid))
            conn.commit()
        finally:
            conn.close()
        res = db.get_certificate_by_code("LAI-2026-OLD1-1234")
        self.assertIsNotNone(res)
        self.assertEqual(res["student_name"], "Legacy")
        self.assertNotIn("verification_hash", res)
