"""Prototype tests for the PostgreSQL backend (database/pg.py).

Unit tests always run. Integration tests require DATABASE_URL pointing at a
DISPOSABLE Neon database and are skipped otherwise. They never touch the
production database and never print credentials.
"""
import os
import unittest

from database import pg
try:
    from tests.postgres_test_config import disposable_pg_url
except ModuleNotFoundError:
    from postgres_test_config import disposable_pg_url


PG_TEST_URL = disposable_pg_url(
    os.environ, "LEARNAI_PG_TEST_URL"
)


class TestPlaceholderTranslation(unittest.TestCase):
    def test_simple_params(self):
        self.assertEqual(
            pg.translate_placeholders("SELECT * FROM t WHERE a = ? AND b = ?"),
            "SELECT * FROM t WHERE a = %s AND b = %s",
        )

    def test_question_mark_inside_string_literal_preserved(self):
        sql = "SELECT * FROM t WHERE note = 'what?' AND id = ?"
        self.assertEqual(
            pg.translate_placeholders(sql),
            "SELECT * FROM t WHERE note = 'what?' AND id = %s",
        )

    def test_escaped_quote_literal(self):
        sql = "SELECT 'it''s ?' , x FROM t WHERE y = ?"
        self.assertEqual(
            pg.translate_placeholders(sql),
            "SELECT 'it''s ?' , x FROM t WHERE y = %s",
        )

    def test_double_quoted_identifier_preserved(self):
        sql = 'SELECT "weird?col" FROM t WHERE id = ?'
        self.assertEqual(
            pg.translate_placeholders(sql),
            'SELECT "weird?col" FROM t WHERE id = %s',
        )

    def test_line_and_block_comments_preserved(self):
        sql = "SELECT 1 -- why?\nWHERE x = ? /* block ? */ AND y = ?"
        self.assertEqual(
            pg.translate_placeholders(sql),
            "SELECT 1 -- why?\nWHERE x = %s /* block ? */ AND y = %s",
        )

    def test_no_params_unchanged(self):
        sql = "SELECT * FROM students ORDER BY name COLLATE NOCASE"
        self.assertEqual(pg.translate_placeholders(sql), sql)


class TestConfig(unittest.TestCase):
    def test_missing_database_url_raises_clear_error(self):
        # Ensure env var absent; secrets also absent in test context.
        old = os.environ.pop("DATABASE_URL", None)
        try:
            with self.assertRaises(pg.PGNotConfigured):
                pg.database_url()
        finally:
            if old is not None:
                os.environ["DATABASE_URL"] = old

    def test_database_url_from_env(self):
        sentinel = "postgresql://user:pass@host/db"  # fake, never a real credential
        old = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = sentinel
        try:
            # clear any st.secrets shadow by relying on env precedence
            self.assertEqual(pg.database_url(), sentinel)
        finally:
            if old is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = old


@unittest.skipUnless(
    PG_TEST_URL,
    "LEARNAI_PG_TEST_URL not set — skipping live PostgreSQL integration tests",
)
class TestPostgresIntegration(unittest.TestCase):
    """Live tests against a disposable Neon database.

    Set DATABASE_URL to a throwaway Neon branch before running. These tests
    create only TEMPORARY tables and never touch application data.
    """

    @classmethod
    def setUpClass(cls):
        os.environ["DATABASE_URL"] = PG_TEST_URL
        cls.conn = pg.get_pg_connection()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def setUp(self):
        self.conn.rollback()

    def tearDown(self):
        self.conn.rollback()

    def test_connect_and_select(self):
        cur = self.conn.execute(pg.translate_sql("SELECT 1 AS one, 'x?y' AS lit"))
        row = cur.fetchone()
        self.assertEqual(row[0], 1)
        self.assertEqual(row[1], "x?y")

    def test_parameterized_insert_and_select(self):
        cur = self.conn.execute(
            pg.translate_sql(
                "CREATE TEMP TABLE _pg_proto (id SERIAL PRIMARY KEY, val TEXT)"
            )
        )
        self.conn.commit()
        try:
            self.conn.execute(
                pg.translate_sql("INSERT INTO _pg_proto (val) VALUES (?)"),
                ("hello?",),
            )
            self.conn.commit()
            row = self.conn.execute(
                pg.translate_sql("SELECT val FROM _pg_proto WHERE val = ?"),
                ("hello?",),
            ).fetchone()
            self.assertEqual(row[0], "hello?")
        finally:
            self.conn.execute("DROP TABLE IF EXISTS _pg_proto")
            self.conn.commit()

    def test_transaction_rollback(self):
        self.conn.execute(
            pg.translate_sql(
                "CREATE TEMP TABLE _pg_rb (id SERIAL PRIMARY KEY, v TEXT)"
            )
        )
        self.conn.commit()
        try:
            self.conn.execute(
                pg.translate_sql("INSERT INTO _pg_rb (v) VALUES (?)"), ("kept?",)
            )
            self.conn.execute(
                pg.translate_sql("INSERT INTO _pg_rb (v) VALUES (?)"), ("lost?",)
            )
            self.conn.rollback()
            rows = self.conn.execute("SELECT v FROM _pg_rb").fetchall()
            self.assertEqual(rows, [])
        finally:
            self.conn.execute("DROP TABLE IF EXISTS _pg_rb")
            self.conn.commit()

    def test_foreign_key_enforcement(self):
        self.conn.execute(
            "CREATE TEMP TABLE _pg_p (id SERIAL PRIMARY KEY);"
            "CREATE TEMP TABLE _pg_c (id SERIAL PRIMARY KEY, pid INT "
            "REFERENCES _pg_p(id))"
        )
        self.conn.commit()
        try:
            with self.assertRaises(Exception):
                self.conn.execute("INSERT INTO _pg_c (pid) VALUES (999)")
            self.conn.rollback()
        finally:
            self.conn.execute(
                "DROP TABLE IF EXISTS _pg_c; DROP TABLE IF EXISTS _pg_p"
            )
            self.conn.commit()


@unittest.skipUnless(
    PG_TEST_URL,
    "LEARNAI_PG_TEST_URL not set — skipping pool integration tests",
)
class TestPostgresPool(unittest.TestCase):
    def test_pool_checkout_and_return(self):
        os.environ["DATABASE_URL"] = PG_TEST_URL
        pool = pg.get_pg_pool()
        try:
            with pool.connection() as conn:
                row = conn.execute(pg.translate_sql("SELECT 1 AS v")).fetchone()
                self.assertEqual(row[0], 1)
            # second checkout proves pool reuse path works
            with pool.connection() as conn:
                row = conn.execute(pg.translate_sql("SELECT 2 AS v")).fetchone()
                self.assertEqual(row[0], 2)
        finally:
            pg.close_pg_pool()


if __name__ == "__main__":
    unittest.main()
