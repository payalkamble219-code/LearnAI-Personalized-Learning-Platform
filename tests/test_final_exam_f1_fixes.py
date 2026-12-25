"""F1 defect-fix tests: legacy modules_json syllabus fallback + teacher nav."""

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
        "options": ["opt A", "opt B", "opt C", "opt D"], "answer_key": key,
    }


def _short(prompt, marks=5):
    return {
        "qtype": "short", "prompt": prompt, "marks": marks,
        "model_answer": f"Model answer for {prompt}",
        "marking_guide": "guide",
    }


def _long(prompt, marks=10):
    return {
        "qtype": "long", "prompt": prompt, "marks": marks,
        "model_answer": f"Model answer for {prompt}",
        "marking_guide": "guide",
    }


def _seventy(prefix="Q"):
    return [_mcq(f"{prefix} mcq {i}") for i in range(35)]


def _gemini_json(prefix="G"):
    """Valid Gemini-style payload: 35x2 = 70."""
    return json.dumps([{
        "qtype": "mcq", "chapter": "M1", "prompt": f"{prefix}mcq{i}?",
        "options": ["a", "b", "c", "d"], "answer_key": "A", "marks": 2,
    } for i in range(35)])


class LegacySyllabusFallbackTests(unittest.TestCase):
    """Defect 1: legacy courses store syllabus in modules_json."""

    MODULE_SETS = [
        ["Intro & Setup", "Core Syntax", "Functions", "OOP", "Projects"],
        ["Data Types", "Control Flow", "Collections", "Modules", "Practice"],
        ["Variables", "Conditions", "Loops", "Strings", "Files"],
        ["Basics", "Operators", "Decisions", "Iteration", "Functions"],
        ["Setup", "Syntax", "Structures", "Algorithms", "Capstone"],
        ["Foundations", "Intermediate", "Advanced Topics", "Review", "Exam Prep"],
    ]

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-fix-", ignore_cleanup_errors=True)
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
        self.legacy_ids = []
        for i, modules in enumerate(self.MODULE_SETS):
            cid = conn.execute(
                "INSERT INTO courses (title, slug, course_type, teacher_id, "
                "is_active, publication_status, modules_json, category, level, "
                "duration, description, learning_objectives) "
                "VALUES (?, ?, 'legacy', ?, 1, 'published', ?, 'Cat', "
                "'Beginner', 'Self-paced', ?, ?)",
                (f"Legacy{i}", f"legacy{i}", self.t1,
                 json.dumps([{"id": j + 1, "title": m, "duration": "30 min",
                              "completed": False}
                             for j, m in enumerate(modules)]),
                 f"Description for Legacy{i} covering core skills.",
                 f"Objectives for Legacy{i}.")).lastrowid
            self.legacy_ids.append(cid)
        conn.commit(); conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _course_record(self, cid):
        courses = [c for c in db.get_teacher_courses(self.t1)
                   if c["id"] == cid]
        self.assertEqual(len(courses), 1)
        return courses[0]

    def test_fallback_text_all_six_legacy_courses(self):
        for cid in self.legacy_ids:
            course = self._course_record(cid)
            text = eg.syllabus_fallback_text(course)
            self.assertTrue(text.strip(), f"empty fallback for course {cid}")
            # every module title must appear
            for m in json.loads(course["modules_json"] if isinstance(
                    course.get("modules"), str) else json.dumps(course["modules"])):
                self.assertIn(m["title"], text)
            self.assertIn("Description for", text)
            self.assertIn("Objectives for", text)

    def test_fallback_text_empty_when_nothing(self):
        self.assertEqual(eg.syllabus_fallback_text({}), "")
        self.assertEqual(eg.syllabus_fallback_text(
            {"modules": [], "description": "", "learning_objectives": ""}), "")
        # modules as raw JSON string also works
        text = eg.syllabus_fallback_text(
            {"modules": '[{"title": "Only Module"}]', "description": "d"})
        self.assertIn("Only Module", text)
        self.assertIn("d", text)

    def test_generate_with_fallback_all_six(self):
        captured = []

        def fake(**kw):
            captured.append(kw["contents"][0]["parts"][0]["text"])
            return (_gemini_json(), None)

        with patch.object(eg, "get_config_value", return_value="k"), \
                patch.object(eg, "call_gemini", side_effect=fake):
            for cid in self.legacy_ids:
                course = self._course_record(cid)
                # legacy courses have no chapters -> outline is empty
                qs, err = eg.generate_exam_questions(
                    course["title"], [], course.get("level") or "Mixed",
                    fallback_syllabus=eg.syllabus_fallback_text(course))
                self.assertIsNone(err, f"course {cid}: {err}")
                self.assertEqual(sum(q["marks"] for q in qs), 70)
                self.assertEqual(len(qs), 35)
        # prompt actually contained module titles
        self.assertTrue(any("Module:" in p for p in captured))

    def test_structured_outline_still_preferred(self):
        conn = db.get_connection()
        cid = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, "
            "duration, description) "
            "VALUES ('SkillX','skillx','skill',?,1,'published','[]','Cat',"
            "'Beginner','Self-paced','d')", (self.t1,)).lastrowid
        conn.commit(); conn.close()
        chapter = db.create_course_chapter(self.t1, cid, "ChX")
        db.create_course_topic(self.t1, chapter, "TopicX")
        outline = db.get_course_outline(cid, teacher_id=self.t1)
        self.assertTrue(outline)
        structured_payload = json.loads(_gemini_json())
        for question in structured_payload:
            question["chapter"] = "ChX"
            question["topic"] = "TopicX"
        with patch.object(eg, "get_config_value", return_value="k"), \
                patch.object(eg, "call_gemini",
                             return_value=(json.dumps(structured_payload), None)) as mock:
            qs, err = eg.generate_exam_questions(
                "SkillX", outline, "Mixed",
                fallback_syllabus="SHOULD NOT BE USED")
        self.assertIsNone(err)
        prompt = mock.call_args.kwargs["contents"][0]["parts"][0]["text"]
        self.assertIn("ChX", prompt)
        self.assertNotIn("SHOULD NOT BE USED", prompt)

    def test_no_syllabus_error(self):
        with patch.object(eg, "get_config_value", return_value="k"):
            qs, err = eg.generate_exam_questions("Empty", [], "Mixed")
            self.assertIsNone(qs)
            self.assertEqual(err, "no_syllabus")
            qs, err = eg.generate_exam_questions(
                "Empty", [], "Mixed", fallback_syllabus="   ")
            self.assertEqual(err, "no_syllabus")


