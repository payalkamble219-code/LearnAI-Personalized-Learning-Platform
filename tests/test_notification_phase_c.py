"""Phase C tests: hooks for quiz, assessment, badge, certificate,
course completion, and admin activity events. Isolated temp DB."""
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


class PhaseCNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-pc-", ignore_cleanup_errors=True)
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
        import utils.notification_dispatch as _nd
        self._notification_dispatch = _nd
        self._mail_patcher = patch.object(
            _nd, "send_parent_event_emails",
            return_value={"linked": True, "sent": 0, "failed": 0})
        self._mail_patcher.start()
        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TC','tc@x.com','h')").lastrowid
        self.student_id = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SC','sc@x.com','h')").lastrowid
        self.other_student_id = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SX','sx@x.com','h')").lastrowid
        # a legacy/skill course (no academic profile needed)
        self.course_id = conn.execute(
            "SELECT id FROM courses WHERE course_type != 'academic' "
            "ORDER BY id LIMIT 1").fetchone()[0]
        conn.execute(
            "UPDATE courses SET teacher_id=?, is_active=1, "
            "publication_status='published', completion_pct_required=100, "
            "quiz_pass_pct_required=0 WHERE id=?",
            (self.teacher_id, self.course_id))
        self.p1 = conn.execute(
            "INSERT INTO parents (student_id,parent_name,parent_email,password) "
            "VALUES (?,'PG','pg@x.com','h')", (self.student_id,)).lastrowid
        self.p_other = conn.execute(
            "INSERT INTO parents (student_id,parent_name,parent_email,password) "
            "VALUES (?,'PX','px@x.com','h')", (self.other_student_id,)).lastrowid
        conn.commit()
        conn.close()
        db.enroll_student_in_course(self.student_id, self.course_id)

    def tearDown(self):
        self._notification_dispatch.wait_for_email_tasks()
        self._mail_patcher.stop()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # ---------- helpers ----------

    @staticmethod
    def _rows(conn, sql, params=()):
        cur = conn.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _pn(self, pid, ntype=None):
        conn = db.get_connection()
        sql = "SELECT * FROM parent_notifications WHERE parent_id=?"
        params = [pid]
        if ntype:
            sql += " AND notification_type=?"
            params.append(ntype)
        rows = self._rows(conn, sql + " ORDER BY id", params)
        conn.close()
        return rows

    def _an(self, ntype=None):
        conn = db.get_connection()
        sql = "SELECT * FROM admin_notifications"
        params = []
        if ntype:
            sql += " WHERE notification_type=?"
            params.append(ntype)
        rows = self._rows(conn, sql + " ORDER BY id", params)
        conn.close()
        return rows

    def _sn(self, sid, ntype=None):
        notifs = db.get_student_notifications(sid, limit=200)
        return [n for n in notifs if ntype is None or n["type"] == ntype]

    def _publish_passing_exam(self):
        questions = [
            {"qtype": "mcq", "prompt": f"MCQ {i}", "marks": 2,
             "options": ["A", "B", "C", "D"], "answer_key": "A"}
            for i in range(35)
        ]
        paper_id = db.create_exam_paper_draft(
            self.teacher_id,
            self.course_id,
            "Temporary Final Exam",
            questions,
        )
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        paper = db.get_published_exam_for_student(
            self.student_id, self.course_id)
        answers = {
            q["id"]: ("A" if q["qtype"] == "mcq" else "Complete answer")
            for q in paper["questions"]
        }
        submission_id = db.submit_exam_attempt(
            self.student_id, paper_id, answers)
        detail = db.get_exam_submission_detail(
            submission_id, self.teacher_id)
        db.approve_exam_submission(
            submission_id,
            self.teacher_id,
            {q["id"]: q["marks"] for q in detail["questions"]},
            feedback="Temporary passing result.",
        )
        return paper_id

    # ---------- assessment_completed ----------

    def test_assessment_completed_fans_out(self):
        db.save_assessment_result(
            self.student_id, "Python Basics", 8, 10, "loops", "Good")
        for coll, label in ((self._pn(self.p1, "assessment_completed"), "parent"),
                            (self._an("assessment_completed"), "admin"),
                            (self._sn(self.student_id, "assessment_completed"), "student")):
            self.assertEqual(len(coll), 1, label)
        self.assertIn("80", self._pn(self.p1, "assessment_completed")[0]["message"])
        self.assertEqual(self._pn(self.p_other, "assessment_completed"), [])

    # ---------- badge_earned ----------

    def test_badge_earned_fans_out_once(self):
        db.award_student_badge(
            self.student_id, "b1", "Star Reader", "⭐", "Read 5 lessons")
        self.assertEqual(len(self._pn(self.p1, "badge_earned")), 1)
        self.assertEqual(len(self._an("badge_earned")), 1)
        # duplicate award -> no duplicate notifications
        db.award_student_badge(
            self.student_id, "b1", "Star Reader", "⭐", "Read 5 lessons")
        self.assertEqual(len(self._pn(self.p1, "badge_earned")), 1)
        self.assertEqual(len(self._an("badge_earned")), 1)

    # ---------- certificate_issued ----------

    def test_certificate_issued_fans_out(self):
        # force eligibility: 100% progress, no quiz requirement
        conn = db.get_connection()
        conn.execute(
            "UPDATE enrollments SET progress_pct=100 WHERE student_id=? "
            "AND course_id=?", (self.student_id, self.course_id))
        conn.commit()
        conn.close()
        self._publish_passing_exam()
        # PASS alone does not issue certificate; teacher approval required.
        self.assertIsNone(db.issue_course_certificate(self.student_id, self.course_id))
        res = db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id, "approved")
        code = res["certificate_code"]
        self.assertTrue(code)
        cert_notifs = self._pn(self.p1, "certificate_issued")
        self.assertEqual(len(cert_notifs), 1)
        self.assertIn(code, cert_notifs[0]["message"])
        self.assertEqual(len(self._an("certificate_issued")), 1)
        # second call returns existing code -> no duplicate notification
        db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id, "approved again")
        self.assertEqual(len(self._pn(self.p1, "certificate_issued")), 1)

    # ---------- course_completed ----------

    def test_course_completion_milestone(self):
        conn = db.get_connection()
        modules = json.loads(conn.execute(
            "SELECT modules_json FROM courses WHERE id=?",
            (self.course_id,)).fetchone()[0])
        conn.close()
        self.assertTrue(modules, "seeded course must have modules")
        for m in modules:
            db.update_module_completion(
                self.student_id, self.course_id, m["id"], True)
        conn = db.get_connection()
        conn.execute(
            "UPDATE enrollments SET progress_pct=100 WHERE student_id=? "
            "AND course_id=?", (self.student_id, self.course_id))
        conn.commit()
        conn.close()
        self._publish_passing_exam()
        completed = [n for n in self._pn(self.p1, "course_completed")]
        self.assertEqual(len(completed), 1)
        self.assertIn("100%", completed[0]["message"])
        self.assertEqual(len(self._an("course_completed")), 1)
        self.assertEqual(len(self._sn(self.student_id, "course_completed")), 1)
        # certificate requires separate teacher approval (no auto-issue)
        self.assertEqual(len(self._pn(self.p1, "certificate_issued")), 0)
        self.assertIsNotNone(db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id, "ok")["certificate_code"])
        self.assertEqual(len(self._pn(self.p1, "certificate_issued")), 1)
        # marking another module again must not re-notify
        db.update_module_completion(
            self.student_id, self.course_id, modules[0]["id"], True)
        self.assertEqual(len(self._pn(self.p1, "course_completed")), 1)

    # ---------- quiz_result (diagnostic path, email suppressed) ----------

    def test_diagnostic_quiz_result_no_double_email(self):
        questions = [
            {"id": i, "prompt": f"Q{i}", "options": ["a", "b"], "ans": 0}
            for i in range(10)]
        answers = [0] * 10
        import utils.notification_dispatch as nd
        with patch.object(nd, "notify_parents_post_commit") as mock_mail:
            db.save_diagnostic_quiz_attempt(
                self.student_id, "Python", 1, questions, answers,
                score=10, total=10, weak_areas="", feedback="Great",
                xp_earned=475, attempt_token=_uniq("tok"))  # 300 + 150 streak + 25 perfect
        self.assertEqual(len(self._pn(self.p1, "quiz_result")), 1)
        self.assertIn("100.0%", self._pn(self.p1, "quiz_result")[0]["message"])
        self.assertEqual(len(self._an("quiz_result")), 1)
        mock_mail.assert_not_called()  # view layer owns quiz emails

    # ---------- admin activity: registrations & course creation ----------

    def test_admin_activity_registrations_and_course(self):
        new_sid = db.register_student(
            "New Learner", _uniq("nl"), password="pw12345",
            learner_category=None)
        self.assertIsInstance(new_sid, int)
        reg = [n for n in self._an("student_registered")
               if n["related_student_id"] == new_sid]
        self.assertEqual(len(reg), 1)
        self.assertEqual(reg[0]["actor_type"], "student")

        ok, msg, payload = db.register_parent(
            "Parent One", _uniq("par"), "pw12345", new_sid)
        self.assertTrue(ok, msg)
        parent_id = payload[0]["id"]
        preg = [n for n in self._an("parent_registered")
                if n["related_parent_id"] == parent_id]
        self.assertEqual(len(preg), 1)
        self.assertEqual(preg[0]["actor_type"], "parent")

        course_id = db.create_teacher_course(
            self.teacher_id, "AI Basics Course", "desc", "skill",
            skill_track="ai")
        created = [n for n in self._an("course_created")]
        self.assertEqual(len(created), 1)
        self.assertIn("AI Basics Course", created[0]["title"])
        self.assertEqual(created[0]["actor_type"], "teacher")


if __name__ == "__main__":
    unittest.main()
