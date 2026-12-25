import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
import utils.learning_insights as li


def _question(prompt, correct="A", n_options=4, marks=1):
    letters = "ABCDEFGH"[:n_options]
    options = [{"id": l, "text": f"{prompt} opt {l}"} for l in letters]
    return {
        "prompt": prompt,
        "options": options,
        "correct_answer": correct,
        "explanation": f"Because {prompt}.",
        "marks": marks,
    }


def _wrong_option(correct="A", n_options=4):
    letters = "ABCDEFGH"[:n_options]
    for l in letters:
        if l != correct:
            return l
    return correct


class CourseQuizWeaknessTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-cqw-", ignore_cleanup_errors=True)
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
        self.s2 = conn.execute(
            "INSERT INTO students (name,email,password) "
            "VALUES ('SB','sb@x.com','h')").lastrowid
        self.c1 = conn.execute(
            "INSERT INTO courses (title, slug, course_type, teacher_id, "
            "is_active, publication_status, modules_json, category, level, duration, description) "
            "VALUES ('Cqw','cqw','skill',?,1,'published','[]','Python','Beginner','Self-paced','d')",
            (self.t1,)).lastrowid
        for sid in (self.s1, self.s2):
            conn.execute(
                "INSERT INTO enrollments (student_id, course_id, progress_pct, "
                "completed_modules) VALUES (?, ?, 0, '[]')", (sid, self.c1))
        conn.commit(); conn.close()
        ch = db.create_course_chapter(self.t1, self.c1, "Ch")
        self.topic = db.create_course_topic(self.t1, ch, "Variables", notes="n")
        self.qids = self._make_quiz(4)

    def tearDown(self):
        for n, v in self._demo.items():
            setattr(db, n, v)
        self._patcher.stop()
        self.temp_dir.cleanup()

    def _make_quiz(self, n_questions, passing_pct=70):
        questions = [_question(f"Q{i+1}?", correct="A") for i in range(n_questions)]
        quiz_id = db.save_topic_quiz(self.t1, self.topic, "Quiz", questions,
                                     passing_pct=passing_pct)
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions "
            "WHERE quiz_id = ? ORDER BY position, id", (quiz_id,)).fetchall()
        conn.close()
        return rows

    def _fresh_topic_quiz(self, n_questions, topic_title="T", passing_pct=70):
        conn = db.get_connection()
        ch_id = conn.execute(
            "SELECT id FROM course_chapters WHERE course_id = ? LIMIT 1",
            (self.c1,)).fetchone()[0]
        conn.close()
        topic = db.create_course_topic(self.t1, ch_id, topic_title, notes="n")
        questions = [_question(f"{topic_title} Q{i+1}?", correct="A")
                     for i in range(n_questions)]
        quiz_id = db.save_topic_quiz(self.t1, topic, "Quiz", questions,
                                     passing_pct=passing_pct)
        conn = db.get_connection()
        rows = conn.execute(
            "SELECT id, correct_answer FROM topic_quiz_questions "
            "WHERE quiz_id = ? ORDER BY position, id", (quiz_id,)).fetchall()
        conn.close()
        return topic, quiz_id, rows

    def _answers(self, qrows, wrong_indexes=()):
        ans = {}
        for i, (qid, correct) in enumerate(qrows):
            ans[str(qid)] = _wrong_option(correct) if i in wrong_indexes else correct
        return ans

    def _ensure_resources_completed(self, student_id, topic_id):
        conn = db.get_connection()
        cur = conn.cursor()
        row = cur.execute(
            "SELECT e.id FROM enrollments e JOIN course_topics t ON 1=1 "
            "JOIN course_chapters ch ON ch.id=t.chapter_id AND ch.course_id=e.course_id "
            "WHERE t.id=? AND e.student_id=?",
            (topic_id, student_id)).fetchone()
        if not row:
            conn.close(); return
        eid = row[0]
        existing = {(r[0] or '').strip().lower() for r in cur.execute("SELECT category FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()}
        for cat, rtype, title in [("notes","document","Notes"),("videos","video","Video"),("examples","link","Example"),("exercises","reading","Exercise")]:
            if cat not in existing:
                cur.execute("INSERT INTO topic_resources (topic_id,resource_type,title,category) VALUES (?,?,?,?)", (topic_id, rtype, title, cat))
        conn.commit()
        rids = [r[0] for r in cur.execute("SELECT id FROM topic_resources WHERE topic_id=?", (topic_id,)).fetchall()]
        for rid in rids:
            cur.execute("INSERT OR IGNORE INTO topic_resource_progress (student_id,enrollment_id,resource_id,completed,completed_at) VALUES (?,?,?,1,CURRENT_TIMESTAMP)", (student_id, eid, rid))
            cur.execute("UPDATE topic_resource_progress SET completed=1, completed_at=CURRENT_TIMESTAMP WHERE student_id=? AND enrollment_id=? AND resource_id=?", (student_id, eid, rid))
        conn.commit(); conn.close()

    def _attempt(self, student_id, quiz_id, qrows, wrong_indexes=()):
        conn = db.get_connection()
        row = conn.execute("SELECT topic_id FROM topic_quizzes WHERE id=?", (quiz_id,)).fetchone()
        conn.close()
        if row:
            self._ensure_resources_completed(student_id, row[0])
        return db.submit_topic_quiz_attempt(
            student_id, quiz_id, self._answers(qrows, wrong_indexes))

    def _insert_raw_attempt(self, student_id, quiz_id, answers_json,
                            percentage=0.0, passed=0):
        conn = db.get_connection()
        cur = conn.execute(
            "INSERT INTO topic_quiz_attempts (quiz_id, student_id, answers_json, "
            "score, total_marks, percentage, passed) VALUES (?,?,?,?,?,?,?)",
            (quiz_id, student_id, answers_json, 0, 4, percentage, passed))
        conn.commit()
        aid = cur.lastrowid
        conn.close()
        return aid

    # ---------- extraction helper ----------

    def test_answer_details_resolve_text_and_correctness(self):
        self._attempt(self.s1, self._quiz_id(), self.qids,
                      wrong_indexes=(0, 2))
        details = db.get_student_topic_quiz_answer_details(self.s1)
        self.assertEqual(len(details), 1)
        att = details[0]
        self.assertEqual(att["course_title"], "Cqw")
        self.assertEqual(att["topic_title"], "Variables")
        self.assertEqual(len(att["questions"]), 4)
        self.assertEqual(att["unmatched_answers"], 0)
        self.assertTrue(att["answers_valid"])
        wrong = [q for q in att["questions"] if not q["is_correct"]]
        right = [q for q in att["questions"] if q["is_correct"]]
        self.assertEqual(len(wrong), 2)
        self.assertEqual(len(right), 2)
        self.assertTrue(wrong[0]["selected_text"])
        self.assertTrue(wrong[0]["correct_text"])
        self.assertTrue(wrong[0]["answered"])

    def _quiz_id(self):
        conn = db.get_connection()
        row = conn.execute(
            "SELECT id FROM topic_quizzes WHERE topic_id = ?",
            (self.topic,)).fetchone()
        conn.close()
        return row[0]

    # ---------- aggregation ----------

    def test_repeated_misses_flag_topic_gap(self):
        # 4 questions; miss Q0 and Q1 in two separate attempts -> 8 seen,
        # 4 missed, 50% accuracy -> confirmed gap.
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertFalse(report["insufficient_data"])
        self.assertEqual(len(report["gaps"]), 1)
        gap = report["gaps"][0]
        self.assertEqual(gap["topic_title"], "Variables")
        self.assertEqual(gap["questions_seen"], 8)
        self.assertEqual(gap["questions_missed"], 4)
        self.assertEqual(gap["accuracy_pct"], 50.0)
        self.assertEqual(gap["attempts"], 2)
        self.assertTrue(gap["samples"])
        self.assertIn("Variables", gap["topic"])
        self.assertIn("Cqw", gap["topic"])

    def test_single_miss_is_watchlist_not_gap(self):
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0,))
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertEqual(report["gaps"], [])
        self.assertEqual(len(report["watchlist"]), 1)
        self.assertEqual(report["watchlist"][0]["questions_missed"], 1)

    def test_two_misses_but_high_accuracy_not_a_gap(self):
        # 10-question quiz; one perfect attempt + one attempt missing 2
        # -> 20 seen, 2 missed, 90% accuracy -> watchlist, not a gap.
        # BigQuiz is the second topic, so Variables must be completed first.
        _, quiz2, qrows = self._fresh_topic_quiz(10, "BigQuiz")
        quiz1 = self._quiz_id()
        self._attempt(self.s1, quiz1, self.qids)  # completes Variables
        self._attempt(self.s1, quiz2, qrows)
        self._attempt(self.s1, quiz2, qrows, wrong_indexes=(0, 1))
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        entry = next(w for w in report["watchlist"]
                     if w["topic_title"] == "BigQuiz")
        self.assertEqual(entry["questions_missed"], 2)
        self.assertEqual(entry["questions_seen"], 20)
        self.assertEqual(entry["accuracy_pct"], 90.0)
        self.assertFalse(any(g["topic_title"] == "BigQuiz"
                             for g in report["gaps"]))

    def test_passed_attempts_still_count_as_evidence(self):
        # All-correct attempts produce seen>0, missed=0 -> not flagged.
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids)
        self._attempt(self.s1, quiz_id, self.qids)
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertEqual(report["gaps"], [])
        self.assertEqual(report["watchlist"], [])
        self.assertEqual(len(report["topic_summary"]), 1)
        self.assertEqual(report["topic_summary"][0]["questions_missed"], 0)

    # ---------- malformed / edge data ----------

    def test_malformed_answers_json_excluded_not_counted(self):
        quiz_id = self._quiz_id()
        self._insert_raw_attempt(self.s1, quiz_id, "{not valid json")
        details = db.get_student_topic_quiz_answer_details(self.s1)
        self.assertEqual(len(details), 1)
        self.assertFalse(details[0]["answers_valid"])
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertTrue(report["insufficient_data"])

    def test_non_dict_answers_json_excluded(self):
        quiz_id = self._quiz_id()
        self._insert_raw_attempt(self.s1, quiz_id, "[1,2,3]")
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertTrue(report["insufficient_data"])

    def test_unknown_question_ids_tolerated(self):
        quiz_id = self._quiz_id()
        answers = {str(qid): correct for qid, correct in self.qids}
        answers["999999"] = "A"
        answers["888888"] = "B"
        self._insert_raw_attempt(self.s1, quiz_id, json.dumps(answers))
        details = db.get_student_topic_quiz_answer_details(self.s1)
        self.assertEqual(details[0]["unmatched_answers"], 2)
        self.assertEqual(len(details[0]["questions"]), 4)
        # all known answers correct -> no weakness
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertEqual(report["gaps"], [])
        self.assertEqual(report["watchlist"], [])

    def test_unanswered_question_counts_as_missed(self):
        quiz_id = self._quiz_id()
        answers = {str(qid): correct for qid, correct in self.qids[:-1]}
        # last question unanswered
        self._insert_raw_attempt(self.s1, quiz_id, json.dumps(answers))
        details = db.get_student_topic_quiz_answer_details(self.s1)
        q = details[0]["questions"][-1]
        self.assertFalse(q["answered"])
        self.assertFalse(q["is_correct"])

    def test_questions_deleted_since_attempt_are_skipped(self):
        quiz_id = self._quiz_id()
        answers = {str(qid): correct for qid, correct in self.qids}
        self._insert_raw_attempt(self.s1, quiz_id, json.dumps(answers))
        # delete the quiz's questions (simulating teacher quiz edit)
        conn = db.get_connection()
        conn.execute("DELETE FROM topic_quiz_questions WHERE quiz_id = ?",
                     (quiz_id,))
        conn.commit(); conn.close()
        details = db.get_student_topic_quiz_answer_details(self.s1)
        self.assertEqual(details[0]["questions"], [])
        self.assertEqual(details[0]["unmatched_answers"], 4)
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertTrue(report["insufficient_data"])

    # ---------- isolation & insufficient data ----------

    def test_no_attempts_returns_insufficient_data(self):
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertTrue(report["insufficient_data"])
        self.assertIn("No topic quiz answer data", report["insufficient_reason"])
        self.assertEqual(report["gaps"], [])
        self.assertEqual(db.get_student_topic_quiz_answer_details(self.s1), [])

    def test_student_isolation(self):
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        # s2 has no attempts
        self.assertEqual(db.get_student_topic_quiz_answer_details(self.s2), [])
        report2 = li.detect_course_quiz_weakness(self.s2, use_gemini=False)
        self.assertTrue(report2["insufficient_data"])
        report1 = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertEqual(len(report1["gaps"]), 1)

    def test_weakness_scoped_per_topic(self):
        # weak topic + clean topic -> only weak one flagged.
        # CleanTopic is second in sequence, so Variables must be completed
        # (a passing attempt) before its quiz can be attempted.
        _, quiz2, qrows2 = self._fresh_topic_quiz(4, "CleanTopic")
        quiz1 = self._quiz_id()
        self._attempt(self.s1, quiz1, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz1, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz1, self.qids)  # pass -> unlock CleanTopic
        self._attempt(self.s1, quiz2, qrows2)
        report = li.detect_course_quiz_weakness(self.s1, use_gemini=False)
        self.assertEqual(len(report["gaps"]), 1)
        self.assertEqual(report["gaps"][0]["topic_title"], "Variables")
        self.assertEqual(len(report["topic_summary"]), 2)

    # ---------- Gemini ----------

    def test_gemini_failure_preserves_deterministic_results(self):
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        with patch.object(li, "get_config_value", return_value="fake-key"), \
             patch.object(li, "call_gemini",
                          side_effect=RuntimeError("API down")):
            report = li.detect_course_quiz_weakness(self.s1, use_gemini=True)
        self.assertIsNone(report["gemini_summary"])
        self.assertEqual(len(report["gaps"]), 1)

    def test_gemini_error_return_preserves_results(self):
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        with patch.object(li, "get_config_value", return_value="fake-key"), \
             patch.object(li, "call_gemini", return_value=("", "rate limited")):
            report = li.detect_course_quiz_weakness(self.s1, use_gemini=True)
        self.assertIsNone(report["gemini_summary"])
        self.assertEqual(len(report["gaps"]), 1)

    def test_gemini_receives_no_student_identifiers(self):
        quiz_id = self._quiz_id()
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        self._attempt(self.s1, quiz_id, self.qids, wrong_indexes=(0, 1))
        captured = {}

        def fake_gemini(api_key, system_prompt, contents):
            captured["prompt"] = contents[0]["parts"][0]["text"]
            return ("summary", "")

        with patch.object(li, "get_config_value", return_value="fake-key"), \
             patch.object(li, "call_gemini", side_effect=fake_gemini):
            report = li.detect_course_quiz_weakness(self.s1, use_gemini=True)
        self.assertEqual(report["gemini_summary"], "summary")
        prompt = captured["prompt"]
        self.assertNotIn("sa@x.com", prompt)
        self.assertNotIn(str(self.s1), prompt)
        self.assertNotIn("SA", prompt.split("Facts")[0])


if __name__ == "__main__":
    unittest.main()
