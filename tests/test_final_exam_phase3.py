"""Phase 3 Final Exam tests: proctoring suspicious-event thresholds,
teacher-facing pause/retake recommendations, and spoken-warning guards.

Proposals are recommendations only — tests verify nothing is applied
automatically and only authorized teachers can read them.
"""

import unittest
from pathlib import Path

import database.data as db
from tests.test_final_exam_phase1 import ExamPhase1Base


SUSPICIOUS = ["tab_hidden", "window_blur", "page_exit"]
BENIGN = ["heartbeat", "media_granted", "media_denied", "media_error",
          "tab_visible", "window_focus", "network_offline", "network_online",
          "session_start"]


def _events(types):
    return [{"type": t, "ts": "2026-01-01T00:00:00Z"} for t in types]


class TestSuspiciousEventCounting(ExamPhase1Base):
    def test_only_suspicious_types_are_counted(self):
        db.record_exam_proctoring_events(
            self.student, self.paper_id,
            _events(BENIGN + ["tab_hidden", "window_blur"]))
        self.assertEqual(
            db.count_suspicious_proctoring_events(
                self.student, self.paper_id), 2)

    def test_benign_events_never_count(self):
        db.record_exam_proctoring_events(
            self.student, self.paper_id, _events(BENIGN))
        self.assertEqual(
            db.count_suspicious_proctoring_events(
                self.student, self.paper_id), 0)

    def test_count_ignores_other_students_and_papers(self):
        db.record_exam_proctoring_events(
            self.student, self.paper_id, _events(["tab_hidden"]))
        self.assertEqual(
            db.count_suspicious_proctoring_events(
                self.student, self.paper_id + 999), 0)


class TestProctoringRecommendation(ExamPhase1Base):
    def _record_n(self, n):
        # rotate through the three suspicious types
        db.record_exam_proctoring_events(
            self.student, self.paper_id,
            _events([SUSPICIOUS[i % 3] for i in range(n)]))

    def test_below_threshold_no_recommendation(self):
        self._record_n(1)
        rec = db.get_exam_proctoring_recommendation(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(rec["level"], "none")
        self.assertEqual(rec["suspicious_events"], 1)
        self.assertEqual(rec["message"], "")

    def test_two_events_propose_pause(self):
        self._record_n(2)
        rec = db.get_exam_proctoring_recommendation(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(rec["level"], "pause")
        self.assertIn("10-minute pause", rec["message"])
        self.assertIn("recommendation only", rec["message"])

    def test_three_events_still_pause(self):
        self._record_n(3)
        rec = db.get_exam_proctoring_recommendation(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(rec["level"], "pause")

    def test_four_events_pause_boundary(self):
        # spec: 2-3 -> pause, >4 -> retake; 4 stays in the pause band
        self._record_n(4)
        rec = db.get_exam_proctoring_recommendation(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(rec["level"], "pause")

    def test_five_events_propose_retake(self):
        self._record_n(5)
        rec = db.get_exam_proctoring_recommendation(
            self.student, self.paper_id, self.teacher)
        self.assertEqual(rec["level"], "retake")
        self.assertIn("retake", rec["message"])

    def test_recommendation_is_teacher_only(self):
        self._record_n(6)
        with self.assertRaises(PermissionError):
            db.get_exam_proctoring_recommendation(
                self.student, self.paper_id, self.other_teacher)
        # a non-teacher id (no teachers row) must be rejected
        with self.assertRaises((PermissionError, ValueError)):
            db.get_exam_proctoring_recommendation(
                self.student, self.paper_id, 999999)

    def test_recommendation_never_applies_action(self):
        self._record_n(6)
        db.get_exam_proctoring_recommendation(
            self.student, self.paper_id, self.teacher)
        # no retake authorization may be created by the recommendation
        self.assertIsNone(db.get_exam_retake_authorization(
            self.student, self.paper_id))


class TestSpokenWarningGuard(unittest.TestCase):
    """Static regression guard: the proctor component must keep the
    speechSynthesis spoken-warning path (D3). Audio itself is verified in
    browser/manual checks — it cannot run under unittest."""

    def test_component_contains_spoken_warning(self):
        html = (Path(__file__).resolve().parent.parent
                / "static" / "exam_proctor" / "index.html")
        text = html.read_text(encoding="utf-8")
        self.assertIn("speechSynthesis", text)
        self.assertIn("SpeechSynthesisUtterance", text)
        self.assertIn(".speak(", text)


if __name__ == "__main__":
    unittest.main()
