"""PostgreSQL maintenance-mode commit protection tests.

These run ONLY when LEARNAI_TEST_DATABASE_URL points at a disposable
PostgreSQL database (never production, never learnai_p3_test). They verify
the commit-time backstop: a write executed before the flag flips cannot
commit after maintenance mode is enabled.

Skipped entirely when the env var is unset.
"""
import os
import unittest

_FLAG = "LEARNAI_MAINTENANCE_MODE"


@unittest.skipUnless(
    os.environ.get("LEARNAI_TEST_DATABASE_URL"),
    "LEARNAI_TEST_DATABASE_URL not set (disposable PG required)",
)
class PGCommitProtectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = os.environ["LEARNAI_TEST_DATABASE_URL"]
        os.environ["LEARNAI_DB_BACKEND"] = "postgres"
        from database import pg  # noqa: PLC0415

        cls.pg = pg
        # ensure schema exists on the disposable DB
        cls.pg.get_wrapped_pg_connection().close()

    def setUp(self):
        self._env = dict(os.environ)
        os.environ.pop(_FLAG, None)
        conn = self.pg.get_wrapped_pg_connection()
        try:
            conn.execute("DROP TABLE IF EXISTS maint_probe")
            conn.execute("CREATE TABLE maint_probe (id SERIAL PRIMARY KEY, v TEXT)")
            conn.commit()
        finally:
            conn.close()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        conn = self.pg.get_wrapped_pg_connection()
        try:
            conn.execute("DROP TABLE IF EXISTS maint_probe")
            conn.commit()
        finally:
            conn.close()

    def _count(self):
        conn = self.pg.get_wrapped_pg_connection()
        try:
            return conn.execute("SELECT COUNT(*) FROM maint_probe").fetchone()[0]
        finally:
            conn.close()

    def test_write_blocked_while_flag_on(self):
        os.environ[_FLAG] = "true"
        from database.maintenance import MaintenanceModeError  # noqa: PLC0415

        conn = self.pg.get_wrapped_pg_connection()
        try:
            with self.assertRaises(MaintenanceModeError):
                conn.execute("INSERT INTO maint_probe (v) VALUES ('x')")
        finally:
            conn.close()
        self.assertEqual(self._count(), 0)

    def test_commit_refuses_pre_flag_write(self):
        """Write executes while flag off; flag flips; commit must roll back."""
        from database.maintenance import MaintenanceModeError  # noqa: PLC0415

        conn = self.pg.get_wrapped_pg_connection()
        try:
            conn.execute("INSERT INTO maint_probe (v) VALUES ('pending')")
            os.environ[_FLAG] = "true"  # maintenance enabled mid-transaction
            with self.assertRaises(MaintenanceModeError):
                conn.commit()
        finally:
            conn.close()
        self.assertEqual(self._count(), 0)  # rolled back, not persisted

    def test_commit_allowed_when_flag_stays_off(self):
        conn = self.pg.get_wrapped_pg_connection()
        try:
            conn.execute("INSERT INTO maint_probe (v) VALUES ('ok')")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(self._count(), 1)

    def test_rollback_clears_write_tracking(self):
        """After rollback, a later commit in a fresh txn is unaffected."""
        conn = self.pg.get_wrapped_pg_connection()
        try:
            conn.execute("INSERT INTO maint_probe (v) VALUES ('discarded')")
            conn.rollback()
            os.environ[_FLAG] = "true"
            conn.execute("SELECT 1")  # read-only txn while flag on
            conn.commit()  # must not raise: no writes pending
        finally:
            conn.close()
        self.assertEqual(self._count(), 0)

    def test_executemany_blocked_while_flag_on(self):
        from database.maintenance import MaintenanceModeError  # noqa: PLC0415

        os.environ[_FLAG] = "true"
        conn = self.pg.get_wrapped_pg_connection()
        try:
            with self.assertRaises(MaintenanceModeError):
                conn.executemany(
                    "INSERT INTO maint_probe (v) VALUES (?)",
                    [("a",), ("b",)],
                )
        finally:
            conn.close()
        self.assertEqual(self._count(), 0)

    def test_reads_work_while_flag_on(self):
        os.environ[_FLAG] = "true"
        conn = self.pg.get_wrapped_pg_connection()
        try:
            row = conn.execute("SELECT COUNT(*) FROM maint_probe").fetchone()
            self.assertEqual(row[0], 0)
            conn.commit()
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
