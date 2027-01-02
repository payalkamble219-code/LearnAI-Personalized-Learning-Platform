"""End-to-end disposable-DB tests for the shared Remedial Learning flow
across published courses regardless of teacher_id or course_type.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db


def _opts(correct="A"):
    return json.dumps([
        {"id": "A", "text": "Option A"},
        {"id": "B", "text": "Option B"},
        {"id": "C", "text": "Option C"},
        {"id": "D", "text": "Option D"},
    ])


def _retest_payload():
    return json.dumps([
        {
            "prompt": f"Fresh Retest Question {i}?",
            "options": ["Right", "Wrong 1", "Wrong 2", "Wrong 3"],
            "correct_answer": "A",
            "explanation": f"Explanation {i}",
        }
        for i in range(10)
    ])


class RemedialPublishedCoursesTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-rempub-", ignore_cleanup_errors=True
        )
        self._patch_db = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db")
        )
        self._patch_email = patch.object(
            db, "dispatch_student_learning_event", return_value=None
        )
        self._patch_db.start()
        self._patch_email.start()
        db.create_tables()
        db.migrate_add_resource_completion_schema()
        db.migrate_remedial_plan_completed_status()

        conn = db.get_connection()
        self.t1 = conn.execute(
            "INSERT INTO teachers (name, email, password) VALUES ('T1', 't1@x.com', 'h')"
        ).lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name, email, password) VALUES ('S1', 's1@x.com', 'h')"
        ).lastrowid
        self.s2 = conn.execute(
            "INSERT INTO students (name, email, password) VALUES ('S2', 's2@x.com', 'h')"
        ).lastrowid

        # Course 1: academic with teacher_id=NULL (like courses 39192..39199)
        self.c_acad = conn.execute(
            """
            INSERT INTO courses (
                title, slug, course_type, teacher_id, is_active,
                publication_status, modules_json, category, level,
                duration, description, quiz_pass_pct_required
            ) VALUES ('Academic Course', 'acad', 'academic', NULL, 1,
                      'published', '[]', 'CS', 'Intermediate', 'Self', 'desc', 80)
            """
        ).lastrowid

        # Course 2: skill with teacher_id=self.t1 (like courses 17639, 47113)
        self.c_skill = conn.execute(
            """
            INSERT INTO courses (
                title, slug, course_type, teacher_id, is_active,
                publication_status, modules_json, category, level,
                duration, description, quiz_pass_pct_required
            ) VALUES ('Skill Course', 'skill', 'skill', ?, 1,
                      'published', '[]', 'AI', 'Beginner', 'Self', 'desc', 80)
            """,
            (self.t1,),
        ).lastrowid

        for cid in (self.c_acad, self.c_skill):
            for sid in (self.s1, self.s2):
                conn.execute(
                    "INSERT INTO enrollments (student_id, course_id, progress_pct, completed_modules) VALUES (?, ?, 0, '[]')",
                    (sid, cid),
                )
        conn.commit()
        conn.close()

        self.acad_data = self._seed_two_topics(self.c_acad)
        self.skill_data = self._seed_two_topics(self.c_skill)

    def tearDown(self):
        self._patch_email.stop()
        self._patch_db.stop()
        self.temp_dir.cleanup()

    def _seed_two_topics(self, course_id):
        conn = db.get_connection()
        ch_id = conn.execute(
            "INSERT INTO course_chapters (course_id, title, position, is_active) VALUES (?, 'Ch1', 0, 1)",
            (course_id,),
        ).lastrowid
        topics = []
        for pos, name in ((0, "Topic 1"), (1, "Topic 2")):
            tid = conn.execute(
                "INSERT INTO course_topics (chapter_id, title, notes, important_concepts, position, is_active) VALUES (?, ?, 'Notes', 'Concepts', ?, 1)",
                (ch_id, f"{name} ({course_id})", pos),
            ).lastrowid
            rids = []
            for cat, rtype in (("notes", "document"), ("videos", "video"), ("examples", "link"), ("exercises", "reading")):
                rids.append(
                    conn.execute(
                        "INSERT INTO topic_resources (topic_id, resource_type, title, url, category) VALUES (?, ?, ?, 'https://example.com', ?)",
                        (tid, rtype, f"{cat} {tid}", cat),
                    ).lastrowid
                )
            qid = conn.execute(
                "INSERT INTO topic_quizzes (topic_id, title, passing_pct, is_active) VALUES (?, ?, 80, 1)",
                (tid, f"Quiz {tid}"),
            ).lastrowid
            qrows = []
            for qpos in range(10):
                qqid = conn.execute(
                    "INSERT INTO topic_quiz_questions (quiz_id, prompt, options_json, correct_answer, explanation, marks, position) VALUES (?, ?, ?, 'A', 'exp', 1, ?)",
                    (qid, f"Prompt {tid}-{qpos}", _opts(), qpos),
                ).lastrowid
                qrows.append(qqid)
            topics.append({"topic_id": tid, "rids": rids, "quiz_id": qid, "qids": qrows})
        conn.commit()
        conn.close()
        return topics

    def _complete_resources(self, student_id, course_id, rids):
        conn = db.get_connection()
        enr_id = conn.execute(
            "SELECT id FROM enrollments WHERE student_id=? AND course_id=?",
            (student_id, course_id),
        ).fetchone()[0]
        conn.close()
        for rid in rids:
            db.mark_topic_resource_completed(student_id, enr_id, rid)

    def _student_xp(self, student_id):
        conn = db.get_connection()
        xp = conn.execute("SELECT xp_points FROM students WHERE id=?", (student_id,)).fetchone()[0]
        conn.close()
        return xp

    def test_direct_pass_8_of_10_unlocks_next_topic(self):
        t1, t2 = self.acad_data[0], self.acad_data[1]
        self._complete_resources(self.s1, self.c_acad, t1["rids"])
        # 8/10 pass
        ans = {str(qid): ("A" if i < 8 else "B") for i, qid in enumerate(t1["qids"])}
        res = db.submit_topic_quiz_attempt(self.s1, t1["quiz_id"], ans)
        self.assertTrue(res["passed"])
        self.assertTrue(res["topic_completed"])
        self.assertFalse(res["remedial_eligible"])

        # Topic 2 is now unlocked for s1, still locked for s2
        self._complete_resources(self.s1, self.c_acad, t2["rids"])
        quiz2 = db.get_topic_quiz_for_student(self.s1, t2["quiz_id"])
        self.assertEqual(len(quiz2["questions"]), 10)
        with self.assertRaises(PermissionError):
            db.get_topic_quiz_for_student(self.s2, t2["quiz_id"])

    def test_fail_triggers_remedial_retest_pass_deactivates_and_isolates_students(self):
        for course_id, data in ((self.c_acad, self.acad_data), (self.c_skill, self.skill_data)):
            t1, t2 = data[0], data[1]
            self._complete_resources(self.s1, course_id, t1["rids"])
            self._complete_resources(self.s2, course_id, t1["rids"])

            # s1 fails Topic 1 quiz with 5/10
            fail_ans = {str(qid): ("A" if i < 5 else "B") for i, qid in enumerate(t1["qids"])}
            fail_res = db.submit_topic_quiz_attempt(self.s1, t1["quiz_id"], fail_ans)
            self.assertFalse(fail_res["passed"])
            self.assertFalse(fail_res["topic_completed"])
            self.assertTrue(fail_res["remedial_eligible"])
            self.assertIsNotNone(fail_res["remedial_plan_id"])

            # Topic 2 remains locked
            with self.assertRaises(PermissionError):
                db.get_topic_quiz_for_student(self.s1, t2["quiz_id"])

            # Create remedial plan (idempotent — no duplicates)
            plan = db.get_or_create_remedial_plan(self.s1, t1["topic_id"])
            plan_again = db.get_or_create_remedial_plan(self.s1, t1["topic_id"])
            self.assertEqual(plan["id"], plan_again["id"])
            self.assertEqual(plan["status"], "active")
            self.assertEqual([l["level"] for l in plan["lessons"]], [1, 2, 3])

            # Student 2 isolation: s2 cannot view s1's plan and sees no plans of their own
            self.assertEqual(
                [p for p in db.get_student_remedial_plans(self.s2) if p["course_id"] == course_id],
                [],
            )
            with self.assertRaises(PermissionError):
                db.get_remedial_plan_for_student(self.s2, plan["id"])

            # Progress through Basic (1) -> Intermediate (2) -> Advanced (3)
            for lvl in (1, 2, 3):
                full = db.get_remedial_plan_for_student(self.s1, plan["id"])
                lesson = next(l for l in full["lessons"] if l["level"] == lvl)
                correct = lesson["content"]["check"]["correct_answer"]
                chk = db.submit_remedial_check(self.s1, plan["id"], lvl, correct)
                self.assertTrue(chk["passed"])

            # Now lessons_completed -> generate retest (idempotent)
            with patch("utils.remedial_gen.get_config_value", return_value="fake-key"), \
                 patch("utils.remedial_gen.call_gemini", return_value=(_retest_payload(), None)):
                retest = db.get_or_create_remedial_retest(self.s1, plan["id"])
                retest_dup = db.get_or_create_remedial_retest(self.s1, plan["id"])
            self.assertEqual(retest["id"], retest_dup["id"])
            self.assertEqual(len(retest["questions"]), 10)

            # Student 2 cannot access or submit s1's retest
            with self.assertRaises(PermissionError):
                db.submit_remedial_quiz_attempt(
                    self.s2, retest["id"], {str(q["id"]): "A" for q in retest["questions"]}
                )

            xp_before = self._student_xp(self.s1)
            # s1 passes retest with 8/10 (80%)
            retest_ans = {
                str(q["id"]): ("A" if i < 8 else "B")
                for i, q in enumerate(retest["questions"])
            }
            retest_res = db.submit_remedial_quiz_attempt(self.s1, retest["id"], retest_ans)
            self.assertTrue(retest_res["passed"])
            self.assertTrue(retest_res["topic_completed"])
            xp_after = self._student_xp(self.s1)
            self.assertGreater(xp_after, xp_before)

            # Terminal state: remedial deactivated, not "lessons_completed" / "Retest ready"
            plans_s1 = db.get_student_remedial_plans(self.s1)
            my_plan = next(p for p in plans_s1 if p["id"] == plan["id"])
            self.assertEqual(my_plan["status"], "completed")
            self.assertIsNone(db.get_remedial_retest_for_student(self.s1, plan["id"]))

            # Topic 2 is now unlocked for s1!
            self._complete_resources(self.s1, course_id, t2["rids"])
            quiz2 = db.get_topic_quiz_for_student(self.s1, t2["quiz_id"])
            self.assertEqual(len(quiz2["questions"]), 10)

            # No duplicate XP if s1 later passes original Topic 1 quiz
            pass_orig = {str(qid): "A" for qid in t1["qids"]}
            db.submit_topic_quiz_attempt(self.s1, t1["quiz_id"], pass_orig)
            self.assertEqual(self._student_xp(self.s1), xp_after)

    def test_legacy_lessons_completed_with_passed_attempt_normalizes_to_completed(self):
        # Simulates pre-migration PG schema where status stayed 'lessons_completed' after pass
        t1 = self.acad_data[0]
        conn = db.get_connection()
        plan_id = conn.execute(
            "INSERT INTO remedial_plans (student_id, topic_id, course_id, status, current_level, cycle_count, evidence_json) VALUES (?, ?, ?, 'lessons_completed', 3, 0, '[]')",
            (self.s1, t1["topic_id"], self.c_acad),
        ).lastrowid
        rq_id = conn.execute(
            "INSERT INTO remedial_quizzes (plan_id, title, passing_pct, is_active) VALUES (?, 'Retest', 80, 0)",
            (plan_id,),
        ).lastrowid
        conn.execute(
            "INSERT INTO remedial_attempts (quiz_id, student_id, answers_json, score, total_marks, percentage, passed) VALUES (?, ?, '{}', 8, 10, 80.0, 1)",
            (rq_id, self.s1),
        )
        conn.commit()
        conn.close()

        plans = db.get_student_remedial_plans(self.s1)
        self.assertEqual(plans[0]["status"], "completed")
        full = db.get_remedial_plan_for_student(self.s1, plan_id)
        self.assertEqual(full["status"], "completed")
        self.assertIsNone(db.get_remedial_retest_for_student(self.s1, plan_id))
