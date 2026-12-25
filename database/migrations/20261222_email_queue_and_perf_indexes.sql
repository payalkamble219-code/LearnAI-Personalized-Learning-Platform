-- LearnAI live-database migration package (ADDITIVE ONLY)
-- Target: learning_platform.db
-- Prepared: 2026-12-22
-- Preflight: backups/preflight_report_20261222_022556.json
--   integrity_check=ok, foreign_key_check=0 violations, 57 tables, 28 indexes
--   email_queue absent; all other code-required tables/columns already present.
--
-- Safety properties:
--   * CREATE TABLE / CREATE INDEX only — no DROP, no ALTER, no DELETE,
--     no UPDATE, no seed data, no changes to existing rows.
--   * Fully backward-compatible: older code ignores the new table/indexes.
--   * Idempotent: safe to re-run (IF NOT EXISTS everywhere).

BEGIN IMMEDIATE;

-- 1) Persistent email queue (required by utils/notification_dispatch.py).
--    Until this is applied, queue_event_emails()/queue_student_event_email()
--    degrade gracefully and parent email uses the async sender path.
CREATE TABLE IF NOT EXISTS email_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    recipient TEXT NOT NULL,
    subject TEXT NOT NULL,
    body_text TEXT NOT NULL,
    email_kind TEXT NOT NULL DEFAULT 'learning_event',
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK (status IN ('queued','sending','sent','failed','suppressed','not_configured')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_attempt_at REAL NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_email_queue_due
    ON email_queue(status, next_attempt_at, id);

-- 2) Read-path indexes identified in report_1c.md (verified against live
--    columns in backups/preflight_report_20261222_022556.json).
CREATE INDEX IF NOT EXISTS idx_enrollments_course_student
    ON enrollments(course_id, student_id);
CREATE INDEX IF NOT EXISTS idx_enrollments_student
    ON enrollments(student_id);
CREATE INDEX IF NOT EXISTS idx_topic_progress_student_topic
    ON topic_progress(student_id, topic_id);
CREATE INDEX IF NOT EXISTS idx_exam_papers_course_status
    ON exam_papers(course_id, status);
CREATE INDEX IF NOT EXISTS idx_parents_student
    ON parents(student_id);
CREATE INDEX IF NOT EXISTS idx_parents_email
    ON parents(parent_email);
-- NOTE: idx_topic_resources_topic already exists in the live database as
-- ON topic_resources(topic_id, id) (a superset of this definition). The
-- IF NOT EXISTS statement below is a no-op safeguard for environments that
-- lack it; on the live DB it creates nothing. Expected NEW objects on live:
-- 1 table + 9 indexes = 10 (not 11).
CREATE INDEX IF NOT EXISTS idx_topic_resources_topic
    ON topic_resources(topic_id);
CREATE INDEX IF NOT EXISTS idx_courses_catalog
    ON courses(program_code, publication_status, is_active);
CREATE INDEX IF NOT EXISTS idx_notifications_student
    ON notifications(student_id, is_read);

COMMIT;
