"""F1 tests: Final Exam schema, paper lifecycle, eligibility, generation."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
import utils.exam_gen as eg


def _mcq(prompt, marks=2, key="A"):
    return {
        "qtype": "mcq", "prompt": prompt, "marks": marks,
        "options": ["opt A", "opt B", "opt C", "opt D"],
        "answer_key": key,
    }


def _short(prompt, marks=5):
    return {
        "qtype": "short", "prompt": prompt, "marks": marks,
        "model_answer": f"Model answer for {prompt}",
        "marking_guide": "Award 1 mark per key point.",
    }


def _long(prompt, marks=10):
    return {
        "qtype": "long", "prompt": prompt, "marks": marks,
        "model_answer": f"Detailed model answer for {prompt}",
        "marking_guide": "Content 5m, structure 3m, examples 2m.",
    }


def _seventy_mark_paper(prefix="Q"):
    """35 MCQs x2 marks = 70 marks."""
    return [_mcq(f"{prefix} mcq {i}") for i in range(35)]


class FinalExamF1Tests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-f1-", ignore_cleanup_errors=True)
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
        db.migrate_add_resource_completion_schema()
        conn = db.get_connection()
        self.t1 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TA','ta@x.com','h')").lastrowid
        self.t2 = conn.execute(
            "INSERT INTO teachers (name,email,password) "
            "VALUES ('TB','tb@x.com','h')").lastrowid
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SA','sa@x.com','h')").lastrowid
        self.s2 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SB','sb@x.com','h')").lastrowid
        # Skill course with a real syllabus (chapter + topic)
        self.c_skill = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description) "
            "VALUES ('SkillC','skillc','skill',?,1,'published','[]','Cat',"
            "'Beginner','Self-paced','d')", (self.t1,)).lastrowid
        # Legacy course — module/progress based, no topics
        self.c_legacy = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description) "
            "VALUES ('LegC','legc','legacy',?,1,'published','[]','Cat',"
            "'Beginner','Self-paced','d')", (self.t1,)).lastrowid
        # Course owned by another teacher
        self.c_other = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description) "
            "VALUES ('OtherC','otherc','skill',?,1,'published','[]','Cat',"
            "'Beginner','Self-paced','d')", (self.t2,)).lastrowid
        for sid in (self.s1, self.s2):
            for cid in (self.c_skill, self.c_legacy):
                conn.execute(
                    "INSERT INTO enrollments (student_id, course_id, "
                    "progress_pct, completed_modules) VALUES (?, ?, 0, '[]')",
                    (sid, cid))
        conn.commit()
        conn.close()
        self.chapter = db.create_course_chapter(self.t1, self.c_skill, "Ch1")
        self.topic = db.create_course_topic(
            self.t1, self.chapter, "Variables",
            notes="Variables store values.", important_concepts="assignment")
        self.topic2 = db.create_course_topic(
            self.t1, self.chapter, "Loops",
            notes="Loops repeat code.", important_concepts="iteration")

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    # ---------- paper creation & validation ----------

    def test_create_draft_70_marks(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Final Exam", _seventy_mark_paper())
        papers = db.get_exam_papers_for_teacher(self.t1)
        self.assertEqual(len(papers), 1)
        self.assertEqual(papers[0]["status"], "draft")
        self.assertEqual(papers[0]["total_marks"], 70)
        self.assertEqual(papers[0]["question_count"], 35)
        qs = db.get_exam_questions(pid, self.t1)
        self.assertEqual(len(qs), 35)
        self.assertEqual(sum(q["marks"] for q in qs), 70)
        self.assertTrue(all(q["answer_key"] or q["model_answer"] for q in qs))

    def test_marks_total_rejected(self):
        for bad_total in (69, 71, 100):
            qs = _seventy_mark_paper()
            qs[0]["marks"] += bad_total - 70
            with self.assertRaises(ValueError):
                db.create_exam_paper_draft(
                    self.t1, self.c_skill, "Bad", qs)
        self.assertEqual(db.get_exam_papers_for_teacher(self.t1), [])

    def test_question_validation(self):
        bad_mcq = _seventy_mark_paper()
        bad_mcq[0] = {"qtype": "mcq", "prompt": "no key", "marks": 2,
                      "options": ["a", "b"]}
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(self.t1, self.c_skill, "X", bad_mcq)
        bad_short = _seventy_mark_paper()
        bad_short[5] = {"qtype": "short", "prompt": "no model", "marks": 5}
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(self.t1, self.c_skill, "X", bad_short)
        bad_type = _seventy_mark_paper()
        bad_type[0]["qtype"] = "essay"
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(self.t1, self.c_skill, "X", bad_type)

    def test_teacher_authorization(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Exam", _seventy_mark_paper())
        # Other teacher cannot read/edit/status the paper
        with self.assertRaises(PermissionError):
            db.get_exam_questions(pid, self.t2)
        with self.assertRaises(PermissionError):
            db.create_exam_paper_draft(
                self.t2, self.c_skill, "Nope", _seventy_mark_paper())
        with self.assertRaises(PermissionError):
            db.set_exam_paper_status(pid, self.t2, "approved")
        qs = db.get_exam_questions(pid, self.t1)
        with self.assertRaises(PermissionError):
            db.update_exam_question(qs[0]["id"], self.t2, prompt="hack")
        with self.assertRaises(PermissionError):
            db.delete_exam_question(qs[0]["id"], self.t2)
        # t2 CAN manage own course
        pid2 = db.create_exam_paper_draft(
            self.t2, self.c_other, "Other Exam", _seventy_mark_paper())
        self.assertIsNotNone(pid2)

    def test_question_editing_and_marks_recompute(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Exam", _seventy_mark_paper())
        qs = db.get_exam_questions(pid, self.t1)
        qid = qs[0]["id"]
        db.update_exam_question(qid, self.t1, prompt="Edited?")
        paper = [p for p in db.get_exam_papers_for_teacher(self.t1)
                 if p["id"] == pid][0]
        self.assertEqual(paper["total_marks"], 70)
        with self.assertRaises(ValueError):
            db.update_exam_question(qid, self.t1, marks=4)
        with self.assertRaises(ValueError):
            db.delete_exam_question(qid, self.t1)
        paper = next(p for p in db.get_exam_papers_for_teacher(self.t1)
                     if p["id"] == pid)
        self.assertEqual(paper["total_marks"], 70)
        self.assertEqual(paper["question_count"], 35)

    # ---------- status transitions ----------

    def _published_paper(self, course=None, prefix="P"):
        pid = db.create_exam_paper_draft(
            self.t1, course or self.c_skill, "Exam",
            _seventy_mark_paper(prefix))
        db.set_exam_paper_status(pid, self.t1, "approved")
        db.set_exam_paper_status(pid, self.t1, "published")
        return pid

    def test_publish_requires_exact_70(self):
        bad = _seventy_mark_paper()
        bad = bad[:34]
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(
                self.t1, self.c_skill, "Exam", bad)

    def test_draft_cannot_be_published_directly(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Exam", _seventy_mark_paper())
        with self.assertRaisesRegex(
            ValueError, "must be approved before it can be published"
        ):
            db.set_exam_paper_status(pid, self.t1, "published")
        paper = next(
            item for item in db.get_exam_papers_for_teacher(self.t1)
            if item["id"] == pid
        )
        self.assertEqual(paper["status"], "draft")

    def test_approved_paper_can_be_published(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Exam", _seventy_mark_paper())
        db.set_exam_paper_status(pid, self.t1, "approved")
        db.set_exam_paper_status(pid, self.t1, "published")
        paper = next(
            item for item in db.get_exam_papers_for_teacher(self.t1)
            if item["id"] == pid
        )
        self.assertEqual(paper["status"], "published")

    def test_unauthorized_teacher_cannot_publish(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Exam", _seventy_mark_paper())
        db.set_exam_paper_status(pid, self.t1, "approved")
        with self.assertRaises(PermissionError):
            db.set_exam_paper_status(pid, self.t2, "published")
        paper = next(
            item for item in db.get_exam_papers_for_teacher(self.t1)
            if item["id"] == pid
        )
        self.assertEqual(paper["status"], "approved")

    def test_publish_retires_previous(self):
        p1 = self._published_paper(prefix="A")
        p2 = self._published_paper(prefix="B")
        papers = {p["id"]: p["status"] for p in db.get_exam_papers_for_teacher(self.t1)}
        self.assertEqual(papers[p1], "retired")
        self.assertEqual(papers[p2], "published")
        # Only one published paper per course
        conn = db.get_connection()
        n = conn.execute(
            "SELECT COUNT(*) FROM exam_papers WHERE course_id = ? "
            "AND status = 'published'", (self.c_skill,)).fetchone()[0]
        conn.close()
        self.assertEqual(n, 1)

    def test_status_transitions(self):
        pid = db.create_exam_paper_draft(
            self.t1, self.c_skill, "Exam", _seventy_mark_paper())
        with self.assertRaises(ValueError):
            db.set_exam_paper_status(pid, self.t1, "bogus")
        db.set_exam_paper_status(pid, self.t1, "approved")
        db.set_exam_paper_status(pid, self.t1, "draft")
        db.set_exam_paper_status(pid, self.t1, "approved")
        db.set_exam_paper_status(pid, self.t1, "retired")
        st = {p["id"]: p["status"] for p in db.get_exam_papers_for_teacher(self.t1)}
        self.assertEqual(st[pid], "retired")

    # ---------- student visibility & key stripping ----------

    def test_student_sees_only_published_without_keys(self):
        pid = self._published_paper()
        # The DAO enforces topic-completion eligibility: s1 must finish the
        # syllabus before the paper is returned at all.
        self.assertIsNone(
            db.get_published_exam_for_student(self.s1, self.c_skill))
        db.set_topic_completion(self.s1, self.topic, True)
        db.set_topic_completion(self.s1, self.topic2, True)
        paper = db.get_published_exam_for_student(self.s1, self.c_skill)
        self.assertIsNotNone(paper)
        self.assertEqual(paper["id"], pid)
        self.assertEqual(len(paper["questions"]), 35)
        for q in paper["questions"]:
            self.assertNotIn("answer_key", q)
            self.assertNotIn("model_answer", q)
            self.assertNotIn("marking_guide", q)
        # Drafts invisible
        db.create_exam_paper_draft(
            self.t1, self.c_legacy, "Draft", _seventy_mark_paper("L"))
        self.assertIsNone(db.get_published_exam_for_student(self.s1, self.c_legacy))
        # Unenrolled student denied
        conn = db.get_connection()
        s3 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SC','sc@x.com','h')").lastrowid
        conn.commit(); conn.close()
        with self.assertRaises(PermissionError):
            db.get_published_exam_for_student(s3, self.c_skill)

    # ---------- eligibility ----------

    def _set_topic_done(self, student_id, topic_id):
        conn = db.get_connection()
        conn.execute(
            "INSERT OR REPLACE INTO topic_progress "
            "(student_id, topic_id, completed, completed_at) "
            "VALUES (?, ?, 1, CURRENT_TIMESTAMP)", (student_id, topic_id))
        conn.commit(); conn.close()

    def test_eligibility_topic_course(self):
        r = db.exam_course_eligible(self.s1, self.c_skill)
        self.assertFalse(r["eligible"])
        self.assertEqual(r["reason"], "topics_incomplete")
        self.assertEqual(r["total_topics"], 2)
        self.assertEqual(r["completed_topics"], 0)
        self._set_topic_done(self.s1, self.topic)
        r = db.exam_course_eligible(self.s1, self.c_skill)
        self.assertFalse(r["eligible"])
        self._set_topic_done(self.s1, self.topic2)
        r = db.exam_course_eligible(self.s1, self.c_skill)
        self.assertTrue(r["eligible"])
        self.assertEqual(r["completed_topics"], 2)

    def test_eligibility_legacy_course(self):
        r = db.exam_course_eligible(self.s1, self.c_legacy)
        self.assertFalse(r["eligible"])
        self.assertEqual(r["reason"], "course_incomplete")
        conn = db.get_connection()
        conn.execute(
            "UPDATE enrollments SET progress_pct = 100 "
            "WHERE student_id = ? AND course_id = ?", (self.s1, self.c_legacy))
        conn.commit(); conn.close()
        r = db.exam_course_eligible(self.s1, self.c_legacy)
        self.assertTrue(r["eligible"])
        # Other student still ineligible
        r = db.exam_course_eligible(self.s2, self.c_legacy)
        self.assertFalse(r["eligible"])

    def test_eligibility_edge_cases(self):
        r = db.exam_course_eligible(self.s1, 99999)
        self.assertFalse(r["eligible"])
        self.assertEqual(r["reason"], "not_enrolled")
        # Unpublished course -> unavailable even if enrolled
        conn = db.get_connection()
        conn.execute(
            "UPDATE courses SET publication_status = 'draft' WHERE id = ?",
            (self.c_legacy,))
        conn.commit(); conn.close()
        r = db.exam_course_eligible(self.s1, self.c_legacy)
        self.assertFalse(r["eligible"])
        self.assertEqual(r["reason"], "course_unavailable")

    # ---------- AI generation ----------

    def _gemini_exam_json(self, n_chapters=1):
        return json.dumps([{
            "qtype": "mcq", "chapter": "Ch1", "topic": "Variables",
            "prompt": f"G mcq {i}?", "options": ["a", "b", "c", "d"],
            "answer_key": "A", "marks": 2,
        } for i in range(35)])

    def test_generate_exam_questions_success(self):
        captured = {}

        def fake(**kw):
            captured["prompt"] = kw["contents"][0]["parts"][0]["text"]
            return (self._gemini_exam_json(), None)

        outline = db.get_course_outline(self.c_skill, teacher_id=self.t1)
        with patch.object(eg, "get_config_value", return_value="k"), \
                patch.object(eg, "call_gemini", side_effect=fake):
            questions, err = eg.generate_exam_questions(
                "SkillC", outline, "Beginner")
        self.assertIsNone(err)
        self.assertEqual(len(questions), 35)
        self.assertEqual(sum(q["marks"] for q in questions), 70)
        self.assertIn("Ch1", captured["prompt"])
        self.assertIn("70", captured["prompt"])
        # chapter/topic titles carried for id resolution
        self.assertEqual(questions[0]["chapter_title"], "Ch1")

    def test_generate_exam_questions_rejects_missing_syllabus_chapter(self):
        with patch.object(eg, "get_config_value", return_value="k"):
            outline = [{
                "title": "Chapter One",
                "learning_objectives": "One",
                "topics": [{"title": "Topic One"}],
            }, {
                "title": "Chapter Two",
                "learning_objectives": "Two",
                "topics": [{"title": "Topic Two"}],
            }]
            raw = [{
                "qtype": "mcq", "chapter": "Chapter One",
                "prompt": f"M{i}", "options": ["a", "b", "c", "d"],
                "answer_key": "A", "marks": 2,
            } for i in range(35)]
            with patch.object(
                eg,
                "call_gemini",
                return_value=(json.dumps(raw), None),
            ):
                questions, error = eg.generate_exam_questions(
                    "Two-Chapter Course", outline, "Mixed")
        self.assertIsNone(questions)
        self.assertEqual(error, "syllabus_coverage")

    def test_generate_exam_questions_failures(self):
        outline = db.get_course_outline(self.c_skill, teacher_id=self.t1)
        with patch.object(eg, "get_config_value", return_value=""):
            q, err = eg.generate_exam_questions("SkillC", outline)
            self.assertIsNone(q)
            self.assertEqual(err, "configuration")
        with patch.object(eg, "get_config_value", return_value="k"), \
                patch.object(eg, "call_gemini", return_value=("not json", None)):
            q, err = eg.generate_exam_questions("SkillC", outline)
            self.assertEqual(err, "malformed")
        bad_marks = json.dumps([_mcq("x", marks=69)])
        with patch.object(eg, "get_config_value", return_value="k"), \
                patch.object(eg, "call_gemini", return_value=(bad_marks, None)):
            q, err = eg.generate_exam_questions("SkillC", outline)
            self.assertEqual(err, "question_count")
        with patch.object(eg, "get_config_value", return_value="k"), \
                patch.object(eg, "call_gemini", return_value=(None, "quota")):
            q, err = eg.generate_exam_questions("SkillC", outline)
            self.assertEqual(err, "quota")
        q, err = eg.generate_exam_questions("SkillC", [])
        self.assertEqual(err, "no_syllabus")

    # ---------- cooldown ----------

    def test_gen_cooldown(self):
        self.assertFalse(db._exam_gen_on_cooldown(self.c_skill, "paper"))
        db._record_exam_gen_failure(self.c_skill, "paper")
        self.assertTrue(db._exam_gen_on_cooldown(self.c_skill, "paper"))
        db._clear_exam_gen_cooldown(self.c_skill, "paper")
        self.assertFalse(db._exam_gen_on_cooldown(self.c_skill, "paper"))


if __name__ == "__main__":
    unittest.main()
