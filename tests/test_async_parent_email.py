import time
import tempfile
import unittest
from email.mime.text import MIMEText
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

from utils import email_otp
from utils.notification_dispatch import submit_email_task
import database.data as db


class AsyncParentEmailTests(unittest.TestCase):
    def test_submit_returns_without_waiting_for_email_worker(self):
        started = Event()
        release = Event()

        def delayed_send():
            started.set()
            release.wait(timeout=2)
            return "accepted"

        start = time.perf_counter()
        future = submit_email_task(delayed_send)
        dispatch_seconds = time.perf_counter() - start
        try:
            self.assertTrue(started.wait(timeout=1))
            self.assertFalse(future.done())
            self.assertLess(dispatch_seconds, 0.5)
        finally:
            release.set()
        self.assertEqual(future.result(timeout=1), "accepted")

    def test_smtp_success_is_recorded_as_provider_acceptance(self):
        server = MagicMock()
        server.__enter__.return_value = server
        server.sendmail.return_value = {}
        message = MIMEText("Mock email only")

        with patch.object(
            email_otp.smtplib, "SMTP", return_value=server
        ) as smtp, patch.object(email_otp, "_log_delivery") as log_delivery:
            succeeded, error = email_otp._smtp_send(
                "sender@example.test",
                "disposable-secret",
                "parent@example.test",
                message,
                "Quiz update",
                "parent_event",
            )

        self.assertTrue(succeeded)
        self.assertIsNone(error)
        smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=6)
        server.starttls.assert_called_once_with()
        server.login.assert_called_once_with(
            "sender@example.test", "disposable-secret"
        )
        log_delivery.assert_called_once()
        self.assertEqual(log_delivery.call_args.args[3], "provider_accepted")
        self.assertIn(
            "inbox delivery is unconfirmed",
            log_delivery.call_args.args[5],
        )

    def test_provider_acceptance_status_and_timestamp_use_disposable_db(self):
        with tempfile.TemporaryDirectory(prefix="learnai-email-test-") as folder:
            path_patch = patch.object(
                db, "DB_PATH", str(Path(folder) / "email-test.db")
            )
            path_patch.start()
            try:
                db.create_tables()
                server = MagicMock()
                server.__enter__.return_value = server
                server.sendmail.return_value = {}
                with patch.object(
                    email_otp.smtplib, "SMTP", return_value=server
                ):
                    succeeded, error = email_otp._smtp_send(
                        "sender@example.test",
                        "disposable-secret",
                        "parent@example.test",
                        MIMEText("Mock email only"),
                        "Quiz update",
                        "parent_event",
                    )

                self.assertTrue(succeeded)
                self.assertIsNone(error)
                conn = db.get_connection()
                try:
                    row = conn.execute(
                        "SELECT status, created_at, attempts, detail "
                        "FROM email_delivery_log WHERE recipient=?",
                        ("parent@example.test",),
                    ).fetchone()
                finally:
                    conn.close()
                self.assertEqual(row[0], "provider_accepted")
                self.assertTrue(row[1])
                self.assertEqual(row[2], 1)
                self.assertIn("inbox delivery is unconfirmed", row[3])
            finally:
                path_patch.stop()


if __name__ == "__main__":
    unittest.main()
