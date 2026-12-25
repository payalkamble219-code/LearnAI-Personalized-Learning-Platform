#!/usr/bin/env python3
"""
Apply only the LearnAI Final Exam Phase 1/2 schema migration to one isolated
database. This script intentionally does not import database.data and does not
call create_tables(), seed functions, application startup, or notification code.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sqlite3
import sys
from pathlib import Path
from typing import Iterable
import ctypes
from ctypes import wintypes


PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIVE_DB = (PROJECT_ROOT / "learning_platform.db").resolve()
ISOLATED_DB = (
    PROJECT_ROOT / "backups" / "learning_platform_phase2_isolated_test_20261214.db"
).resolve()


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
    event_type TEXT NOT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (student_id) REFERENCES students(id),
    FOREIGN KEY (paper_id) REFERENCES exam_papers(id),
    FOREIGN KEY (submission_id) REFERENCES exam_submissions(id)
)
"""

# The exact source definition has event_type TEXT NOT NULL.
EXAM_PROCTORING_EVENTS_DDL = EXAM_PROCTORING_EVENTS_DDL.replace(
    "event_type TEXT NOT NOT NULL", "event_type TEXT NOT NULL"
)


REQUIRED_COLUMNS = {
    "exam_papers": {
        "id", "teacher_id", "course_id", "title", "status", "total_marks",
        "duration_minutes", "generated_by", "created_at", "updated_at",
        "approved_at", "published_at",
    },
    "exam_questions": {
        "id", "paper_id", "chapter_id", "topic_id", "qtype", "prompt",
        "options_json", "answer_key", "model_answer", "marking_guide",
        "marks", "position",
    },
    "exam_gen_cooldowns": {"course_id", "kind", "failed_at"},
    "exam_submissions": {
        "id", "paper_id", "student_id", "attempt_no", "status",
        "total_awarded", "total_max", "percentage", "result", "feedback",
        "eval_model", "eval_error", "submitted_at", "evaluated_at",
        "approved_at", "approved_by",
    },
    "exam_submission_answers": {
        "id", "submission_id", "question_id", "student_answer",
        "awarded_marks", "teacher_note", "ai_suggested_marks",
        "eval_status", "eval_confidence", "eval_detail",
    },
    "exam_retake_authorizations": {
        "id", "paper_id", "student_id", "submission_id", "authorized_by",
        "authorized_at", "consumed_submission_id",
    },
    "exam_attempt_drafts": {
        "id", "paper_id", "student_id", "attempt_no", "started_at",
        "deadline", "submitted_submission_id", "created_at", "updated_at",
    },
    "exam_draft_answers": {
        "id", "draft_id", "question_id", "answer_text",
        "marked_for_review", "updated_at",
    },
    "exam_proctoring_events": {
        "id", "student_id", "paper_id", "submission_id", "event_type",
        "detail", "created_at",
    },
}


class MigrationError(RuntimeError):
    pass


def quote_identifier(name: str) -> str:
    if "\x00" in name:
        raise MigrationError("NUL is not allowed in a SQLite identifier")
    return '"' + name.replace('"', '""') + '"'


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def table_columns(cursor: sqlite3.Cursor, table: str) -> list[tuple]:
    rows = cursor.execute(f"PRAGMA table_info({quote_identifier(table)})").fetchall()
    return rows


def table_exists(cursor: sqlite3.Cursor, table: str) -> bool:
    row = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def table_snapshot(cursor: sqlite3.Cursor, table: str) -> dict:
    if not table_exists(cursor, table):
        return {
            "exists": False,
            "count": 0,
            "columns": [],
            "primary_keys": [],
            "rows": {},
        }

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

    column_indexes = {name: index for index, name in enumerate(columns)}
    row_map = {}
    for row_index, row in enumerate(rows):
        if primary_keys:
            key = tuple(row[column_indexes[name]] for name in primary_keys)
        else:
            key = ("row", row_index)
        row_map[key] = tuple(row)

    return {
        "exists": True,
        "count": len(rows),
        "columns": columns,
        "primary_keys": primary_keys,
        "rows": row_map,
    }


def snapshot_preserved_rows(
    cursor: sqlite3.Cursor,
    table: str,
) -> dict:
    snapshot = table_snapshot(cursor, table)
    if snapshot["exists"]:
        print(
            f"SNAPSHOT {table}: count={snapshot['count']} "
            f"primary_keys={snapshot['primary_keys']} "
            f"ids={sorted(snapshot['rows'].keys(), key=repr)}"
        )
    return snapshot


