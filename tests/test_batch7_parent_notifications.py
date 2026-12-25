"""Batch 7 Task 2: parent/student notification coverage matrix.

Uses isolated temp DB and mocked email transport. No live DB, no migrations,
no real email.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


class Batch7ParentNotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-b7p2-")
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
        # mock email transport
        import utils.notification_dispatch as nd
        self._notification_dispatch = nd
        self._email_calls = []
        def fake_send(student_id, student_name, title, message, notification_type):
            self._email_calls.append({
                "student_id": student_id,
                "student_name": student_name,
                "title": title,
                "message": message,
                "type": notification_type,
            })
            return {"linked": True, "sent": 1, "failed": 0, "skipped": False}
        self._email_patch = patch.object(nd, "send_parent_event_email",
                                         side_effect=lambda **kw: True)
        self._email_patch.start()
        # also patch the higher-level sender to capture policy decisions
        self._send_patch = patch.object(nd, "send_parent_event_emails",
                                        side_effect=fake_send)
        self._send_patch.start()

        conn = db.get_connection()
        self.teacher_id = conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('T','t@x.com','h')"
        ).lastrowid
        self.student_id = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S','s@x.com','h')"
        ).lastrowid
        self.parent_id = conn.execute(
            "INSERT INTO parents (student_id,parent_name,parent_email,password) VALUES (?,?,?,?)",
            (self.student_id, "P", "p@x.com", "h")
        ).lastrowid
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")
        self.course_id = conn.execute(
            """INSERT INTO courses (title,slug,description,category,level,duration,icon,course_type,program_code,
                academic_year,semester_or_year,publication_status,completion_pct_required,quiz_pass_pct_required,
                is_active,teacher_id,modules_json)
               VALUES ('Test Course','test-course','desc','CS','Beginner','1h','📘','skill','', '', '', 'published',100,0,1,?,?)""",
            (self.teacher_id, json.dumps([{"id": 1, "title": "M1"}]))
        ).lastrowid
        self.chapter_id = conn.execute(
            "INSERT INTO course_chapters (course_id,title,description,position,is_active) VALUES (?,?,?,?,1)",
            (self.course_id, "Chapter 1", "d", 1)
        ).lastrowid
        self.topic_id = conn.execute(
            """INSERT INTO course_topics (chapter_id,title,description,learning_objectives,notes,important_concepts,position,is_active)
               VALUES (?,?,?,?,?,?,1,1)""",
            (self.chapter_id, "Topic 1", "d", "obj", "notes", "concepts")
        ).lastrowid
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")
        conn.close()
        db.enroll_student_in_course(self.student_id, self.course_id)

    def tearDown(self):
        self._notification_dispatch.wait_for_email_tasks()
        self._send_patch.stop()
        self._email_patch.stop()
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # helpers
    def _student_notifs(self, ntype=None):
        rows = db.get_student_notifications(self.student_id, limit=200)
        return [r for r in rows if ntype is None or r["type"] == ntype]

    def _parent_notifs(self, ntype=None):
        rows = db.get_parent_notifications(self.parent_id, limit=200)
        return [r for r in rows if ntype is None or r["type"] == ntype]

    def _email_types(self):
        self._notification_dispatch.wait_for_email_tasks()
        return [c["type"] for c in self._email_calls]

    def _seed_topic_quiz(self, topic_id, passing_pct=70, n=1):
        questions = []
        for i in range(n):
            questions.append({
                "prompt": f"Q{i+1}",
                "options": [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}],
                "correct_answer": "a",
                "explanation": "because",
                "marks": 1,
            })
        return db.save_topic_quiz(self.teacher_id, topic_id, "Quiz", questions, passing_pct=passing_pct)

    def _get_topic_for_course(self):
        conn = db.get_connection()
        row = conn.execute(
            """SELECT t.id, t.title FROM course_topics t
               JOIN course_chapters ch ON ch.id=t.chapter_id
               WHERE ch.course_id=? AND t.is_active=1 AND ch.is_active=1
               ORDER BY ch.position, t.position, t.id LIMIT 1""",
            (self.course_id,)).fetchone()
        conn.close()
        if not row:
            return {"id": self.topic_id, "title": "Topic 1"}
        return {"id": row[0], "title": row[1]}

    def _complete_resources_for_topic(self, topic_id):
        """Best-effort: satisfy resource gate when schema supports it.

        Fresh schemas in this codebase treat missing category metadata as
        non-blocking (legacy-compatible path), so no rows is sufficient.
        """
        conn = db.get_connection()
        try:
            rows = conn.execute("SELECT id FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()
            # If schema has no category column/data, are_all_topic_resources_completed returns True.
            return
        finally:
            conn.close()

    def _publish_passing_exam_and_approve(self):
        questions = [
            {"qtype": "mcq", "prompt": f"MCQ {i}", "marks": 2,
             "options": ["A", "B", "C", "D"], "answer_key": "A"}
            for i in range(35)
        ]
        paper_id = db.create_exam_paper_draft(self.teacher_id, self.course_id, "Final Exam", questions)
        db.set_exam_paper_status(paper_id, self.teacher_id, "approved")
        db.set_exam_paper_status(paper_id, self.teacher_id, "published")
        paper = db.get_published_exam_for_student(self.student_id, self.course_id)
        answers = {q["id"]: ("A" if q["qtype"] == "mcq" else "ans") for q in paper["questions"]}
        sub_id = db.submit_exam_attempt(self.student_id, paper_id, answers)
        detail = db.get_exam_submission_detail(sub_id, self.teacher_id)
        db.approve_exam_submission(sub_id, self.teacher_id,
                                   {q["id"]: q["marks"] for q in detail["questions"]},
                                   feedback="ok")
        return paper_id

    def _make_course_fully_complete(self):
        conn = db.get_connection()
        modules = json.loads(conn.execute("SELECT modules_json FROM courses WHERE id=?",
                                          (self.course_id,)).fetchone()[0] or "[]")
        conn.close()
        for m in modules:
            db.update_module_completion(self.student_id, self.course_id, m["id"], True)
        conn = db.get_connection()
        conn.execute("UPDATE enrollments SET progress_pct=100 WHERE student_id=? AND course_id=?",
                     (self.student_id, self.course_id))
        conn.commit(); conn.close()
        # also mark all topics completed to satisfy issue_course_certificate topic-quiz checks
        conn = db.get_connection()
        topic_ids = [r[0] for r in conn.execute(
            """SELECT t.id FROM course_topics t JOIN course_chapters ch ON ch.id=t.chapter_id
               WHERE ch.course_id=?""", (self.course_id,)).fetchall()]
        for tid in topic_ids:
            conn.execute("""INSERT INTO topic_progress(student_id,topic_id,completed,completed_at)
                            VALUES(?,?,1,CURRENT_TIMESTAMP)
                            ON CONFLICT(student_id,topic_id) DO UPDATE SET completed=1,
                            completed_at=COALESCE(topic_progress.completed_at,CURRENT_TIMESTAMP)""",
                         (self.student_id, tid))
        # satisfy quiz_pass_pct_required if any active quiz exists by inserting passing attempts
        quizzes = conn.execute("""SELECT q.id, q.passing_pct FROM topic_quizzes q
            JOIN course_topics t ON t.id=q.topic_id JOIN course_chapters ch ON ch.id=t.chapter_id
            WHERE ch.course_id=? AND q.is_active=1""", (self.course_id,)).fetchall()
        for qid, pct in quizzes:
            conn.execute("""INSERT INTO topic_quiz_attempts(quiz_id,student_id,answers_json,score,total_marks,percentage,passed)
                            VALUES(?,?,'{}',1,1,100.0,1)""", (qid, self.student_id))
        conn.commit(); conn.close()

    # ---- tests ----

    def test_quiz_result_parent_inapp_and_email_and_student(self):
        topic = self._get_topic_for_course()
        qid = self._seed_topic_quiz(topic["id"], passing_pct=70, n=2)
        self._complete_resources_for_topic(topic["id"])
        res = db.submit_topic_quiz_attempt(self.student_id, qid, {"1": "b", "2": "a"})  # 50%
        self.assertFalse(res["passed"])
        self.assertTrue(any(n["type"] == "quiz_result" for n in self._student_notifs()))
        self.assertTrue(any(n["type"] == "quiz_result" for n in self._parent_notifs()))
        self.assertIn("quiz_result", self._email_types())

    def test_remedial_assigned_parent_inapp_no_email(self):
        topic = self._get_topic_for_course()
        qid = self._seed_topic_quiz(topic["id"], passing_pct=70, n=2)
        self._complete_resources_for_topic(topic["id"])
        # fail twice to create confirmed weakness (needs >=2 missed and <80%)
        db.submit_topic_quiz_attempt(self.student_id, qid, {"1": "b", "2": "b"})
        db.submit_topic_quiz_attempt(self.student_id, qid, {"1": "b", "2": "b"})
        plan = db.get_or_create_remedial_plan(self.student_id, topic["id"])
        self.assertTrue(plan["id"])
        self.assertTrue(any(n["type"] == "remedial_assigned" for n in self._student_notifs()))
        self.assertTrue(any(n["type"] == "remedial_assigned" for n in self._parent_notifs()))
        self.assertNotIn("remedial_assigned", self._email_types())

    def test_remedial_retest_result_parent_inapp_and_email(self):
        topic = self._get_topic_for_course()
        qid = self._seed_topic_quiz(topic["id"], passing_pct=70, n=2)
        self._complete_resources_for_topic(topic["id"])
        db.submit_topic_quiz_attempt(self.student_id, qid, {"1": "b", "2": "b"})
        db.submit_topic_quiz_attempt(self.student_id, qid, {"1": "b", "2": "b"})
        plan = db.get_or_create_remedial_plan(self.student_id, topic["id"])
        # complete levels using stored fallback lesson content (no Gemini)
        for level in (1, 2, 3):
            p = db.get_remedial_plan_for_student(self.student_id, plan["id"])
            lesson_row = next(l for l in p["lessons"] if l["level"] == level)
            check = lesson_row["content"]["check"]
            db.submit_remedial_check(self.student_id, plan["id"], level, check["correct_answer"])
        # force a known retest quiz (avoid Gemini dependency)
        conn = db.get_connection()
        conn.execute("INSERT INTO remedial_quizzes(plan_id,title,passing_pct,is_active) VALUES (?,?,80,1)",
                     (plan["id"], "Retest"))
        rqid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        opts = json.dumps([{"id":"a","text":"A"},{"id":"b","text":"B"}])
        for i in range(10):
            conn.execute("""INSERT INTO remedial_quiz_questions(quiz_id,prompt,options_json,correct_answer,explanation,marks,position)
                            VALUES (?,?,?,?,?,?,?)""", (rqid, f"RQ{i+1}", opts, "a", "e", 1, i))
        conn.execute("UPDATE remedial_plans SET status='lessons_completed' WHERE id=?", (plan["id"],))
        conn.commit(); conn.close()
        self._email_calls.clear()
        answers = {str(r["id"]): "a" for r in db.get_remedial_retest_for_student(self.student_id, plan["id"])["questions"]}
        res = db.submit_remedial_quiz_attempt(self.student_id, rqid, answers)
        self.assertTrue(res["passed"])
        self.assertTrue(any(n["type"] == "quiz_result" and "Remedial retest" in (n.get("title") or "") for n in self._student_notifs()))
        parent_retest = [n for n in self._parent_notifs() if n["type"] == "quiz_result" and "Remedial retest" in (n.get("title") or "")]
        self.assertTrue(parent_retest)
        self.assertIn("quiz_result", self._email_types())

    def test_course_completion_student_parent_inapp_and_email(self):
        self._make_course_fully_complete()
        # trigger completion via update_module_completion path? use direct path by calling set up that gives 100
        # call update_module_completion on a module to trigger event: set one module incomplete then complete
        conn = db.get_connection()
        modules = json.loads(conn.execute("SELECT modules_json FROM courses WHERE id=?",
                                          (self.course_id,)).fetchone()[0] or "[]")
        conn.close()
        if modules:
            # make it not 100 then complete last module
            db.update_module_completion(self.student_id, self.course_id, modules[-1]["id"], False)
            self._email_calls.clear()
            conn = db.get_connection()
            # force others completed and progress just below
            conn.execute("UPDATE enrollments SET progress_pct=99 WHERE student_id=? AND course_id=?",
                         (self.student_id, self.course_id))
            conn.commit(); conn.close()
            db.update_module_completion(self.student_id, self.course_id, modules[-1]["id"], True)
        else:
            self.skipTest("seed course has no modules")
        self.assertTrue(any(n["type"] == "course_completed" for n in self._student_notifs()))
        self.assertTrue(any(n["type"] == "course_completed" for n in self._parent_notifs()))
        self.assertIn("course_completed", self._email_types())

    def test_certificate_eligible_parent_inapp_no_email(self):
        self._make_course_fully_complete()
        self._publish_passing_exam_and_approve()
        eligible = [n for n in self._student_notifs() if n["type"] == "certificate_eligible"]
        parent_eligible = [n for n in self._parent_notifs() if n["type"] == "certificate_eligible"]
        self.assertTrue(eligible)
        self.assertTrue(parent_eligible)
        self.assertNotIn("certificate_eligible", self._email_types())

    def test_certificate_approved_parent_inapp_and_email(self):
        self._make_course_fully_complete()
        self._publish_passing_exam_and_approve()
        self._email_calls.clear()
        res = db.approve_certificate_for_course(self.teacher_id, self.student_id, self.course_id, "ok")
        self.assertTrue(res["certificate_code"])
        self.assertTrue(any(n["type"] == "certificate_approved" for n in self._student_notifs()))
        self.assertTrue(any(n["type"] == "certificate_approved" for n in self._parent_notifs()))
        self.assertIn("certificate_approved", self._email_types())
        # issued also happens (separate event) - email policy allows it
        self.assertTrue(any(n["type"] == "certificate_issued" for n in self._student_notifs()))
        self.assertTrue(any(n["type"] == "certificate_issued" for n in self._parent_notifs()))

    def test_topic_completed_student_and_parent_inapp_no_email(self):
        topic = self._get_topic_for_course()
        qid = self._seed_topic_quiz(topic["id"], passing_pct=70, n=2)
        self._complete_resources_for_topic(topic["id"])
        self._email_calls.clear()
        res = db.submit_topic_quiz_attempt(self.student_id, qid, {"1": "a", "2": "a"})  # 100%
        self.assertTrue(res["topic_completed"])
        self.assertTrue(any(n["type"] == "topic_completed" for n in self._student_notifs()))
        self.assertTrue(any(n["type"] == "topic_completed" for n in self._parent_notifs()))
        self.assertNotIn("topic_completed", self._email_types())


if __name__ == "__main__":
    unittest.main()
