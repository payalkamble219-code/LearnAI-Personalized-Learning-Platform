import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db

DEFECTIVE_CHECK = {
    "prompt": "Which of the following code snippets correctly adheres to "
              "Python's comment syntax, identifier naming rules, and "
              "output functionality?",
    "options": [
        {"id": "A", "text": "# Set user details\n_user_id = 101\nprint(_user_id)"},
        {"id": "B", "text": "$ Set user details\n1st_user = 101\nprint(1st_user)"},
        {"id": "C", "text": "# Set user details\nuser-id = 101\ninput(user-id)"},
        {"id": "D", "text": "// Set user details\n2nd_user = 101\nprint(2nd_user)"},
    ],
    "correct_answer": "A",
    "explanation": "old",
}


def _lesson_content(check):
    return {
        "title": "Advanced: topic",
        "tagline": "",
        "sections": [],
        "resources": [],
        "check": check,
    }


class RemedialMcqPatchTests(unittest.TestCase):
    """Approved MCQ replacement for the defective stored understanding check."""

    def test_patch_replaces_defective_check(self):
        content = _lesson_content(dict(DEFECTIVE_CHECK))
        out = db._patch_remedial_check(content)
        check = out["check"]
        self.assertIn("comment, a valid identifier", check["prompt"])
        self.assertEqual(check["correct_answer"], "A")
        self.assertEqual([o["id"] for o in check["options"]], ["A", "B", "C", "D"])
        # correct option preserves real newline characters
        self.assertEqual(
            check["options"][0]["text"],
            "# Set user details\n_user_id = 101\nprint(_user_id)")

    def test_patched_options_single_correct(self):
        out = db._patch_remedial_check(_lesson_content(dict(DEFECTIVE_CHECK)))
        texts = {o["id"]: o["text"] for o in out["check"]["options"]}
        compile(texts["A"], "<A>", "exec")  # must be valid Python
        for oid in ("B", "C"):
            with self.assertRaises(SyntaxError, msg=f"option {oid} must be invalid"):
                compile(texts[oid], f"<{oid}>", "exec")
        # D compiles but performs input() instead of printing -> logic error
        self.assertNotIn("print(", texts["D"])
        self.assertIn("input(", texts["D"])

    def test_patch_leaves_other_content_untouched(self):
        other = _lesson_content({
            "prompt": "A different question?",
            "options": [{"id": "A", "text": "_user_id"}],
            "correct_answer": "A",
        })
        out = db._patch_remedial_check(other)
        self.assertEqual(out["check"]["prompt"], "A different question?")
        self.assertEqual(out["check"]["options"][0]["text"], "_user_id")
        # matching prompt but without the code-snippet signature stays untouched
        same_prompt_no_sig = _lesson_content({
            "prompt": DEFECTIVE_CHECK["prompt"],
            "options": [{"id": "A", "text": "plain text"}],
            "correct_answer": "A",
        })
        out2 = db._patch_remedial_check(same_prompt_no_sig)
        self.assertEqual(out2["check"]["options"][0]["text"], "plain text")


class RemedialCheckValidationTests(unittest.TestCase):
    """submit_remedial_check must validate against the patched check."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-remmcq-", ignore_cleanup_errors=True)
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
        self.s1 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SA','sa@x.com','h')").lastrowid
        self.c1 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description) VALUES ('RemC','remc','skill',?,1,"
            "'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        conn.commit()
        conn.close()
        ch = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.topic = db.create_course_topic(
            self.t1, ch, "Comments & Identifiers",
            notes="n", important_concepts="naming")
        # plan parked at level 3 whose stored lesson carries the defective check
        conn = db.get_connection()
        conn.execute("""
            INSERT INTO remedial_plans (
                student_id, topic_id, course_id, status, current_level,
                cycle_count, evidence_json)
            VALUES (?, ?, ?, 'active', 3, 0, '[]')
        """, (self.s1, self.topic, self.c1))
        self.plan_id = conn.execute(
            "SELECT last_insert_rowid()").fetchone()[0]
        conn.execute("""
            INSERT INTO remedial_lessons (
                plan_id, level, cycle, title, content_json, source)
            VALUES (?, 3, 0, 'Advanced', ?, 'gemini')
        """, (self.plan_id, json.dumps(
            _lesson_content(DEFECTIVE_CHECK), ensure_ascii=False)))
        conn.commit()
        conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _status(self):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT status, current_level FROM remedial_plans WHERE id=?",
            (self.plan_id,)).fetchone()
        conn.close()
        return row

    def test_wrong_answer_rejected_and_stays_level3(self):
        result = db.submit_remedial_check(self.s1, self.plan_id, 3, "B")
        self.assertFalse(result["passed"])
        self.assertEqual(result["correct_answer"], "A")
        self.assertEqual(self._status(), ("active", 3))

    def test_correct_answer_completes_plan(self):
        result = db.submit_remedial_check(self.s1, self.plan_id, 3, "A")
        self.assertTrue(result["passed"])
        self.assertTrue(result["plan_completed"])
        self.assertEqual(self._status(), ("lessons_completed", 3))

    def test_unknown_option_rejected(self):
        with self.assertRaises(ValueError):
            db.submit_remedial_check(self.s1, self.plan_id, 3, "Z")

    def test_gemini_source_skips_regeneration(self):
        """A stored 'gemini' lesson must not trigger another API call."""
        plan = db.get_remedial_plan_for_student(
            self.s1, self.plan_id, lessons_cycle=0)
        lesson = next(l for l in plan["lessons"] if l["level"] == 3)
        self.assertEqual(lesson["source"], "gemini")
        # DAO-level: upgrade returns stored gemini content without generating
        with patch(
            "utils.remedial_gen.generate_level_lesson",
            side_effect=AssertionError("must not regenerate"),
        ):
            out = db.upgrade_remedial_lesson(self.s1, self.plan_id, 3)
        self.assertEqual(out["source"], "gemini")
        self.assertEqual(
            out["content"]["check"]["correct_answer"], "A")

    def test_answer_details_single_query_batch(self):
        """Batched question fetch returns identical detail structure."""
        details = db.get_student_topic_quiz_answer_details(self.s1)
        self.assertIsInstance(details, list)  # no attempts -> empty, no error


if __name__ == "__main__":
    unittest.main()
