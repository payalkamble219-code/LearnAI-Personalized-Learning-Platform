"""Read-only PostgreSQL schema verifier for a disposable Neon branch.

Requires LEARNAI_PG_TEST_URL. Never reads DATABASE_URL and never accepts
known production database names. It executes no DDL or writes.
"""
from __future__ import annotations

import os
import sys

from urllib.parse import urlparse


FORBIDDEN_DATABASE_NAMES = {"neondb", "production", "prod", "learnai_prod"}
REQUIRED_TABLES = {
    "students",
    "courses",
    "enrollments",
    "course_chapters",
    "course_topics",
    "topic_resources",
    "topic_resource_progress",
    "topic_quizzes",
    "topic_quiz_questions",
    "topic_quiz_attempts",
    "topic_progress",
    "remedial_plans",
    "remedial_lessons",
    "remedial_quizzes",
    "remedial_quiz_questions",
    "remedial_attempts",
    "exam_papers",
    "exam_questions",
    "exam_submissions",
    "exam_submission_answers",
    "exam_retake_authorizations",
    "certificates",
    "auth_login_attempts",
}


def _dsn_and_database_name():
    dsn = (os.environ.get("LEARNAI_PG_TEST_URL") or "").strip()
    if not dsn:
        raise RuntimeError("LEARNAI_PG_TEST_URL is required")
    parsed = urlparse(dsn)
    name = (parsed.path or "").rstrip("/").rsplit("/", 1)[-1].lower()
    if parsed.scheme not in ("postgres", "postgresql") or not parsed.netloc:
        raise RuntimeError("LEARNAI_PG_TEST_URL is not a PostgreSQL URL")
    if name in FORBIDDEN_DATABASE_NAMES:
        raise RuntimeError(
            f"refusing known production database name: {name or '(empty)'}"
        )
    return dsn


def main() -> int:
    try:
        dsn = _dsn_and_database_name()
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    try:
        import psycopg
    except ImportError:
        print("ERROR: psycopg is not installed", file=sys.stderr)
        return 2

    conn = psycopg.connect(dsn, autocommit=True)
    try:
        cur = conn.cursor()
        database_name = cur.execute(
            "SELECT current_database()"
        ).fetchone()[0].lower()
        if database_name in FORBIDDEN_DATABASE_NAMES:
            print(
                f"ERROR: refusing known production database name '{database_name}'",
                file=sys.stderr,
            )
            return 2

        cur.execute("""
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
        """)
        tables = {row[0] for row in cur.fetchall()}
        missing = sorted(REQUIRED_TABLES - tables)
        if missing:
            print("ERROR: missing required tables: " + ", ".join(missing),
                  file=sys.stderr)
            return 1

        cur.execute("""
            SELECT conrelid::regclass::text, contype
            FROM pg_constraint
            WHERE connamespace = 'public'::regnamespace
              AND contype IN ('f', 'u', 'p')
        """)
        constraint_rows = cur.fetchall()
        foreign_keys = sum(1 for _, kind in constraint_rows if kind == "f")
        unique_constraints = sum(1 for _, kind in constraint_rows if kind == "u")
        primary_keys = sum(1 for _, kind in constraint_rows if kind == "p")

        cur.execute("""
            SELECT indexname
            FROM pg_indexes
            WHERE schemaname = 'public'
        """)
        index_count = len(cur.fetchall())

        print(f"database={database_name}")
        print(f"tables={len(tables)}")
        print(f"foreign_keys={foreign_keys}")
        print(f"unique_constraints={unique_constraints}")
        print(f"primary_keys={primary_keys}")
        print(f"indexes={index_count}")
        print("schema verification: PASS")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
