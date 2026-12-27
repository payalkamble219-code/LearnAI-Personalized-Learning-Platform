-- LearnAI live-database migration package (ADDITIVE ONLY)
-- Target: learning_platform.db
-- Prepared: 2026-12-26
--
-- Purpose: audit table for Admin certificate approvals on Admin-managed
-- courses (courses.teacher_id IS NULL). The teacher workflow records
-- approvers in certificate_approvals.approved_by_teacher_id (FK -> teachers);
-- admins are not teacher rows, so a separate table keeps attribution honest.
--
-- Safety properties:
--   * CREATE TABLE only — no DROP, no ALTER, no DELETE, no UPDATE,
--     no seed data, no changes to existing rows.
--   * Fully backward-compatible: older code ignores the new table.
--   * Idempotent: safe to re-run (IF NOT EXISTS).

BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS admin_certificate_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    course_id INTEGER NOT NULL,
    exam_submission_id INTEGER NOT NULL,
    admin_email TEXT NOT NULL,
    approval_note TEXT NOT NULL DEFAULT '',
    approved_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(student_id, course_id),
    FOREIGN KEY (student_id) REFERENCES students(id),
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (exam_submission_id) REFERENCES exam_submissions(id)
);

COMMIT;
