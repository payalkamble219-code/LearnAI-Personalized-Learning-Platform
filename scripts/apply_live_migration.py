"""Apply the approved additive live migration to learning_platform.db.

GATED: refuses to run without --i-understand-live-write.
Performs: fresh backup -> integrity/FK preflight -> apply SQL -> post-checks.
Never drops, deletes, or updates existing rows.
"""

import argparse
import datetime
import os
import sqlite3
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_DB = os.path.join(BASE, "learning_platform.db")
SQL_FILE = os.path.join(
    BASE, "database", "migrations",
    "20261222_email_queue_and_perf_indexes.sql")
BACKUP_DIR = os.path.join(BASE, "backups")

KEY_TABLES = [
    "students", "teachers", "parents", "courses", "enrollments",
    "course_chapters", "course_topics", "topic_quizzes",
    "topic_quiz_attempts", "question_papers", "paper_questions",
    "exam_papers", "exam_questions", "exam_submissions",
    "exam_submission_answers", "certificates", "certificate_approvals",
    "notifications", "email_queue",
]


def connect_ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def table_counts(conn):
    names = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    return {t: (conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                if t in names else None) for t in KEY_TABLES}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--i-understand-live-write", action="store_true")
    args = ap.parse_args()
    if not args.i_understand_live_write:
        sys.exit("Refusing: pass --i-understand-live-write to confirm the "
                 "live database migration was explicitly approved.")

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = os.path.join(BACKUP_DIR, f"learning_platform_pre_migration_{ts}.db")

    # 1) Fresh backup via SQLite Backup API
    src = connect_ro(LIVE_DB)
    dst = sqlite3.connect(backup)
    src.backup(dst)
    dst.close()
    src.close()
    print(f"backup: {backup} ({os.path.getsize(backup)} bytes)")

    # 2) Verify backup
    b = connect_ro(backup)
    integrity = b.execute("PRAGMA integrity_check").fetchone()[0]
    fk = len(b.execute("PRAGMA foreign_key_check").fetchall())
    b.close()
    print(f"backup integrity_check={integrity} fk_violations={fk}")
    if integrity != "ok" or fk:
        sys.exit("Backup verification failed; aborting without live writes.")

    # 3) Preflight counts on live (read-only)
    live = connect_ro(LIVE_DB)
    before = table_counts(live)
    live.close()
    print("pre-migration counts:", before)

    # 4) Apply additive SQL inside one transaction
    sql = open(SQL_FILE, encoding="utf-8").read()
    conn = sqlite3.connect(LIVE_DB)
    try:
        conn.executescript(sql)  # file wraps itself in BEGIN/COMMIT
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()

    # 5) Post-checks
    live = connect_ro(LIVE_DB)
    after = table_counts(live)
    integrity2 = live.execute("PRAGMA integrity_check").fetchone()[0]
    fk2 = len(live.execute("PRAGMA foreign_key_check").fetchall())
    live.close()
    print("post-migration counts:", after)
    print(f"post integrity_check={integrity2} fk_violations={fk2}")
    # A newly created table legitimately transitions None -> 0; only flag
    # changes to tables that existed before the migration.
    changed = {t: (before[t], after[t]) for t in KEY_TABLES
               if before[t] is not None and before[t] != after[t]}
    new_tables_with_rows = {t: after[t] for t in KEY_TABLES
                            if before[t] is None and after[t]}
    print("row-count changes (must be empty):", changed)
    print("new tables with rows (must be empty):", new_tables_with_rows)
    if integrity2 != "ok" or fk2 or changed or new_tables_with_rows:
        sys.exit("Post-migration verification failed; restore from "
                 f"{backup} and investigate.")
    print("MIGRATION OK")


if __name__ == "__main__":
    main()
