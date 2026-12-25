import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database.data as db
from utils import notification_dispatch as nd


class EmailQueueTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="learnai-email-queue-")
        self.addCleanup(self._tmp.cleanup)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self._tmp.name) / "queue.db"))
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        db.create_tables()
        self.student_id = db.register_student(
            "Queue Student", "queue.student@example.test", "pw")
        ok, message, _ = db.register_parent(
            "Queue Parent", "queue.parent@example.test", "pw", self.student_id)
        self.assertTrue(ok, message)

    def _recipients(self):
        conn = db.get_connection()
        try:
            return [row[0] for row in conn.execute(
                "SELECT recipient FROM email_queue ORDER BY id").fetchall()]
        finally:
            conn.close()

    def test_create_tables_does_not_apply_email_queue_migration(self):
        with tempfile.TemporaryDirectory(prefix="learnai-noqueue-") as folder:
            with patch.object(db, "DB_PATH", str(Path(folder) / "plain.db")):
                db.create_tables()
                self.assertFalse(db.email_queue_available())

    def test_enqueue_is_idempotent_and_stats_track_status(self):
        db.create_email_queue_schema()
        first = db.enqueue_email_message(
            "evt-1", "Student@Example.test", "Quiz", "Body", "quiz_result")
        second = db.enqueue_email_message(
            "evt-1", "student@example.test", "Quiz", "Body", "quiz_result")
        self.assertTrue(first["queued"])
        self.assertFalse(second["queued"])
        self.assertEqual(first["id"], second["id"])

        stats = db.get_email_queue_stats()
        self.assertEqual(stats["queued"], 1)
        self.assertTrue(stats["available"])

        claimed = db.claim_due_email_messages()
        self.assertEqual(len(claimed), 1)
        db.complete_email_message(claimed[0]["id"], "sent")
        stats = db.get_email_queue_stats()
        self.assertEqual(stats["sent"], 1)

    def test_retry_uses_backoff_and_cap(self):
        db.create_email_queue_schema()
        db.enqueue_email_message("evt-retry", "a@example.test", "S", "B")
        claimed = db.claim_due_email_messages()
        self.assertEqual(len(claimed), 1)
        db.retry_email_message(claimed[0]["id"], "temporary", 2)
        self.assertEqual(db.claim_due_email_messages(now=0), [])
        stats = db.get_email_queue_stats()
        self.assertEqual(stats["queued"], 1)
        self.assertEqual(stats["sent"], 0)

    def test_quiz_event_queues_student_and_linked_parent_once(self):
        db.create_email_queue_schema()
        with patch.object(
                nd, "send_queue_email",
                return_value=(False, "suppressed", "suppressed")):
            first = nd.queue_event_emails(
                self.student_id, "quiz_result", "Quiz result",
                "Scored 8/10", event_key="attempt:1")
            second = nd.queue_event_emails(
                self.student_id, "quiz_result", "Quiz result",
                "Scored 8/10", event_key="attempt:1")
            nd.wait_for_email_tasks(timeout=2)

        self.assertEqual(first["recipients"], 2)
        self.assertEqual(sorted(self._recipients()), [
            "queue.parent@example.test", "queue.student@example.test"])
        stats = db.get_email_queue_stats()
        self.assertEqual(stats["total"], 2)
        self.assertEqual(stats["suppressed"], 2)


if __name__ == "__main__":
    unittest.main()
