"""PostgreSQL maintenance-mode commit protection tests.

These run ONLY when LEARNAI_TEST_DATABASE_URL points at a disposable
PostgreSQL database (never production, never learnai_p3_test). They verify
the commit-time backstop: a write executed before the flag flips cannot
commit after maintenance mode is enabled.

Skipped entirely when the env var is unset.
"""
import os
import unittest

try:
    from tests.postgres_test_config import disposable_pg_url
except ModuleNotFoundError:
    from postgres_test_config import disposable_pg_url


_FLAG = "LEARNAI_MAINTENANCE_MODE"
PG_TEST_URL = disposable_pg_url(os.environ, "LEARNAI_TEST_DATABASE_URL")


@unittest.skipUnless(
    PG_TEST_URL,
    "LEARNAI_TEST_DATABASE_URL not set (disposable PG required)",
)
class PGCommitProtectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._original_backend = os.environ.get("LEARNAI_DB_BACKEND")
        os.environ["DATABASE_URL"] = PG_TEST_URL
        os.environ["LEARNAI_DB_BACKEND"] = "postgres"
        from database import pg  # noqa: PLC0415

        cls.pg = pg
        # ensure schema exists on the disposable DB
        cls.pg.get_wrapped_pg_connection().close()

    @classmethod
    def tearDownClass(cls):
        if cls._original_backend is None:
            os.environ.pop("LEARNAI_DB_BACKEND", None)
        else:
            os.environ["LEARNAI_DB_BACKEND"] = cls._original_backend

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

    def test_pool_discards_stale_connection(self):
        """A server-killed pooled connection must not reach the caller.

        Simulates Neon's idle connection reaping: return a connection to
        the pool, terminate its backend server-side, then check out again.
        With check=ConnectionPool.check_connection the pool must discard
        the dead connection and hand out a working one.
        """
        import psycopg  # noqa: PLC0415

        dsn = PG_TEST_URL
        conn = self.pg.get_pooled_wrapped_pg_connection()
        backend_pid = conn._conn.info.backend_pid
        conn.close()  # return (now-idle) connection to the pool

        killer = psycopg.connect(dsn, autocommit=True)
        try:
            killer.execute(
                "SELECT pg_terminate_backend(%s)", (backend_pid,))
        finally:
            killer.close()

        # Next checkout must yield a working connection, not the corpse.
        conn2 = self.pg.get_pooled_wrapped_pg_connection()
        try:
            row = conn2.execute("SELECT 1").fetchone()
            self.assertEqual(row[0], 1)
        finally:
            conn2.close()

    def test_pool_healthy_connection_roundtrip(self):
        """Normal checkout/return cycle still works with check enabled."""
        conn = self.pg.get_pooled_wrapped_pg_connection()
        try:
            row = conn.execute("SELECT COUNT(*) FROM maint_probe").fetchone()
            self.assertEqual(row[0], 0)
        finally:
            conn.close()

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
