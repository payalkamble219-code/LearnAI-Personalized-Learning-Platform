"""Phase A tests: parent_notifications + admin_notifications helpers.

Runs against an isolated temp copy of the live DB (SQLite backup API).
"""
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

import database.data as db


def _counts(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def _uniq(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}@test.dev"


class TestParentAdminNotifications(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.db_path = Path(cls._tmp.name) / "test_notif_a.db"
        src = sqlite3.connect(
            f"file:{PROJECT_ROOT / 'learning_platform.db'}?mode=ro", uri=True)
        dst = sqlite3.connect(cls.db_path)
        src.backup(dst)
        dst.close()
        src.close()
        cls._patcher = patch.object(db, "DB_PATH", cls.db_path)
        cls._patcher.start()
        db.create_tables()
        cls.conn = sqlite3.connect(cls.db_path)
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls._patcher.stop()
        cls._tmp.cleanup()

    # ---------- fixtures ----------

    def _make_student(self):
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO students (name, email, password) VALUES (?,?,?)",
            ("Notif Student", _uniq("nstu"), db.hash_password("pw")),
        )
        self.conn.commit()
        return cur.lastrowid

    def _make_parent(self, student_id, tag="par"):
        cur = self.conn.cursor()
        cur.execute(
            "INSERT INTO parents (student_id, parent_name, parent_email, password) "
            "VALUES (?,?,?,?)",
            (student_id, "Guardian", _uniq(tag), db.hash_password("pw")),
        )
        self.conn.commit()
        return cur.lastrowid

    def _fanout(self, student_id, ntype="test_event", title="T", message="M"):
        conn = db.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.cursor()
            inserted = db._fanout_parent_notifications(
                cur, student_id, ntype, title, message)
            conn.commit()
            return inserted
        finally:
            conn.close()

    # ---------- parent fan-out ----------

    def test_fanout_reaches_only_linked_parents(self):
        sid = self._make_student()
        pid_linked = self._make_parent(sid, "linked")
        other_sid = self._make_student()
        pid_other = self._make_parent(other_sid, "other")

        inserted = self._fanout(sid)
        self.assertEqual(inserted, 1)

        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM parent_notifications WHERE student_id=?",
            (sid,)), 1)
        row = self.conn.execute(
            "SELECT parent_id, notification_type, title, is_read "
            "FROM parent_notifications WHERE student_id=?", (sid,)).fetchone()
        self.assertEqual(row["parent_id"], pid_linked)
        self.assertEqual(row["notification_type"], "test_event")
        self.assertEqual(row["is_read"], 0)
        # unrelated parent's student got nothing
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM parent_notifications WHERE parent_id=?",
            (pid_other,)), 0)

    def test_multiple_parents_same_student(self):
        sid = self._make_student()
        p1 = self._make_parent(sid, "p1")
        p2 = self._make_parent(sid, "p2")
        self._fanout(sid, ntype="multi")
        rows = self.conn.execute(
            "SELECT parent_id FROM parent_notifications "
            "WHERE student_id=? AND notification_type='multi'",
            (sid,)).fetchall()
        self.assertEqual(sorted(r["parent_id"] for r in rows), sorted([p1, p2]))

    def test_insert_rejects_unlinked_pair(self):
        sid_a = self._make_student()
        sid_b = self._make_student()
        pid_b = self._make_parent(sid_b, "pb")
        conn = db.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.cursor()
            db._insert_parent_notification(
                cur, pid_b, sid_a, "spoof", "T", "M")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(_counts(self.conn,
            "SELECT COUNT(*) FROM parent_notifications WHERE parent_id=?",
            (pid_b,)), 0)

    # ---------- parent read helpers ----------

    def test_parent_reads_scoped_and_mark_read(self):
        sid = self._make_student()
        p1 = self._make_parent(sid, "r1")
        p2 = self._make_parent(sid, "r2")
        self._fanout(sid, ntype="scope")

        notifs_p1 = db.get_parent_notifications(p1)
        mine = [n for n in notifs_p1 if n["type"] == "scope"]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["student_name"], "Notif Student")

        nid = mine[0]["id"]
        # p2 cannot mark p1's notification
        self.assertFalse(db.mark_parent_notification_read(nid, p2))
        self.assertTrue(db.mark_parent_notification_read(nid, p1))
        self.assertEqual(db.get_unread_parent_notification_count(p1),
                         sum(1 for n in notifs_p1 if n["type"] != "scope") )
        # mark-all only affects own rows
        before = db.get_unread_parent_notification_count(p2)
        db.mark_all_parent_notifications_read(p2)
        self.assertEqual(db.get_unread_parent_notification_count(p2), 0)
        self.assertGreaterEqual(
            db.get_unread_parent_notification_count(p1), before - 1)

    # ---------- admin activity ----------

    def test_admin_activity_lifecycle(self):
        before = db.get_unread_admin_notification_count()
        nid = db.record_admin_activity(
            "student_registered", "New student registered",
            "Test Student joined", actor_type="student",
            actor_name="Test Student")
        self.assertIsInstance(nid, int)
        self.assertEqual(db.get_unread_admin_notification_count(), before + 1)

        feed = db.get_admin_notifications(limit=5)
        entry = next(n for n in feed if n["id"] == nid)
        self.assertEqual(entry["type"], "student_registered")
        self.assertEqual(entry["actor_name"], "Test Student")
        self.assertFalse(entry["is_read"])

        self.assertTrue(db.mark_admin_notification_read(nid))
        self.assertFalse(
            next(n for n in db.get_admin_notifications(limit=5)
                 if n["id"] == nid)["is_read"] is False)
        db.mark_all_admin_notifications_read()
        self.assertEqual(db.get_unread_admin_notification_count(), 0)

    def test_cursor_insert_admin_notification(self):
        conn = db.get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.cursor()
            db._insert_admin_notification(
                cur, "paper_published", "Paper live", "msg",
                actor_type="teacher", actor_name="Ms. Rao",
                related_assignment_id=None)
            conn.commit()
        finally:
            conn.close()
        feed = db.get_admin_notifications(limit=3)
        self.assertEqual(feed[0]["type"], "paper_published")
        self.assertEqual(feed[0]["actor_name"], "Ms. Rao")


if __name__ == "__main__":
    unittest.main()
