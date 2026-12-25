import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from database import final_exam_maintenance as migration


def create_legacy_database(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript("""
        CREATE TABLE teachers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        );
        CREATE TABLE students (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL
        );
        CREATE TABLE courses (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL
        );
        CREATE TABLE exam_papers (
            id INTEGER PRIMARY KEY,
            teacher_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft','approved','published','retired')),
            total_marks INTEGER NOT NULL DEFAULT 70,
            generated_by TEXT NOT NULL DEFAULT 'manual',
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            approved_at TIMESTAMP,
            published_at TIMESTAMP,
            FOREIGN KEY (teacher_id) REFERENCES teachers(id),
            FOREIGN KEY (course_id) REFERENCES courses(id)
        );
        CREATE TABLE exam_questions (
            id INTEGER PRIMARY KEY,
            paper_id INTEGER NOT NULL,
            qtype TEXT NOT NULL,
            prompt TEXT NOT NULL,
            marks INTEGER NOT NULL,
            position INTEGER NOT NULL,
            FOREIGN KEY (paper_id) REFERENCES exam_papers(id)
        );
        CREATE TABLE exam_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'submitted'
                CHECK (status IN ('submitted','evaluated','approved')),
            total_awarded REAL,
            total_max REAL,
            percentage REAL,
            result TEXT CHECK (result IS NULL OR result IN ('PASS','FAIL')),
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
        );
        CREATE TABLE exam_submission_answers (
            id INTEGER PRIMARY KEY,
            submission_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            student_answer TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (submission_id)
                REFERENCES exam_submissions(id) ON DELETE CASCADE,
            FOREIGN KEY (question_id) REFERENCES exam_questions(id)
        );
        CREATE INDEX custom_submission_status
            ON exam_submissions(status, id);
        CREATE TRIGGER preserve_submission_feedback
            AFTER UPDATE OF feedback ON exam_submissions
            BEGIN
                SELECT NEW.feedback;
            END;
        CREATE VIEW exam_submission_view AS
            SELECT id, paper_id, student_id, status
            FROM exam_submissions;

        INSERT INTO teachers (id, name) VALUES (1, 'Teacher');
        INSERT INTO students (id, name) VALUES (1, 'Student');
        INSERT INTO courses (id, title) VALUES (39193, 'Temporary');
        INSERT INTO exam_papers
            (id, teacher_id, course_id, title)
            VALUES (1, 1, 39193, 'Final');
        INSERT INTO exam_questions
            (id, paper_id, qtype, prompt, marks, position)
            VALUES (1, 1, 'mcq', 'Question', 2, 0);
        INSERT INTO exam_submissions
            (id, paper_id, student_id, status, feedback)
            VALUES (7, 1, 1, 'approved', 'Preserve');
        INSERT INTO exam_submission_answers
            (id, submission_id, question_id, student_answer)
            VALUES (11, 7, 1, 'Answer');
    """)
    conn.commit()
    conn.close()


class FinalExamMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            prefix="learnai-final-exam-maintenance-",
            ignore_cleanup_errors=True,
        )
        self.root = Path(self.temp_dir.name)
        self.target = self.root / "temporary-disposable.db"
        create_legacy_database(self.target)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_migration_preserves_records_indexes_trigger_view_and_foreign_keys(self):
        backup = self.root / "safety.db"
        result = migration._run_migration_unchecked(self.target, backup)

        conn = sqlite3.connect(str(self.target))
        conn.execute("PRAGMA foreign_keys=ON")
        self.assertEqual(
            conn.execute(
                "SELECT id, paper_id, student_id, attempt_no, status, feedback "
                "FROM exam_submissions"
            ).fetchall(),
            [(7, 1, 1, 1, "approved", "Preserve")],
        )
        self.assertEqual(
            conn.execute(
                "SELECT id, submission_id, question_id, student_answer "
                "FROM exam_submission_answers"
            ).fetchall(),
            [(11, 7, 1, "Answer")],
        )
        self.assertIsNotNone(conn.execute(
            "SELECT 1 FROM sqlite_schema "
            "WHERE type='index' AND name='custom_submission_status'"
        ).fetchone())
        self.assertIsNotNone(conn.execute(
            "SELECT 1 FROM sqlite_schema "
            "WHERE type='trigger' "
            "AND name='preserve_submission_feedback'"
        ).fetchone())
        self.assertIsNotNone(conn.execute(
            "SELECT 1 FROM sqlite_schema "
            "WHERE type='view' AND name='exam_submission_view'"
        ).fetchone())
        self.assertEqual(
            [],
            conn.execute("PRAGMA foreign_key_check").fetchall(),
        )
        self.assertEqual(
            ("ok",),
            conn.execute("PRAGMA integrity_check").fetchone(),
        )
        conn.close()
        self.assertTrue(backup.is_file())
        self.assertEqual(
            0,
            result["foreign_key_violations"].__len__(),
        )

    def test_second_run_is_idempotent(self):
        backup1 = self.root / "safety-first.db"
        result1 = migration._run_migration_unchecked(self.target, backup1)
        schema1 = result1["final_schema"]
        data1 = result1["final_data"]

        backup2 = self.root / "safety-second.db"
        result2 = migration._run_migration_unchecked(self.target, backup2)

        self.assertEqual(schema1, result2["final_schema"])
        self.assertEqual(data1, result2["final_data"])

    def test_failure_hook_rolls_back_and_restores_backup(self):
        before = sqlite3.connect(str(self.target))
        before_data = migration.snapshot_database(before.cursor())
        before_schema = migration.snapshot_schema(before.cursor())
        before.close()

        backup = self.root / "safety-failure.db"

        def inject_failure(_connection):
            raise migration.MigrationError("Injected pre-commit failure")

        with self.assertRaises(migration.MigrationError):
            migration._run_migration_unchecked(
                self.target,
                backup,
                failure_hook=inject_failure,
            )

        restored = sqlite3.connect(str(self.target))
        after_data = migration.snapshot_database(restored.cursor())
        after_schema = migration.snapshot_schema(restored.cursor())
        integrity = restored.execute("PRAGMA integrity_check").fetchone()
        foreign_keys = restored.execute("PRAGMA foreign_key_check").fetchall()
        restored.close()

        self.assertEqual(before_data, after_data)
        self.assertEqual(before_schema, after_schema)
        self.assertEqual(("ok",), integrity)
        self.assertEqual([], foreign_keys)
        self.assertTrue(backup.is_file())

    def test_existing_backup_is_never_overwritten(self):
        backup = self.root / "existing.db"
        backup.write_bytes(b"do not overwrite")
        with self.assertRaises(migration.MigrationError):
            migration.run_migration(self.target, backup)
        self.assertEqual(b"do not overwrite", backup.read_bytes())

    def test_wrong_approved_target_is_rejected(self):
        wrong = self.root / "wrong.db"
        create_legacy_database(wrong)
        backup = self.root / "wrong-safety.db"
        with self.assertRaises(migration.MigrationError):
            migration.run_migration(
                wrong,
                backup,
            )
        self.assertFalse(backup.exists())

    def test_custom_unique_constraint_fails_closed(self):
        conn = sqlite3.connect(str(self.target))
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "CREATE UNIQUE INDEX custom_submission_unique "
            "ON exam_submissions(status, feedback)"
        )
        conn.commit()
        conn.close()

        conn = sqlite3.connect(str(self.target))
        conn.execute("BEGIN IMMEDIATE")
        with self.assertRaises(migration.MigrationError):
            migration.rebuild_exam_submissions(conn.cursor())
        conn.rollback()
        conn.close()

    def test_custom_check_constraint_fails_closed(self):
        conn = sqlite3.connect(str(self.target))
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("ALTER TABLE exam_submissions ADD COLUMN extra TEXT")
        conn.execute("ALTER TABLE exam_submissions RENAME TO exam_submissions_old")
        conn.executescript("""
            CREATE TABLE exam_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'submitted'
                    CHECK (status IN ('submitted','evaluated','approved')),
                total_awarded REAL,
                total_max REAL,
                percentage REAL,
                result TEXT CHECK (result IS NULL OR result IN ('PASS','FAIL')),
                feedback TEXT,
                eval_model TEXT,
                eval_error TEXT,
                submitted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                evaluated_at TIMESTAMP,
                approved_at TIMESTAMP,
                approved_by INTEGER,
                extra TEXT,
                FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
                FOREIGN KEY (student_id) REFERENCES students(id),
                FOREIGN KEY (approved_by) REFERENCES teachers(id),
                UNIQUE(paper_id, student_id),
                CHECK (length(extra) <= 100)
            );
            INSERT INTO exam_submissions
                (id,paper_id,student_id,status,feedback,extra)
            SELECT id,paper_id,student_id,status,feedback,extra
            FROM exam_submissions_old;
            DROP TABLE exam_submissions_old;
        """)
        conn.commit()
        conn.close()

        conn = sqlite3.connect(str(self.target))
        conn.execute("BEGIN IMMEDIATE")
        with self.assertRaises(migration.MigrationError):
            migration.rebuild_exam_submissions(conn.cursor())
        conn.rollback()
        conn.close()

    def test_wal_backup_and_restore_preserve_committed_rows(self):
        conn = sqlite3.connect(str(self.target))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "UPDATE exam_submissions SET feedback='Wal committed' "
            "WHERE id=7"
        )
        conn.commit()
        conn.close()

        backup = self.root / "wal-safety.db"
        migration.create_exclusive_backup(self.target, backup)

        backup_conn = sqlite3.connect(str(backup))
        row = backup_conn.execute(
            "SELECT feedback FROM exam_submissions WHERE id=7"
        ).fetchone()
        backup_conn.close()
        self.assertEqual(("Wal committed",), row)

    def test_restore_failure_is_reported(self):
        backup = self.root / "restore-failure.db"

        def inject_failure(_connection):
            raise migration.MigrationError("Injected pre-commit failure")

        with patch.object(
            migration,
            "restore_verified_backup",
            side_effect=migration.MigrationError("Injected restore failure"),
        ):
            with self.assertRaises(migration.MigrationError):
                migration._run_migration_unchecked(
                    self.target,
                    backup,
                    failure_hook=inject_failure,
                )

    def test_post_commit_snapshot_failure_restores_backup(self):
        backup = self.root / "post-commit-failure.db"
        with patch.object(
            migration,
            "snapshot_schema",
            side_effect=[migration.snapshot_schema] if False else
            migration.MigrationError("Injected post-commit snapshot failure"),
        ):
            with self.assertRaises(migration.MigrationError):
                migration._run_migration_unchecked(
                    self.target,
                    backup,
                )

    def test_commit_failure_restores_backup(self):
        backup = self.root / "commit-failure.db"
        with patch.object(
            migration,
            "commit_transaction",
            side_effect=migration.MigrationError("Injected commit failure"),
        ):
            with self.assertRaises(migration.MigrationError):
                migration._run_migration_unchecked(
                    self.target,
                    backup,
                )
        self.assertTrue(backup.is_file())

    def test_rollback_failure_still_restores_backup(self):
        backup = self.root / "rollback-failure.db"
        def inject_failure(_connection):
            raise migration.MigrationError("Injected pre-commit failure")

        with patch.object(
            migration,
            "rollback_transaction",
            side_effect=migration.MigrationError("Injected rollback failure"),
        ):
            with self.assertRaises(migration.MigrationError):
                migration._run_migration_unchecked(
                    self.target,
                    backup,
                    failure_hook=inject_failure,
                )
        self.assertTrue(backup.is_file())

    def test_post_commit_hook_failure_restores_backup(self):
        backup = self.root / "post-commit-hook.db"
        def inject_post_commit(_target):
            raise migration.MigrationError("Injected post-commit failure")

        with self.assertRaises(migration.MigrationError):
            migration._run_migration_unchecked(
                self.target,
                backup,
                post_commit_hook=inject_post_commit,
            )
        self.assertTrue(backup.is_file())


if __name__ == "__main__":
    unittest.main()
