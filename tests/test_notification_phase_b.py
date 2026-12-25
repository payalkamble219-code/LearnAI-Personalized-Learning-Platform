"""Phase B tests: parent/admin fan-out on existing assignment & paper events.

Isolated temp DB via create_tables (same pattern as test_teacher_notifications).
"""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


class PhaseBNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-pb-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        # Never attempt real SMTP during tests
        import utils.notification_dispatch as _nd
        self._notification_dispatch = _nd
        self._mail_patcher = patch.object(
            _nd, "send_parent_event_emails",
            return_value={"linked": True, "sent": 0, "failed": 0})
        self._mail_patcher.start()
        self._demo = {n: getattr(db, n) for n in (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
        for n in self._demo:
            setattr(db, n, "")
        db.create_tables()
        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('T1','t1@x.com','h')").lastrowid
        self.student_id = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('S1','s1@x.com','h')").lastrowid
        self.other_student_id = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('S2','s2@x.com','h')").lastrowid
        self.course_id = conn.execute(
            "SELECT id FROM courses ORDER BY id LIMIT 1").fetchone()[0]
        conn.execute(
            "UPDATE courses SET teacher_id=?, is_active=1, "
            "publication_status='published' WHERE id=?",
            (self.teacher_id, self.course_id))
        # two linked guardians + one guardian of another student
        self.p1 = conn.execute(
            "INSERT INTO parents (student_id,parent_name,parent_email,password) "
            "VALUES (?,'G1','g1@x.com','h')", (self.student_id,)).lastrowid
        self.p2 = conn.execute(
            "INSERT INTO parents (student_id,parent_name,parent_email,password) "
            "VALUES (?,'G2','g2@x.com','h')", (self.student_id,)).lastrowid
        self.p_other = conn.execute(
            "INSERT INTO parents (student_id,parent_name,parent_email,password) "
            "VALUES (?,'G3','g3@x.com','h')", (self.other_student_id,)).lastrowid
        conn.execute(
            "INSERT INTO enrollments (student_id, course_id) VALUES (?,?)",
            (self.student_id, self.course_id))
        # other_student is deliberately NOT enrolled -> their guardian must
        # receive nothing for course-scoped events
        conn.commit()
        conn.close()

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

    def _pn(self, pid):
        conn = db.get_connection()
        rows = self._rows(conn,
            "SELECT * FROM parent_notifications WHERE parent_id=? "
            "ORDER BY id", (pid,))
        conn.close()
        return rows

    def _an(self):
        conn = db.get_connection()
        rows = self._rows(conn,
            "SELECT * FROM admin_notifications ORDER BY id")
        conn.close()
        return rows

    def _sn(self, sid):
        return db.get_student_notifications(sid, limit=100)

    def _make_assignment(self):
        return db.create_assignment(
            self.teacher_id, self.course_id, "Asg B", "desc",
            due_date="2030-01-01")

    def _make_paper(self):
        return db.create_question_paper(
            self.teacher_id, self.course_id, "Topic B", "Easy",
            [{"qtype": "short", "prompt": "Q?", "options": None,
              "answer_key": "a", "model_answer": None, "marks": 5}])

    def _submission_id(self, aid, sid):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT id FROM submissions WHERE assignment_id=? AND student_id=?",
            (aid, sid)).fetchone()
        conn.close()
        return row[0]

    # ---------- 1. assignment published fan-out ----------

    def test_assignment_published_fans_out(self):
        aid = self._make_assignment()
        for pid in (self.p1, self.p2):
            rows = [n for n in self._pn(pid) if n["notification_type"] ==
                    "assignment_published"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["related_assignment_id"], aid)
        self.assertEqual(self._pn(self.p_other), [])
        admin = [n for n in self._an() if n["notification_type"] ==
                 "assignment_published"]
        self.assertEqual(len(admin), 1)
        self.assertIn("Asg B", admin[0]["title"])

    # ---------- 2. submission events ----------

    def test_assignment_submitted_notifies_parent_and_admin(self):
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        for pid in (self.p1, self.p2):
            rows = [n for n in self._pn(pid) if n["notification_type"] ==
                    "assignment_submitted"]
            self.assertEqual(len(rows), 1)
            self.assertIn("S1", rows[0]["message"])
        admin = [n for n in self._an() if n["notification_type"] ==
                 "assignment_submitted"]
        self.assertEqual(len(admin), 1)
        self.assertEqual(admin[0]["actor_type"], "student")

    # ---------- 3. grading + dedupe ----------

    def test_grade_fans_out_and_dedupes(self):
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        sid_sub = self._submission_id(aid, self.student_id)
        db.grade_student_submission(sid_sub, self.teacher_id, 40, "Good")

        for pid in (self.p1, self.p2):
            rows = [n for n in self._pn(pid) if n["notification_type"] ==
                    "assignment_graded"]
            self.assertEqual(len(rows), 1)
            self.assertIn("40", rows[0]["message"])
            self.assertIn("Good", rows[0]["message"])
        admin = [n for n in self._an() if n["notification_type"] ==
                 "assignment_graded"]
        self.assertEqual(len(admin), 1)
        student_notifs = [n for n in self._sn(self.student_id)
                          if n["type"] == "assignment_graded"]
        self.assertEqual(len(student_notifs), 1)

        # deliberate re-grade notifies again (existing re-grade semantics)
        db.grade_student_submission(sid_sub, self.teacher_id, 45, "Better")
        for pid in (self.p1, self.p2):
            self.assertEqual(len([n for n in self._pn(pid)
                                  if n["notification_type"] ==
                                  "assignment_graded"]), 2)
        self.assertEqual(len([n for n in self._an()
                              if n["notification_type"] ==
                              "assignment_graded"]), 2)
        self.assertEqual(len([n for n in self._sn(self.student_id)
                              if n["type"] == "assignment_graded"]), 2)

    def test_approve_auto_eval_dedupes_against_manual_grade(self):
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        sid_sub = self._submission_id(aid, self.student_id)
        # manual grade first
        db.grade_student_submission(sid_sub, self.teacher_id, 40, "ok")
        # create pending auto_evaluation with valid fingerprint
        conn = db.get_connection()
        cur = conn.cursor()
        fp = db._eval_fingerprint(cur, sid_sub)
        eval_id = cur.execute(
            "INSERT INTO auto_evaluations (submission_id, assignment_id, "
            "teacher_id, eval_type, status, input_fingerprint) VALUES (?,?,?,?,?,?)",
            (sid_sub, aid, self.teacher_id, "rubric_ai", "pending", fp)).lastrowid
        conn.commit()
        conn.close()
        # approve -> grading applies but NO duplicate notifications
        db.approve_auto_evaluation(eval_id, self.teacher_id, 45, "ai ok")
        for pid in (self.p1, self.p2):
            self.assertEqual(len([n for n in self._pn(pid)
                                  if n["notification_type"] ==
                                  "assignment_graded"]), 1)
        self.assertEqual(len([n for n in self._an()
                              if n["notification_type"] ==
                              "assignment_graded"]), 1)
        self.assertEqual(len([n for n in self._sn(self.student_id)
                              if n["type"] == "assignment_graded"]), 1)

    def test_approve_auto_eval_alone_notifies_once(self):
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        sid_sub = self._submission_id(aid, self.student_id)
        conn = db.get_connection()
        cur = conn.cursor()
        fp = db._eval_fingerprint(cur, sid_sub)
        eval_id = cur.execute(
            "INSERT INTO auto_evaluations (submission_id, assignment_id, "
            "teacher_id, eval_type, status, input_fingerprint) VALUES (?,?,?,?,?,?)",
            (sid_sub, aid, self.teacher_id, "rubric_ai", "pending", fp)).lastrowid
        conn.commit()
        conn.close()
        db.approve_auto_evaluation(eval_id, self.teacher_id, 50, "great")
        for pid in (self.p1, self.p2):
            self.assertEqual(len([n for n in self._pn(pid)
                                  if n["notification_type"] ==
                                  "assignment_graded"]), 1)
        self.assertEqual(len([n for n in self._sn(self.student_id)
                              if n["type"] == "assignment_graded"]), 1)

    # ---------- 4. paper events ----------

    def test_paper_published_fans_out(self):
        pid = self._make_paper()
        db.set_paper_status(pid, self.teacher_id, "approved")
        for p in (self.p1, self.p2):
            rows = [n for n in self._pn(p) if n["notification_type"] ==
                    "paper_published"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["related_question_paper_id"], pid)
        self.assertEqual(self._pn(self.p_other), [])
        self.assertEqual(len([n for n in self._an()
                              if n["notification_type"] ==
                              "paper_published"]), 1)

    def test_paper_submit_and_check_fan_out(self):
        pid = self._make_paper()
        db.set_paper_status(pid, self.teacher_id, "approved")
        conn = db.get_connection()
        qids = [r[0] for r in conn.execute(
            "SELECT id FROM paper_questions WHERE paper_id=?", (pid,))]
        conn.close()
        db.submit_paper_answers(
            self.student_id, pid, {q: "a" for q in qids})
        for p in (self.p1, self.p2):
            rows = [n for n in self._pn(p) if n["notification_type"] ==
                    "paper_submitted"]
            self.assertEqual(len(rows), 1)
        self.assertEqual(len([n for n in self._an()
                              if n["notification_type"] ==
                              "paper_submitted"]), 1)

        # check the submission
        conn = db.get_connection()
        sub_id = conn.execute(
            "SELECT id FROM paper_submissions WHERE paper_id=? AND "
            "student_id=?", (pid, self.student_id)).fetchone()[0]
        marks = {q: 5 for q in qids}
        conn.close()
        db.evaluate_paper_submission(sub_id, self.teacher_id, marks, "Well done")
        for p in (self.p1, self.p2):
            rows = [n for n in self._pn(p) if n["notification_type"] ==
                    "paper_checked"]
            self.assertEqual(len(rows), 1)
            self.assertIn("PASS", rows[0]["message"])
            self.assertIn("Well done", rows[0]["message"])
        self.assertEqual(len([n for n in self._an()
                              if n["notification_type"] ==
                              "paper_checked"]), 1)
        # student message unchanged format (no Result suffix requirement kept)
        stu = [n for n in self._sn(self.student_id)
               if n["type"] == "paper_checked"]
        self.assertEqual(len(stu), 1)

    # ---------- 5. email failure must not affect committed data ----------

    def test_email_failure_does_not_roll_back(self):
        import utils.notification_dispatch as nd
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        sid_sub = self._submission_id(aid, self.student_id)
        with patch.object(nd, "notify_parents_post_commit",
                          side_effect=RuntimeError("smtp down")):
            result = db.grade_student_submission(
                sid_sub, self.teacher_id, 40, "ok")
        self.assertTrue(result)
        # grade + notifications committed despite email failure
        conn = db.get_connection()
        status = conn.execute(
            "SELECT submission_status FROM submissions WHERE id=?",
            (sid_sub,)).fetchone()[0]
        conn.close()
        self.assertEqual(status, "Graded")
        for p in (self.p1, self.p2):
            self.assertEqual(len([n for n in self._pn(p)
                                  if n["notification_type"] ==
                                  "assignment_graded"]), 1)


if __name__ == "__main__":
    unittest.main()
