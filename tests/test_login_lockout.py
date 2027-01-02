import tempfile
import unittest
import time
from pathlib import Path
from unittest.mock import patch

import database.data as db


class LoginLockoutTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="learnai-lockout-", ignore_cleanup_errors=True)
        self._patcher = patch.object(
            db, "DB_PATH", str(Path(self.temp_dir.name) / "test.db")
        )
        self._patcher.start()
        self.addCleanup(self._patcher.stop)
        self.addCleanup(self.temp_dir.cleanup)
        db.create_tables()

        conn = db.get_connection()
        try:
            conn.execute(
                "INSERT INTO students (name,email,password) "
                "VALUES ('Lockout Student','lockout@example.test',?)",
                (db.hash_password("CorrectPass123"),),
            )
            conn.commit()
        finally:
            conn.close()

    def test_five_failed_attempts_lock_then_success_clears(self):
        email = "lockout@example.test"
        for _ in range(db.LOGIN_MAX_FAILED_ATTEMPTS - 1):
            self.assertIsNone(db.login_student(email, "WrongPass"))
        self.assertFalse(db.is_login_locked(email))

        self.assertIsNone(db.login_student(email, "WrongPass"))
        self.assertTrue(db.is_login_locked(email))
        self.assertIsNone(db.login_student(email, "CorrectPass123"))

        db.clear_failed_logins(email)
        self.assertFalse(db.is_login_locked(email))
        self.assertIsNotNone(db.login_student(email, "CorrectPass123"))

    def test_failed_attempt_window_expires_without_permanent_lockout(self):
        email = "lockout@example.test"
        for _ in range(db.LOGIN_MAX_FAILED_ATTEMPTS - 1):
            db.record_failed_login(email)

        conn = db.get_connection()
        try:
            conn.execute(
                "UPDATE auth_login_attempts SET updated_at = ? "
                "WHERE identifier = ?",
                (time.time() - db.LOGIN_FAILED_WINDOW_SECONDS - 1, email),
            )
            conn.commit()
        finally:
            conn.close()

        self.assertFalse(db.is_login_locked(email))
        self.assertIsNotNone(db.login_student(email, "CorrectPass123"))
