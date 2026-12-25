import os
import sqlite3
import tempfile
import unittest
import importlib.util
from pathlib import Path


SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "migrate_phase1_phase2_disposable.py"
)
SPEC = importlib.util.spec_from_file_location(
    "learnai_disposable_migration",
    SCRIPT_PATH,
)
migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(migration)


def create_legacy_database(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("""
        CREATE TABLE teachers (
            id INTEGER PRIMARY KEY,
            name TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE students (
            id INTEGER PRIMARY KEY,
            name TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE courses (
            id INTEGER PRIMARY KEY,
            title TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE exam_papers (
            id INTEGER PRIMARY KEY,
            teacher_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft', 'approved', 'published', 'retired')),
            total_marks INTEGER NOT NULL DEFAULT 70,
            generated_by TEXT NOT NULL DEFAULT 'manual',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            approved_at TIMESTAMP,
            published_at TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE exam_questions (
            id INTEGER PRIMARY KEY,
            paper_id INTEGER NOT NULL,
            qtype TEXT NOT NULL,
            prompt TEXT NOT NULL,
            marks INTEGER NOT NULL,
            position INTEGER NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE exam_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'submitted'
                CHECK (status IN ('submitted', 'evaluated', 'approved')),
            total_awarded REAL,
            total_max REAL,
            percentage REAL,
            result TEXT
                CHECK (result IS NULL OR result IN ('PASS', 'FAIL')),
            feedback TEXT,
            eval_model TEXT,
            eval_error TEXT,
            submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            evaluated_at TIMESTAMP,
            approved_at TIMESTAMP,
            approved_by INTEGER,
            FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
            FOREIGN KEY (student_id) REFERENCES students(id),
            FOREIGN KEY (approved_by) REFERENCES teachers(id),
            UNIQUE(paper_id, student_id)
        )
    """)
    conn.execute("""
        CREATE TABLE exam_submission_answers (
            id INTEGER PRIMARY KEY,
            submission_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            student_answer TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (submission_id)
                REFERENCES exam_submissions(id) ON DELETE CASCADE
        )
    """)
    conn.execute(
        "INSERT INTO teachers (id, name) VALUES (1, 'Teacher')"
    )
    conn.execute(
        "INSERT INTO students (id, name) VALUES (1, 'Student')"
    )
    conn.execute(
        "INSERT INTO courses (id, title) VALUES (39193, 'Python')"
    )
    conn.execute(
        "INSERT INTO exam_papers "
        "(id, teacher_id, course_id, title) "
        "VALUES (1, 1, 39193, 'Final')"
    )
    conn.execute(
        "INSERT INTO exam_questions "
        "(id, paper_id, qtype, prompt, marks, position) "
        "VALUES (1, 1, 'mcq', 'Question', 2, 0)"
    )
    conn.execute("""
        INSERT INTO exam_submissions
        (id, paper_id, student_id, status, feedback)
        VALUES (7, 1, 1, 'approved', 'Preserve me')
    """)
    conn.execute("""
        INSERT INTO exam_submission_answers
        (id, submission_id, question_id, student_answer)
        VALUES (11, 7, 1, 'Answer')
    """)
    conn.execute("""
        CREATE INDEX custom_exam_submission_status
        ON exam_submissions(status, id)
    """)
    conn.execute("""
        CREATE TRIGGER preserve_exam_submission_trigger
        AFTER UPDATE OF feedback ON exam_submissions
        BEGIN
            SELECT NEW.feedback;
        END
    """)
    conn.execute("""
        CREATE VIEW exam_submission_view AS
        SELECT id, paper_id, student_id, status
        FROM exam_submissions
    """)
    conn.commit()
    conn.close()


class DisposableMigrationRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-disposable-migration-",
            ignore_cleanup_errors=True,
        )
        self.root = Path(self.temp_dir.name)
        self.target = self.root / "disposable.db"
        self.safety = self.root / "disposable_pre_migration.db"
        create_legacy_database(self.target)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_exact_target_hash_and_size_helpers(self):
        digest = migration.sha256_file(self.target)
        migration.verify_target_identity(
            self.target,
            digest,
            self.target.stat().st_size,
        )

    def test_live_and_source_names_are_not_constants(self):
        source = migration.SCRIPT_PATH if hasattr(migration, "SCRIPT_PATH") else ""
        text = Path(SCRIPT_PATH).read_text(encoding="utf-8")
        self.assertNotIn("learning_platform.db", text)
        self.assertNotIn(
            "learning_platform_phase2_isolated_test_20261214.db",
            text,
        )
        self.assertEqual(source, "")

    def test_safety_copy_refuses_existing_file(self):
        self.safety.write_bytes(b"do not overwrite")
        with self.assertRaises(migration.RunnerError):
            migration.create_exclusive_safety_copy(
                self.target,
                self.safety,
            )
        self.assertEqual(self.safety.read_bytes(), b"do not overwrite")

    def test_safety_copy_is_exact_and_exclusive(self):
        migration.create_exclusive_safety_copy(
            self.target,
            self.safety,
        )
        source = migration.immutable_readonly(self.target)
        backup = migration.immutable_readonly(self.safety)
        try:
            source_snapshot = migration.snapshot_database(source.cursor())
            backup_snapshot = migration.snapshot_database(backup.cursor())
            source_schema = migration.snapshot_schema_objects(source.cursor())
            backup_schema = migration.snapshot_schema_objects(backup.cursor())
        finally:
            backup.close()
            source.close()
        self.assertEqual(source_snapshot, backup_snapshot)
        self.assertEqual(source_schema, backup_schema)

    def test_rebuild_preserves_index_trigger_view_child_and_foreign_keys(self):
        conn = sqlite3.connect(str(self.target))
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()

        before_answers = cursor.execute(
            "SELECT id, submission_id, question_id, student_answer "
            "FROM exam_submission_answers"
        ).fetchall()
        before_submission = cursor.execute(
            "SELECT id, paper_id, student_id, status, feedback "
            "FROM exam_submissions"
        ).fetchall()

        migration.rebuild_exam_submissions(cursor, {})

        after_answers = cursor.execute(
            "SELECT id, submission_id, question_id, student_answer "
            "FROM exam_submission_answers"
        ).fetchall()
        after_submission = cursor.execute(
            "SELECT id, paper_id, student_id, status, feedback "
            "FROM exam_submissions"
        ).fetchall()
        self.assertEqual(before_answers, after_answers)
        self.assertEqual(
            [(7, 1, 1, "approved", "Preserve me")],
            after_submission,
        )
        self.assertIsNotNone(cursor.execute(
            "SELECT 1 FROM sqlite_schema "
            "WHERE type='index' "
            "AND name='custom_exam_submission_status'"
        ).fetchone())
        self.assertIsNotNone(cursor.execute(
            "SELECT 1 FROM sqlite_schema "
            "WHERE type='trigger' "
            "AND name='preserve_exam_submission_trigger'"
        ).fetchone())
        self.assertIsNotNone(cursor.execute(
            "SELECT 1 FROM sqlite_schema "
            "WHERE type='view' AND name='exam_submission_view'"
        ).fetchone())
        violations = cursor.execute("PRAGMA foreign_key_check").fetchall()
        self.assertEqual([], violations)
        conn.rollback()
        conn.close()

    def test_two_passes_preserve_schema_and_data(self):
        conn = sqlite3.connect(str(self.target))
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()

        before_data = migration.snapshot_database(cursor)
        before_schema = migration.snapshot_schema_objects(cursor)

        migration.rebuild_exam_submissions(cursor, {})
        conn.execute("PRAGMA foreign_keys=ON")
        migration.apply_migration(cursor)
        pass1_schema = migration.snapshot_schema_objects(cursor)
        pass1_data = migration.snapshot_database(cursor)

        migration.apply_migration(cursor)
        pass2_schema = migration.snapshot_schema_objects(cursor)
        pass2_data = migration.snapshot_database(cursor)

        self.assertEqual(pass1_schema, pass2_schema)
        self.assertEqual(pass1_data, pass2_data)

        for table, before_table in before_data.items():
            self.assertIn(table, pass2_data)
            if table in {
                "exam_papers",
                "exam_questions",
                "exam_submissions",
                "exam_submission_answers",
                "courses",
                "teachers",
                "students",
            }:
                migration.verify_snapshot_unchanged(
                    cursor,
                    before_data,
                    "test",
                )
        migration.verify_required_schema(cursor)
        self.assertEqual(
            [],
            cursor.execute("PRAGMA foreign_key_check").fetchall(),
        )
        self.assertEqual(
            ("ok",),
            cursor.execute("PRAGMA integrity_check").fetchone(),
        )
        conn.rollback()
        conn.close()

    def test_transaction_rolls_back_all_changes(self):
        conn = sqlite3.connect(str(self.target))
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.cursor()
        before = migration.snapshot_database(cursor)

        cursor.execute(
            "ALTER TABLE exam_papers "
            "ADD COLUMN duration_minutes INTEGER NOT NULL DEFAULT 180"
        )
        cursor.execute(
            "CREATE TABLE exam_attempt_drafts "
            "(id INTEGER PRIMARY KEY)"
        )
        conn.rollback()

        after_conn = sqlite3.connect(str(self.target))
        after = migration.snapshot_database(after_conn.cursor())
        after_conn.close()
        self.assertEqual(before, after)
        check = sqlite3.connect(str(self.target))
        has_duration = any(
            row[1] == "duration_minutes"
            for row in check.execute(
                "PRAGMA table_info(exam_papers)"
            ).fetchall()
        )
        check.close()
        self.assertFalse(has_duration)


if __name__ == "__main__":
    unittest.main()