class TeacherExamNavTests(unittest.TestCase):
    """Defect 2: teacher_exams reachable without a student session."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-exam-nav-", ignore_cleanup_errors=True)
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
        conn.commit(); conn.close()

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _view_path(self):
        return str(Path(__file__).resolve().parents[1]
                   / "views" / "teacher_exams.py")

    def test_teacher_without_student_account_renders(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(self._view_path(), default_timeout=60)
        at.session_state["teacher_logged_in"] = True
        at.session_state["teacher_user"] = {
            "id": self.t1, "name": "TA", "department": "AI"}
        # deliberately NO student session keys
        at.run()
        self.assertFalse(at.exception, at.exception)
        labels = [str(b.label) for b in at.button]
        self.assertTrue(
            any("Generate 70-mark draft" in l for l in labels)
            or any("no managed courses" in str(m.value).lower()
                   for m in at.info),
            f"expected exam UI, buttons={labels[:8]}")

    def test_student_cannot_access_teacher_management(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file(self._view_path(), default_timeout=60)
        at.session_state["logged_in"] = True
        at.session_state["user"] = {"id": self.s1, "name": "SA"}
        # teacher_user intentionally absent
        at.run()
        # page must not render management UI
        labels = [str(b.label) for b in at.button]
        self.assertFalse(
            any("Generate 70-mark draft" in l for l in labels),
            "student saw teacher exam generation UI")
        errors = [str(e.value) for e in at.error]
        self.assertTrue(
            any("instructor session" in e.lower() for e in errors),
            f"expected auth error, got {errors}")

    def test_app_py_registers_page_in_auth_pages(self):
        src = Path(__file__).resolve().parents[1].joinpath("app.py").read_text(
            encoding="utf-8")
        auth_idx = src.index("auth_pages = [")
        student_idx = src.index("student_pages = [")
        teacher_idx = src.index("teacher_pages = [")
        parent_idx = src.index("parent_pages = [")
        # Public/auth navigation exposes the Final Examinations entry through
        # final_exams_public_page, and the teacher workspace exposes Final Exam
        # Management. The student workspace must not contain the teacher page.
        auth_block = src[auth_idx:student_idx]
        self.assertIn("final_exams_public_page", auth_block,
                      "Final Examinations missing from auth_pages")
        teacher_block = src[teacher_idx:parent_idx]
        self.assertIn('"views/teacher_exams.py"', teacher_block,
                      "teacher_exams missing from teacher_pages")
        with self.assertRaises(ValueError):
            src.index('"views/teacher_exams.py"', student_idx, teacher_idx)


if __name__ == "__main__":
    unittest.main()
