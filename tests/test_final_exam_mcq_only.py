import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
import utils.exam_gen as exam_gen


def mcq(i=0, marks=2, options=None, answer_key="A", qtype="mcq"):
    return {
        "qtype": qtype,
        "prompt": f"Question {i}",
        "marks": marks,
        "options": options if options is not None else ["A text", "B text", "C text", "D text"],
        "answer_key": answer_key,
    }


def paper(count=35):
    return [mcq(i) for i in range(count)]


class FinalExamMCQOnlyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-mcq-only-", ignore_cleanup_errors=True)
        self.patch_db = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db"))
        self.patch_db.start()
        db.create_tables()
        conn = db.get_connection()
        self.teacher = conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('T','t@x','h')"
        ).lastrowid
        self.other = conn.execute(
            "INSERT INTO teachers (name,email,password) VALUES ('O','o@x','h')"
        ).lastrowid
        self.student = conn.execute(
            "INSERT INTO students (name,email,password) VALUES ('S','s@x','h')"
        ).lastrowid
        self.course = conn.execute(
            "INSERT INTO courses (title,slug,course_type,teacher_id,is_active,"
            "publication_status,modules_json,category,level,duration,description)"
            " VALUES ('Course','course','skill',?,1,'published','[]','Cat','Mixed','Self','d')",
            (self.teacher,),
        ).lastrowid
        conn.commit()
        conn.close()

    def tearDown(self):
        self.patch_db.stop()
        self.temp_dir.cleanup()

    def test_exactly_35_valid_mcqs_pass(self):
        pid = db.create_exam_paper_draft(
            self.teacher, self.course, "Final", paper())
        qs = db.get_exam_questions(pid, self.teacher)
        self.assertEqual(len(qs), 35)
        self.assertTrue(all(q["qtype"] == "mcq" for q in qs))
        self.assertTrue(all(len(q["options"]) == 4 for q in qs))
        self.assertTrue(all(q["marks"] == 2 for q in qs))
        self.assertEqual(sum(q["marks"] for q in qs), 70)

    def test_34_and_36_questions_rejected(self):
        for count in (34, 36):
            with self.subTest(count=count), self.assertRaises(ValueError):
                db.create_exam_paper_draft(
                    self.teacher, self.course, "Bad", paper(count))

    def test_mixed_short_and_long_rejected(self):
        for qtype in ("short", "long"):
            bad = paper()
            bad[10] = mcq(10, qtype=qtype)
            with self.subTest(qtype=qtype), self.assertRaises(ValueError):
                db.create_exam_paper_draft(
                    self.teacher, self.course, "Mixed", bad)

    def test_three_and_five_options_rejected(self):
        for options in (
            ["A", "B", "C"],
            ["A", "B", "C", "D", "E"],
        ):
            bad = paper()
            bad[0]["options"] = options
            with self.assertRaises(ValueError):
                db.create_exam_paper_draft(
                    self.teacher, self.course, "Options", bad)

    def test_duplicate_options_exact_rejected(self):
        bad = paper()
        bad[0]["options"] = ["Delhi", "Mumbai", "Delhi", "Pune"]
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(
                self.teacher, self.course, "DupExact", bad)

    def test_duplicate_options_case_insensitive_rejected(self):
        bad = paper()
        bad[0]["options"] = ["Delhi", "delhi", "Mumbai", "Pune"]
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(
                self.teacher, self.course, "DupCase", bad)

    def test_duplicate_options_whitespace_rejected(self):
        bad = paper()
        bad[0]["options"] = ["Delhi", " Delhi ", "Mumbai", "Pune"]
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(
                self.teacher, self.course, "DupWS", bad)

    def test_unique_options_accepted(self):
        pid = db.create_exam_paper_draft(
            self.teacher, self.course, "Unique", paper())
        qs = db.get_exam_questions(pid, self.teacher)
        self.assertEqual(len(qs), 35)
        self.assertTrue(all(len(q["options"]) == 4 for q in qs))

    def test_duplicate_options_in_one_question_rejected(self):
        bad = paper()
        bad[3]["options"] = ["Alpha", "Beta", "Alpha", "Gamma"]
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(
                self.teacher, self.course, "DupOne", bad)

    def test_generator_rejects_duplicate_options(self):
        bad = [mcq(i) for i in range(35)]
        bad[0]["options"] = ["Delhi", "delhi", "Mumbai", "Pune"]
        questions, error = exam_gen._validate_exam_questions(bad)
        self.assertIsNone(questions)
        self.assertEqual(error, "invalid_options")

    def test_generator_accepts_unique_options(self):
        questions, error = exam_gen._validate_exam_questions(paper())
        self.assertIsNone(error)
        self.assertEqual(len(questions), 35)

    def test_missing_and_multiple_answers_rejected(self):
        for key in (None, "", "A,B", ["A", "B"]):
            bad = paper()
            bad[0]["answer_key"] = key
            with self.subTest(key=key), self.assertRaises(ValueError):
                db.create_exam_paper_draft(
                    self.teacher, self.course, "Answer", bad)

    def test_wrong_marks_and_total_rejected(self):
        for marks in (1, 3):
            bad = paper()
            bad[0]["marks"] = marks
            with self.subTest(marks=marks), self.assertRaises(ValueError):
                db.create_exam_paper_draft(
                    self.teacher, self.course, "Marks", bad)
        bad = paper()
        bad[0]["marks"] = 2
        bad[-1]["marks"] = 2
        bad.append(mcq(35, marks=1))
        with self.assertRaises(ValueError):
            db.create_exam_paper_draft(
                self.teacher, self.course, "Total", bad)

    def test_edit_add_delete_and_publish_validation(self):
        pid = db.create_exam_paper_draft(
            self.teacher, self.course, "Draft", paper())
        qs = db.get_exam_questions(pid, self.teacher)
        with self.assertRaises(ValueError):
            db.update_exam_question(qs[0]["id"], self.teacher, marks=3)
        with self.assertRaises(ValueError):
            db.update_exam_question(
                qs[0]["id"], self.teacher, options=["A", "B", "C"])
        with self.assertRaises(ValueError):
            db.update_exam_question(
                qs[0]["id"], self.teacher, answer_key="A,B")
        with self.assertRaises(ValueError):
            db.update_exam_question(
                qs[0]["id"], self.teacher, qtype="short")
        with self.assertRaises(ValueError):
            db.delete_exam_question(qs[0]["id"], self.teacher)
        with self.assertRaises(ValueError):
            db.add_exam_question(pid, self.teacher, mcq(99))
        db.set_exam_paper_status(pid, self.teacher, "approved")
        db.set_exam_paper_status(pid, self.teacher, "published")

    def test_unauthorized_teacher_cannot_publish(self):
        pid = db.create_exam_paper_draft(
            self.teacher, self.course, "Draft", paper())
        db.set_exam_paper_status(pid, self.teacher, "approved")
        with self.assertRaises(PermissionError):
            db.set_exam_paper_status(pid, self.other, "published")
        paper_row = next(
            p for p in db.get_exam_papers_for_teacher(self.teacher)
            if p["id"] == pid
        )
        self.assertEqual(paper_row["status"], "approved")

    def test_paper_one_is_legacy_compatible(self):
        conn = db.get_connection()
        conn.execute(
            "INSERT INTO courses (id,title,slug,course_type,teacher_id,is_active,"
            "publication_status,modules_json,category,level,duration,description)"
            " VALUES (39193,'Python for Data Science','py-ds','skill',?,1,"
            "'published','[]','Cat','Mixed','Self','d')",
            (self.teacher,),
        )
        conn.execute(
            "INSERT INTO exam_papers (id,teacher_id,course_id,title,status,"
            "total_marks,generated_by) VALUES (1,?,39193,'Legacy','published',70,'manual')",
            (self.teacher,),
        )
        conn.execute(
            "INSERT INTO exam_questions (paper_id,qtype,prompt,marks,position)"
            " VALUES (1,'short','Legacy short',5,0)"
        )
        conn.execute(
            "INSERT INTO exam_questions (paper_id,qtype,prompt,marks,position)"
            " VALUES (1,'long','Legacy long',10,1)"
        )
        conn.commit()
        conn.close()
        qs = db.get_exam_questions(1, self.teacher)
        self.assertEqual(len(qs), 2)
        db.update_exam_question(qs[0]["id"], self.teacher, prompt="Legacy edited")
        db.set_exam_paper_status(1, self.teacher, "approved")
        db.set_exam_paper_status(1, self.teacher, "published")

    def test_generator_prompt_and_validation_are_mcq_only(self):
        raw = [mcq(i) for i in range(35)]
        questions, error = exam_gen._validate_exam_questions(raw)
        self.assertIsNone(error)
        self.assertEqual(len(questions), 35)
        invalid = [mcq(i) for i in range(34)]
        questions, error = exam_gen._validate_exam_questions(invalid)
        self.assertIsNone(questions)
        self.assertEqual(error, "question_count")
        with patch.object(exam_gen, "get_config_value", return_value="k"), \
                patch.object(exam_gen, "call_gemini",
                             return_value=(None, "provider")):
            questions, error = exam_gen.generate_exam_questions(
                "Course", [{"title": "Ch1", "topics": [{"title": "T1"}]}])
        self.assertIsNone(questions)
        self.assertEqual(error, "provider")


if __name__ == "__main__":
    unittest.main()