def verify_snapshot_unchanged(
    cursor: sqlite3.Cursor,
    table: str,
    before: dict,
) -> None:
    after = table_snapshot(cursor, table)
    if not before["exists"]:
        return
    if not after["exists"]:
        raise MigrationError(f"{table}: table disappeared during migration")
    if before["count"] != after["count"]:
        raise MigrationError(
            f"{table}: row count changed from {before['count']} "
            f"to {after['count']}"
        )

    before_indexes = {
        name: index for index, name in enumerate(before["columns"])
    }
    after_indexes = {
        name: index for index, name in enumerate(after["columns"])
    }

    if set(before["rows"]) != set(after["rows"]):
        raise MigrationError(
            f"{table}: primary-key IDs changed. "
            f"before={sorted(before['rows'].keys(), key=repr)} "
            f"after={sorted(after['rows'].keys(), key=repr)}"
        )

    for key, before_row in before["rows"].items():
        after_row = after["rows"][key]
        for name in before["columns"]:
            before_value = before_row[before_indexes[name]]
            after_value = after_row[after_indexes[name]]
            if before_value != after_value:
                raise MigrationError(
                    f"{table}: row {key} column {name} changed"
                )


def discover_submission_child_tables(cursor: sqlite3.Cursor) -> list[str]:
    names = []
    for row in cursor.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        " ORDER BY name"
    ):
        table = row[0]
        for fk in cursor.execute(
            f"PRAGMA foreign_key_list({quote_identifier(table)})"
        ):
            if fk[2].lower() == "exam_submissions":
                names.append(table)
                break

    for nested in ("exam_draft_answers",):
        if table_exists(cursor, nested) and nested not in names:
            names.append(nested)
    return sorted(set(names))


def ensure_columns(
    cursor: sqlite3.Cursor,
    table: str,
    definitions: dict[str, str],
) -> None:
    existing = {
        row[1] for row in table_columns(cursor, table)
    }
    for name, definition in definitions.items():
        if name not in existing:
            cursor.execute(
                f"ALTER TABLE {quote_identifier(table)} "
                f"ADD COLUMN {quote_identifier(name)} {definition}"
            )


