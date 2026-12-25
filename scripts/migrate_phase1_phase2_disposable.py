#!/usr/bin/env python3
"""
Apply only the reviewed LearnAI Final Exam Phase 1/2 schema changes to the
single disposable database created for this task.

This runner does not import or invoke the earlier isolated migration script,
database.data, create_tables(), seed code, Streamlit, or notification code.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
from pathlib import Path
import ctypes
from ctypes import wintypes


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TARGET_DB = (
    PROJECT_ROOT
    / "backups"
    / "learning_platform_phase2_disposable_test_20261214_131557.db"
).resolve(strict=False)
SAFETY_COPY = (
    PROJECT_ROOT
    / "backups"
    / "learning_platform_phase2_disposable_test_20261214_131557_pre_migration.db"
).resolve(strict=False)
REPORT = (
    PROJECT_ROOT
    / "LearnAI_Reports_Review"
    / "phase2_disposable_migration_execution_report.md"
).resolve(strict=False)

EXPECTED_TARGET_SHA256 = (
    "41fba55a9c662c62c36facf76c58c2a9862770fb5832c9abfb2cf43084ca2165"
)
EXPECTED_TARGET_SIZE = 3919872


EXAM_PAPERS_DDL = """
CREATE TABLE IF NOT EXISTS exam_papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    teacher_id INTEGER NOT NULL,
    course_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'published', 'retired')),
    total_marks INTEGER NOT NULL DEFAULT 70 CHECK (total_marks >= 0),
    duration_minutes INTEGER NOT NULL DEFAULT 180
        CHECK (duration_minutes > 0),
    generated_by TEXT NOT NULL DEFAULT 'manual'
        CHECK (generated_by IN ('manual', 'gemini')),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TIMESTAMP,
    published_at TIMESTAMP,
    FOREIGN KEY (teacher_id) REFERENCES teachers(id),
    FOREIGN KEY (course_id) REFERENCES courses(id)
)
"""

EXAM_QUESTIONS_DDL = """
CREATE TABLE IF NOT EXISTS exam_questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    chapter_id INTEGER,
    topic_id INTEGER,
    qtype TEXT NOT NULL
        CHECK (qtype IN ('mcq', 'short', 'long')),
    prompt TEXT NOT NULL,
    options_json TEXT,
    answer_key TEXT,
    model_answer TEXT,
    marking_guide TEXT,
    marks INTEGER NOT NULL DEFAULT 1 CHECK (marks > 0),
    position INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (paper_id) REFERENCES exam_papers(id) ON DELETE CASCADE
)
"""

EXAM_GEN_COOLDOWNS_DDL = """
CREATE TABLE IF NOT EXISTS exam_gen_cooldowns (
    course_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    failed_at REAL NOT NULL,
    PRIMARY KEY (course_id, kind)
)
"""

EXAM_SUBMISSIONS_DDL = """
CREATE TABLE IF NOT EXISTS exam_submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL DEFAULT 1 CHECK (attempt_no >= 1),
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
    UNIQUE(paper_id, student_id, attempt_no)
)
"""

EXAM_SUBMISSIONS_NEW_DDL = EXAM_SUBMISSIONS_DDL.replace(
    "CREATE TABLE IF NOT EXISTS exam_submissions",
    "CREATE TABLE exam_submissions_new",
)

EXAM_SUBMISSION_ANSWERS_DDL = """
CREATE TABLE IF NOT EXISTS exam_submission_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submission_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    student_answer TEXT NOT NULL DEFAULT '',
    awarded_marks REAL,
    teacher_note TEXT,
    ai_suggested_marks REAL,
    eval_status TEXT,
    eval_confidence TEXT,
    eval_detail TEXT,
    FOREIGN KEY (submission_id) REFERENCES exam_submissions(id) ON DELETE CASCADE,
    FOREIGN KEY (question_id) REFERENCES exam_questions(id),
    UNIQUE(submission_id, question_id)
)
"""

EXAM_RETAKE_AUTHORIZATIONS_DDL = """
CREATE TABLE IF NOT EXISTS exam_retake_authorizations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    submission_id INTEGER NOT NULL,
    authorized_by INTEGER NOT NULL,
    authorized_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    consumed_submission_id INTEGER,
    FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
    FOREIGN KEY (student_id) REFERENCES students(id),
    FOREIGN KEY (submission_id) REFERENCES exam_submissions(id),
    FOREIGN KEY (authorized_by) REFERENCES teachers(id),
    FOREIGN KEY (consumed_submission_id)
        REFERENCES exam_submissions(id)
)
"""

EXAM_ATTEMPT_DRAFTS_DDL = """
CREATE TABLE IF NOT EXISTS exam_attempt_drafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    student_id INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL CHECK (attempt_no >= 1),
    started_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    deadline TIMESTAMP NOT NULL,
    submitted_submission_id INTEGER,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
    FOREIGN KEY (student_id) REFERENCES students(id),
    FOREIGN KEY (submitted_submission_id)
        REFERENCES exam_submissions(id),
    UNIQUE(paper_id, student_id, attempt_no)
)
"""

EXAM_DRAFT_ANSWERS_DDL = """
CREATE TABLE IF NOT EXISTS exam_draft_answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    draft_id INTEGER NOT NULL,
    question_id INTEGER NOT NULL,
    answer_text TEXT NOT NULL DEFAULT '',
    marked_for_review INTEGER NOT NULL DEFAULT 0
        CHECK (marked_for_review IN (0, 1)),
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (draft_id) REFERENCES exam_attempt_drafts(id)
        ON DELETE CASCADE,
    FOREIGN KEY (question_id) REFERENCES exam_questions(id),
    UNIQUE(draft_id, question_id)
)
"""

EXAM_PROCTORING_EVENTS_DDL = """
CREATE TABLE IF NOT EXISTS exam_proctoring_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL,
    paper_id INTEGER NOT NULL,
    submission_id INTEGER,
    event_type TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (student_id) REFERENCES students(id),
    FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
    FOREIGN KEY (submission_id) REFERENCES exam_submissions(id)
)
"""


class RunnerError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def windows_physical_identity(path: Path) -> tuple[int, int] | None:
    if os.name != "nt":
        stat_result = path.stat()
        return (getattr(stat_result, "st_dev", -1),
                getattr(stat_result, "st_ino", -1))

    class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.GetFileInformationByHandle.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(BY_HANDLE_FILE_INFORMATION),
    )
    kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    invalid_handle = wintypes.HANDLE(-1).value
    share_flags = 0x00000001 | 0x00000002 | 0x00000004
    handle = kernel32.CreateFileW(
        str(path),
        0,
        share_flags,
        None,
        3,
        0,
        None,
    )
    if handle == invalid_handle or handle is None:
        raise RunnerError(
            f"Cannot open file for physical identity verification: "
            f"{path}"
        )

    try:
        info = BY_HANDLE_FILE_INFORMATION()
        if not kernel32.GetFileInformationByHandle(
            handle,
            ctypes.byref(info),
        ):
            raise RunnerError(
                f"Cannot read physical file identity: {path}"
            )
        file_index = (info.nFileIndexHigh << 32) | info.nFileIndexLow
        return (info.dwVolumeSerialNumber, file_index)
    finally:
        if not kernel32.CloseHandle(handle):
            raise RunnerError(
                f"Cannot close physical identity handle: {path}"
            )


def find_reparse_point(path: Path) -> Path | None:
    if os.name != "nt":
        return None

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
    kernel32.GetFileAttributesW.restype = wintypes.DWORD

    resolved = Path(os.path.abspath(str(path)))
    if not resolved.drive:
        return None
    parts = resolved.parts
    current = Path(parts[0])
    for part in parts[1:] if len(parts) > 1 else []:
        current = current / part
        attrs = kernel32.GetFileAttributesW(str(current))
        if attrs == 0xFFFFFFFF:
            error_code = ctypes.get_last_error()
            if error_code == 2:
                continue
            raise RunnerError(
                f"Cannot inspect reparse-point path {current}: "
                f"WinError {error_code}"
            )
        if attrs & 0x400:
            return current
    return None


def verify_target_identity(
    target: Path,
    expected_hash: str,
    expected_size: int,
) -> tuple[int, int]:
    if target.is_symlink():
        raise RunnerError(f"Refusing symbolic-link target: {target}")
    reparse_point = find_reparse_point(target)
    if reparse_point is not None:
        raise RunnerError(
            f"Refusing reparse-point target {target}: {reparse_point}"
        )
    if not target.is_file():
        raise RunnerError(f"Disposable target is missing: {target}")
    if target.stat().st_size != expected_size:
        raise RunnerError("Disposable target size mismatch")
    if sha256_file(target) != expected_hash:
        raise RunnerError("Disposable target SHA-256 mismatch")
    identity = windows_physical_identity(target)
    if identity is None:
        raise RunnerError("Cannot verify disposable target identity")
    return identity


def quote_identifier(name: str) -> str:
    if "\x00" in name:
        raise RunnerError("NUL is not allowed in a SQLite identifier")
    return '"' + name.replace('"', '""') + '"'


def table_columns(cursor: sqlite3.Cursor, table: str) -> list[tuple]:
    return cursor.execute(
        f"PRAGMA table_info({quote_identifier(table)})"
    ).fetchall()


def table_exists(cursor: sqlite3.Cursor, table: str) -> bool:
    return cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone() is not None


def add_column(
    cursor: sqlite3.Cursor,
    table: str,
    name: str,
    definition: str,
) -> bool:
    existing = {row[1] for row in table_columns(cursor, table)}
    if name in existing:
        return False
    cursor.execute(
        f"ALTER TABLE {quote_identifier(table)} "
        f"ADD COLUMN {quote_identifier(name)} {definition}"
    )
    return True


def snapshot_database(cursor: sqlite3.Cursor) -> dict:
    snapshot = {}
    table_names = [
        row[0]
        for row in cursor.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )
    ]
    for table in table_names:
        columns_info = table_columns(cursor, table)
        columns = [row[1] for row in columns_info]
        primary_keys = [
            row[1]
            for row in sorted(columns_info, key=lambda row: row[5])
            if row[5] > 0
        ]
        rows = cursor.execute(
            f"SELECT * FROM {quote_identifier(table)}"
        ).fetchall()
        indexes = {name: i for i, name in enumerate(columns)}
        row_map = {}
        for row_index, row in enumerate(rows):
            if primary_keys:
                key = tuple(row[indexes[name]] for name in primary_keys)
            else:
                key = ("row", row_index)
            row_map[key] = tuple(row)
        snapshot[table] = {
            "columns": columns,
            "primary_keys": primary_keys,
            "rows": row_map,
            "count": len(rows),
        }
    return snapshot


def snapshot_schema_objects(cursor: sqlite3.Cursor) -> dict:
    rows = cursor.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite_%' "
        "ORDER BY type, name"
    ).fetchall()
    return {
        (row_type, name): (table_name, sql)
        for row_type, name, table_name, sql in rows
    }


def verify_existing_schema_objects(
    cursor: sqlite3.Cursor,
    before: dict,
    label: str,
) -> None:
    after = snapshot_schema_objects(cursor)
    for key, before_object in before.items():
        if key not in after:
            raise RunnerError(
                f"{label}: existing schema object disappeared: {key}"
            )
        if after[key] != before_object:
            raise RunnerError(
                f"{label}: existing schema object changed: {key}"
            )


def verify_snapshot_unchanged(
    cursor: sqlite3.Cursor,
    before: dict,
    label: str,
) -> None:
    after = snapshot_database(cursor)
    for table, before_table in before.items():
        if table not in after:
            raise RunnerError(f"{label}: existing table disappeared: {table}")
        after_table = after[table]
        if before_table["count"] != after_table["count"]:
            raise RunnerError(
                f"{label}: {table} row count changed "
                f"{before_table['count']} -> {after_table['count']}"
            )
        if set(before_table["rows"]) != set(after_table["rows"]):
            raise RunnerError(
                f"{label}: {table} primary-key IDs changed"
            )

        before_indexes = {
            name: i for i, name in enumerate(before_table["columns"])
        }
        after_indexes = {
            name: i for i, name in enumerate(after_table["columns"])
        }
        for key, before_row in before_table["rows"].items():
            after_row = after_table["rows"][key]
            for name in before_table["columns"]:
                if name not in after_indexes:
                    continue
                if before_row[before_indexes[name]] != after_row[after_indexes[name]]:
                    raise RunnerError(
                        f"{label}: {table} row {key} column {name} changed"
                    )


def rebuild_exam_submissions(
    cursor: sqlite3.Cursor,
    parent_before: dict,
) -> bool:
    if not table_exists(cursor, "exam_submissions"):
        cursor.execute(EXAM_SUBMISSIONS_DDL)
        return False

    columns = {row[1] for row in table_columns(cursor, "exam_submissions")}
    if "attempt_no" in columns:
        return False

    allowed = {
        "id", "paper_id", "student_id", "status", "total_awarded",
        "total_max", "percentage", "result", "feedback", "eval_model",
        "eval_error", "submitted_at", "evaluated_at", "approved_at",
        "approved_by",
    }
    if not {"id", "paper_id", "student_id"}.issubset(columns):
        raise RunnerError("Legacy exam_submissions lacks required identity columns")
    unknown = columns - allowed
    if unknown:
        raise RunnerError(
            f"Refusing rebuild with unknown legacy exam_submissions columns: "
            f"{sorted(unknown)}"
        )
    if table_exists(cursor, "exam_submissions_new"):
        raise RunnerError("Refusing rebuild because exam_submissions_new exists")

    legacy_table_sql_row = cursor.execute(
        "SELECT sql FROM sqlite_schema "
        "WHERE type='table' AND name='exam_submissions'"
    ).fetchone()
    legacy_table_sql = legacy_table_sql_row[0] if legacy_table_sql_row else ""

    # Preserve every explicit index and trigger attached to exam_submissions.
    custom_indexes = []
    for index_row in cursor.execute(
        "PRAGMA index_list('exam_submissions')"
    ).fetchall():
        index_name = index_row[1]
        index_sql_row = cursor.execute(
            "SELECT sql FROM sqlite_schema "
            "WHERE type='index' AND name=?",
            (index_name,),
        ).fetchone()
        if index_sql_row and index_sql_row[0]:
            custom_indexes.append((index_name, index_sql_row[0]))

    legacy_triggers = cursor.execute(
        "SELECT name, sql FROM sqlite_schema "
        "WHERE type='trigger' AND tbl_name='exam_submissions'"
        " ORDER BY name"
    ).fetchall()

    legacy_views = cursor.execute(
        "SELECT name, sql FROM sqlite_schema "
        "WHERE type='view' "
        "AND lower(COALESCE(sql, '')) LIKE '%exam_submissions%' "
        "ORDER BY name"
    ).fetchall()

    legacy_foreign_keys = cursor.execute(
        "PRAGMA foreign_key_list('exam_submissions')"
    ).fetchall()

    known_foreign_tables = {
        row[2] for row in legacy_foreign_keys
    }
    if known_foreign_tables - {"exam_papers", "students", "teachers"}:
        raise RunnerError(
            "Refusing rebuild with unexpected exam_submissions foreign keys"
        )

    legacy_unique_signatures = []
    for index_row in cursor.execute(
        "PRAGMA index_list('exam_submissions')"
    ).fetchall():
        if not index_row[2]:
            continue
        index_name = index_row[1]
        indexed_columns = tuple(
            row[2]
            for row in cursor.execute(
                f"PRAGMA index_info({quote_identifier(index_name)})"
            ).fetchall()
            if row[2] is not None
        )
        legacy_unique_signatures.append(indexed_columns)
    if legacy_unique_signatures != [("paper_id", "student_id")]:
        raise RunnerError(
            "Refusing rebuild with unexpected exam_submissions "
            "UNIQUE constraints"
        )
    if legacy_table_sql:
        if legacy_table_sql.count("CHECK") != 2:
            raise RunnerError(
                "Refusing rebuild with unknown exam_submissions CHECK constraints"
            )

    for view_name, _view_sql in legacy_views:
        cursor.execute(
            f"DROP VIEW {quote_identifier(view_name)}"
        )

    cursor.execute(EXAM_SUBMISSIONS_NEW_DDL)

    insert_columns = [
        "id", "paper_id", "student_id", "attempt_no", "status",
        "total_awarded", "total_max", "percentage", "result", "feedback",
        "eval_model", "eval_error", "submitted_at", "evaluated_at",
        "approved_at", "approved_by",
    ]
    defaults = {
        "status": "'submitted'",
        "total_awarded": "NULL",
        "total_max": "NULL",
        "percentage": "NULL",
        "result": "NULL",
        "feedback": "NULL",
        "eval_model": "NULL",
        "eval_error": "NULL",
        "submitted_at": "CURRENT_TIMESTAMP",
        "evaluated_at": "NULL",
        "approved_at": "NULL",
        "approved_by": "NULL",
    }
    expressions = ["id", "paper_id", "student_id", "1"]
    for name in insert_columns[4:]:
        expressions.append(
            quote_identifier(name) if name in columns else defaults[name]
        )

    cursor.execute(
        f"INSERT INTO exam_submissions_new "
        f"({', '.join(quote_identifier(n) for n in insert_columns)}) "
        f"SELECT {', '.join(expressions)} FROM exam_submissions"
    )
    cursor.execute("DROP TABLE exam_submissions")
    cursor.execute(
        "ALTER TABLE exam_submissions_new RENAME TO exam_submissions"
    )
    for view_name, view_sql in legacy_views:
        if view_sql:
            cursor.execute(view_sql)
    for _index_name, index_sql in custom_indexes:
        cursor.execute(index_sql)
    for _trigger_name, trigger_sql in legacy_triggers:
        if trigger_sql:
            cursor.execute(trigger_sql)

    cursor.execute(
        "CREATE INDEX idx_exam_submissions_paper "
        "ON exam_submissions(paper_id, status, id)"
    )
    cursor.execute(
        "CREATE INDEX idx_exam_submissions_student "
        "ON exam_submissions(student_id, status, id)"
    )
    cursor.execute(
        "INSERT OR REPLACE INTO sqlite_sequence (name, seq) "
        "SELECT 'exam_submissions', COALESCE(MAX(id), 0) "
        "FROM exam_submissions"
    )

    for index_name, index_sql in custom_indexes:
        recreated = cursor.execute(
            "SELECT sql FROM sqlite_schema "
            "WHERE type='index' AND name=?",
            (index_name,),
        ).fetchone()
        if not recreated or recreated[0] != index_sql:
            raise RunnerError(
                f"Custom exam_submissions index was not preserved: "
                f"{index_name}"
            )

    for trigger_name, trigger_sql in legacy_triggers:
        recreated = cursor.execute(
            "SELECT sql FROM sqlite_schema "
            "WHERE type='trigger' AND name=?",
            (trigger_name,),
        ).fetchone()
        if not recreated or recreated[0] != trigger_sql:
            raise RunnerError(
                f"exam_submissions trigger was not preserved: "
                f"{trigger_name}"
            )

    for view_name, view_sql in legacy_views:
        recreated = cursor.execute(
            "SELECT sql FROM sqlite_schema "
            "WHERE type='view' AND name=?",
            (view_name,),
        ).fetchone()
        if not recreated or recreated[0] != view_sql:
            raise RunnerError(
                f"View referencing exam_submissions changed: {view_name}"
            )

    new_foreign_keys = cursor.execute(
        "PRAGMA foreign_key_list('exam_submissions')"
    ).fetchall()
    if len(new_foreign_keys) != len(legacy_foreign_keys):
        raise RunnerError(
            "exam_submissions foreign-key count changed during rebuild"
        )
    legacy_fk_signature = {
        (row[2], row[3], row[4], row[5], row[6])
        for row in legacy_foreign_keys
    }
    new_fk_signature = {
        (row[2], row[3], row[4], row[5], row[6])
        for row in new_foreign_keys
    }
    if new_fk_signature != legacy_fk_signature:
        raise RunnerError(
            "exam_submissions foreign-key definitions changed during rebuild"
        )

    new_table_sql_row = cursor.execute(
        "SELECT sql FROM sqlite_schema "
        "WHERE type='table' AND name='exam_submissions'"
    ).fetchone()
    if not new_table_sql_row or "attempt_no" not in new_table_sql_row[0]:
        raise RunnerError(
            "Rebuilt exam_submissions table lacks attempt_no constraint"
        )
    if legacy_table_sql:
        for required_constraint in (
            "FOREIGN KEY (paper_id)",
            "FOREIGN KEY (student_id)",
            "FOREIGN KEY (approved_by)",
        ):
            if required_constraint not in legacy_table_sql:
                raise RunnerError(
                    f"Legacy exam_submissions missing expected constraint: "
                    f"{required_constraint}"
                )
    return True


def apply_migration(cursor: sqlite3.Cursor) -> bool:
    cursor.execute(EXAM_PAPERS_DDL)
    cursor.execute(EXAM_QUESTIONS_DDL)
    cursor.execute(EXAM_GEN_COOLDOWNS_DDL)

    rebuilt = rebuild_exam_submissions(
        cursor,
        {},
    )

    cursor.execute(EXAM_SUBMISSION_ANSWERS_DDL)
    cursor.execute(EXAM_RETAKE_AUTHORIZATIONS_DDL)
    cursor.execute(EXAM_ATTEMPT_DRAFTS_DDL)
    cursor.execute(EXAM_DRAFT_ANSWERS_DDL)
    cursor.execute(EXAM_PROCTORING_EVENTS_DDL)

    add_column(
        cursor,
        "exam_papers",
        "duration_minutes",
        "INTEGER NOT NULL DEFAULT 180 CHECK (duration_minutes > 0)",
    )
    add_column(
        cursor,
        "exam_proctoring_events",
        "submission_id",
        "INTEGER REFERENCES exam_submissions(id)",
    )

    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_exam_papers_course "
        "ON exam_papers(course_id, status, id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_exam_questions_paper "
        "ON exam_questions(paper_id, position, id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_exam_submissions_paper "
        "ON exam_submissions(paper_id, status, id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_exam_submissions_student "
        "ON exam_submissions(student_id, status, id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_exam_answers_submission "
        "ON exam_submission_answers(submission_id, question_id)"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_exam_retake_active "
        "ON exam_retake_authorizations(paper_id, student_id) "
        "WHERE consumed_submission_id IS NULL"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_exam_proctoring_lookup "
        "ON exam_proctoring_events(paper_id, student_id, id)"
    )
    return rebuilt


def immutable_readonly(path: Path) -> sqlite3.Connection:
    uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def create_exclusive_safety_copy(
    target: Path,
    safety_copy: Path,
) -> None:
    if safety_copy.exists():
        raise RunnerError(
            f"Pre-migration safety copy already exists: {safety_copy}"
        )
    reparse_point = find_reparse_point(safety_copy)
    if reparse_point is not None:
        raise RunnerError(
            f"Refusing reparse-point safety copy path "
            f"{safety_copy}: {reparse_point}"
        )

    try:
        descriptor = os.open(
            str(safety_copy),
            os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_BINARY,
            0o600,
        )
    except FileExistsError as error:
        raise RunnerError(
            f"Refusing to overwrite existing safety copy: {safety_copy}"
        ) from error
    except OSError as error:
        raise RunnerError(
            f"Cannot create safety copy exclusively: {error}"
        ) from error

    os.close(descriptor)

    source = immutable_readonly(target)
    safety = sqlite3.connect(str(safety_copy))
    try:
        source.backup(safety)
        safety.commit()
    except Exception:
        try:
            safety.close()
        finally:
            source.close()
            safety_copy.unlink(missing_ok=True)
        raise
    finally:
        if safety is not None:
            safety.close()
        source.close()


def restore_safety_copy(
    target: Path,
    safety_copy: Path,
) -> None:
    if not safety_copy.is_file():
        raise RunnerError("Cannot restore: safety copy is missing")
    safety = immutable_readonly(safety_copy)
    restored = sqlite3.connect(str(target), timeout=30.0)
    try:
        safety.backup(restored)
        restored.commit()
    finally:
        restored.close()
        safety.close()


def verify_required_schema(cursor: sqlite3.Cursor) -> None:
    required = {
        "exam_papers": {"id", "duration_minutes", "status"},
        "exam_questions": {"id", "paper_id", "qtype", "prompt", "marks", "position"},
        "exam_submissions": {"id", "attempt_no", "status"},
        "exam_submission_answers": {"id", "submission_id", "question_id"},
        "exam_retake_authorizations": {"id", "paper_id", "student_id", "submission_id"},
        "exam_attempt_drafts": {"id", "paper_id", "student_id", "attempt_no", "deadline"},
        "exam_draft_answers": {"id", "draft_id", "question_id", "answer_text"},
        "exam_proctoring_events": {"id", "student_id", "paper_id", "submission_id"},
        "exam_gen_cooldowns": {"course_id", "kind", "failed_at"},
    }
    for table, columns in required.items():
        if not table_exists(cursor, table):
            raise RunnerError(f"Required table missing: {table}")
        actual = {row[1] for row in table_columns(cursor, table)}
        missing = columns - actual
        if missing:
            raise RunnerError(
                f"{table} missing required columns: {sorted(missing)}"
            )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Apply reviewed Final Exam migrations to the disposable copy."
    )
    parser.add_argument(
        "--target",
        required=True,
        help="Exact disposable database path",
    )
    return parser


def main() -> int:
    args = parse_args().parse_args()
    lexical_target = Path(args.target).expanduser()
    if lexical_target.is_symlink():
        raise RunnerError(
            f"Refusing symbolic-link target: {lexical_target}"
        )
    target = lexical_target.resolve(strict=False)

    if target != TARGET_DB:
        raise RunnerError(
            "Refusing target. Only this exact disposable database is allowed:\n"
            f"  {TARGET_DB}\n"
            f"  supplied: {target}"
        )
    pre_open_identity = verify_target_identity(
        target,
        EXPECTED_TARGET_SHA256,
        EXPECTED_TARGET_SIZE,
    )
    target_hash = sha256_file(target)
    if SAFETY_COPY.exists():
        raise RunnerError(
            f"Pre-migration safety copy already exists: {SAFETY_COPY}"
        )

    create_exclusive_safety_copy(target, SAFETY_COPY)

    check = immutable_readonly(SAFETY_COPY)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchall()
        foreign_keys = check.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        check.close()
    if integrity != [("ok",)] or foreign_keys:
        SAFETY_COPY.unlink(missing_ok=True)
        raise RunnerError(
            f"Safety copy verification failed: integrity={integrity}, "
            f"foreign_keys={foreign_keys}"
        )

    target_check = immutable_readonly(target)
    safety_check = immutable_readonly(SAFETY_COPY)
    try:
        target_snapshot = snapshot_database(target_check.cursor())
        safety_snapshot = snapshot_database(safety_check.cursor())
        target_schema = snapshot_schema_objects(target_check.cursor())
        safety_schema = snapshot_schema_objects(safety_check.cursor())
    finally:
        safety_check.close()
        target_check.close()
    if target_snapshot != safety_snapshot or target_schema != safety_schema:
        SAFETY_COPY.unlink(missing_ok=True)
        raise RunnerError(
            "Safety copy does not exactly preserve target data and schema"
        )

    conn = sqlite3.connect(str(target), timeout=30.0, isolation_level=None)
    conn.execute("PRAGMA foreign_keys=ON")
    post_open_identity = verify_target_identity(
        target,
        EXPECTED_TARGET_SHA256,
        EXPECTED_TARGET_SIZE,
    )
    if post_open_identity != pre_open_identity:
        conn.close()
        raise RunnerError(
            "Disposable target physical identity changed before migration"
        )
    cursor = conn.cursor()

    rebuild_needed = False
    if table_exists(cursor, "exam_submissions"):
        columns = {
            row[1]
            for row in table_columns(cursor, "exam_submissions")
        }
        rebuild_needed = "attempt_no" not in columns
    if rebuild_needed:
        conn.execute("PRAGMA foreign_keys=OFF")

    conn.execute("BEGIN IMMEDIATE")
    try:
        before_pass1 = snapshot_database(cursor)
        before_schema = snapshot_schema_objects(cursor)
        rebuilt = rebuild_exam_submissions(
            cursor,
            before_pass1.get("exam_submissions", {}),
        )

        cursor.execute(EXAM_PAPERS_DDL)
        cursor.execute(EXAM_QUESTIONS_DDL)
        cursor.execute(EXAM_GEN_COOLDOWNS_DDL)
        cursor.execute(EXAM_SUBMISSION_ANSWERS_DDL)
        cursor.execute(EXAM_RETAKE_AUTHORIZATIONS_DDL)
        cursor.execute(EXAM_ATTEMPT_DRAFTS_DDL)
        cursor.execute(EXAM_DRAFT_ANSWERS_DDL)
        cursor.execute(EXAM_PROCTORING_EVENTS_DDL)

        add_column(
            cursor,
            "exam_papers",
            "duration_minutes",
            "INTEGER NOT NULL DEFAULT 180 CHECK (duration_minutes > 0)",
        )
        add_column(
            cursor,
            "exam_proctoring_events",
            "submission_id",
            "INTEGER REFERENCES exam_submissions(id)",
        )

        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_exam_papers_course "
            "ON exam_papers(course_id, status, id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_exam_questions_paper "
            "ON exam_questions(paper_id, position, id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_exam_submissions_paper "
            "ON exam_submissions(paper_id, status, id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_exam_submissions_student "
            "ON exam_submissions(student_id, status, id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_exam_answers_submission "
            "ON exam_submission_answers(submission_id, question_id)"
        )
        cursor.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_exam_retake_active "
            "ON exam_retake_authorizations(paper_id, student_id) "
            "WHERE consumed_submission_id IS NULL"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_exam_proctoring_lookup "
            "ON exam_proctoring_events(paper_id, student_id, id)"
        )

        if rebuilt:
            bad_attempts = cursor.execute(
                "SELECT id, attempt_no FROM exam_submissions "
                "WHERE attempt_no != 1"
            ).fetchall()
            if bad_attempts:
                raise RunnerError(
                    f"Rebuilt submissions have unexpected attempt_no values: "
                    f"{bad_attempts}"
                )

        verify_snapshot_unchanged(
            cursor,
            before_pass1,
            "post-pass-1",
        )
        verify_required_schema(cursor)
        foreign_keys = cursor.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise RunnerError(
                f"Foreign-key violations after pass 1: {foreign_keys}"
            )
        integrity = cursor.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RunnerError(
                f"Integrity check failed after pass 1: {integrity}"
            )
        pass1_snapshot = snapshot_database(cursor)
        pass1_schema = snapshot_schema_objects(cursor)
        verify_existing_schema_objects(
            cursor,
            before_schema,
            "single-transaction-pass-1",
        )

        apply_migration(cursor)
        verify_snapshot_unchanged(
            cursor,
            pass1_snapshot,
            "single-transaction-pass-2",
        )
        pass2_schema = snapshot_schema_objects(cursor)
        if pass2_schema != pass1_schema:
            raise RunnerError(
                "Second migration pass changed sqlite_schema objects"
            )
        verify_required_schema(cursor)
        foreign_keys = cursor.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_keys:
            raise RunnerError(
                f"Foreign-key violations after pass 2: {foreign_keys}"
            )
        integrity = cursor.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RunnerError(
                f"Integrity check failed after pass 2: {integrity}"
            )
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        conn.close()
        try:
            restore_safety_copy(target, SAFETY_COPY)
            restored_check = immutable_readonly(target)
            try:
                restored_integrity = restored_check.execute(
                    "PRAGMA integrity_check"
                ).fetchone()
                restored_foreign_keys = restored_check.execute(
                    "PRAGMA foreign_key_check"
                ).fetchall()
            finally:
                restored_check.close()
            if restored_integrity != ("ok",) or restored_foreign_keys:
                raise RunnerError(
                    "Safety-copy restoration failed integrity/foreign-key check"
                )
        except Exception as restore_error:
            raise RunnerError(
                f"Migration failed and safety-copy restoration failed: "
                f"{restore_error}"
            ) from restore_error
        raise
    finally:
        conn.close()

    final_hash = sha256_file(target)
    report = (
        "# Phase 1/2 Disposable Migration Execution Report\n\n"
        f"- Target: `{target}`\n"
        f"- Pre-migration safety copy: `{SAFETY_COPY}`\n"
        f"- Safety copy SHA-256: `{sha256_file(SAFETY_COPY)}`\n"
        f"- Final target SHA-256: `{final_hash}`\n"
        "- Status: PASS\n"
        "- Migration pass 1: completed\n"
        "- Migration pass 2: idempotency verification completed\n"
        "- Existing record snapshot verification: passed\n"
        "- Foreign-key check: passed\n"
        "- Integrity check: passed\n"
    )
    REPORT.write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RunnerError, sqlite3.Error, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
