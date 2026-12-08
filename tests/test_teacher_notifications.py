"""Tests for the teacher notification center (isolated temp DB)."""

import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


class TeacherNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-tnotif-")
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
        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('T1','t1@x.com','h')"
        ).lastrowid
        self.other_teacher_id = conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('T2','t2@x.com','h')"
        ).lastrowid
        self.student_id = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S1','s1@x.com','h')"
        ).lastrowid
        self.student2_id = conn.execute(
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

    def _notifs(self, tid):
        return db.get_teacher_notifications(tid, limit=100)

    def _enroll(self, sid):
        db.enroll_student_in_course(sid, self.course_id)

    def _make_assignment(self):
        return db.create_assignment(
            self.teacher_id, self.course_id, "Asg", "desc",
            due_date="2030-01-01")

    def _make_paper(self):
        return db.create_question_paper(
            self.teacher_id, self.course_id, "Topic A", "Easy",
            [{"qtype": "short", "prompt": "Q?", "options": None,
              "answer_key": "a", "model_answer": None, "marks": 5}])

    # 1+2. assignment submission notifies creator only
    def test_assignment_submit_notifies_creator_only(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        mine = self._notifs(self.teacher_id)
        sub_notifs = [n for n in mine if n["type"] == "assignment_submitted"]
        self.assertEqual(len(sub_notifs), 1)
        self.assertEqual(sub_notifs[0]["assignment_id"], aid)
        self.assertIsNotNone(sub_notifs[0]["submission_id"])
        self.assertIn("S1", sub_notifs[0]["message"])
        self.assertEqual(self._notifs(self.other_teacher_id), [])

    # 3. resubmission while Submitted -> no duplicate notification
    def test_assignment_resubmit_no_duplicate_notification(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "v1")
        db.submit_student_assignment(aid, self.student_id, "v2")
        sub_notifs = [n for n in self._notifs(self.teacher_id)
                      if n["type"] == "assignment_submitted"]
        self.assertEqual(len(sub_notifs), 1)

    # 4+5. paper submission notifies paper creator only
    def test_paper_submit_notifies_creator_only(self):
        self._enroll(self.student_id)
        pid = self._make_paper()
        db.set_paper_status(pid, self.teacher_id, "approved")
        conn = db.get_connection()
        qids = [r[0] for r in conn.execute(
            "SELECT id FROM paper_questions WHERE paper_id=?", (pid,))]
        conn.close()
        db.submit_paper_answers(self.student_id, pid, {q: "a" for q in qids})
        mine = [n for n in self._notifs(self.teacher_id)
                if n["type"] == "paper_submitted"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["paper_id"], pid)
        self.assertIsNotNone(mine[0]["paper_submission_id"])
        self.assertEqual(
            [n for n in self._notifs(self.other_teacher_id)
             if n["type"] == "paper_submitted"], [])

    # 6. teacher A cannot read teacher B's notifications
    def test_cross_teacher_read_isolation(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        self.assertEqual(self._notifs(self.other_teacher_id), [])
        self.assertGreater(db.get_unread_teacher_notification_count(
            self.teacher_id), 0)
        self.assertEqual(db.get_unread_teacher_notification_count(
            self.other_teacher_id), 0)

    # 7. cannot mark another teacher's notification read
    def test_cannot_mark_others_read(self):
        # create a real notification via assignment submission
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        nid = self._notifs(self.teacher_id)[0]["id"]
        self.assertFalse(db.mark_teacher_notification_read(nid, self.other_teacher_id))
        self.assertTrue(all(not n["is_read"] for n in self._notifs(self.teacher_id)))

    # 8. mark all read scoped to teacher
    def test_mark_all_scoped(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        self.assertEqual(db.mark_all_teacher_notifications_read(
            self.other_teacher_id), 0)
        self.assertEqual(db.mark_all_teacher_notifications_read(self.teacher_id), 1)
        self.assertEqual(db.get_unread_teacher_notification_count(self.teacher_id), 0)

    # 9. read state persists across re-query
    def test_read_state_persists(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        nid = self._notifs(self.teacher_id)[0]["id"]
        db.mark_teacher_notification_read(nid, self.teacher_id)
        again = db.get_teacher_notifications(self.teacher_id)
        self.assertTrue(again[0]["is_read"])

    # 10. deep-link ids stored
    def test_deep_link_ids(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "code")
        n = [x for x in self._notifs(self.teacher_id)
             if x["type"] == "assignment_submitted"][0]
        self.assertEqual(n["assignment_id"], aid)
        self.assertIsNotNone(n["submission_id"])
        self.assertIsNone(n["paper_id"])

    # 11. student notifications unaffected (regression covered by suite;
    #     here verify student side still works alongside)
    def test_student_notifications_still_work(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        student_notifs = db.get_student_notifications(self.student_id)
        self.assertTrue(any(n["type"] == "assignment_published"
                            for n in student_notifs))

    # 12. grading + resubmission lock unchanged
    def test_grading_and_lock_unchanged(self):
        self._enroll(self.student_id)
        aid = self._make_assignment()
        db.submit_student_assignment(aid, self.student_id, "v1")
        db.submit_student_assignment(aid, self.student_id, "v2")
        sub = db.get_assignment_submissions(aid, self.teacher_id)[0]
        db.grade_student_submission(sub["id"], self.teacher_id, 50, "ok")
        with self.assertRaises(PermissionError):
            db.submit_student_assignment(aid, self.student_id, "v3")

    # 13. paper permissions unchanged
    def test_paper_permissions_unchanged(self):
        self._enroll(self.student_id)
        pid = self._make_paper()
        # draft paper not submittable
        conn = db.get_connection()
        qids = [r[0] for r in conn.execute(
            "SELECT id FROM paper_questions WHERE paper_id=?", (pid,))]
        conn.close()
        with self.assertRaises(PermissionError):
            db.submit_paper_answers(self.student_id, pid, {q: "a" for q in qids})
        db.set_paper_status(pid, self.teacher_id, "approved")
        db.submit_paper_answers(self.student_id, pid, {q: "a" for q in qids})
        # second submission blocked
        with self.assertRaises(PermissionError):
            db.submit_paper_answers(self.student_id, pid, {q: "b" for q in qids})


if __name__ == "__main__":
    unittest.main()