def rebuild_exam_submissions(
    cursor: sqlite3.Cursor,
    parent_before: dict,
) -> bool:
    if not parent_before["exists"]:
        cursor.execute(EXAM_SUBMISSIONS_DDL)
        return False

    legacy_columns = set(parent_before["columns"])
    if "attempt_no" in legacy_columns:
        return False

    if {"id", "paper_id", "student_id"} - legacy_columns:
        raise MigrationError(
            "Legacy exam_submissions is missing id, paper_id, or student_id"
        )

    exact_legacy_columns = {
        "id", "paper_id", "student_id", "status", "total_awarded",
        "total_max", "percentage", "result", "feedback", "eval_model",
        "eval_error", "submitted_at", "evaluated_at", "approved_at",
        "approved_by",
    }
    unknown_columns = legacy_columns - exact_legacy_columns
    if unknown_columns:
        raise MigrationError(
            "Refusing rebuild because legacy exam_submissions has unknown "
            f"columns: {sorted(unknown_columns)}"
        )
    if table_exists(cursor, "exam_submissions_new"):
        raise MigrationError(
            "Refusing rebuild because exam_submissions_new already exists"
        )

    cursor.execute(EXAM_SUBMISSIONS_NEW_DDL)

    source_fields = {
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

    insert_columns = [
        "id", "paper_id", "student_id", "attempt_no", "status",
        "total_awarded", "total_max", "percentage", "result", "feedback",
        "eval_model", "eval_error", "submitted_at", "evaluated_at",
        "approved_at", "approved_by",
    ]
    expressions = []
    expressions.extend([
        "id", "paper_id", "student_id", "1",
    ])
    for name in insert_columns[4:]:
        expressions.append(
            quote_identifier(name)
            if name in legacy_columns
            else source_fields[name]
        )

    cursor.execute(
        f"INSERT INTO exam_submissions_new "
        f"({', '.join(quote_identifier(name) for name in insert_columns)}) "
        f"SELECT {', '.join(expressions)} FROM exam_submissions"
    )
    cursor.execute("DROP TABLE exam_submissions")
    cursor.execute(
        "ALTER TABLE exam_submissions_new RENAME TO exam_submissions"
    )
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
    return True


def verify_parent_preserved(
    cursor: sqlite3.Cursor,
    before: dict,
    rebuilt: bool,
) -> None:
    if not before["exists"]:
        return
    after = table_snapshot(cursor, "exam_submissions")
    if before["count"] != after["count"]:
        raise MigrationError(
            "exam_submissions: row count changed from "
            f"{before['count']} to {after['count']}"
        )
    if set(before["rows"]) != set(after["rows"]):
        raise MigrationError(
            "exam_submissions: primary-key IDs changed"
        )

    before_indexes = {
        name: index for index, name in enumerate(before["columns"])
    }
    after_indexes = {
        name: index for index, name in enumerate(after["columns"])
    }

    for submission_id, before_row in before["rows"].items():
        after_row = after["rows"][submission_id]
        for name in before["columns"]:
            if name == "attempt_no":
                continue
            if name not in after_indexes:
                continue
            if before_row[before_indexes[name]] != after_row[after_indexes[name]]:
                raise MigrationError(
                    f"exam_submissions row {submission_id}: "
                    f"column {name} changed"
                )
        if rebuilt:
            attempt_index = after_indexes["attempt_no"]
            if after_row[attempt_index] != 1:
                raise MigrationError(
                    f"exam_submissions row {submission_id}: attempt_no is not 1"
                )


def verify_required_schema(cursor: sqlite3.Cursor) -> None:
    for table, required in REQUIRED_COLUMNS.items():
        if not table_exists(cursor, table):
            raise MigrationError(f"Required table missing: {table}")
        actual = {
            row[1] for row in table_columns(cursor, table)
        }
        missing = required - actual
        if missing:
            raise MigrationError(
                f"Required table {table} is missing columns: "
                f"{sorted(missing)}"
            )


def file_hashes(paths: Iterable[Path]) -> dict[str, str]:
    result = {}
    for path in paths:
        if path.exists():
            result[str(path)] = sha256_file(path)
    return result


def resolve_target_argument(target_text: str) -> Path:
    """Resolve relative targets from the project root, never from caller cwd."""
    target = Path(target_text).expanduser()
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    return Path(os.path.abspath(str(target)))


def windows_physical_identity(path: Path) -> tuple[int, int] | None:
    """Return Windows volume/file-index identity where the API is available."""
    if os.name != "nt":
        try:
            stat_result = path.stat()
        except OSError as error:
            raise MigrationError(
                f"Cannot verify physical file identity: {error}"
            ) from error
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

    invalid_handle = wintypes.HANDLE(-1).value
    share_flags = 0x00000001 | 0x00000002 | 0x00000004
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
        error_code = ctypes.get_last_error()
        raise MigrationError(
            f"Cannot open file for physical identity verification "
            f"{path}: WinError {error_code}"
        )

    try:
        info = BY_HANDLE_FILE_INFORMATION()
        if not kernel32.GetFileInformationByHandle(
            handle,
            ctypes.byref(info),
        ):
            error_code = ctypes.get_last_error()
            raise MigrationError(
                f"Cannot verify physical file identity for {path}: "
                f"WinError {error_code}"
            )
        file_index = (info.nFileIndexHigh << 32) | info.nFileIndexLow
        return (info.dwVolumeSerialNumber, file_index)
    finally:
        if not kernel32.CloseHandle(handle):
            error_code = ctypes.get_last_error()
            raise MigrationError(
                f"Cannot close physical identity handle for {path}: "
                f"WinError {error_code}"
            )


def normalized_windows_path(path: Path) -> str:
    resolved = path.resolve(strict=False)
    text = str(resolved)
    if os.name == "nt":
        return text.casefold()
    return text


def find_windows_reparse_point(path: Path) -> Path | None:
    """Reject any junction or reparse-point component in a Windows path."""
    if os.name != "nt":
        return None

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetFileAttributesW.argtypes = (wintypes.LPCWSTR,)
    kernel32.GetFileAttributesW.restype = wintypes.DWORD

    resolved = Path(os.path.abspath(str(path)))
    drive = resolved.drive
    if not drive:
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
            raise MigrationError(
                f"Cannot inspect path component for reparse points "
                f"{current}: WinError {error_code}"
            )
        if attrs & 0x400:
            return current
    return None


def verify_support_file_aliases(target: Path, live_db: Path) -> None:
    """Reject reparse aliases for SQLite main and sidecar paths."""
    live_files = [
        live_db,
        Path(str(live_db) + "-journal"),
        Path(str(live_db) + "-wal"),
        Path(str(live_db) + "-shm"),
    ]
    for suffix in ("", "-journal", "-wal", "-shm"):
        support_path = Path(str(target) + suffix)
        if not support_path.exists():
            continue
        if support_path.is_symlink():
            raise MigrationError(
                f"Refusing symbolic-link SQLite support file: {support_path}"
            )
        reparse_point = find_windows_reparse_point(support_path)
        if reparse_point is not None:
            raise MigrationError(
                f"Refusing reparse-point SQLite support file "
                f"{support_path}: {reparse_point}"
            )
        for live_file in live_files:
            if not live_file.exists():
                continue
            try:
                if os.path.samefile(support_path, live_file):
                    raise MigrationError(
                        f"Refusing SQLite support file aliasing the live "
                        f"database family: {support_path}"
                    )
            except FileNotFoundError:
                continue
            except OSError as error:
                raise MigrationError(
                    f"Cannot verify SQLite support file identity "
                    f"{support_path}: {error}"
                ) from error


def verify_safe_target(
    target: Path,
    live_db: Path,
    isolated_db: Path,
) -> tuple[int, int]:
    lexical_target = target
    lexical_isolated = isolated_db
    lexical_live = live_db

    target_reparse = find_windows_reparse_point(lexical_target)
    if target_reparse is not None:
        raise MigrationError(
            f"Refusing reparse-point target path {lexical_target}: "
            f"{target_reparse}"
        )
    isolated_reparse = find_windows_reparse_point(lexical_isolated)
    if isolated_reparse is not None:
        raise MigrationError(
            f"Refusing reparse-point approved isolated path "
            f"{lexical_isolated}: {isolated_reparse}"
        )
    live_reparse = find_windows_reparse_point(lexical_live)
    if live_reparse is not None:
        raise MigrationError(
            f"Refusing reparse-point live database path "
            f"{lexical_live}: {live_reparse}"
        )

    target = target.resolve(strict=False)
    live_db = live_db.resolve(strict=False)
    isolated_db = isolated_db.resolve(strict=False)

    if target.is_symlink():
        raise MigrationError(
            f"Refusing symbolic-link target: {target}"
        )
    if not target.is_file():
        raise MigrationError(f"Isolated database does not exist: {target}")


    if normalized_windows_path(target) == normalized_windows_path(live_db):
        raise MigrationError(f"Refusing live database: {target}")
    if normalized_windows_path(target) != normalized_windows_path(isolated_db):
        raise MigrationError(
            "Refusing target outside the explicitly approved isolated database:\n"
            f"  approved: {isolated_db}\n"
            f"  supplied: {target}"
        )

    try:
        if os.path.samefile(target, live_db):
            raise MigrationError(
                f"Refusing target that is the live database file: {target}"
            )
        if not os.path.samefile(target, isolated_db):
            raise MigrationError(
                f"Refusing target that is not the approved isolated file: "
                f"{target}"
            )
    except FileNotFoundError as error:
        raise MigrationError(
            f"Cannot verify physical file identity: {error}"
        ) from error
    except OSError as error:
        raise MigrationError(
            f"Cannot verify physical file identity: {error}"
        ) from error

    target_identity = windows_physical_identity(target)
    live_identity = windows_physical_identity(live_db)
    isolated_identity = windows_physical_identity(isolated_db)
    if target_identity is None or live_identity is None or isolated_identity is None:
        raise MigrationError(
            "Fail closed: physical file identity could not be verified"
        )
    if (
        target_identity == live_identity
    ):
        raise MigrationError(
            f"Refusing target sharing live Windows file identity: {target}"
        )
    if target_identity != isolated_identity:
        raise MigrationError(
            f"Refusing target whose physical identity differs from the "
            f"approved isolated database: {target}"
        )
    verify_support_file_aliases(target, live_db)
    return target_identity


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Apply only Final Exam Phase 1/2 schema changes to the named "
            "isolated LearnAI database."
        )
    )
    parser.add_argument(
        "--target",
        required=True,
        help="Exact absolute or relative path to the isolated test database",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    target = resolve_target_argument(args.target)
    expected_target_identity = verify_safe_target(
        target,
        LIVE_DB,
        ISOLATED_DB,
    )

    live_protected_files = [
        LIVE_DB,
        Path(str(LIVE_DB) + "-wal"),
        Path(str(LIVE_DB) + "-shm"),
    ]
    live_before = file_hashes(live_protected_files)
    target_before_hash = sha256_file(target)

    try:
        conn = sqlite3.connect(str(target), timeout=30.0, isolation_level=None)
    except sqlite3.Error as error:
        raise MigrationError(
            f"Could not open approved isolated database safely: {error}"
        ) from error

    try:
        post_open_identity = verify_safe_target(
            target,
            LIVE_DB,
            ISOLATED_DB,
        )
        if post_open_identity != expected_target_identity:
            raise MigrationError(
                "Target physical identity changed between verification "
                "and SQLite open"
            )
    except Exception:
        conn.close()
        raise

    conn.execute("PRAGMA foreign_keys = ON")

    rebuild_needed = False
    cursor = conn.cursor()
    if table_exists(cursor, "exam_submissions"):
        legacy_columns = {
            row[1] for row in table_columns(cursor, "exam_submissions")
        }
        rebuild_needed = "attempt_no" not in legacy_columns

    if rebuild_needed:
        conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN IMMEDIATE")

    try:
        parent_before = snapshot_preserved_rows(
            cursor, "exam_submissions"
        )
        child_tables = discover_submission_child_tables(cursor)
        child_before = {
            table: snapshot_preserved_rows(cursor, table)
            for table in child_tables
        }

        cursor.execute(EXAM_PAPERS_DDL)
        cursor.execute(EXAM_QUESTIONS_DDL)
        cursor.execute(EXAM_GEN_COOLDOWNS_DDL)

        rebuilt = rebuild_exam_submissions(cursor, parent_before)

        cursor.execute(EXAM_SUBMISSION_ANSWERS_DDL)
        cursor.execute(EXAM_RETAKE_AUTHORIZATIONS_DDL)
        cursor.execute(EXAM_ATTEMPT_DRAFTS_DDL)
        cursor.execute(EXAM_DRAFT_ANSWERS_DDL)
        cursor.execute(EXAM_PROCTORING_EVENTS_DDL)

        ensure_columns(
            cursor,
            "exam_papers",
            {
                "duration_minutes":
                    "INTEGER NOT NULL DEFAULT 180 "
                    "CHECK (duration_minutes > 0)",
            },
        )
        ensure_columns(
            cursor,
            "exam_submission_answers",
            {
                "ai_suggested_marks": "REAL",
                "eval_status": "TEXT",
                "eval_confidence": "TEXT",
                "eval_detail": "TEXT",
            },
        )
        ensure_columns(
            cursor,
            "exam_submissions",
            {
                "attempt_no":
                    "INTEGER NOT NULL DEFAULT 1 CHECK (attempt_no >= 1)",
                "status":
                    "TEXT NOT NULL DEFAULT 'submitted' "
                    "CHECK (status IN ('submitted', 'evaluated', 'approved'))",
                "total_awarded": "REAL",
                "total_max": "REAL",
                "percentage": "REAL",
                "result":
                    "TEXT CHECK (result IS NULL OR result IN ('PASS', 'FAIL'))",
                "feedback": "TEXT",
                "eval_model": "TEXT",
                "eval_error": "TEXT",
                "submitted_at":
                    "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP",
                "evaluated_at": "TIMESTAMP",
                "approved_at": "TIMESTAMP",
                "approved_by": "INTEGER",
            },
        )
        ensure_columns(
            cursor,
            "exam_proctoring_events",
            {
                "submission_id":
                    "INTEGER REFERENCES exam_submissions(id)",
            },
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

        verify_parent_preserved(cursor, parent_before, rebuilt)
        for table, before in child_before.items():
            verify_snapshot_unchanged(cursor, table, before)

        verify_required_schema(cursor)

        violations = cursor.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise MigrationError(
                f"Foreign-key violations: {violations}"
            )

        integrity = cursor.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise MigrationError(
                f"SQLite integrity check failed: {integrity}"
            )

        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.close()

    live_after = file_hashes(live_protected_files)
    if live_after != live_before:
        raise MigrationError(
            "LIVE DATABASE FILE CHANGE DETECTED AFTER MIGRATION"
        )
    target_after_hash = sha256_file(target)

    print("MIGRATION COMPLETED")
    print(f"target={target}")
    print(f"target_sha256_before={target_before_hash}")
    print(f"target_sha256_after={target_after_hash}")
    print("live_database_unchanged=true")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (MigrationError, sqlite3.Error, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
