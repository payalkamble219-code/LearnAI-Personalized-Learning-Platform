"""Tests for the student notification center (isolated temp DB)."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-notif-")
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self._patcher.start()
        # silence optional demo seeds
        self._demo = {n: getattr(db, n) for n in (
            "DEMO_STUDENT_EMAIL", "DEMO_STUDENT_PASSWORD",
            "DEMO_PARENT_EMAIL", "DEMO_PARENT_PASSWORD",
            "DEMO_TEACHER_EMAIL", "DEMO_TEACHER_PASSWORD")}
        for n in self._demo:
            setattr(db, n, "")
        db.create_tables()
        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('T','t@x.com','h')"
        ).lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S1','s1@x.com','h')"
        ).lastrowid
        self.s2 = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S2','s2@x.com','h')"
        ).lastrowid
        self.course_id = conn.execute(
            "SELECT id FROM courses ORDER BY id LIMIT 1").fetchone()[0]
        conn.execute(
            "UPDATE courses SET teacher_id=?, is_active=1, "
            "publication_status='published' WHERE id=?",
            (self.teacher_id, self.course_id))
        conn.commit()
        conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _notifs(self, sid):
        return db.get_student_notifications(sid, limit=100)

    def _make_assignment(self, targets=None):
        return db.create_assignment(
            self.teacher_id, self.course_id, "Asg", "desc",
            due_date="2030-01-01", target_student_ids=targets)

    def _enroll(self, sid):
        db.enroll_student_in_course(sid, self.course_id)

    def _make_paper(self):
        pid = db.create_question_paper(
            self.teacher_id, self.course_id, "Topic A", "Easy",
            [{"qtype": "short", "prompt": "Q?", "options": None,
              "answer_key": "a", "model_answer": None, "marks": 5}])
        return pid

    # --- 1. assignment published: targeted recipients only ---
    def test_assignment_published_targeted(self):
        self._enroll(self.s1)
        self._enroll(self.s2)
        aid = self._make_assignment(targets=[self.s1])
        n1 = self._notifs(self.s1)
        n2 = self._notifs(self.s2)
        self.assertEqual(len(n1), 1)
        self.assertEqual(n1[0]["type"], "assignment_published")
        self.assertEqual(n1[0]["assignment_id"], aid)
        self.assertEqual(len(n2), 0)

    # --- 2. assignment published untargeted: all enrollees ---
    def test_assignment_published_enrolled(self):
        self._enroll(self.s1)
        self._enroll(self.s2)
        aid = self._make_assignment()
        for sid in (self.s1, self.s2):
            ns = self._notifs(sid)
            self.assertEqual(len(ns), 1)
            self.assertEqual(ns[0]["assignment_id"], aid)
        # a third non-enrolled student gets nothing
        conn = db.get_connection()
        s3 = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S3','s3@x.com','h')"
        ).lastrowid
        conn.commit(); conn.close()
        self.assertEqual(len(self._notifs(s3)), 0)

    # --- 3. grading notifies only the graded student ---
    def test_assignment_graded_notifies_student(self):
        self._enroll(self.s1)
        self._enroll(self.s2)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.s1, "code1")
        db.submit_student_assignment(aid, self.s2, "code2")
        subs = {r["student_name"]: r for r in
                db.get_assignment_submissions(aid, self.teacher_id)}
        s1_sub = subs["S1"]["id"]
        s2_sub = subs["S2"]["id"]
        # clear publish notifications to isolate
        conn = db.get_connection()
        conn.execute("DELETE FROM notifications"); conn.commit(); conn.close()
        db.grade_student_submission(s1_sub, self.teacher_id, 60, "Well done")
        n1 = self._notifs(self.s1)
        n2 = self._notifs(self.s2)
        graded = [n for n in n1 if n["type"] == "assignment_graded"]
        self.assertEqual(len(graded), 1)
        self.assertEqual(graded[0]["assignment_id"], aid)
        self.assertEqual(len([n for n in n2 if n["type"] == "assignment_graded"]), 0)

    # --- 4. re-grade creates an update notification, no silent dupes ---
    def test_assignment_regrade_notifies_again(self):
        self._enroll(self.s1)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.s1, "code1")
        sub = db.get_assignment_submissions(aid, self.teacher_id)[0]
        db.grade_student_submission(sub["id"], self.teacher_id, 50, "ok")
        db.grade_student_submission(sub["id"], self.teacher_id, 70, "better")
        graded = [n for n in self._notifs(self.s1) if n["type"] == "assignment_graded"]
        self.assertEqual(len(graded), 2)  # one per deliberate grade action

    # --- 5. paper publish notifies enrollees ---
    def test_paper_published_notifies_enrolled(self):
        self._enroll(self.s1)
        self._enroll(self.s2)
        pid = self._make_paper()
        # creation alone must NOT notify
        self.assertEqual(len(self._notifs(self.s1)), 0)
        db.set_paper_status(pid, self.teacher_id, "approved")
        n1 = [n for n in self._notifs(self.s1) if n["type"] == "paper_published"]
        n2 = [n for n in self._notifs(self.s2) if n["type"] == "paper_published"]
        self.assertEqual(len(n1), 1)
        self.assertEqual(n1[0]["paper_id"], pid)
        self.assertEqual(len(n2), 1)
        # reverting to draft must not notify
        db.set_paper_status(pid, self.teacher_id, "draft")
        self.assertEqual(len([n for n in self._notifs(self.s1)
                              if n["type"] == "paper_published"]), 1)

    # --- 6. paper checked notifies only that student ---
    def test_paper_checked_notifies_student(self):
        self._enroll(self.s1)
        self._enroll(self.s2)
        pid = self._make_paper()
        db.set_paper_status(pid, self.teacher_id, "approved")
        conn = db.get_connection()
        qids = [r[0] for r in conn.execute(
            "SELECT id FROM paper_questions WHERE paper_id=?", (pid,))]
        conn.close()
        answers = {q: "ans" for q in qids}
        sub1 = db.submit_paper_answers(self.s1, pid, answers)
        sub2 = db.submit_paper_answers(self.s2, pid, answers)
        conn = db.get_connection()
        conn.execute("DELETE FROM notifications"); conn.commit(); conn.close()
        marks = {q: 5 for q in qids}
        db.evaluate_paper_submission(sub1, self.teacher_id, marks, "good")
        n1 = [n for n in self._notifs(self.s1) if n["type"] == "paper_checked"]
        n2 = [n for n in self._notifs(self.s2) if n["type"] == "paper_checked"]
        self.assertEqual(len(n1), 1)
        self.assertEqual(n1[0]["paper_id"], pid)
        self.assertEqual(len(n2), 0)

    # --- 7. read/unread persistence + mark all ---
    def test_read_state_and_mark_all(self):
        db.create_notification(self.s1, "test", "T", "M")
        db.create_notification(self.s1, "test", "T2", "M2")
        self.assertEqual(db.get_unread_notification_count(self.s1), 2)
        nid = self._notifs(self.s1)[0]["id"]
        self.assertTrue(db.mark_notification_read(nid, self.s1))
        self.assertEqual(db.get_unread_notification_count(self.s1), 1)
        self.assertEqual(db.mark_all_notifications_read(self.s1), 1)
        self.assertEqual(db.get_unread_notification_count(self.s1), 0)
        # re-query: state persists
        self.assertTrue(all(n["is_read"] for n in self._notifs(self.s1)))

    # --- 8. cross-student isolation ---
    def test_student_cannot_read_others_notifications(self):
        nid = db.create_notification(self.s1, "test", "Private", "secret")
        # mark as other student must not work
        self.assertFalse(db.mark_notification_read(nid, self.s2))
        self.assertEqual(self._notifs(self.s2), [])
        # still unread for owner
        self.assertEqual(db.get_unread_notification_count(self.s1), 1)

    # --- 9. notification carries correct link ids ---
    def test_notification_link_ids(self):
        self._enroll(self.s1)
        aid = self._make_assignment()
        n = self._notifs(self.s1)[0]
        self.assertEqual(n["assignment_id"], aid)
        self.assertIsNone(n["paper_id"])
        pid = self._make_paper()
        db.set_paper_status(pid, self.teacher_id, "approved")
        paper_n = [x for x in self._notifs(self.s1)
                   if x["type"] == "paper_published"][0]
        self.assertEqual(paper_n["paper_id"], pid)
        self.assertIsNone(paper_n["assignment_id"])

    # --- 10. existing workflows unaffected ---
    def test_existing_assignment_workflow(self):
        self._enroll(self.s1)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.s1, "v1")
        db.submit_student_assignment(aid, self.s1, "v2")  # resubmit ok
        sub = db.get_assignment_submissions(aid, self.teacher_id)[0]
        db.grade_student_submission(sub["id"], self.teacher_id, 40, "ok")
        # post-grading resubmission still blocked (prior fix preserved)
        with self.assertRaises(PermissionError):
            db.submit_student_assignment(aid, self.s1, "v3")


if __name__ == "__main__":
    unittest.main()
